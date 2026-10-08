//! Pure native owners and isolated Tape fixture; synthetic marker receipts are no production authority.
use super::*;
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Px, Vol};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::time::Tf;
use crypto_runtime::live::ingest::{
    ClosedMinutePlan, ClosedMinutePollCommand, MinuteAdmissionReceipt,
};
use crypto_store::holdout::HoldoutLedger;

fn history() -> Fallible<Vec<OwnedSymbolSource<'static>>> {
    let mut seeds = sources()?;
    for source in &mut seeds {
        source.history_start = Ts(SYNTH_START - MINUTE);
        source.book.apply_minute(Bar::try_from(BarFields {
            series_id: SeriesId {
                venue: Venue::BinanceUm,
                symbol: source.symbol,
                origin: SeriesOrigin::Native,
            },
            tf: Tf::M1,
            open_time: source.history_start,
            open: Px(100_00000000),
            high: Px(110_00000000),
            low: Px(90_00000000),
            close: Px(100_00000000),
            volume: Vol(1_00000000),
            finalized: true,
            bar_source_revision: 0,
            late: false,
        })?)?;
    }
    Ok(seeds)
}
fn guard() -> Fallible<HoldoutLedger> {
    // Fabricated minutes own a separate canonical chain; no repository lock is opened.
    let root = tempfile::Builder::new()
        .prefix("crypto-catchup-holdout-")
        .tempdir()?;
    let path = root.path().join("holdout.jsonl");
    let mut seed = crypto_domain::canonical::encode_canonical(&json!({
        "schema": "crypto.v3.holdout_ledger.v1", "seq": 1, "prev_sha256": "0".repeat(64),
        "kind": "BURNED", "id": "SYNTHETIC-CATCHUP", "identity": null, "unit": null,
        "venue": "*", "symbols": CORE_SYMBOLS, "reason": "fabricated native owner fixture",
        "source": "live_decision_session/catchup.rs", "created_at_us": SYNTH_START,
        "window": {"t0_us": SYNTH_START - MINUTE, "t1_us": SYNTH_START + 16 * MINUTE,
            "end_open": false}
    }))?;
    seed.push(b'\n');
    std::fs::write(&path, seed)?;
    Ok(HoldoutLedger::load(&path)?)
}
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 10_000,
        max_string_bytes: 100_000,
    }
}
// Component protocol fixture only. Production acknowledgements originate in typed Tape metadata.
fn receipt(sequence: u64) -> MinuteAdmissionReceipt {
    MinuteAdmissionReceipt {
        tape_sequence: sequence,
        prefix_digest: Digest32([1; 32]),
        admission_digest: Digest32([2; 32]),
    }
}
fn page(
    endpoint: RestEndpoint,
    symbol: Symbol,
    plan: ClosedMinutePlan,
    at: Ts,
) -> Fallible<IngestInput> {
    let request = PublicRestRequest::closed_minutes(endpoint, symbol, plan)?;
    let rows: Vec<_> = (0..(plan.end.0 - plan.start.0) / MINUTE)
        .map(|i| {
            let open = plan.start.0 + i * MINUTE;
            json!([
                open / 1000,
                "100",
                "110",
                "90",
                "101",
                "1",
                (open + MINUTE) / 1000 - 1,
                "100",
                1,
                "0.5",
                "50",
                "0"
            ])
        })
        .collect();
    Ok(IngestInput::RestPolled {
        endpoint,
        symbol,
        frames: decode_rest_body(&request, json!(rows).to_string().as_bytes(), at)?,
        trade_poll: None,
        at,
    })
}
fn range(command: ClosedMinutePollCommand) -> Fallible<ClosedMinutePlan> {
    if let ClosedMinutePollCommand::Range(plan) = command {
        Ok(plan)
    } else {
        Err("expected bounded Range".into())
    }
}

