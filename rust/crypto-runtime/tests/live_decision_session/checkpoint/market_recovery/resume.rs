//! Same pending owner/cut count continues after authenticated market and writer handoff.
use super::*;

#[derive(Clone, Copy)]
enum Mode {
    Native,
    Recovered,
    NativeSuffix,
    RecoveredSuffix,
    RecoveredHistoricalBar,
    Incomplete,
    WrongTail,
    ChangedPointer,
}

#[test]
fn recovered_pending_cut_matches_native_restart_and_writer_refusals_preserve_prefix() -> Fallible<()>
{
    let native = continuation(Mode::Native)?.ok_or("native continuation")?;
    let restored = continuation(Mode::Recovered)?.ok_or("recovered continuation")?;
    assert_eq!(restored, native);
    assert_eq!(
        continuation(Mode::RecoveredSuffix)?.ok_or("recovered suffix continuation")?,
        continuation(Mode::NativeSuffix)?.ok_or("native suffix continuation")?,
    );
    continuation(Mode::Incomplete)?;
    continuation(Mode::WrongTail)?;
    continuation(Mode::ChangedPointer)?;
    Ok(())
}

#[test]
fn resumed_native_r1_publishes_unseen_preboot_minute_once_and_recheckpoints() -> Fallible<()> {
    continuation(Mode::RecoveredHistoricalBar)?.ok_or("historical R1 continuation")?;
    Ok(())
}

