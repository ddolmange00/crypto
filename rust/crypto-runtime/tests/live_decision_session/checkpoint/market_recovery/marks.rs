//! Held upgrades and acknowledged Range marks use the original native selector and cold owner.
use super::*;
use crate::checkpoint::recovery::minute_admission::{Changed, append_admission, guard, page};
use crypto_domain::shadow::MarkSource;
use crypto_runtime::live::ingest::{ClosedMinutePlan, ClosedMinutePollCommand};
use crypto_runtime::live::recorder::checkpoint::recovery::{
    RecorderRecovery, recover_recorder_from_checkpoint_guarded,
};
use crypto_store::holdout::HoldoutLedger;

fn rest(request: &PublicRestRequest, body: serde_json::Value, at: Ts) -> Fallible<IngestInput> {
    Ok(IngestInput::RestPolled {
        endpoint: request.endpoint(),
        symbol: request.symbol(),
        frames: decode_rest_body(request, body.to_string().as_bytes(), at)?,
        trade_poll: None,
        at,
    })
}

#[test]
fn held_sampled_mark_is_upgraded_by_native_official_selector_and_staged_once() -> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    let path = root.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    let lake = root.path().join("lake");
    std::fs::create_dir_all(&lake)?;
    let mut sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let captured = Ts(SYNTH_START + 134 * Dur::SECOND.0);
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        for second in [10, 70, 130] {
            let at = Ts(SYNTH_START + second * Dur::SECOND.0);
            core.apply_input_observed(rest(&PublicRestRequest::premium_index(Symbol::BTC), json!({
                "symbol":"BTCUSDT","markPrice":"100","indexPrice":"100",
                "estimatedSettlePrice":"100","lastFundingRate":"0.0001",
                "nextFundingTime":(SYNTH_START+8*Dur::HOUR.0)/1000,"interestRate":"0.0001","time":at.0/1000,
            }), at)?, &mut sink, &mut session)?;
        }
        core.apply_input_observed(
            rest_bar(
                Symbol::BTC,
                Ts(SYNTH_START),
                Ts(captured.0 - Dur::SECOND.0),
                "101",
            )?,
            &mut sink,
            &mut session,
        )?;
        assert!(session.execute_ready(&mut core, &mut sink, Ts(captured.0 - Dur::SECOND.0))?);
        session.record_store_checkpoint(
            &mut core,
            &sink,
            root.path(),
            "state",
            captured,
            limits(),
        )?;
    }
    let chain = *kernel.chain();
    let summary = kernel.state().build_summary();
    drop(sink);
    drop(core);
    drop(kernel);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = ledger.verify()?;
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let end = tape
        .records()
        .collect::<Result<Vec<_>, _>>()?
        .last()
        .ok_or("physical end")?
        .tape_seq;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: root.path(),
        checkpoint_seq: before.last_seq,
        tape: &tape,
        tape_range: Some((1, end)),
        artifact_limits: limits().artifact,
        kernel_limits: limits().kernel,
    };
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    let started = Ts(SYNTH_START + 140 * Dur::SECOND.0);
    let history = PublicationHistory::load(
        &PublicationRequest {
            lake_root: &lake,
            window: StagingWindow {
                t0_us: SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
                t1_us: started.0.div_euclid(MINUTE) * MINUTE,
            },
            cutoff_us: started.0,
            budget: PublicationBudget {
                max_rows: 1000,
                max_files: 100,
                max_jobs: 100,
                max_bytes: 64 << 20,
            },
        },
        &Allow,
    )?;
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let mut market =
        recovered.begin_market_reconciliation(sink, history, started, limits().live)?;
    assert_eq!(market.held_mark_count(), 1);
    let official_at = Ts(SYNTH_START + 150 * Dur::SECOND.0);
    let open = SYNTH_START + MINUTE;
    market.apply_input(rest(
        &PublicRestRequest::mark_price_klines_1m(Symbol::BTC, 2)?,
        json!([[
            open / 1000,
            "100",
            "104",
            "98",
            "102",
            "0",
            (open + MINUTE) / 1000 - 1,
            "0",
            0,
            "0",
            "0",
            "0"
        ]]),
        official_at,
    )?)?;
    assert_eq!(market.held_mark_count(), 0);
    let recorder = RecorderPolicy::initial();
    let flush = Ts((SYNTH_START.div_euclid(Dur::HOUR.0) + 1) * Dur::HOUR.0
        + recorder.rollup_close_grace.0
        + recorder.mark_official_window.0
        + Dur::SECOND.0);
    market.evaluate(flush)?;
    let published = PublicationHistory::load(
        &PublicationRequest {
            lake_root: &lake,
            window: StagingWindow {
                t0_us: SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
                t1_us: flush.0.div_euclid(MINUTE) * MINUTE,
            },
            cutoff_us: flush.0,
            budget: PublicationBudget {
                max_rows: 1000,
                max_files: 100,
                max_jobs: 100,
                max_bytes: 64 << 20,
            },
        },
        &Allow,
    )?;
    let expected = MarkRow {
        open_time_us: open,
        revision: 0,
        available_at_us: official_at.0,
        open_e8: 10_000_000_000,
        high_e8: 10_400_000_000,
        low_e8: 9_800_000_000,
        close_e8: 10_200_000_000,
        mark_source: MarkSource::MarkOfficial,
    };
    assert_eq!(published.read_mark(Symbol::BTC, open), Some(&expected));
    let staged = market.sink_counters().jobs_staged;
    market.evaluate(Ts(flush.0 + Dur::SECOND.0))?;
    assert_eq!(market.sink_counters().jobs_staged, staged);
    assert_eq!(market.kernel().chain(), &chain);
    assert_eq!(market.kernel().state().build_summary(), summary);
    assert_eq!(ledger.verify()?, before);
    Ok(())
}