#[test]
fn sealed_window_requires_all_core5_marks_and_tracks_moving_clock_and_finish() -> Fallible<()> {
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, history()?, None)?;
    let mut core = core();
    let mut sink = AcceptCut::new()?;
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
    let armed = Ts(SYNTH_START + 5 * Dur::SECOND.0);
    session.arm_closed_minute_catchup(&mut core, armed)?;
    assert!(
        session
            .capture_snapshot_checked(&core, armed, limits())?
            .inputs
            .catchup
            .is_some()
    );
    let now = Ts(SYNTH_START + 3 * MINUTE + Dur::SECOND.0);
    let command = session.prepare_closed_minute_command(&mut core, &guard()?, 1500, now)?;
    let plan = range(command)?;
    assert!(
        session
            .capture_snapshot_checked(&core, now, limits())
            .is_err()
    );
    assert_eq!(
        session.read_pending_closed_minute_admission()?,
        Some(command)
    );
    session.acknowledge_closed_minute_admission(&mut core, command, receipt(1))?;
    session.acknowledge_closed_minute_admission(&mut core, command, receipt(1))?;
    assert!(
        session
            .acknowledge_closed_minute_admission(&mut core, command, receipt(2))
            .is_err()
    );
    assert_eq!(
        session.read_closed_minute_admission_receipt(command)?,
        Some(receipt(1))
    );
    let received = Ts(now.0 + 1000);
    for symbol in CORE_SYMBOLS {
        feed(
            &mut core,
            &mut session,
            page(RestEndpoint::Klines1m, symbol, plan, received)?,
        )?;
    }
    for symbol in CORE_SYMBOLS
        .into_iter()
        .filter(|symbol| *symbol != Symbol::BNB)
    {
        feed(
            &mut core,
            &mut session,
            page(RestEndpoint::MarkPriceKlines1m, symbol, plan, received)?,
        )?;
    }
    assert!(!session.execute_ready(&mut core, &mut sink, Ts(received.0 + 1000))?);
    assert!(sink.records.is_empty());
    feed(
        &mut core,
        &mut session,
        page(RestEndpoint::MarkPriceKlines1m, Symbol::BNB, plan, received)?,
    )?;
    // The same authorized window remains valid while the actual fixture clock moves another minute.
    let moved = Ts(SYNTH_START + 4 * MINUTE + Dur::SECOND.0);
    assert_eq!(
        session.prepare_closed_minute_command(&mut core, &guard()?, 1500, moved)?,
        command
    );
    assert_eq!(
        session
            .capture_snapshot_checked(&core, moved, limits())?
            .inputs
            .recovery_late_through,
        Some(Ts(SYNTH_START + 4 * MINUTE))
    );
    for i in 0..3 {
        assert!(session.execute_ready(&mut core, &mut sink, Ts(moved.0 + i + 1))?);
    }
    let next =
        session.prepare_closed_minute_command(&mut core, &guard()?, 1500, Ts(moved.0 + 10))?;
    let second = range(next)?;
    assert_eq!(second.start, plan.end);
    assert_eq!(second.end, Ts(SYNTH_START + 4 * MINUTE));
    session.acknowledge_closed_minute_admission(&mut core, next, receipt(2))?;
    let second_receipt = Ts(moved.0 + 20);
    for endpoint in [RestEndpoint::Klines1m, RestEndpoint::MarkPriceKlines1m] {
        for symbol in CORE_SYMBOLS {
            feed(
                &mut core,
                &mut session,
                page(endpoint, symbol, second, second_receipt)?,
            )?;
        }
    }
    assert!(session.execute_ready(&mut core, &mut sink, Ts(moved.0 + 30))?);
    let finished =
        session.prepare_closed_minute_command(&mut core, &guard()?, 1500, Ts(moved.0 + 40))?;
    assert_eq!(finished, ClosedMinutePollCommand::Ordinary);
    assert!(
        session
            .capture_snapshot_checked(&core, Ts(moved.0 + 40), limits())
            .is_err()
    );
    session.acknowledge_closed_minute_admission(&mut core, finished, receipt(3))?;
    session.capture_snapshot_checked(&core, Ts(moved.0 + 50), limits())?;
    let cuts = crypto_runtime::decision_tape::decode_steps(&sink.records)?;
    assert_eq!(cuts.len(), 4);
    for cut in cuts {
        for event in &cut.batch.events {
            if let Some(EventPayload::Bar(bar)) = cut.payloads.get(&event.event_id) {
                assert!(bar.late);
                assert_eq!(
                    event.available_at,
                    if bar.open_time < second.start {
                        received
                    } else {
                        second_receipt
                    }
                );
            }
        }
    }
    // A partial original next-minute prefix survives finished->armed without overwriting receipt.
    let original = Ts(SYNTH_START + 5 * MINUTE + Dur::SECOND.0);
    feed(
        &mut core,
        &mut session,
        rest_bar(Symbol::BTC, Ts(SYNTH_START + 4 * MINUTE), original, "101")?,
    )?;
    let old = ClosedMinutePlan::authorize(
        &guard()?,
        Ts(SYNTH_START + 4 * MINUTE),
        Ts(SYNTH_START + 5 * MINUTE),
        1,
        original,
    )?;
    for symbol in CORE_SYMBOLS {
        feed(
            &mut core,
            &mut session,
            page(RestEndpoint::MarkPriceKlines1m, symbol, old, original)?,
        )?;
    }
    let rearm = Ts(SYNTH_START + 6 * MINUTE + Dur::SECOND.0);
    session.arm_closed_minute_catchup(&mut core, rearm)?;
    let snapshot = session.capture_snapshot_checked(&core, rearm, limits())?;
    assert_eq!(
        snapshot
            .inputs
            .catchup
            .as_ref()
            .and_then(|proof| proof.previous_admission),
        Some(receipt(3))
    );
    let command = session.prepare_closed_minute_command(&mut core, &guard()?, 1500, rearm)?;
    let plan = range(command)?;
    session.acknowledge_closed_minute_admission(&mut core, command, receipt(4))?;
    for symbol in CORE_SYMBOLS {
        feed(
            &mut core,
            &mut session,
            page(RestEndpoint::Klines1m, symbol, plan, Ts(rearm.0 + 1000))?,
        )?;
    }
    // First-minute facts are complete, but the current R3 pages have not all been received.
    assert!(!session.execute_ready(&mut core, &mut sink, Ts(rearm.0 + 1500))?);
    for symbol in CORE_SYMBOLS {
        feed(
            &mut core,
            &mut session,
            page(
                RestEndpoint::MarkPriceKlines1m,
                symbol,
                plan,
                Ts(rearm.0 + 1600),
            )?,
        )?;
    }
    assert!(session.execute_ready(&mut core, &mut sink, Ts(rearm.0 + 2000))?);
    let cuts = crypto_runtime::decision_tape::decode_steps(&sink.records)?;
    let last = cuts.last().ok_or("last partial-prefix cut")?;
    for event in &last.batch.events {
        if event.symbol == Some(Symbol::BTC)
            && matches!(
                last.payloads.get(&event.event_id),
                Some(EventPayload::Bar(_) | EventPayload::Mark(_))
            )
        {
            assert_eq!(event.available_at, original);
        }
    }
    Ok(())
}

