//! An incomplete native market catchup may publish state, while execution remains quarantined.
use super::*;

#[test]
fn waiting_market_checkpoint_retains_quarantine_and_only_advances_verified_pointer() -> Fallible<()>
{
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    let path = root.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    std::fs::create_dir(root.path().join("lake"))?;
    let mut sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let cut = Ts(SYNTH_START + 73 * Dur::SECOND.0);
    let captured = Ts(SYNTH_START + 124 * Dur::SECOND.0);
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        for (id, second) in [(100, 10), (101, 70)] {
            core.apply_input_observed(
                trade_poll(
                    Symbol::BTC,
                    (id != 100).then_some(id),
                    &[(id, second)],
                    Ts(SYNTH_START + (second + 1) * Dur::SECOND.0),
                )?,
                &mut sink,
                &mut session,
            )?;
        }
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
    sink.close(captured)?;
    let chain = *kernel.chain();
    drop(kernel);
    drop(core);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let checkpoint_seq = ledger.verify()?.last_seq;
    let original = ledger.read_row(checkpoint_seq)?.and_then(|row| row.checkpoint())
        .and_then(|row| row.state).ok_or("original full pointer")?;
    let basis = crypto_store::checkpoint::CheckpointBasis::prepare(
        root.path(), &original, limits().artifact, 2 << 20,
    )?;
    let publication = crypto_runtime::live::recorder::checkpoint::RecorderCheckpointPublication {
        limits: limits(), basis: Some(&basis),
    };
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let end = tape
        .records()
        .try_fold(0, |_, row| row.map(|r| r.tape_seq))?;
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
    let started = Ts(SYNTH_START + 140 * Dur::SECOND.0);
    let start = SYNTH_START.div_euclid(Dur::HOUR.0) * Dur::HOUR.0;
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let mut market = recovered.begin_market_reconciliation(
        sink,
        history(root.path(), started, start)?,
        started,
        limits().live,
    )?;
    // Pending ETH is older than the fixture's sixteen-minute receipt-retention horizon.
    let waiting = Ts(SYNTH_START + 2404 * Dur::SECOND.0);
    market.apply_input(trade_poll(
        Symbol::BTC,
        Some(102),
        &[(102, 80), (103, 135), (104, 195)],
        waiting,
    )?)?;
    market.evaluate(waiting)?;
    assert_eq!(market.quarantined_trade_count(), 3);
    assert!(market.confirm_trade_catchup().is_err());
    let pending = serde_json::to_vec(&market.pending_snapshot(waiting, limits().live)?.pending)?;
    let before = ledger.verify()?;
    market.record_store_checkpoint(
        *writer(&path, &config)?,
        root.path(),
        "state",
        waiting,
        publication,
    )?;
    let first_pointer = ledger.verify()?.last_seq;
    assert_eq!(market.kernel().chain(), &chain);
    assert_eq!(market.quarantined_trade_count(), 3);
    assert!(first_pointer > before.last_seq);
    assert_eq!(ledger.verify()?.chain, before.chain);
    assert!(market.confirm_trade_catchup().is_err());
    // The same waiting owner must authenticate against its newly committed pointer/tail.
    market.record_store_checkpoint(
        *writer(&path, &config)?,
        root.path(),
        "state",
        waiting,
        publication,
    )?;
    let pointer = ledger.verify()?.last_seq;
    assert!(pointer > first_pointer);
    let committed = ledger.verify()?;
    let foreign = *writer(&root.path().join("foreign.sqlite3"), &config)?;
    assert!(
        market
            .record_store_checkpoint(foreign, root.path(), "state", waiting, limits())
            .is_err()
    );
    assert_eq!(ledger.verify()?, committed);
    assert_eq!(market.kernel().chain(), &chain);
    assert!(market.evaluate(waiting).is_err());
    drop(market);
    // The new owner appended a lease segment; authenticate the current physical catalog.
    let tape = TapeReader::open(&root.path().join("tape"))?;
    let end = tape
        .records()
        .try_fold(0, |_, row| row.map(|r| r.tape_seq))?;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: root.path(),
        checkpoint_seq: pointer,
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
    let restart = Ts(SYNTH_START + 2420 * Dur::SECOND.0);
    let sink = StoreRollupSink::open(
        store_config(root.path()),
        &RecorderPolicy::initial(),
        Box::new(PlentyOfSpace),
    )?;
    let mut market = recovered.begin_market_reconciliation(
        sink,
        history(root.path(), restart, start)?,
        restart,
        limits().live,
    )?;
    assert_eq!(market.quarantined_trade_count(), 3);
    assert_eq!(
        serde_json::to_vec(&market.pending_snapshot(restart, limits().live)?.pending)?,
        pending
    );
    let covered = Ts(SYNTH_START + 2464 * Dur::SECOND.0);
    for symbol in CORE_SYMBOLS {
        market.apply_input(trade_poll(
            symbol,
            (symbol == Symbol::BTC).then_some(105),
            &[],
            covered,
        )?)?;
    }
    market.evaluate(covered)?;
    market.confirm_trade_catchup()?;
    assert_eq!(market.quarantined_trade_count(), 0);
    let mut resumed = market.resume_decisions(*writer(&path, &config)?, covered)?;
    assert!(resumed.execute_ready(covered)?);
    assert_eq!(resumed.committed_cuts()?, 2);
    Ok(())
}