fn first_official_cut(
    session: &mut DecisionSession<'_, '_>,
    core: &mut RecorderCore,
    sink: &mut StoreRollupSink,
) -> Fallible<()> {
    let receipt = Ts(SYNTH_START + MINUTE + 2 * Dur::SECOND.0);
    for symbol in CORE_SYMBOLS {
        core.apply_input_observed(
            rest_bar(symbol, Ts(SYNTH_START), receipt, "101")?,
            sink,
            session,
        )?;
        core.apply_input_observed(
            rest(
                &PublicRestRequest::mark_price_klines_1m(symbol, 2)?,
                json!([[
                    SYNTH_START / 1000,
                    "100",
                    "110",
                    "90",
                    "101",
                    "1",
                    (SYNTH_START + MINUTE) / 1000 - 1,
                    "100",
                    1,
                    "0.5",
                    "50",
                    "0"
                ]]),
                receipt,
            )?,
            sink,
            session,
        )?;
    }
    assert!(session.execute_ready(core, sink, Ts(receipt.0 + Dur::SECOND.0))?);
    assert_eq!(session.committed_cuts(), 1);
    assert_eq!(session.pending_count(), 0);
    Ok(())
}

fn record_authorized_mark_range(
    root: &Path,
    config: &KernelConfig,
    guard: &HoldoutLedger,
) -> Fallible<(ClosedMinutePlan, crypto_runtime::chain::HashChain)> {
    let path = root.join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(config, sources()?, Some(writer(&path, config)?))?;
    let mut original_core = core();
    std::fs::create_dir(root.join("lake"))?;
    let mut sink = StoreRollupSink::open(
        store_config(root),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let authorized = Ts(SYNTH_START + 3 * MINUTE + Dur::SECOND.0);
    let captured = Ts(authorized.0 + Dur::SECOND.0);
    let plan;
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        first_official_cut(&mut session, &mut original_core, &mut sink)?;
        let armed = Ts(SYNTH_START + 64 * Dur::SECOND.0);
        session.arm_closed_minute_catchup(&mut original_core, armed)?;
        session.record_store_checkpoint(
            &mut original_core,
            &sink,
            root,
            "armed",
            armed,
            limits(),
        )?;
        let command =
            session.prepare_closed_minute_command(&mut original_core, guard, 2, authorized)?;
        let ClosedMinutePollCommand::Range(original_plan) = command else {
            return Err("original bounded Range was not prepared".into());
        };
        plan = original_plan;
        assert_eq!(plan.start, Ts(SYNTH_START + MINUTE));
        assert_eq!(plan.end, Ts(SYNTH_START + 3 * MINUTE));
        append_admission(
            &mut session,
            &mut original_core,
            &mut sink,
            guard,
            command,
            authorized,
            Changed::None,
        )?;
        session.record_store_checkpoint(
            &mut original_core,
            &sink,
            root,
            "range",
            captured,
            limits(),
        )?;
    }
    let chain = *kernel.chain();
    // The original first minute is positively published before the native owners are destroyed.
    sink.close(captured)?;
    drop(original_core);
    drop(kernel);
    Ok((plan, chain))
}

fn mark_history(root: &Path, at: Ts) -> Fallible<PublicationHistory> {
    Ok(PublicationHistory::load(
        &PublicationRequest {
            lake_root: &root.join("lake"),
            window: StagingWindow {
                t0_us: SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
                t1_us: at.0.div_euclid(MINUTE) * MINUTE,
            },
            cutoff_us: at.0,
            budget: PublicationBudget {
                max_rows: 1000,
                max_files: 100,
                max_jobs: 100,
                max_bytes: 64 << 20,
            },
        },
        &Allow,
    )?)
}

