//! Genuine genesis checkpoints retain absent decisions and the original raw/pending owners.
use super::*;
use crypto_runtime::live::recorder::checkpoint::recovery::{RecoveryDecisionRun, RecoveryRunPhase};
#[path = "boot/wal.rs"]
mod wal;

fn history(root: &Path, at: Ts) -> Fallible<PublicationHistory> {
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

fn recover<'a>(root: &Path, config: &'a KernelConfig, at: Ts) -> Fallible<RecoveryDecisionRun<'a>> {
    let ledger = LedgerReader::open(&root.join("ledger.sqlite3"), &LedgerPolicy::default())?;
    let tape = TapeReader::open(&root.join("tape"))?;
    let end = tape
        .records()
        .try_fold(0, |_, row| row.map(|r| r.tape_seq))?;
    let recovered = recover_recorder_from_checkpoint(
        config,
        sources()?,
        &CheckpointRecovery {
            read_control: Default::default(),
            ledger: &ledger,
            checkpoint_root: root,
            checkpoint_seq: ledger.verify()?.last_seq,
            tape: &tape,
            tape_range: (end != 0).then_some((1, end)),
            artifact_limits: limits().artifact,
            kernel_limits: limits().kernel,
        },
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    let sink = StoreRollupSink::open(
        store_config(root),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let market =
        recovered.begin_market_reconciliation(sink, history(root, at)?, at, limits().live)?;
    Ok(RecoveryDecisionRun::new(
        market,
        *writer(&root.join("ledger.sqlite3"), config)?,
    )?)
}

#[test]
fn zero_cut_empty_boot_recheckpoint_close_and_cold_restore_keep_decision_absent() -> Fallible<()> {
    let root = tempfile::tempdir()?;
    std::fs::create_dir(root.path().join("lake"))?;
    let config = kernel_config()?;
    let path = root.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let seed = Ts(SYNTH_START);
    {
        let mut session = DecisionSession::new(&mut kernel, seed, policy())?;
        let captured = session.capture_store_checkpoint(&core, &sink, seed, limits())?;
        assert_eq!(captured.decision_at(), None);
        assert_eq!(captured.reference_at(), seed);
        session.record_store_checkpoint(&mut core, &sink, root.path(), "state", seed, limits())?;
    }
    let chain = *kernel.chain();
    let authority = kernel.state().authority.clone();
    drop(sink);
    drop(core);
    drop(kernel);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    assert_eq!(ledger.verify()?.last_seq, 1);
    assert_eq!(ledger.verify()?.chain.last_seq, 0);
    let initial_chain = ledger.verify()?.chain;
    let joint = read_recorder_checkpoint(
        root.path(),
        &ledger,
        1,
        config.run_key,
        seed,
        &resident_policy(),
        limits(),
    )?;
    let native = joint.kernel();
    assert_eq!(native.completed_steps(), 0);
    assert_eq!(native.last_cut(), None);
    assert_eq!(native.captured().sections().captured_at, seed);
    let at = Ts(SYNTH_START + 40 * Dur::SECOND.0);
    let mut run = recover(root.path(), &config, at)?;
    assert_eq!(run.report().decision_at, None);
    assert_eq!(run.report().authority, authority);
    assert_eq!(run.committed_cuts()?, 0);
    assert!(!run.advance(at)?);
    assert_eq!(run.phase(), RecoveryRunPhase::Market);
    run.record_store_checkpoint(root.path(), "state", at, limits())?;
    let saved = ledger.verify()?;
    assert_eq!(saved.chain, initial_chain);
    let done = run.close(at)?;
    assert_eq!(done.rows_staged, 0);
    assert_eq!(run.report().phase, RecoveryRunPhase::Closed);
    assert_eq!(run.report().confirmed_phase, RecoveryRunPhase::Market);
    assert_eq!(run.report().decision_at, None);
    assert_eq!(ledger.verify()?, saved);
    drop(run);
    let restarted = recover(root.path(), &config, Ts(at.0 + Dur::SECOND.0))?;
    assert_eq!(restarted.kernel()?.chain(), &chain);
    assert_eq!(restarted.report().authority, authority);
    assert_eq!(restarted.report().decision_at, None);
    assert_eq!(restarted.pending_count()?, 0);
    Ok(())
}

#[test]
fn zero_cut_pending_raw_suffix_resumes_first_actual_cut_as_native_original_owner() -> Fallible<()> {
    assert_eq!(first_cut(false)?, first_cut(true)?);
    Ok(())
}

fn first_cut(cold: bool) -> Fallible<Vec<u8>> {
    let root = tempfile::tempdir()?;
    std::fs::create_dir(root.path().join("lake"))?;
    let config = kernel_config()?;
    let path = root.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    let mut sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let seed = Ts(SYNTH_START);
    let captured_at = Ts(SYNTH_START + 64 * Dur::SECOND.0);
    let started = Ts(SYNTH_START + 70 * Dur::SECOND.0);
    let cut = Ts(SYNTH_START + 124 * Dur::SECOND.0);
    let mut session = DecisionSession::new(&mut kernel, seed, policy())?;
    session.record_store_checkpoint(&mut core, &sink, root.path(), "state", seed, limits())?;
    for symbol in CORE_SYMBOLS {
        core.apply_input_observed(
            rest_bar(symbol, seed, Ts(captured_at.0 - Dur::SECOND.0), "101")?,
            &mut sink,
            &mut session,
        )?;
    }
    let pending = session.capture_snapshot_checked(&core, captured_at, limits().live)?;
    assert_eq!(pending.cuts, 0);
    assert_eq!(pending.last_position, None);
    assert_eq!(pending.inputs.last_decision, None);
    assert_eq!(pending.inputs.boundary, Ts(seed.0 + MINUTE));
    assert_eq!(pending.inputs.pending.len(), 2 * CORE_SYMBOLS.len());
    session.record_store_checkpoint(
        &mut core,
        &sink,
        root.path(),
        "state",
        captured_at,
        limits(),
    )?;
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let checkpoint_seq = ledger.verify()?.last_seq;
    // A real post-artifact reservation is part of the unchanged source suffix. Reopen must
    // burn it, even though its allocated number never appeared in a decision.
    sink.allocate_ingest_sequence(1_000_000, Ts(captured_at.0 + 1))?;
    drop(sink);
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let prefix = tape.records().collect::<Result<Vec<_>, _>>()?;
    let prefix_len = prefix.len();
    let before = ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    if cold {
        drop(session);
        drop(core);
        drop(kernel);
        let mut run = recover(root.path(), &config, started)?;
        assert_eq!(run.report().decision_at, None);
        assert_eq!(run.pending_count()?, pending.inputs.pending.len());
        assert!(!run.advance(started)?);
        run.record_store_checkpoint(root.path(), "state", started, limits())?;
        assert_eq!(run.report().decision_at, None);
        assert_eq!(run.committed_cuts()?, 0);
        run.apply_input(rest_bar(
            Symbol::ETH,
            Ts(seed.0 + MINUTE),
            Ts(cut.0 - Dur::SECOND.0),
            "102",
        )?)?;
        assert!(
            run.core()?
                .capture_snapshot_checked(cut, limits().live)?
                .sequencer
                .next
                > 1_000_000
        );
        for symbol in CORE_SYMBOLS {
            run.apply_input(trade_poll(symbol, None, &[], cut)?)?;
        }
        run.evaluate(cut)?;
        assert!(run.advance(cut)?);
        assert_eq!(run.phase(), RecoveryRunPhase::Decision);
        assert_eq!(run.committed_cuts()?, 1);
        assert_eq!(run.report().decision_at, Some(cut));
        assert_eq!(run.pending_count()?, 2);
        assert_eq!(
            ledger
                .rows_after(0)
                .take(before.len())
                .collect::<Result<Vec<_>, _>>()?,
            before
        );
        assert_eq!(
            tape.records()
                .take(prefix_len)
                .collect::<Result<Vec<_>, _>>()?,
            prefix
        );
        return Ok(serde_json::to_vec(
            run.kernel()?
                .capture_full_state(cut, limits().kernel.campaign)?
                .sections(),
        )?);
    }
    let (_, _, _, buffers) = read_recorder_checkpoint(
        root.path(),
        &ledger,
        checkpoint_seq,
        config.run_key,
        seed,
        &resident_policy(),
        limits(),
    )?
    .into_parts();
    let mut sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    sink.restore_checkpoint_buffers(
        buffers.ok_or("native buffers")?,
        &history(root.path(), started)?,
        started,
    )?;
    session.prepare_transport_restart(&mut core, started)?;
    session.record_store_checkpoint(&mut core, &sink, root.path(), "state", started, limits())?;
    core.apply_input_observed(
        rest_bar(
            Symbol::ETH,
            Ts(seed.0 + MINUTE),
            Ts(cut.0 - Dur::SECOND.0),
            "102",
        )?,
        &mut sink,
        &mut session,
    )?;
    assert!(
        core.capture_snapshot_checked(cut, limits().live)?
            .sequencer
            .next
            > 1_000_000
    );
    for symbol in CORE_SYMBOLS {
        core.apply_input_observed(trade_poll(symbol, None, &[], cut)?, &mut sink, &mut session)?;
    }
    core.evaluate_observed(cut, &mut sink, &mut session)?;
    assert!(session.execute_ready(&mut core, &mut sink, cut)?);
    assert_eq!(session.committed_cuts(), 1);
    assert_eq!(session.pending_count(), 2);
    drop(session);
    Ok(serde_json::to_vec(
        kernel
            .capture_full_state(cut, limits().kernel.campaign)?
            .sections(),
    )?)
}

#[test]
fn zero_cut_rejects_legacy_absence_changed_cursor_and_unreserved_source() -> Fallible<()> {
    let config = kernel_config()?;
    let root = tempfile::tempdir()?;
    std::fs::create_dir(root.path().join("lake"))?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut target = Kernel::create_owned(&config, sources()?, None)?;
    let core = core();
    let seed = Ts(SYNTH_START);
    let session = DecisionSession::new(&mut kernel, seed, policy())?;
    let dto = session.capture_snapshot_checked(&core, seed, limits().live)?;
    for case in 0..4 {
        let mut changed = dto.clone();
        match case {
            0 => changed.schema = "crypto.v3.DecisionSession.v1".into(),
            1 => changed.cuts = 1,
            2 => changed.inputs.last_decision = Some(seed),
            _ => changed.inputs.boundary = Ts(seed.0 + 2 * MINUTE),
        }
        assert!(
            DecisionSession::restore_snapshot_checked(
                &mut target,
                &core,
                changed,
                seed,
                seed,
                policy(),
                limits().live,
            )
            .is_err()
        );
    }
    let mut source_core = super::core();
    let source_root = tempfile::tempdir()?;
    std::fs::create_dir(source_root.path().join("lake"))?;
    let mut source = StoreRollupSink::open(
        store_config(source_root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let mut source_kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut source_session = DecisionSession::new(&mut source_kernel, seed, policy())?;
    for symbol in CORE_SYMBOLS {
        source_core.apply_input_observed(
            rest_bar(symbol, seed, Ts(seed.0 + 63 * Dur::SECOND.0), "101")?,
            &mut source,
            &mut source_session,
        )?;
    }
    let raw = TapeReader::open(&source_root.path().join("tape"))?
        .records()
        .collect::<Result<Vec<_>, _>>()?
        .into_iter()
        .find(|row| {
            row.record
                .payload
                .get("kind")
                .and_then(serde_json::Value::as_str)
                == Some("KLINE_1M")
        })
        .ok_or("original raw frame")?
        .record;
    let mut sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    sink.write_ahead(&raw)?;
    assert!(
        session
            .capture_store_checkpoint(&core, &sink, Ts(seed.0 + 64 * Dur::SECOND.0), limits())
            .is_err()
    );
    assert!(source_session.execute_ready(
        &mut source_core,
        &mut source,
        Ts(seed.0 + 64 * Dur::SECOND.0)
    )?);
    assert!(
        session
            .capture_store_checkpoint(&core, &source, Ts(seed.0 + 64 * Dur::SECOND.0), limits())
            .is_err()
    );
    Ok(())
}