#[test]
fn full_original_partial_checkpoint_preserves_rows_and_reports_capacity_failure() -> Fallible<()> {
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, history()?, None)?;
    let mut core = core();
    let mut bounded = policy();
    bounded.max_pending_events = 15;
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), bounded)?;
    for i in 0..5 {
        let open = Ts(SYNTH_START + i * MINUTE);
        let received = Ts(open.0 + MINUTE + Dur::SECOND.0);
        feed(
            &mut core,
            &mut session,
            rest_bar(Symbol::BTC, open, received, "101")?,
        )?;
        let original =
            ClosedMinutePlan::authorize(&guard()?, open, Ts(open.0 + MINUTE), 1, received)?;
        feed(
            &mut core,
            &mut session,
            page(
                RestEndpoint::MarkPriceKlines1m,
                Symbol::BTC,
                original,
                received,
            )?,
        )?;
    }
    assert_eq!(session.pending_count(), 15);
    let now = Ts(SYNTH_START + 6 * MINUTE + Dur::SECOND.0);
    session.arm_closed_minute_catchup(&mut core, now)?;
    let error = session
        .prepare_closed_minute_command(&mut core, &guard()?, 1500, now)
        .err().ok_or("invalid catchup unexpectedly admitted")?;
    assert!(
        error
            .to_string()
            .contains("startup backfill has no bounded pending capacity")
    );
    assert_eq!(session.pending_count(), 15);
    assert_eq!(session.committed_cuts(), 0);
    assert!(session.read_pending_closed_minute_admission()?.is_none());
    Ok(())
}