fn cold_mark_owner<'a>(
    root: &Path,
    config: &'a KernelConfig,
    ledger: &LedgerReader,
    guard: &HoldoutLedger,
) -> Fallible<RecorderRecovery<'a>> {
    let tape = TapeReader::open(&root.join("tape"))?;
    let end = tape
        .records()
        .try_fold(0, |_, row| row.map(|r| r.tape_seq))?;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger,
        checkpoint_root: root,
        checkpoint_seq: ledger.verify()?.last_seq,
        tape: &tape,
        tape_range: Some((1, end)),
        artifact_limits: limits().artifact,
        kernel_limits: limits().kernel,
    };
    Ok(recover_recorder_from_checkpoint_guarded(
        config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
        guard,
    )?)
}

fn official_row(open: Ts, receipt: Ts) -> MarkRow {
    MarkRow {
        open_time_us: open.0,
        revision: 0,
        available_at_us: receipt.0,
        open_e8: 10_000_000_000,
        high_e8: 11_000_000_000,
        low_e8: 9_000_000_000,
        close_e8: 10_100_000_000,
        mark_source: MarkSource::MarkOfficial,
    }
}

fn assert_delayed_official_pending(
    snapshot: &DecisionInputsSnapshot,
    plan: ClosedMinutePlan,
    receipt: Ts,
) -> Fallible<()> {
    // Each actual R1 minute has its bar and rich source fact; the official R3 is independent.
    assert_eq!(snapshot.pending.len(), CORE_SYMBOLS.len() * 2 * 3);
    let mut sequences = BTreeSet::new();
    let mut identities = BTreeSet::new();
    for pending in &snapshot.pending {
        assert!(sequences.insert(pending.envelope.ingest_seq.ok_or("native input sequence")?));
        assert!(identities.insert(pending.envelope.event_id));
    }
    for symbol in CORE_SYMBOLS {
        for open in [plan.start, Ts(plan.start.0 + MINUTE)] {
            assert_pending_bar_sources(snapshot, symbol, open, receipt)?;
            let pending = snapshot.pending.iter().find(|pending| {
                pending.envelope.symbol == Some(symbol)
                    && matches!(&pending.body, EventPayload::Mark(mark) if mark.open_time == open)
            }).ok_or("original delayed official R3")?;
            assert_eq!(pending.envelope.stream.as_str(), "R3");
            assert_eq!(pending.envelope.source_event_time, Some(open));
            assert_eq!(pending.envelope.received_at, receipt);
            assert_eq!(pending.envelope.available_at, receipt);
            assert_eq!(pending.close, Ts(open.0 + MINUTE));
            assert_eq!(pending.envelope.payload_hash, pending.body.digest()?);
            let EventPayload::Mark(fact) = &pending.body else {
                return Err("native official body".into());
            };
            let (ohlc, original_receipt) = fact.official.ok_or("official slot")?;
            assert_eq!(original_receipt, receipt);
            assert_eq!(
                (ohlc.open.0, ohlc.high.0, ohlc.low.0, ohlc.close.0),
                (
                    10_000_000_000,
                    11_000_000_000,
                    9_000_000_000,
                    10_100_000_000
                )
            );
            assert!(fact.ws.is_none() && fact.sampled.is_none() && fact.last.is_none());
        }
    }
    Ok(())
}