fn continuation(mode: Mode) -> Fallible<Option<Vec<u8>>> {
    let suffix = matches!(mode, Mode::NativeSuffix | Mode::RecoveredSuffix);
    let inherited_cuts = if suffix { 2 } else { 1 };
    let trade_second = if suffix { 205 } else { 145 };
    let trade_rows = [(100, trade_second)];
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
    let cut = Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0);
    let captured = Ts(SYNTH_START + (if suffix { 185 } else { 124 }) * Dur::SECOND.0);
    let started = Ts(SYNTH_START + (if suffix { 200 } else { 140 }) * Dur::SECOND.0);
    let covered = Ts(SYNTH_START + (if suffix { 244 } else { 184 }) * Dur::SECOND.0);
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
    for symbol in CORE_SYMBOLS {
        core.apply_input_observed(
            rest_bar(symbol, Ts(SYNTH_START), Ts(cut.0 - Dur::SECOND.0), "101")?,
            &mut sink,
            &mut session,
        )?;
    }
    assert!(session.execute_ready(&mut core, &mut sink, cut)?);
    core.apply_input_observed(
        rest_bar(
            Symbol::ETH,
            Ts(SYNTH_START + MINUTE),
            Ts(SYNTH_START + 123 * Dur::SECOND.0),
            "102",
        )?,
        &mut sink,
        &mut session,
    )?;
    let pending = session
        .capture_snapshot_checked(&core, Ts(SYNTH_START + 123 * Dur::SECOND.0), limits().live)?
        .inputs;
    assert_eq!(pending.pending.len(), 2);
    assert_pending_bar_sources(
        &pending,
        Symbol::ETH,
        Ts(SYNTH_START + MINUTE),
        Ts(SYNTH_START + 123 * Dur::SECOND.0),
    )?;
    if suffix {
        core.apply_input_observed(
            rest_bar(
                Symbol::SOL,
                Ts(SYNTH_START + 2 * MINUTE),
                Ts(SYNTH_START + 183 * Dur::SECOND.0),
                "103",
            )?,
            &mut sink,
            &mut session,
        )?;
        let pending = session
            .capture_snapshot_checked(&core, Ts(SYNTH_START + 183 * Dur::SECOND.0), limits().live)?
            .inputs;
        assert_eq!(pending.pending.len(), 4);
        assert_pending_bar_sources(
            &pending,
            Symbol::SOL,
            Ts(SYNTH_START + 2 * MINUTE),
            Ts(SYNTH_START + 183 * Dur::SECOND.0),
        )?;
    }
    session.record_store_checkpoint(&mut core, &sink, root.path(), "state", captured, limits())?;
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let checkpoint_seq = ledger.verify()?.last_seq;
    if suffix {
        assert!(session.execute_ready(
            &mut core,
            &mut sink,
            Ts(SYNTH_START + 190 * Dur::SECOND.0)
        )?);
        assert_eq!(session.committed_cuts(), 2);
        assert_eq!(session.pending_count(), 2);
    }
    let prefix = ledger.verify()?;
    let prefix_len = usize::try_from(prefix.last_seq)?;
    let prefix_rows = ledger
        .rows_after(0)
        .take(prefix_len)
        .collect::<Result<Vec<_>, _>>()?;
    drop(sink);
    let mut sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    if matches!(mode, Mode::Native | Mode::NativeSuffix) {
        session.prepare_transport_restart(&mut core, started)?;
        for symbol in CORE_SYMBOLS {
            core.apply_input_observed(
                trade_poll(
                    symbol,
                    None,
                    if symbol == Symbol::BTC {
                        trade_rows.as_slice()
                    } else {
                        &[]
                    },
                    covered,
                )?,
                &mut sink,
                &mut session,
            )?;
        }
        core.evaluate_observed(covered, &mut sink, &mut session)?;
        assert!(session.execute_ready(&mut core, &mut sink, covered)?);
        assert_eq!(session.committed_cuts(), inherited_cuts + 1);
        assert_eq!(session.pending_count(), 0);
        drop(session);
        return Ok(Some(serde_json::to_vec(
            kernel
                .capture_full_state(covered, limits().kernel.campaign)?
                .sections(),
        )?));
    }
    drop(session);
    drop(kernel);
    drop(core);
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
        checkpoint_seq,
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
    let mut market =
        recovered.begin_market_reconciliation(sink, history, started, limits().live)?;
    if !matches!(mode, Mode::Incomplete) {
        for symbol in CORE_SYMBOLS {
            market.apply_input(trade_poll(
                symbol,
                None,
                if symbol == Symbol::BTC {
                    trade_rows.as_slice()
                } else {
                    &[]
                },
                covered,
            )?)?;
        }
        market.evaluate(covered)?;
    }
    let writer_path = if matches!(mode, Mode::WrongTail) {
        root.path().join("other-ledger.sqlite3")
    } else {
        path.clone()
    };
    let mut decision_writer = *writer(&writer_path, &config)?;
    if matches!(mode, Mode::ChangedPointer) {
        let row = ledger
            .read_row(checkpoint_seq)?
            .ok_or("original checkpoint pointer")?;
        let checkpoint: crypto_store::ledger::CheckpointRecord =
            serde_json::from_str(&row.payload)?;
        decision_writer.writer.append_checkpoint(
            checkpoint.state.ok_or("original checkpoint file")?,
            Ts(covered.0 + Dur::SECOND.0),
            Watermark::W0,
        )?;
        let changed_tail = ledger.verify()?;
        let changed_rows = ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?;
        assert_eq!(changed_tail.chain, prefix.chain);
        assert!(changed_tail.last_seq > prefix.last_seq);
        assert!(
            market
                .resume_decisions(decision_writer, Ts(covered.0 + Dur::SECOND.0))
                .is_err()
        );
        assert_eq!(ledger.verify()?, changed_tail);
        assert_eq!(
            ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?,
            changed_rows
        );
        return Ok(None);
    }
    let handoff = market.resume_decisions(decision_writer, covered);
    if matches!(mode, Mode::Incomplete | Mode::WrongTail) {
        assert!(handoff.is_err());
        assert_eq!(ledger.verify()?, prefix);
        assert_eq!(
            ledger
                .rows_after(0)
                .take(prefix_len)
                .collect::<Result<Vec<_>, _>>()?,
            prefix_rows
        );
        return Ok(None);
    }
    let mut resumed = handoff?;
    assert_eq!(resumed.committed_cuts()?, inherited_cuts);
    assert_eq!(resumed.pending_count()?, 2);
    let next = resumed
        .core()
        .capture_snapshot_checked(covered, limits().live)?
        .sequencer
        .next;
    assert!(
        next >= 4096,
        "reopened durable lease is retained at handoff"
    );
    let historical = matches!(mode, Mode::RecoveredHistoricalBar);
    let original_tape_rows = if historical {
        Some(tape.records().collect::<Result<Vec<_>, _>>()?)
    } else {
        None
    };
    if historical {
        let open = Ts(SYNTH_START + MINUTE);
        let source = resumed
            .core()
            .capture_snapshot_checked(covered, limits().live)?;
        let old_open = source
            .bars
            .last_open
            .iter()
            .find_map(|(symbol, open)| (*symbol == Symbol::BTC).then_some(*open))
            .ok_or("original native BTC R1 cursor")?;
        assert_eq!(open, old_open.checked_add(Dur::MINUTE)?);
        assert!(open.0 < started.0.div_euclid(MINUTE) * MINUTE);
        assert!(covered > started);
        let bars = resumed.core().counters().bars;
        resumed.apply_input(rest_bar(Symbol::BTC, open, covered, "102")?)?;
        assert_eq!(resumed.core().counters().bars, bars + 1);
        assert_eq!(resumed.pending_count()?, 4);
        resumed.apply_input(rest_bar(Symbol::BTC, open, covered, "105")?)?;
        assert_eq!(resumed.core().counters().bars, bars + 1);
        assert_eq!(resumed.pending_count()?, 4);
        assert_eq!(resumed.committed_cuts()?, inherited_cuts);
        assert_eq!(ledger.verify()?, prefix);
    }
    assert!(resumed.execute_ready(covered)?);
    assert_eq!(resumed.committed_cuts()?, inherited_cuts + 1);
    assert_eq!(resumed.pending_count()?, 0);
    assert_eq!(
        ledger
            .rows_after(0)
            .take(prefix_len)
            .collect::<Result<Vec<_>, _>>()?,
        prefix_rows
    );
    if historical {
        let open = Ts(SYNTH_START + MINUTE);
        let chain = *resumed.kernel().chain();
        let bars = resumed.core().counters().bars;
        resumed.apply_input(rest_bar(Symbol::BTC, open, covered, "106")?)?;
        assert_eq!(resumed.core().counters().bars, bars);
        assert_eq!(resumed.pending_count()?, 0);
        assert!(!resumed.execute_ready(covered)?);
        assert_eq!(*resumed.kernel().chain(), chain);
        let before_checkpoint = ledger.verify()?;
        let capture = covered.checked_add(Dur::SECOND)?;
        resumed.record_store_checkpoint(root.path(), "state", capture, limits())?;
        let next_pointer = ledger.verify()?.last_seq;
        assert!(next_pointer > checkpoint_seq);
        assert_eq!(ledger.verify()?.chain, before_checkpoint.chain);
        let loaded = read_recorder_checkpoint(
            root.path(),
            &ledger,
            next_pointer,
            config.run_key,
            Ts(SYNTH_START),
            &resident_policy(),
            limits(),
        )?;
        assert_eq!(loaded.kernel().completed_steps(), inherited_cuts + 1);
        let (_, loaded_core, _, buffers) = loaded.into_parts();
        assert!(
            buffers.is_some(),
            "genuine joint checkpoint retains Store buffers"
        );
        assert!(
            loaded_core
                .capture_snapshot_checked(capture, limits().live)?
                .bars
                .last_open
                .contains(&(Symbol::BTC, open))
        );
        let original_tape_rows = original_tape_rows.ok_or("original physical Tape prefix")?;
        let physical_rows = TapeReader::open(&root.path().join("tape"))?
            .records()
            .collect::<Result<Vec<_>, _>>()?;
        assert_eq!(
            physical_rows.get(..original_tape_rows.len()),
            Some(original_tape_rows.as_slice())
        );
        let physical_end = physical_rows.last().ok_or("genuine Tape end")?.tape_seq;
        let cuts = crypto_runtime::decision_tape::decode_positioned_steps(
            &physical_rows,
            Some((1, physical_end)),
            true,
        )?;
        assert_eq!(cuts.len(), 2);
        let native_cut = &cuts[1].step;
        assert_eq!(native_cut.batch.decision_at, covered);
        let (envelope, bar) = native_cut
            .batch
            .events
            .iter()
            .find_map(
                |envelope| match native_cut.payloads.get(&envelope.event_id) {
                    Some(EventPayload::Bar(bar))
                        if bar.series_id.symbol == Symbol::BTC && bar.open_time == open =>
                    {
                        Some((envelope, bar))
                    }
                    _ => None,
                },
            )
            .ok_or("new native R1 in the actual follow-up cut")?;
        assert!(bar.late, "restart receipt keeps the original late fence");
        assert_eq!(bar.close.0, 10_200_000_000);
        assert_eq!(envelope.received_at, covered);
        assert_eq!(envelope.available_at, covered);
        assert!(envelope.ingest_seq.is_some_and(|seq| seq >= next));
        assert_eq!(
            ledger
                .rows_after(0)
                .take(prefix_len)
                .collect::<Result<Vec<_>, _>>()?,
            prefix_rows
        );
        let recorder = RecorderPolicy::initial();
        let flush = Ts((SYNTH_START.div_euclid(Dur::HOUR.0) + 1) * Dur::HOUR.0
            + recorder.rollup_close_grace.0
            + recorder.mark_official_window.0
            + Dur::SECOND.0);
        resumed.evaluate(flush)?;
        assert_eq!(
            (
                resumed.sink_counters().jobs_staged,
                resumed.sink_counters().rows_staged
            ),
            (5, 7)
        );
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
        let IngestInput::RestPolled { frames, .. } = rest_bar(Symbol::BTC, open, covered, "102")?
        else {
            return Err("original native REST bar".into());
        };
        let MarketPayload::Kline(bar) = &frames[0].payload else {
            return Err("original decoded R1 payload".into());
        };
        let expected = crypto_runtime::live::rollup::BarDeduper::default()
            .build_bar_row(Symbol::BTC, bar, covered)?
            .ok_or("original native R1 row")?;
        assert_eq!(published.read_bar(Symbol::BTC, open.0), Some(&expected));
        assert_eq!(
            published
                .read_bar(Symbol::BTC, SYNTH_START)
                .ok_or("original checkpoint BTC row")?
                .available_at_us,
            cut.0 - Dur::SECOND.0
        );
        let tail = ledger.verify()?;
        resumed.evaluate(flush.checked_add(Dur::SECOND)?)?;
        assert_eq!(
            (
                resumed.sink_counters().jobs_staged,
                resumed.sink_counters().rows_staged
            ),
            (5, 7)
        );
        assert_eq!(ledger.verify()?, tail);
        assert_eq!(*resumed.kernel().chain(), chain);
    }
    Ok(Some(serde_json::to_vec(
        resumed
            .kernel()
            .capture_full_state(covered, limits().kernel.campaign)?
            .sections(),
    )?))
}
