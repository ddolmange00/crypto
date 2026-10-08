//! Authentic pre-row metadata and whole public pages, through isolated native cold/WAL owners.
use super::*;
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Px, Vol};
use crypto_domain::time::Tf;
use crypto_runtime::decision_tape::{
    MINUTE_ADMISSION_VERSION, MinuteAdmission, MinuteAdmissionDirective, PositionedTapeItem,
    PositionedTapeReader, encode_minute_admission,
};
use crypto_runtime::live::ingest::{
    ClosedMinutePlan, ClosedMinutePollCommand, MinuteAdmissionReceipt,
};
use crypto_runtime::live::recorder::checkpoint::recovery::recover_recorder_from_checkpoint_guarded;
use crypto_runtime::live::recorder::decision_sink::IngestSequenceSink;
use crypto_store::holdout::HoldoutLedger;
use crypto_store::lake::{
    PublicationBudget, PublicationHistory, PublicationRequest, StagingWindow,
};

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

pub(in crate::checkpoint) fn guard() -> Fallible<HoldoutLedger> {
    // Synthetic 2024 prices are fixture data. The real BNB FINAL_LOCK stays untouched.
    // An empty ledger is invalid, so authenticate one canonical BURNED fixture row.
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("fixture_holdout.jsonl");
    let row = json!({
        "created_at_us": SYNTH_START,
        "id": "TAPE-ADMISSION-FIXTURE",
        "identity": null,
        "kind": "BURNED",
        "prev_sha256": "0".repeat(64),
        "reason": "synthetic native admission recovery fixture",
        "schema": crypto_store::holdout::LEDGER_SCHEMA,
        "seq": 1,
        "source": "tests/live_decision_session/checkpoint/recovery/minute_admission.rs",
        "symbols": CORE_SYMBOLS.map(|symbol| symbol.code()),
        "unit": null,
        "venue": "*",
        "window": {"end_open": false, "t0_us": SYNTH_START - MINUTE,
            "t1_us": SYNTH_START + 24 * 60 * MINUTE}
    });
    let mut bytes = crypto_domain::canonical::encode_canonical(&row)?;
    bytes.push(b'\n');
    std::fs::write(&path, bytes)?;
    // Loading owns every checked row and its real hash; no open file/path survives TempDir.
    Ok(HoldoutLedger::load(&path)?)
}