#[test]
fn acknowledged_range_official_marks_after_handoff_preserve_receipt_through_recheckpoint_and_cold()
-> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    let guard = guard()?;
    let (plan, chain) = record_authorized_mark_range(root.path(), &config, &guard)?;
    let path = root.path().join("ledger.sqlite3");
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let original_rows = ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    let started = Ts(SYNTH_START + 4 * MINUTE + 10 * Dur::SECOND.0);
    let receipt = Ts(SYNTH_START + 5 * MINUTE + 5 * Dur::SECOND.0);
    assert!(plan.end < started && started < receipt);
    // A plain public sink cannot admit the same unknown historical minute. Only the original
    // acknowledged Range lent by the native selector may authorize the later adapter output.
    {
        let mut public_sink = StoreRollupSink::open(
            store_config(root.path()),
            &RecorderPolicy::initial(),
            Box::new(PlentyOfSpace),
        )?;
        public_sink.reconcile_publications(mark_history(root.path(), started)?)?;
        assert!(
            public_sink
                .record_mark(Symbol::BTC, official_row(plan.start, receipt))
                .is_err()
        );
        assert_eq!(public_sink.counters().jobs_staged, 0);
    }
    let recovered = cold_mark_owner(root.path(), &config, &ledger, &guard)?;
    assert_eq!(recovered.completed_steps(), 1);
    assert!(
        recovered
            .durable_pending_snapshot(started, limits().live)?
            .pending
            .is_empty()
    );
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let mut market = recovered.begin_market_reconciliation(
        sink,
        mark_history(root.path(), started)?,
        started,
        limits().live,
    )?;
    assert_eq!(market.held_mark_count(), 0);
    let covered = Ts(receipt.0 - Dur::SECOND.0);
    for symbol in CORE_SYMBOLS {
        market.apply_input(trade_poll(symbol, None, &[], covered)?)?;
    }
    market.evaluate(covered)?;
    let mut resumed = market.resume_decisions(*writer(&path, &config)?, covered)?;
    for endpoint in [RestEndpoint::Klines1m, RestEndpoint::MarkPriceKlines1m] {
        for symbol in CORE_SYMBOLS {
            resumed.apply_input(page(endpoint, symbol, plan, receipt)?)?;
        }
    }
    assert_eq!(resumed.pending_count()?, CORE_SYMBOLS.len() * 2 * 3);
    assert_eq!(resumed.core().counters().marks, 15);
    let selectors = serde_json::to_vec(
        &resumed
            .core()
            .capture_snapshot_checked(receipt, limits().live)?
            .selectors,
    )?;
    // Genuine full-page retries keep their original selected receipt and pending identities.
    for symbol in CORE_SYMBOLS {
        resumed.apply_input(page(
            RestEndpoint::MarkPriceKlines1m,
            symbol,
            plan,
            Ts(receipt.0 + 1000),
        )?)?;
    }
    assert_eq!(resumed.pending_count()?, CORE_SYMBOLS.len() * 2 * 3);
    assert_eq!(resumed.core().counters().marks, 15);
    let captured = Ts(receipt.0 + Dur::SECOND.0);
    resumed.record_store_checkpoint(root.path(), "delayed_marks", captured, limits())?;
    assert_eq!(resumed.kernel().chain(), &chain);
    drop(resumed);
    assert_eq!(
        ledger
            .rows_after(0)
            .take(original_rows.len())
            .collect::<Result<Vec<_>, _>>()?,
        original_rows
    );
    let recovered = cold_mark_owner(root.path(), &config, &ledger, &guard)?;
    assert_eq!(recovered.completed_steps(), 1);
    assert_eq!(recovered.kernel().chain(), &chain);
    assert_eq!(
        serde_json::to_vec(
            &recovered
                .checkpoint_core()
                .capture_snapshot_checked(captured, limits().live)?
                .selectors,
        )?,
        selectors
    );
    let pending = recovered.durable_pending_snapshot(captured, limits().live)?;
    assert_delayed_official_pending(&pending, plan, receipt)?;
    let original_pending = serde_json::to_vec(&pending.pending)?;
    let restart = Ts(receipt.0 + 10 * Dur::SECOND.0);
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let mut market = recovered.begin_market_reconciliation(
        sink,
        mark_history(root.path(), restart)?,
        restart,
        limits().live,
    )?;
    assert_eq!(
        serde_json::to_vec(&market.pending_snapshot(restart, limits().live)?.pending)?,
        original_pending
    );
    let recorder = RecorderPolicy::initial();
    let flush = Ts((SYNTH_START.div_euclid(Dur::HOUR.0) + 1) * Dur::HOUR.0
        + recorder.rollup_close_grace.0
        + recorder.mark_official_window.0
        + Dur::SECOND.0);
    market.evaluate(flush)?;
    let published = mark_history(root.path(), flush)?;
    for symbol in CORE_SYMBOLS {
        for open in [plan.start, Ts(plan.start.0 + MINUTE)] {
            assert_eq!(
                published.read_mark(symbol, open.0),
                Some(&official_row(open, receipt))
            );
        }
    }
    let staged = market.sink_counters().jobs_staged;
    assert!(staged > 0);
    market.evaluate(Ts(flush.0 + Dur::SECOND.0))?;
    assert_eq!(market.sink_counters().jobs_staged, staged);
    assert_eq!(market.kernel().chain(), &chain);
    assert_eq!(
        serde_json::to_vec(&market.pending_snapshot(flush, limits().live)?.pending)?,
        original_pending
    );
    drop(market);
    let mut public_sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    public_sink.reconcile_publications(published)?;
    public_sink.record_mark(Symbol::BTC, official_row(plan.start, receipt))?;
    assert_eq!(public_sink.counters().rows_reconciled, 1);
    assert_eq!(public_sink.counters().jobs_staged, 0);
    let mut changed = official_row(plan.start, receipt);
    changed.close_e8 += 100_000_000;
    assert!(public_sink.record_mark(Symbol::BTC, changed).is_err());
    Ok(())
}
