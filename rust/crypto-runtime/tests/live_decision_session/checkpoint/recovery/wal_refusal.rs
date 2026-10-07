//! Writer adoption rechecks physical source/tail; failed native WAL application is consumed.
use super::*;

fn append_native_wal(root: &Path, config: &KernelConfig, tape: &mut AcceptCut) -> Fallible<()> {
    std::fs::create_dir_all(root)?;
    let mut kernel = Kernel::create_owned(
        config,
        sources()?,
        Some(writer(&root.join("ledger.sqlite3"), config)?),
    )?;
    let mut core = core();
    let mut reference = AcceptCut::new()?;
    let prefix_len = tape.records.len();
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        prefix(&mut core, &mut session, &mut reference)?;
        assert_eq!(reference.records, tape.records);
        suffix(&mut core, &mut session, &mut reference, cutoff())?;
    }
    tape.write_decision_cut(&reference.records[prefix_len..])?;
    Ok(())
}

#[test]
fn changed_physical_tape_after_cold_recovery_refuses_writer_without_ledger_effects() -> Fallible<()>
{
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    let (mut tape, seq, _) = checkpoint_only(root.path(), &config)?;
    let path = root.path().join("ledger.sqlite3");
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = ledger.verify()?;
    let original_rows = ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    let tape_reader = TapeReader::open(tape._root.path())?;
    let input = recovery_input(
        root.path(),
        &ledger,
        seq,
        &tape_reader,
        physical_end(&tape_reader)?,
    );
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    append_native_wal(&root.path().join("reference"), &config, &mut tape)?;
    assert!(
        recovered
            .apply_write_ahead(&tape.writer, *writer(&path, &config)?)
            .is_err()
    );
    assert_eq!(ledger.verify()?, before);
    assert_eq!(
        ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?,
        original_rows
    );
    Ok(())
}

#[test]
fn same_chain_with_new_checkpoint_pointer_is_a_changed_ledger_tail() -> Fallible<()> {
    use crypto_store::ledger::CheckpointRecord;
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    let (tape, seq, _) = checkpoint_only(root.path(), &config)?;
    let path = root.path().join("ledger.sqlite3");
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = ledger.verify()?;
    let row = ledger.read_row(seq)?.ok_or("checkpoint pointer")?;
    let checkpoint: CheckpointRecord = serde_json::from_str(&row.payload)?;
    let file = checkpoint.state.ok_or("checkpoint file")?;
    let tape_reader = TapeReader::open(tape._root.path())?;
    let input = recovery_input(
        root.path(),
        &ledger,
        seq,
        &tape_reader,
        physical_end(&tape_reader)?,
    );
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    let mut sink = writer(&path, &config)?;
    sink.writer
        .append_checkpoint(file, Ts(cutoff().0 + 1), Watermark::W0)?;
    let changed = ledger.verify()?;
    assert_eq!(
        changed.chain, before.chain,
        "pointer preserves economic chain"
    );
    assert!(changed.last_seq > before.last_seq);
    let changed_rows = ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert!(recovered.apply_write_ahead(&tape.writer, *sink).is_err());
    assert_eq!(ledger.verify()?, changed);
    assert_eq!(
        ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?,
        changed_rows
    );
    Ok(())
}

#[test]
fn native_commit_limit_wal_refusal_requires_cold_recovery_then_healthy_writer() -> Fallible<()> {
    use crypto_store::ledger::{LedgerOptions, LedgerWriter};
    let root = tempfile::tempdir()?;
    let config = kernel_config()?;
    let (mut tape, seq, _) = checkpoint_only(root.path(), &config)?;
    append_native_wal(&root.path().join("reference"), &config, &mut tape)?;
    let path = root.path().join("ledger.sqlite3");
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let tape_reader = TapeReader::open(tape._root.path())?;
    let end = physical_end(&tape_reader)?;
    let prefix_before = tape.writer.prefix()?;
    let tape_before = tape_reader.records().collect::<Result<Vec<_>, _>>()?;
    let input = recovery_input(root.path(), &ledger, seq, &tape_reader, end);
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    assert_eq!(recovered.inputs().write_ahead_cuts(), 2);
    let stopped = WriterSink {
        writer: LedgerWriter::open(
            &path,
            LedgerOptions {
                genesis: config.run_key,
                owner: LockOwner::current("wal-commit-limit-fixture"),
                policy: LedgerPolicy {
                    max_rows_per_commit: 1,
                    ..LedgerPolicy::default()
                },
                preflight: Preflight {
                    min_free: ByteSize(1 << 20),
                    write_multiplier: DecimalMilli(1500),
                },
                free_space: Box::new(PlentyOfSpace),
            },
        )?,
        watermark: Watermark::W0,
    };
    let before = ledger.verify()?;
    // The actual multi-row native batch exceeds the writer's checked commit bound. The
    // consumed failed economic owner cannot be reused; recovery starts again from evidence.
    let error = recovered
        .apply_write_ahead(&tape.writer, stopped)
        .err()
        .ok_or("oversized native commit accepted")?;
    let detail = error.to_string();
    assert!(
        detail.contains("commit") && detail.contains("rows"),
        "{detail}"
    );
    assert_eq!(
        ledger.verify()?,
        before,
        "commit validation precedes ledger mutation"
    );
    assert_eq!(tape.writer.prefix()?, prefix_before);
    assert_eq!(
        tape_reader.records().collect::<Result<Vec<_>, _>>()?,
        tape_before
    );
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let input = recovery_input(root.path(), &ledger, seq, &tape_reader, end);
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    let recovered = recovered.apply_write_ahead(&tape.writer, *writer(&path, &config)?)?;
    assert_eq!(recovered.completed_steps(), 3);
    assert_eq!(recovered.inputs().write_ahead_cuts(), 0);
    assert!(recovered.awaiting_market_reconciliation());
    assert_eq!(recovered.kernel().confirmation().queued_rows, 0);
    assert_eq!(tape.writer.prefix()?, prefix_before);
    assert_eq!(
        tape_reader.records().collect::<Result<Vec<_>, _>>()?,
        tape_before
    );
    ledger.verify()?;
    Ok(())
}
