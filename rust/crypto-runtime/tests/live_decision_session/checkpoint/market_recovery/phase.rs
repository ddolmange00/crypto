//! One controlled dequeue owner waits, then applies its original pending cut without restart.
use super::*;
use crypto_runtime::live::recorder::checkpoint::recovery::{RecoveryDecisionRun, RecoveryRunPhase};

#[test]
fn actual_store_phase_waits_then_transitions_once_and_fatal_proofs_latch() -> Fallible<()> {
    for failure in [None, Some("receipt"), Some("gap")] {
        phase_case(failure)?;
    }
    Ok(())
}

fn phase_case(failure: Option<&str>) -> Fallible<()> {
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
    let cut = Ts(SYNTH_START + 63 * Dur::SECOND.0);
    let captured = Ts(SYNTH_START + 124 * Dur::SECOND.0);
    {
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
            .capture_snapshot_checked(&core, captured, limits().live)?
            .inputs;
        assert_eq!(pending.pending.len(), 2);
        assert_pending_bar_sources(
            &pending,
            Symbol::ETH,
            Ts(SYNTH_START + MINUTE),
            Ts(SYNTH_START + 123 * Dur::SECOND.0),
        )?;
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
    drop(sink);
    drop(core);
    drop(kernel);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = ledger.verify()?;
    let prefix = ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?;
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
    let start = Ts(SYNTH_START + 140 * Dur::SECOND.0);
    let covered = Ts(SYNTH_START + 184 * Dur::SECOND.0);
    let history = PublicationHistory::load(
        &PublicationRequest {
            lake_root: &lake,
            window: StagingWindow {
                t0_us: SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
                t1_us: start.0.div_euclid(MINUTE) * MINUTE,
            },
            cutoff_us: start.0,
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
    let market = recovered.begin_market_reconciliation(sink, history, start, limits().live)?;
    let mut run = RecoveryDecisionRun::new(market, *writer(&path, &config)?)?;
    run.evaluate(start)?;
    assert!(!run.advance(start)?);
    assert_eq!(run.phase(), RecoveryRunPhase::Market);
    assert_eq!(run.pending_count()?, 2);
    assert_eq!(ledger.verify()?, before);
    let pointer = ledger.checkpoints()?;
    assert!(run.read_ledger_health()?.is_some());
    assert!(matches!(
        run.try_ledger_wal_maintenance()?,
        crypto_runtime::kernel::ledger::LedgerWalAttempt::Attempted(_)
    ));
    assert_eq!(
        ledger.verify()?,
        before,
        "Market WAL work must preserve the original tail"
    );
    assert_eq!(ledger.checkpoints()?, pointer);
    assert_eq!(run.phase(), RecoveryRunPhase::Market);
    assert_eq!(run.pending_count()?, 2);
    if failure == Some("receipt") {
        let mut invalid = trade_poll(Symbol::BTC, None, &[], covered)?;
        if let IngestInput::RestPolled {
            trade_poll: Some(receipt),
            ..
        } = &mut invalid
        {
            receipt.pages[0].received_at = Ts(covered.0 + 1);
        }
        assert!(run.apply_input(invalid).is_err());
    } else {
        run.apply_input(trade_poll(Symbol::BTC, None, &[(100, 145)], covered)?)?;
        if failure == Some("gap") {
            // The page satisfies its request; its first ID still skips the native cursor101.
            run.apply_input(trade_poll(Symbol::BTC, Some(102), &[(102, 150)], covered)?)?;
            assert_eq!(run.core()?.counters().trade_gaps, 1);
            assert!(run.advance(covered).is_err());
        } else {
            for symbol in [Symbol::ETH, Symbol::SOL, Symbol::XRP] {
                run.apply_input(trade_poll(symbol, None, &[], covered)?)?;
            }
            run.evaluate(covered)?;
            assert!(!run.advance(covered)?);
            assert_eq!(run.phase(), RecoveryRunPhase::Market);
            assert_eq!(run.kernel()?.chain(), &chain);
            assert_eq!(ledger.verify()?, before);
            run.apply_input(trade_poll(Symbol::BNB, None, &[], covered)?)?;
            let prior = run
                .core()?
                .capture_snapshot_checked(covered, limits().live)?;
            assert!(run.advance(covered)?);
            let after = run
                .core()?
                .capture_snapshot_checked(covered, limits().live)?;
            assert_eq!(run.phase(), RecoveryRunPhase::Decision);
            assert_eq!(run.committed_cuts()?, 2);
            assert_eq!(run.pending_count()?, 0);
            assert_eq!(after.route_epochs, prior.route_epochs);
            assert!(after.sequencer.next >= prior.sequencer.next && prior.sequencer.next >= 4096);
            let tail = ledger.verify()?;
            let checkpoint = ledger.checkpoints()?;
            let native_chain = *run.kernel()?.chain();
            assert!(run.read_ledger_health()?.is_some());
            assert!(matches!(
                run.try_ledger_wal_maintenance()?,
                crypto_runtime::kernel::ledger::LedgerWalAttempt::Attempted(_)
            ));
            assert_eq!(
                ledger.verify()?,
                tail,
                "Decision WAL work cannot append or consume rows"
            );
            assert_eq!(ledger.checkpoints()?, checkpoint);
            assert_eq!(*run.kernel()?.chain(), native_chain);
            assert_eq!(run.committed_cuts()?, 2);
            run.evaluate(covered)?;
            assert_eq!(run.phase(), RecoveryRunPhase::Decision);
            assert_eq!(ledger.verify()?, tail);
            assert_eq!(
                ledger
                    .rows_after(0)
                    .take(prefix.len())
                    .collect::<Result<Vec<_>, _>>()?,
                prefix
            );
            return Ok(());
        }
    }
    assert_eq!(run.phase(), RecoveryRunPhase::Failed);
    assert!(run.read_ledger_health().is_err());
    assert!(run.try_ledger_wal_maintenance().is_err());
    assert!(run.advance(covered).is_err());
    assert!(run.evaluate(covered).is_err());
    assert!(
        run.apply_input(trade_poll(Symbol::BNB, None, &[], covered)?)
            .is_err()
    );
    assert_eq!(ledger.verify()?, before);
    assert_eq!(ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?, prefix);
    Ok(())
}
