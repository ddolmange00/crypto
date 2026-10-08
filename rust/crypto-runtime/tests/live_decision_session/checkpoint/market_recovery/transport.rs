//! Preset stop exercises the real phase entrypoint without constructing transport clients.
use super::*;
use crypto_runtime::live::clock::WallClock;
use crypto_runtime::live::recorder::checkpoint::recovery::{RecoveryDecisionRun, RecoveryRunPhase};
use crypto_runtime::live::recorder::run::execute_recovery_decision_recorder;
use std::sync::Arc;

struct Fixed(Ts);
impl WallClock for Fixed {
    fn read_now(&self) -> Ts {
        self.0
    }
}

#[test]
fn recovery_preset_stop_preserves_authenticated_phase_owners_and_validates_policy() -> Fallible<()>
{
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    let path = root.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    let store = store_config(root.path());
    let lake = store.lake_root.clone();
    std::fs::create_dir_all(&lake)?;
    let mut sink =
        StoreRollupSink::open(store, &RecorderPolicy::initial(), Box::new(PlentyOfSpace))?;
    let cut = Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0);
    let captured = Ts(SYNTH_START + 124 * Dur::SECOND.0);
    let started = Ts(SYNTH_START + 140 * Dur::SECOND.0);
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
        session.record_store_checkpoint(
            &mut core,
            &sink,
            root.path(),
            "state",
            captured,
            limits(),
        )?;
    }
    drop(sink);
    drop(core);
    drop(kernel);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let ledger_before = ledger.verify()?;
    let ledger_rows = ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let tape_rows = tape.records().collect::<Result<Vec<_>, _>>()?;
    let end = tape_rows.last().ok_or("physical end")?.tape_seq;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: root.path(),
        checkpoint_seq: ledger_before.last_seq,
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
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let market = recovered.begin_market_reconciliation(sink, history, started, limits().live)?;
    let mut driver = RecoveryDecisionRun::new(market, *writer(&path, &config)?)?;
    let before = serde_json::to_vec(
        &driver
            .core()?
            .capture_snapshot_checked(started, limits().live)?,
    )?;
    let pending = driver.pending_count()?;
    let runtime = tokio::runtime::Builder::new_current_thread().build()?;
    let (_stop, stopped) = tokio::sync::watch::channel(true);
    runtime.block_on(execute_recovery_decision_recorder(
        LivePolicy::initial(),
        RecorderPolicy::initial(),
        Arc::new(Fixed(started)),
        stopped.clone(),
        &mut driver,
    ))?;
    let mut wrong = RecorderPolicy::initial();
    wrong.mark_official_window = Dur(wrong.mark_official_window.0 + Dur::SECOND.0);
    assert!(
        runtime
            .block_on(execute_recovery_decision_recorder(
                LivePolicy::initial(),
                wrong,
                Arc::new(Fixed(started)),
                stopped,
                &mut driver
            ))
            .is_err()
    );
    assert_eq!(driver.phase(), RecoveryRunPhase::Market);
    assert_eq!(driver.pending_count()?, pending);
    assert_eq!(driver.committed_cuts()?, 1);
    assert_eq!(
        serde_json::to_vec(
            &driver
                .core()?
                .capture_snapshot_checked(started, limits().live)?
        )?,
        before
    );
    assert_eq!(ledger.verify()?, ledger_before);
    assert_eq!(
        ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?,
        ledger_rows
    );
    assert_eq!(tape.records().collect::<Result<Vec<_>, _>>()?, tape_rows);
    Ok(())
}
