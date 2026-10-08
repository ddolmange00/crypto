//! Ordinary recovered termination seals the owned Tape and stages accepted windows exactly once.
use super::*;
use crypto_runtime::live::recorder::checkpoint::recovery::{RecoveryDecisionRun, RecoveryRunPhase};
use std::path::PathBuf;

fn seed_checkpoint(root: &Path, config: &KernelConfig) -> Fallible<()> {
    std::fs::create_dir(root.join("lake"))?;
    let mut kernel = Kernel::create_owned(
        config,
        sources()?,
        Some(writer(&root.join("ledger.sqlite3"), config)?),
    )?;
    let mut core = core();
    let mut sink = StoreRollupSink::open(
        store_config(root),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let cut = Ts(SYNTH_START + 63 * Dur::SECOND.0);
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
    session.record_store_checkpoint(
        &mut core,
        &sink,
        root,
        "state",
        Ts(SYNTH_START + 124 * Dur::SECOND.0),
        limits(),
    )?;
    assert_eq!(sink.counters().rows_staged, 0);
    // Simulated crash: accepted six rows are solely in the authenticated buffer artifact.
    Ok(())
}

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

fn recovered_run<'a>(
    root: &Path,
    config: &'a KernelConfig,
    at: Ts,
    probe: Box<dyn FreeSpaceProbe + Send>,
) -> Fallible<RecoveryDecisionRun<'a>> {
    recovered_run_controlled(root, config, at, probe, &Default::default())
}

fn recovered_run_controlled<'a>(
    root: &Path,
    config: &'a KernelConfig,
    at: Ts,
    probe: Box<dyn FreeSpaceProbe + Send>,
    control: &crypto_store::checkpoint::CheckpointReadControl,
) -> Fallible<RecoveryDecisionRun<'a>> {
    let ledger = LedgerReader::open(&root.join("ledger.sqlite3"), &LedgerPolicy::default())?;
    let tape = TapeReader::open(&root.join("tape"))?;
    let end = tape
        .records()
        .try_fold(0, |_, row| row.map(|row| row.tape_seq))?;
    let recovered = recover_recorder_from_checkpoint(
        config,
        sources()?,
        &CheckpointRecovery {
            read_control: Default::default(),
            ledger: &ledger,
            checkpoint_root: root,
            checkpoint_seq: ledger.verify()?.last_seq,
            tape: &tape,
            tape_range: Some((1, end)),
            artifact_limits: limits().artifact,
            kernel_limits: limits().kernel,
        },
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    let sink = StoreRollupSink::open(store_config(root), &RecorderPolicy::initial(), probe)?;
    let market = recovered.begin_market_reconciliation_controlled(
        sink,
        history(root, at)?,
        at,
        limits().live,
        control,
    )?;
    Ok(RecoveryDecisionRun::new(
        market,
        *writer(&root.join("ledger.sqlite3"), config)?,
    )?)
}

#[test]
fn cancelled_market_assembly_never_exposes_partial_owners_or_changes_original_ledger()
-> Fallible<()> {
    use crypto_store::checkpoint::CheckpointReadControl;
    use std::sync::{
        Arc,
        atomic::{AtomicUsize, Ordering},
    };
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    seed_checkpoint(root.path(), &config)?;
    let ledger = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    let before = ledger.verify()?;
    let originals: Vec<_> = crypto_store::tape::list_segments(&root.path().join("tape"))?
        .into_iter()
        .map(|(_, path)| Ok((path.clone(), std::fs::read(path)?)))
        .collect::<Result<_, std::io::Error>>()?;
    let at = Ts(SYNTH_START + 140 * Dur::SECOND.0);
    let make_probe = |stop: usize| {
        let count = Arc::new(AtomicUsize::new(0));
        let calls = count.clone();
        (
            CheckpointReadControl::new(move || {
                if calls.fetch_add(1, Ordering::Relaxed) == stop {
                    Err(std::io::Error::other("stop before market owner adoption"))
                } else {
                    Ok(())
                }
            }),
            count,
        )
    };
    let (control, calls) = make_probe(usize::MAX);
    let expected =
        recovered_run_controlled(root.path(), &config, at, Box::new(PlentyOfSpace), &control)?;
    let report = expected.report();
    let pending = expected.pending_count()?;
    drop(expected);
    for stop in 0..calls.load(Ordering::Relaxed) {
        assert!(
            recovered_run_controlled(
                root.path(),
                &config,
                at,
                Box::new(PlentyOfSpace),
                &make_probe(stop).0
            )
            .is_err()
        );
        assert_eq!(ledger.verify()?, before);
        assert!(staging_bytes(root.path())?.is_empty());
        for (path, bytes) in &originals {
            assert_eq!(std::fs::read(path)?, *bytes);
        }
    }
    let recovered = recovered_run(root.path(), &config, at, Box::new(PlentyOfSpace))?;
    assert_eq!(recovered.report(), report);
    assert_eq!(recovered.pending_count()?, pending);
    assert_eq!(ledger.verify()?, before);
    Ok(())
}