#[test]
fn original_scalar_internal_hole_and_incomplete_window_fail_before_consumption() -> Fallible<()> {
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, history()?, None)?;
    let mut core = core();
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
    feed(
        &mut core,
        &mut session,
        rest_bar(
            Symbol::BTC,
            Ts(SYNTH_START + MINUTE),
            Ts(SYNTH_START + 2 * MINUTE + 1000),
            "101",
        )?,
    )?;
    assert!(
        session
            .arm_closed_minute_catchup(&mut core, Ts(SYNTH_START + 3 * MINUTE))
            .is_err()
    );
    assert_eq!(session.committed_cuts(), 0);
    let mut kernel = Kernel::create_owned(&config, history()?, None)?;
    let mut core = super::core();
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
    session.arm_closed_minute_catchup(&mut core, Ts(SYNTH_START + 1000))?;
    let now = Ts(SYNTH_START + 2 * MINUTE + 1000);
    let locked = HoldoutLedger::load(
        &Path::new(env!("CARGO_MANIFEST_DIR")).join("../../config/v3/holdout_ledger.jsonl"),
    )?;
    let denied = session
        .prepare_closed_minute_command(&mut core, &locked, 1500, now)
        .err().ok_or("locked catchup unexpectedly admitted")?;
    assert!(denied.to_string().contains("FINAL_LOCK"));
    assert!(session.read_pending_closed_minute_admission()?.is_none());
    assert_eq!(session.committed_cuts(), 0);
    let command = session.prepare_closed_minute_command(&mut core, &guard()?, 1500, now)?;
    let plan = range(command)?;
    session.acknowledge_closed_minute_admission(&mut core, command, receipt(1))?;
    let mut hole = page(RestEndpoint::Klines1m, Symbol::BTC, plan, Ts(now.0 + 1000))?;
    if let IngestInput::RestPolled { frames, .. } = &mut hole {
        frames.remove(0);
    }
    assert!(feed(&mut core, &mut session, hole).is_err());
    assert_eq!(session.committed_cuts(), 0);
    assert!(
        session
            .kernel()
            .read_native_minute_tails()
            .values()
            .all(|tail| *tail == Some(Ts(SYNTH_START)))
    );
    Ok(())
}

#[test]
fn waiting_rollover_keeps_original_sample_pending_without_publishing_future_mark() -> Fallible<()> {
    let config = kernel_config()?;
    let mut kernel = Kernel::create_owned(&config, history()?, None)?;
    let mut core = core();
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
    feed(
        &mut core,
        &mut session,
        IngestInput::WsConnected {
            route: WsRoute::Market,
            epoch: 1,
            pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::MarkPrice1s)]),
            at: Ts(SYNTH_START),
        },
    )?;
    for i in 0..3 {
        core.apply_input_observed_before(
            ws_sample(Ts(SYNTH_START + i * MINUTE + 10 * Dur::SECOND.0), "105"),
            Ts(SYNTH_START),
            &mut Capture,
            &mut session,
        )?;
    }
    let now = Ts(SYNTH_START + 3 * MINUTE + Dur::SECOND.0);
    core.evaluate_observed_before(now, Ts(SYNTH_START), &mut Capture, &mut session)?;
    let before = core.capture_snapshot_checked(now, limits())?;
    let mark = before
        .selectors
        .iter()
        .find(|(symbol, _)| *symbol == Symbol::BTC)
        .ok_or("BTC pending selector")?;
    assert!(mark.1.last_emitted.is_none());
    assert!(!mark.1.pending.is_empty());
    session.arm_closed_minute_catchup(&mut core, now)?;
    let armed = session.capture_snapshot_checked(&core, now, limits())?;
    let original = armed
        .inputs
        .pending
        .iter()
        .find(|p| {
            matches!(p.body,EventPayload::Mark(mark)
        if mark.open_time==Ts(SYNTH_START+MINUTE) && mark.ws.is_some())
        })
        .ok_or("original future sampled owner")?;
    assert_eq!(
        original.envelope.received_at,
        Ts(SYNTH_START + 2 * MINUTE + 10 * Dur::SECOND.0 + 1000)
    );
    assert_eq!(session.committed_cuts(), 0);
    Ok(())
}