pub(in crate::checkpoint) fn page(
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

#[derive(Clone, Copy)]
pub(in crate::checkpoint) enum Changed {
    None,
    Chain,
    Consumer,
    Holdout,
}

pub(in crate::checkpoint) fn append_admission(
    session: &mut DecisionSession<'_, '_>,
    core: &mut RecorderCore,
    sink: &mut StoreRollupSink,
    guard: &HoldoutLedger,
    command: ClosedMinutePollCommand,
    at: Ts,
    changed: Changed,
) -> Fallible<()> {
    // Allocate from the real Tape namespace. The next recorder intake uses its actual grant,
    // which can jump over this nondecision allocation; no raw+1 identity is synthesized.
    let ingest_seq = sink.allocate_ingest_sequence(1, at)?;
    let confirmed = session
        .read_closed_minute_confirmed_through()?
        .ok_or("confirmed tail")?;
    let kernel = session.kernel();
    let mut marker = MinuteAdmission {
        version: MINUTE_ADMISSION_VERSION.into(),
        run_key: kernel.read_run_key(),
        genesis_at: kernel.genesis_at(),
        last_cut: if session.committed_cuts() == 0 {
            None
        } else {
            Some(
                session
                    .checkpoint_position_checked(
                        kernel
                            .state()
                            .last_decision_at
                            .ok_or("native last decision")?,
                    )?
                    .clone(),
            )
        },
        confirmed_through: confirmed,
        chain_count: kernel.chain().count(),
        chain_head: kernel.chain().head(),
        holdout_head: Digest32::from_hex(&guard.summary().last_sha256)?,
        before_tape_seq: sink.tape_writer().next_seq() - 1,
        before: sink.tape_writer().prefix()?,
        ingest_seq,
        observed_at: at,
        directive: match command {
            ClosedMinutePollCommand::Range(plan) => MinuteAdmissionDirective::Range {
                start: plan.start,
                end: plan.end,
                limit: plan.limit,
                authorized_at: plan.authorized_at,
            },
            ClosedMinutePollCommand::Ordinary => {
                MinuteAdmissionDirective::Finished { through: confirmed }
            }
            ClosedMinutePollCommand::Waiting => {
                return Err("Waiting cannot create authority".into());
            }
        },
    };
    match changed {
        Changed::None => {}
        Changed::Chain => marker.chain_head = Digest32([9; 32]),
        Changed::Consumer => {
            marker.confirmed_through = Ts(confirmed.0 - MINUTE);
            if let MinuteAdmissionDirective::Range { ref mut start, .. } = marker.directive {
                *start = marker.confirmed_through;
            }
        }
        Changed::Holdout => marker.holdout_head = Digest32([9; 32]),
    }
    sink.write_ahead(&encode_minute_admission(&marker)?)?;
    let last = sink.tape_writer().next_seq() - 1;
    let receipt =
        sink.tape_writer()
            .with_locked_reader(|reader| -> Fallible<MinuteAdmissionReceipt> {
                let mut items = PositionedTapeReader::new(reader.records(), Some((1, last)), true)?;
                let mut receipt = None;
                while let Some(item) = items.next_item() {
                    if let PositionedTapeItem::Admission(item) = item?
                        && item.receipt.tape_sequence == last
                    {
                        receipt = Some(MinuteAdmissionReceipt {
                            tape_sequence: item.receipt.tape_sequence,
                            prefix_digest: item.receipt.prefix_digest,
                            admission_digest: item.receipt.admission_digest,
                        });
                    }
                }
                assert_eq!(items.verified_prefix(), Some(sink.tape_writer().prefix()?));
                receipt.ok_or_else(|| "original stored marker receipt".into())
            })??;
    session.acknowledge_closed_minute_admission(core, command, receipt)?;
    Ok(())
}

struct Original {
    root: tempfile::TempDir,
    checkpoint_seq: u64,
    expected: Vec<u8>,
    at: Ts,
    reference_at: Ts,
    prefix: crypto_store::tape::TapePrefix,
    end: u64,
}

fn original(
    config: &KernelConfig,
    covered: bool,
    cuts: bool,
    finish: bool,
    changed: Changed,
) -> Fallible<Original> {
    let root = tempfile::tempdir()?;
    let ledger_path = root.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(config, history()?, Some(writer(&ledger_path, config)?))?;
    let armed = Ts(SYNTH_START + Dur::SECOND.0);
    // The genuine recorder starts before arm. Preparing that later permission must record
    // its actual observation clock, or the joint checkpoint rejects the selector proof.
    let mut core = core();
    let store = store_config(root.path());
    std::fs::create_dir_all(&store.lake_root)?;
    let mut sink =
        StoreRollupSink::open(store, &RecorderPolicy::initial(), Box::new(PlentyOfSpace))?;
    let now = Ts(SYNTH_START + 2 * MINUTE + Dur::SECOND.0);
    let mut at = Ts(now.0 + 10_000);
    let guard = guard()?;
    assert!(
        kernel
            .read_native_minute_tails()
            .values()
            .all(|tail| *tail == Some(Ts(SYNTH_START))),
        "ordinary fixture proof begins at the actual CORE5 native seed tail"
    );
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
    session.arm_closed_minute_catchup(&mut core, armed)?;
    session.record_store_checkpoint(&mut core, &sink, root.path(), "armed", armed, limits())?;
    let mut checkpoint_seq = LedgerReader::open(&ledger_path, &LedgerPolicy::default())?
        .verify()?
        .last_seq;
    let command = session.prepare_closed_minute_command(&mut core, &guard, 1500, now)?;
    let ClosedMinutePollCommand::Range(plan) = command else {
        return Err("bounded original plan".into());
    };
    append_admission(
        &mut session,
        &mut core,
        &mut sink,
        &guard,
        command,
        now,
        changed,
    )?;
    for endpoint in [RestEndpoint::Klines1m, RestEndpoint::MarkPriceKlines1m] {
        for symbol in CORE_SYMBOLS {
            core.apply_input_observed(
                page(endpoint, symbol, plan, Ts(now.0 + 1000))?,
                &mut sink,
                &mut session,
            )?;
        }
    }
    if covered {
        session.record_store_checkpoint(
            &mut core,
            &sink,
            root.path(),
            "pages",
            Ts(now.0 + 2000),
            limits(),
        )?;
        checkpoint_seq = LedgerReader::open(&ledger_path, &LedgerPolicy::default())?
            .verify()?
            .last_seq;
    }
    if cuts {
        for i in 0..2 {
            assert!(session.execute_ready(&mut core, &mut sink, Ts(now.0 + 3000 + i))?);
        }
        assert_eq!(session.committed_cuts(), 2);
        if finish {
            // A new original Range follows a potentially zero-effect/WAL-only native cut.
            // Its permission must wait until WAL reaches that exact native cut.
            let moved = Ts(now.0 + MINUTE);
            let command = session.prepare_closed_minute_command(&mut core, &guard, 1500, moved)?;
            let ClosedMinutePollCommand::Range(next) = command else {
                return Err("second original window".into());
            };
            append_admission(
                &mut session,
                &mut core,
                &mut sink,
                &guard,
                command,
                moved,
                Changed::None,
            )?;
            for endpoint in [RestEndpoint::Klines1m, RestEndpoint::MarkPriceKlines1m] {
                for symbol in CORE_SYMBOLS {
                    core.apply_input_observed(
                        page(endpoint, symbol, next, Ts(moved.0 + 1000))?,
                        &mut sink,
                        &mut session,
                    )?;
                }
            }
            assert!(session.execute_ready(&mut core, &mut sink, Ts(moved.0 + 3000))?);
            let command = session.prepare_closed_minute_command(
                &mut core,
                &guard,
                1500,
                Ts(moved.0 + 4000),
            )?;
            assert_eq!(command, ClosedMinutePollCommand::Ordinary);
            append_admission(
                &mut session,
                &mut core,
                &mut sink,
                &guard,
                command,
                Ts(moved.0 + 4000),
                Changed::None,
            )?;
            at = Ts(moved.0 + 10_000);
        }
    }
    drop(session);
    let reference_at = kernel
        .state()
        .last_decision_at
        .unwrap_or(kernel.genesis_at());
    let expected = serde_json::to_vec(
        kernel
            .capture_full_state(reference_at, limits().kernel.campaign)?
            .sections(),
    )?;
    let prefix = sink.tape_writer().prefix()?;
    let end = sink.tape_writer().next_seq() - 1;
    drop(sink);
    drop(core);
    drop(kernel);
    Ok(Original {
        root,
        checkpoint_seq,
        expected,
        at,
        reference_at,
        prefix,
        end,
    })
}

#[test]
fn guarded_original_pages_cold_and_wal_match_native_owner_once_including_covered_marker()
-> Fallible<()> {
    for covered in [false, true] {
        let config = kernel_config()?;
        let original = original(&config, covered, true, true, Changed::None)?;
        let path = original.root.path().join("ledger.sqlite3");
        let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
        let before = ledger.verify()?;
        let tape = TapeReader::open(&original.root.path().join("tape"))?;
        let input = recovery_input(
            original.root.path(),
            &ledger,
            original.checkpoint_seq,
            &tape,
            original.end,
        );
        assert!(
            recover_recorder_from_checkpoint(
                &config,
                history()?,
                &input,
                Ts(SYNTH_START),
                &resident_policy(),
                limits().live
            )
            .is_err()
        );
        let recovered = recover_recorder_from_checkpoint_guarded(
            &config,
            history()?,
            &input,
            Ts(SYNTH_START),
            &resident_policy(),
            limits().live,
            &guard()?,
        )?;
        assert_eq!(
            ledger.verify()?,
            before,
            "cold pass never writes native effects"
        );
        let unapplied = recovered.inputs().write_ahead_cuts();
        assert_eq!(recovered.completed_steps() + unapplied, 3);
        let tape_writer = TapeWriter::open(
            &original.root.path().join("tape"),
            store_config(original.root.path()).tape,
        )?;
        assert_eq!(tape_writer.prefix()?, original.prefix);
        assert_eq!(tape_writer.next_seq(), original.end + 1);
        let recovered = recovered.apply_write_ahead_guarded(
            &tape_writer,
            *writer(&path, &config)?,
            &guard()?,
        )?;
        assert_eq!(recovered.completed_steps(), 3);
        assert_eq!(recovered.inputs().write_ahead_cuts(), 0);
        // Recovery used to advance only the backfill proof. A fresh core snapshot then
        // refused a finished proof whose actual mark selector still stopped a minute short.
        let restored_core = recovered
            .checkpoint_core()
            .capture_snapshot_checked(original.at, limits().live)?;
        for (_, selector) in &restored_core.selectors {
            let proof = selector.backfill.as_ref().ok_or("restored source proof")?;
            assert!(proof.finished);
            assert_eq!(
                selector.last_emitted.map(|open| open.0 + MINUTE),
                Some(proof.through.0)
            );
        }
        assert_eq!(
            serde_json::to_vec(
                recovered
                    .kernel()
                    .capture_full_state(original.reference_at, limits().kernel.campaign)?
                    .sections()
            )?,
            original.expected
        );
        let pending = recovered.durable_pending_snapshot(original.at, limits().live)?;
        assert!(pending.catchup.as_ref().is_some_and(|proof| proof.finished));
        assert!(pending.pending.is_empty());
        assert_eq!(
            ledger.verify()?,
            before,
            "original ledger-backed effects cannot be appended twice"
        );
        // A second cold/WAL pass authenticates the same markers and consumes no native cut twice.
        drop(recovered);
        drop(tape_writer);
        let recovered = recover_recorder_from_checkpoint_guarded(
            &config,
            history()?,
            &input,
            Ts(SYNTH_START),
            &resident_policy(),
            limits().live,
            &guard()?,
        )?;
        let tape_writer = TapeWriter::open(
            &original.root.path().join("tape"),
            store_config(original.root.path()).tape,
        )?;
        let recovered = recovered.apply_write_ahead_guarded(
            &tape_writer,
            *writer(&path, &config)?,
            &guard()?,
        )?;
        assert_eq!(recovered.completed_steps(), 3);
        assert_eq!(ledger.verify()?, before);
        drop(tape_writer);
        // A real replacement owner must adopt the WAL-selected rows, checkpoint again,
        // and survive another cold load. A proof-only repair failed before this boundary.
        let published = || -> Fallible<_> {
            Ok(PublicationHistory::load(
                &PublicationRequest {
                    lake_root: &original.root.path().join("lake"),
                    window: StagingWindow {
                        t0_us: SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
                        t1_us: original.at.0.div_euclid(MINUTE) * MINUTE,
                    },
                    cutoff_us: original.at.0,
                    budget: PublicationBudget {
                        max_rows: 1000,
                        max_files: 100,
                        max_jobs: 100,
                        max_bytes: 64 << 20,
                    },
                },
                &guard()?,
            )?)
        };
        let open_sink = || {
            StoreRollupSink::open(
                store_config(original.root.path()),
                &RecorderPolicy::initial(),
                Box::new(PlentyOfSpace),
            )
        };
        let mut market = recovered.begin_market_reconciliation(
            open_sink()?,
            published()?,
            original.at,
            limits().live,
        )?;
        market.record_store_checkpoint(
            *writer(&path, &config)?,
            original.root.path(),
            "recovered",
            original.at,
            limits(),
        )?;
        let pointer = ledger.verify()?.last_seq;
        assert_eq!(ledger.verify()?.chain, before.chain);
        drop(market);
        let tape = TapeReader::open(&original.root.path().join("tape"))?;
        let input = recovery_input(
            original.root.path(),
            &ledger,
            pointer,
            &tape,
            physical_end(&tape)?,
        );
        let recovered = recover_recorder_from_checkpoint_guarded(
            &config,
            history()?,
            &input,
            Ts(SYNTH_START),
            &resident_policy(),
            limits().live,
            &guard()?,
        )?;
        let mut market = recovered.begin_market_reconciliation(
            open_sink()?,
            published()?,
            original.at,
            limits().live,
        )?;
        market.record_store_checkpoint(
            *writer(&path, &config)?,
            original.root.path(),
            "recovered",
            original.at,
            limits(),
        )?;
        assert_eq!(ledger.verify()?.chain, before.chain);
    }
    Ok(())
}

#[test]
fn acknowledged_raw_only_suffix_restores_window_without_inventing_derived_pending() -> Fallible<()>
{
    let config = kernel_config()?;
    let original = original(&config, false, false, false, Changed::None)?;
    let ledger = LedgerReader::open(
        &original.root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    let before = ledger.verify()?;
    let tape = TapeReader::open(&original.root.path().join("tape"))?;
    let input = recovery_input(
        original.root.path(),
        &ledger,
        original.checkpoint_seq,
        &tape,
        original.end,
    );
    let recovered = recover_recorder_from_checkpoint_guarded(
        &config,
        history()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
        &guard()?,
    )?;
    assert_eq!(recovered.completed_steps(), 0);
    let pending = recovered.durable_pending_snapshot(original.at, limits().live)?;
    let proof = pending
        .catchup
        .as_ref()
        .ok_or("acknowledged original window")?;
    assert!(proof.admission.is_some());
    assert!(proof.window.is_some());
    assert_eq!(proof.through, Ts(SYNTH_START));
    assert!(
        pending.pending.is_empty(),
        "raw pages cannot reveal separately allocated derived identities"
    );
    assert!(recovered.awaiting_market_reconciliation());
    let mut tape_writer = TapeWriter::open(
        &original.root.path().join("tape"),
        store_config(original.root.path()).tape,
    )?;
    assert_eq!(tape_writer.prefix()?, original.prefix);
    let high = tape_writer
        .reserved_ingest_end()?
        .ok_or("original reserved high-water")?;
    assert!(tape_writer.allocate_ingest_sequence(1, original.at)? >= high);
    assert_eq!(ledger.verify()?, before);
    Ok(())
}

#[test]
fn guarded_marker_requires_original_chain_consumer_and_holdout_owner() -> Fallible<()> {
    for changed in [Changed::Chain, Changed::Consumer, Changed::Holdout] {
        let config = kernel_config()?;
        let original = original(&config, false, false, false, changed)?;
        let ledger = LedgerReader::open(
            &original.root.path().join("ledger.sqlite3"),
            &LedgerPolicy::default(),
        )?;
        let before = ledger.verify()?;
        let tape = TapeReader::open(&original.root.path().join("tape"))?;
        let input = recovery_input(
            original.root.path(),
            &ledger,
            original.checkpoint_seq,
            &tape,
            original.end,
        );
        assert!(
            recover_recorder_from_checkpoint_guarded(
                &config,
                history()?,
                &input,
                Ts(SYNTH_START),
                &resident_policy(),
                limits().live,
                &guard()?
            )
            .is_err()
        );
        assert_eq!(ledger.verify()?, before);
    }
    Ok(())
}

#[test]
fn whole_original_page_and_raw_body_are_required_before_any_native_recovery() -> Fallible<()> {
    for missing_page in [false, true] {
        let config = kernel_config()?;
        let original = original(&config, false, true, false, Changed::None)?;
        let ledger = LedgerReader::open(
            &original.root.path().join("ledger.sqlite3"),
            &LedgerPolicy::default(),
        )?;
        let before = ledger.verify()?;
        let source = TapeReader::open(&original.root.path().join("tape"))?;
        let rows = source.records().collect::<Result<Vec<_>, _>>()?;
        let mutated = tempfile::tempdir()?;
        let mut writer = TapeWriter::open(mutated.path(), store_config(mutated.path()).tape)?;
        let mut changed = false;
        for row in rows {
            if missing_page
                && row.record.payload["kind"] == "MARK_KLINE_1M"
                && row.record.envelope.symbol == Some(Symbol::BNB)
            {
                changed = true;
                continue;
            }
            let mut record = row.record;
            if !missing_page && !changed && record.payload["kind"] == "KLINE_1M" {
                record.payload["close_e8"] = json!(102_00000000i64);
                changed = true;
            }
            writer.append(&[record])?;
        }
        assert!(changed);
        let end = writer.next_seq() - 1;
        drop(writer);
        let tape = TapeReader::open(mutated.path())?;
        let input = recovery_input(
            original.root.path(),
            &ledger,
            original.checkpoint_seq,
            &tape,
            end,
        );
        assert!(
            recover_recorder_from_checkpoint_guarded(
                &config,
                history()?,
                &input,
                Ts(SYNTH_START),
                &resident_policy(),
                limits().live,
                &guard()?
            )
            .is_err()
        );
        assert_eq!(ledger.verify()?, before);
    }
    Ok(())
}

#[test]
fn two_full_ranges_keep_completed_and_pending_bar_owners_through_store_cold_and_wal() -> Fallible<()>
{
    let config = kernel_config()?;
    let root = tempfile::tempdir()?;
    let path = root.path().join("ledger.sqlite3");
    let mut native = Kernel::create_owned(&config, history()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    let store = store_config(root.path());
    std::fs::create_dir_all(&store.lake_root)?;
    let mut sink =
        StoreRollupSink::open(store, &RecorderPolicy::initial(), Box::new(PlentyOfSpace))?;
    // This is a smaller caller budget, not a change to any production limit.
    let mut bounded = policy();
    bounded.retained_minutes = 4;
    let mut resident = resident_policy();
    resident.inputs = bounded;
    let holdout = guard()?;
    let now = Ts(SYNTH_START + 8 * MINUTE + Dur::SECOND.0);
    let armed = Ts(SYNTH_START + Dur::SECOND.0);
    let mut session = DecisionSession::new(&mut native, Ts(SYNTH_START), bounded)?;
    session.arm_closed_minute_catchup(&mut core, armed)?;
    session.record_store_checkpoint(&mut core, &sink, root.path(), "armed", armed, limits())?;

    let command = session.prepare_closed_minute_command(&mut core, &holdout, 1500, now)?;
    let ClosedMinutePollCommand::Range(first) = command else {
        return Err("first complete bounded Range".into());
    };
    assert_eq!(first.start, Ts(SYNTH_START));
    assert_eq!(first.end, Ts(SYNTH_START + 4 * MINUTE));
    append_admission(
        &mut session,
        &mut core,
        &mut sink,
        &holdout,
        command,
        now,
        Changed::None,
    )?;
    for endpoint in [RestEndpoint::Klines1m, RestEndpoint::MarkPriceKlines1m] {
        for symbol in CORE_SYMBOLS {
            core.apply_input_observed(
                page(endpoint, symbol, first, Ts(now.0 + 1000))?,
                &mut sink,
                &mut session,
            )?;
        }
    }
    for i in 0..4 {
        assert!(session.execute_ready(&mut core, &mut sink, Ts(now.0 + 2000 + i))?);
    }
    let second_at = Ts(now.0 + 3000);
    let command = session.prepare_closed_minute_command(&mut core, &holdout, 1500, second_at)?;
    let ClosedMinutePollCommand::Range(second) = command else {
        return Err("second complete bounded Range".into());
    };
    assert_eq!(second.start, first.end);
    assert_eq!(second.end.0 - second.start.0, 4 * MINUTE);
    append_admission(
        &mut session,
        &mut core,
        &mut sink,
        &holdout,
        command,
        second_at,
        Changed::None,
    )?;
    let second_receipt = Ts(now.0 + 4000);
    for endpoint in [RestEndpoint::Klines1m, RestEndpoint::MarkPriceKlines1m] {
        for symbol in CORE_SYMBOLS {
            core.apply_input_observed(
                page(endpoint, symbol, second, second_receipt)?,
                &mut sink,
                &mut session,
            )?;
        }
    }
    let checkpoint_at = Ts(now.0 + 5000);
    let pending = session
        .capture_snapshot_checked(&core, checkpoint_at, limits().live)?
        .inputs;
    assert_eq!(pending.pending.len(), 4 * CORE_SYMBOLS.len() * 3);
    assert_eq!(pending.bars.len(), 7 * CORE_SYMBOLS.len());
    assert!(pending.bars.len() > bounded.retained_minutes * CORE_SYMBOLS.len());
    assert!(
        pending.bars.len()
            <= bounded.retained_minutes * CORE_SYMBOLS.len() + bounded.max_pending_events
    );
    let restored = DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&pending)?)?,
        checkpoint_at,
        Ts(SYNTH_START),
        bounded,
        limits().live,
    )?;
    assert_eq!(
        serde_json::to_vec(&restored.capture_snapshot_checked(checkpoint_at, limits().live)?)?,
        serde_json::to_vec(&pending)?
    );
    session.record_store_checkpoint(
        &mut core,
        &sink,
        root.path(),
        "second_pending",
        checkpoint_at,
        limits(),
    )?;
    let checkpoint_seq = LedgerReader::open(&path, &LedgerPolicy::default())?
        .verify()?
        .last_seq;
    let last_cut_at = Ts(now.0 + 6003);
    for i in 0..4 {
        assert!(session.execute_ready(&mut core, &mut sink, Ts(now.0 + 6000 + i))?);
    }
    assert_eq!(session.committed_cuts(), 8);
    let finish_at = Ts(now.0 + 7000);
    let finished = session.prepare_closed_minute_command(&mut core, &holdout, 1500, finish_at)?;
    assert_eq!(finished, ClosedMinutePollCommand::Ordinary);
    append_admission(
        &mut session,
        &mut core,
        &mut sink,
        &holdout,
        finished,
        finish_at,
        Changed::None,
    )?;
    let at = Ts(now.0 + 8000);
    let expected_inputs = session
        .capture_snapshot_checked(&core, at, limits().live)?
        .inputs;
    let expected_full = serde_json::to_vec(
        session
            .kernel()
            .capture_full_state(last_cut_at, limits().kernel.campaign)?
            .sections(),
    )?;
    let prefix = sink.tape_writer().prefix()?;
    let end = sink.tape_writer().next_seq() - 1;
    drop(session);
    drop(sink);
    drop(core);
    drop(native);

    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = ledger.verify()?;
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let physical = tape.records().collect::<Result<Vec<_>, _>>()?;
    let mut checked = PositionedTapeReader::new(tape.records(), Some((1, end)), true)?;
    let mut original_cuts = 0;
    while let Some(item) = checked.next_item() {
        if let PositionedTapeItem::Step(cut) = item? {
            original_cuts += 1;
            for event in &cut.step.batch.events {
                if let Some(EventPayload::Bar(bar)) = cut.step.payloads.get(&event.event_id) {
                    assert!(bar.late);
                    assert_eq!(event.received_at, event.available_at);
                    assert_eq!(
                        event.available_at,
                        if bar.open_time < second.start {
                            Ts(now.0 + 1000)
                        } else {
                            second_receipt
                        }
                    );
                }
            }
        }
    }
    assert_eq!(original_cuts, 8);
    assert_eq!(checked.verified_prefix(), Some(prefix));
    let input = recovery_input(root.path(), &ledger, checkpoint_seq, &tape, end);
    let recovered = recover_recorder_from_checkpoint_guarded(
        &config,
        history()?,
        &input,
        Ts(SYNTH_START),
        &resident,
        limits().live,
        &holdout,
    )?;
    assert_eq!(
        recovered.completed_steps() + recovered.inputs().write_ahead_cuts(),
        8
    );
    assert_eq!(ledger.verify()?, before);
    let tape_writer = TapeWriter::open(&root.path().join("tape"), store_config(root.path()).tape)?;
    assert_eq!(tape_writer.prefix()?, prefix);
    assert_eq!(tape_writer.next_seq(), end + 1);
    let recovered =
        recovered.apply_write_ahead_guarded(&tape_writer, *writer(&path, &config)?, &holdout)?;
    assert_eq!(recovered.completed_steps(), 8);
    assert_eq!(recovered.inputs().write_ahead_cuts(), 0);
    assert_eq!(
        serde_json::to_vec(&recovered.durable_pending_snapshot(at, limits().live)?)?,
        serde_json::to_vec(&expected_inputs)?
    );
    assert_eq!(
        serde_json::to_vec(
            recovered
                .kernel()
                .capture_full_state(last_cut_at, limits().kernel.campaign)?
                .sections()
        )?,
        expected_full
    );
    assert_eq!(tape.records().collect::<Result<Vec<_>, _>>()?, physical);
    assert_eq!(tape_writer.prefix()?, prefix);
    assert_eq!(ledger.verify()?, before);
    Ok(())
}