fn staging_bytes(root: &Path) -> Fallible<BTreeMap<PathBuf, Vec<u8>>> {
    let staging = root.join("lake/_staging");
    let mut files = BTreeMap::new();
    if staging.exists() {
        for job in std::fs::read_dir(staging)? {
            for file in std::fs::read_dir(job?.path())? {
                let path = file?.path();
                if path.is_file() {
                    files.insert(path.clone(), std::fs::read(path)?);
                }
            }
        }
    }
    Ok(files)
}

fn expected_bar(
    symbol: Symbol,
    open: i64,
    receipt: Ts,
    close: &str,
) -> Fallible<crypto_store::lake::BarRow> {
    let IngestInput::RestPolled { frames, .. } = rest_bar(symbol, Ts(open), receipt, close)? else {
        return Err("REST bar fixture".into());
    };
    let MarketPayload::Kline(bar) = &frames[0].payload else {
        return Err("native bar fixture".into());
    };
    Ok(crypto_store::lake::BarRow {
        open_time_us: bar.open_time.0,
        revision: 0,
        available_at_us: receipt.0,
        open_e8: bar.open.0,
        high_e8: bar.high.0,
        low_e8: bar.low.0,
        close_e8: bar.close.0,
        volume_e8: bar.volume.0,
        quote_volume_e8: Some(bar.quote_volume.0),
        trade_count: Some(bar.trade_count),
        taker_buy_volume_e8: Some(bar.taker_buy_volume.0),
        taker_buy_quote_volume_e8: Some(bar.taker_buy_quote_volume.0),
    })
}

#[test]
fn recovered_shutdown_stages_current_hour_rows_and_next_cold_shutdown_reconciles_once()
-> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    seed_checkpoint(root.path(), &config)?;
    let started = Ts(SYNTH_START + 140 * Dur::SECOND.0);
    let covered = Ts(SYNTH_START + 184 * Dur::SECOND.0);
    let mut run = recovered_run(root.path(), &config, started, Box::new(PlentyOfSpace))?;
    for symbol in CORE_SYMBOLS {
        run.apply_input(trade_poll(symbol, None, &[], covered)?)?;
    }
    run.evaluate(covered)?;
    assert!(run.advance(covered)?);
    assert_eq!(run.phase(), RecoveryRunPhase::Decision);
    let receipt = Ts(SYNTH_START + 185 * Dur::SECOND.0);
    run.apply_input(rest_bar(
        Symbol::SOL,
        Ts(SYNTH_START + 2 * MINUTE),
        receipt,
        "103",
    )?)?;
    run.record_store_checkpoint(root.path(), "state", receipt, limits())?;
    let saved = run.report();
    assert_eq!(saved.committed_cuts, 2);
    assert_eq!(saved.pending_events, 2);
    let ledger = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    let before = ledger.verify()?;
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let records = tape.records().collect::<Result<Vec<_>, _>>()?;
    let done = run.close(Ts(receipt.0 + Dur::SECOND.0))?;
    assert_eq!((done.jobs_staged, done.rows_staged), (5, 7));
    assert_eq!(run.phase(), RecoveryRunPhase::Closed);
    let report = run.report();
    assert_eq!(report.confirmed_phase, RecoveryRunPhase::Decision);
    assert_eq!(report.decision_hash, saved.decision_hash);
    assert_eq!(report.authority, saved.authority);
    assert_eq!(report.pending_events, 2);
    assert!(run.close(Ts(receipt.0 + 2 * Dur::SECOND.0)).is_err());
    assert_eq!(run.report(), report);
    assert!(
        run.apply_input(trade_poll(Symbol::BTC, None, &[], receipt)?)
            .is_err()
    );
    assert_eq!(ledger.verify()?, before);
    assert_eq!(
        TapeReader::open(&root.path().join("tape"))?
            .records()
            .collect::<Result<Vec<_>, _>>()?,
        records
    );
    let original = staging_bytes(root.path())?;
    assert!(!original.is_empty());
    let restart = Ts(SYNTH_START + 240 * Dur::SECOND.0);
    let proof = history(root.path(), restart)?;
    for symbol in CORE_SYMBOLS {
        assert_eq!(
            proof.assess_buffered_bar(
                symbol,
                &expected_bar(
                    symbol,
                    SYNTH_START,
                    Ts(SYNTH_START + 62 * Dur::SECOND.0),
                    "101"
                )?
            )?,
            crypto_store::lake::PublicationDisposition::AlreadyPublished
        );
    }
    assert_eq!(
        proof.assess_buffered_bar(
            Symbol::SOL,
            &expected_bar(Symbol::SOL, SYNTH_START + 2 * MINUTE, receipt, "103")?
        )?,
        crypto_store::lake::PublicationDisposition::AlreadyPublished
    );
    let mut next = recovered_run(root.path(), &config, restart, Box::new(PlentyOfSpace))?;
    assert_eq!(next.phase(), RecoveryRunPhase::Market);
    assert_eq!(next.pending_count()?, 2);
    next.record_store_checkpoint(root.path(), "state", restart, limits())?;
    let done = next.close(Ts(restart.0 + Dur::SECOND.0))?;
    assert_eq!((done.jobs_staged, done.rows_staged), (0, 0));
    assert_eq!(next.report().confirmed_phase, RecoveryRunPhase::Market);
    assert_eq!(next.report().committed_cuts, 2);
    assert_eq!(next.report().pending_events, 2);
    assert_eq!(staging_bytes(root.path())?, original);
    Ok(())
}