#[test]
fn pending_bars_use_original_pending_budget_and_restore_rejects_unowned_or_changed_ids()
-> Fallible<()> {
    let mut bounded = policy();
    bounded.retained_minutes = 2;
    bounded.max_pending_events = 6;
    let seed = Ts(SYNTH_START);
    let mut inputs = DecisionInputs::new(seed, bounded)?;
    let mut producer = core();
    for i in 0..3 {
        let open = Ts(SYNTH_START + i * MINUTE);
        feed(
            &mut producer,
            &mut inputs,
            rest_bar(
                Symbol::BTC,
                open,
                Ts(open.0 + MINUTE + Dur::SECOND.0),
                "101",
            )?,
        )?;
    }
    // All three raw bar identities are pending, despite the completed-history budget of two.
    assert_eq!(inputs.pending_count(), bounded.max_pending_events);
    let at = Ts(SYNTH_START + 4 * MINUTE);
    let snapshot = inputs.capture_snapshot_checked(at, limits())?;
    assert_eq!(snapshot.bars.len(), 3);
    let restored =
        DecisionInputs::restore_snapshot_checked(snapshot.clone(), at, seed, bounded, limits())?;
    assert_eq!(
        serde_json::to_vec(&restored.capture_snapshot_checked(at, limits())?)?,
        serde_json::to_vec(&snapshot)?
    );
    let mut changed = snapshot.clone();
    changed.bars[0].2.0[0] ^= 1;
    assert!(
        DecisionInputs::restore_snapshot_checked(changed, at, seed, bounded, limits()).is_err()
    );
    let mut unowned = snapshot.clone();
    unowned.pending.retain(|pending| {
        !matches!(&pending.body,
        EventPayload::Bar(bar) if bar.open_time == seed)
    });
    assert!(
        DecisionInputs::restore_snapshot_checked(unowned, at, seed, bounded, limits()).is_err()
    );
    let mut over_pending = snapshot.clone();
    over_pending.pending.push(over_pending.pending[0].clone());
    assert!(
        DecisionInputs::restore_snapshot_checked(over_pending, at, seed, bounded, limits())
            .is_err()
    );
    let mut over_total = snapshot.clone();
    let limit = CORE_SYMBOLS.len() * bounded.retained_minutes + bounded.max_pending_events;
    over_total.bars = (0..=limit)
        .map(|i| {
            (
                Symbol::BTC,
                Ts(SYNTH_START + i as i64 * MINUTE),
                Digest32([1; 32]),
            )
        })
        .collect();
    assert!(
        DecisionInputs::restore_snapshot_checked(over_total, at, seed, bounded, limits())
            .err()
            .is_some_and(|error| error
                .to_string()
                .contains("retained and pending bar identity budget exceeded"))
    );
    assert!(
        feed(
            &mut producer,
            &mut inputs,
            rest_bar(
                Symbol::BTC,
                Ts(SYNTH_START + 3 * MINUTE),
                Ts(SYNTH_START + 4 * MINUTE + Dur::SECOND.0),
                "101"
            )?
        )
        .is_err()
    );
    assert!(
        inputs
            .capture_snapshot_checked(Ts(at.0 + Dur::SECOND.0), limits())
            .is_err()
    );

    let mut tiny_bytes = bounded;
    tiny_bytes.max_pending_bytes = 1;
    let mut byte_inputs = DecisionInputs::new(seed, tiny_bytes)?;
    assert!(
        feed(
            &mut core(),
            &mut byte_inputs,
            rest_bar(
                Symbol::BTC,
                seed,
                Ts(seed.0 + MINUTE + Dur::SECOND.0),
                "101"
            )?
        )
        .is_err()
    );
    Ok(())
}