#[test]
fn failed_recovery_report_retains_confirmed_prefix_and_close_keeps_original_buffers() -> Fallible<()>
{
    for invalid_input in [false, true] {
        let root = tempfile::tempdir()?;
        let config = kernel_config()?;
        seed_checkpoint(root.path(), &config)?;
        let at = Ts(SYNTH_START + 140 * Dur::SECOND.0);
        let mut run = recovered_run(root.path(), &config, at, Box::new(PlentyOfSpace))?;
        if invalid_input {
            run.record_store_checkpoint(root.path(), "state", at, limits())?;
            let mut bad = trade_poll(Symbol::BTC, None, &[], at)?;
            if let IngestInput::RestPolled {
                trade_poll: Some(receipt),
                ..
            } = &mut bad
            {
                receipt.pages[0].received_at = Ts(at.0 + 1);
            }
            assert!(run.apply_input(bad).is_err());
        }
        let view = run.report();
        let ledger = LedgerReader::open(
            &root.path().join("ledger.sqlite3"),
            &LedgerPolicy::default(),
        )?;
        let before = ledger.verify()?;
        assert!(run.close(at).is_err());
        let failed = run.report();
        assert_eq!(failed.phase, RecoveryRunPhase::Failed);
        assert_eq!(failed.confirmed_phase, RecoveryRunPhase::Market);
        assert_eq!(
            (
                failed.decision_hash,
                failed.committed_cuts,
                failed.pending_events
            ),
            (view.decision_hash, view.committed_cuts, view.pending_events)
        );
        assert_eq!(failed.authority, view.authority);
        assert!(failed.failure.is_some());
        assert!(run.kernel().is_err());
        assert!(run.advance(at).is_err());
        assert!(staging_bytes(root.path())?.is_empty());
        assert_eq!(ledger.verify()?, before);
        // A failed owner retains its actual Tape lease and unflushed buffers until it is dropped.
        assert!(
            StoreRollupSink::open(
                store_config(root.path()),
                &RecorderPolicy::initial(),
                Box::new(PlentyOfSpace)
            )
            .is_err()
        );
    }
    Ok(())
}

struct NoSpace;
impl FreeSpaceProbe for NoSpace {
    fn read_available_bytes(&self, _: &Path) -> std::io::Result<u64> {
        Ok(0)
    }
}

#[test]
fn recovered_shutdown_staging_failure_is_latched_and_latest_checkpoint_restores_rows()
-> Fallible<()> {
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    seed_checkpoint(root.path(), &config)?;
    let at = Ts(SYNTH_START + 140 * Dur::SECOND.0);
    let mut run = recovered_run(root.path(), &config, at, Box::new(NoSpace))?;
    run.record_store_checkpoint(root.path(), "state", at, limits())?;
    let saved = run.report();
    let ledger = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    let before = ledger.verify()?;
    assert!(run.close(at).is_err());
    assert_eq!(run.report().phase, RecoveryRunPhase::Failed);
    assert_eq!(run.report().decision_hash, saved.decision_hash);
    assert_eq!(run.report().pending_events, saved.pending_events);
    assert!(
        run.record_store_checkpoint(root.path(), "state", at, limits())
            .is_err()
    );
    assert_eq!(ledger.verify()?, before);
    assert!(staging_bytes(root.path())?.is_empty());
    let later = Ts(at.0 + MINUTE);
    let mut restored = recovered_run(root.path(), &config, later, Box::new(PlentyOfSpace))?;
    restored.record_store_checkpoint(root.path(), "state", later, limits())?;
    let done = restored.close(later)?;
    assert_eq!((done.jobs_staged, done.rows_staged), (5, 6));
    assert_eq!(restored.report().pending_events, saved.pending_events);
    Ok(())
}
