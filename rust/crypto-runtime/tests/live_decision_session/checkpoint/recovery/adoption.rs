//! A native durable cut consumes its checkpoint inputs; the later WAL cut preserves ownership.
use super::*;

fn pending_prefix(
    core: &mut RecorderCore,
    session: &mut DecisionSession<'_, '_>,
    tape: &mut AcceptCut,
) -> Fallible<()> {
    prefix(core, session, tape)?;
    feed(
        core,
        session,
        rest_bar(
            Symbol::BTC,
            Ts(SYNTH_START + 2 * MINUTE),
            Ts(SYNTH_START + 3 * MINUTE + Dur::SECOND.0),
            "103",
        )?,
    )?;
    let pending = session
        .capture_snapshot_checked(
            core,
            Ts(SYNTH_START + 3 * MINUTE + Dur::SECOND.0),
            limits().live,
        )?
        .inputs;
    assert_eq!(pending.pending.len(), 5);
    assert_pending_bar_sources(
        &pending,
        Symbol::BTC,
        Ts(SYNTH_START + 2 * MINUTE),
        Ts(SYNTH_START + 3 * MINUTE + Dur::SECOND.0),
    )?;
    Ok(())
}

fn retained_edge_prefix(
    core: &mut RecorderCore,
    session: &mut DecisionSession<'_, '_>,
    tape: &mut AcceptCut,
) -> Fallible<()> {
    feed(
        core,
        session,
        rest_bar(
            Symbol::BTC,
            Ts(SYNTH_START),
            Ts(SYNTH_START + MINUTE + Dur::SECOND.0),
            "101",
        )?,
    )?;
    assert!(session.execute_ready(core, tape, Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0))?);
    // Dequeued after the commit: close equals the new retention floor, while open precedes it.
    feed(
        core,
        session,
        rest_bar(
            Symbol::ETH,
            Ts(SYNTH_START),
            Ts(SYNTH_START + MINUTE + 2 * Dur::SECOND.0),
            "102",
        )?,
    )?;
    let pending = session
        .capture_snapshot_checked(
            core,
            Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0),
            limits().live,
        )?
        .inputs;
    assert_eq!(pending.pending.len(), 2);
    assert_pending_bar_sources(
        &pending,
        Symbol::ETH,
        Ts(SYNTH_START),
        Ts(SYNTH_START + MINUTE + 2 * Dur::SECOND.0),
    )?;
    Ok(())
}

#[test]
fn zero_durable_adoption_preserves_retained_edge_pending_for_empty_and_wal_suffix() -> Fallible<()>
{
    let config = kernel_config()?;
    let root = tempfile::Builder::new()
        .prefix("joint_retained_edge_")
        .tempdir()?;
    let path = root.path().join("ledger.sqlite3");
    let mut retained = policy();
    retained.retained_minutes = 1;
    let first_at = Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0);
    let checkpoint_at = Ts(first_at.0 + 1000);
    let mut native = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut native_core = core();
    let mut tape = AcceptCut::new()?;
    let checkpoint_inputs;
    {
        let mut session = DecisionSession::new(&mut native, Ts(SYNTH_START), retained)?;
        retained_edge_prefix(&mut native_core, &mut session, &mut tape)?;
        checkpoint_inputs = session
            .capture_snapshot_checked(&native_core, checkpoint_at, limits().live)?
            .inputs;
        let pending = &checkpoint_inputs.pending[0];
        let floor = Ts(checkpoint_inputs.boundary.0 - MINUTE);
        assert_eq!(pending.close, floor);
        assert!(
            matches!(&pending.body, EventPayload::Bar(bar) if bar.open_time.0 + MINUTE == floor.0 && !bar.late)
        );
        session.record_recorder_checkpoint(
            &mut native_core,
            root.path(),
            "state",
            checkpoint_at,
            limits(),
        )?;
    }
    drop(native_core);
    drop(native);
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = reader.verify()?;
    let seq = before.last_seq;
    let prefix_rows = tape.records.len();
    let mut recovery_policy = resident_policy();
    recovery_policy.inputs = retained;
    for wal_only in [false, true] {
        if wal_only {
            let mut reference = Kernel::create_owned(&config, sources()?, None)?;
            let mut reference_core = core();
            let mut reference_tape = AcceptCut::new()?;
            {
                let mut session = DecisionSession::new(&mut reference, Ts(SYNTH_START), retained)?;
                retained_edge_prefix(&mut reference_core, &mut session, &mut reference_tape)?;
                assert_eq!(reference_tape.records, tape.records);
                assert!(session.execute_ready(
                    &mut reference_core,
                    &mut reference_tape,
                    Ts(SYNTH_START + 2 * MINUTE + 3 * Dur::SECOND.0)
                )?);
                assert_eq!(session.pending_count(), 0);
            }
            tape.write_decision_cut(&reference_tape.records[prefix_rows..])?;
        }
        let tape_reader = TapeReader::open(tape._root.path())?;
        let end = physical_end(&tape_reader)?;
        let input = recovery_input(root.path(), &reader, seq, &tape_reader, end);
        let recovered = recover_recorder_from_checkpoint(
            &config,
            sources()?,
            &input,
            Ts(SYNTH_START),
            &recovery_policy,
            limits().live,
        )?;
        assert!(recovered.awaiting_market_reconciliation());
        assert_eq!(recovered.completed_steps(), 1);
        assert_eq!(recovered.inputs().applied_cuts(), 0);
        assert_eq!(recovered.inputs().write_ahead_cuts(), u64::from(wal_only));
        assert_eq!(recovered.inputs().consumed_pending_count(), 0);
        assert_eq!(
            recovered.inputs().remaining_pending_sequences(),
            pending_sequences(&checkpoint_inputs)?
        );
        let preserved = recovered.durable_pending_snapshot(checkpoint_at, limits().live)?;
        assert_eq!(
            serde_json::to_vec(&preserved)?,
            serde_json::to_vec(&checkpoint_inputs)?,
            "zero applied cuts cannot trim the retained-edge pending identity"
        );
        assert_eq!(reader.verify()?, before);
        assert_eq!(physical_end(&tape_reader)?, end);
    }
    Ok(())
}

#[test]
fn mixed_durable_and_wal_adoption_keeps_original_future_pending_at_durable_boundary() -> Fallible<()>
{
    let config = kernel_config()?;
    let root = tempfile::Builder::new()
        .prefix("joint_pending_adoption_")
        .tempdir()?;
    let path = root.path().join("ledger.sqlite3");
    let checkpoint_at = Ts(SYNTH_START + 3 * MINUTE + 2 * Dur::SECOND.0);
    let durable_at = Ts(SYNTH_START + 3 * MINUTE + 4 * Dur::SECOND.0);
    let wal_at = Ts(SYNTH_START + 3 * MINUTE + 5 * Dur::SECOND.0);
    let mut native = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut native_core = core();
    let mut tape = AcceptCut::new()?;
    let seq;
    let checkpoint_inputs;
    {
        let mut session = DecisionSession::new(&mut native, Ts(SYNTH_START), policy())?;
        pending_prefix(&mut native_core, &mut session, &mut tape)?;
        checkpoint_inputs = session
            .capture_snapshot_checked(&native_core, checkpoint_at, limits().live)?
            .inputs;
        session.record_recorder_checkpoint(
            &mut native_core,
            root.path(),
            "state",
            checkpoint_at,
            limits(),
        )?;
        seq = LedgerReader::open(&path, &LedgerPolicy::default())?
            .verify()?
            .last_seq;
        assert!(session.execute_ready(&mut native_core, &mut tape, durable_at)?);
        assert_eq!(session.committed_cuts(), 2);
        assert_eq!(session.pending_count(), 2);
    }
    drop(native_core);
    drop(native);
    let durable_rows = tape.records.len();
    let mut reference = Kernel::create_owned(&config, sources()?, None)?;
    let mut reference_core = core();
    let mut reference_tape = AcceptCut::new()?;
    let expected_position;
    {
        let mut reference_session =
            DecisionSession::new(&mut reference, Ts(SYNTH_START), policy())?;
        pending_prefix(
            &mut reference_core,
            &mut reference_session,
            &mut reference_tape,
        )?;
        assert!(reference_session.execute_ready(
            &mut reference_core,
            &mut reference_tape,
            durable_at
        )?);
        assert_eq!(
            reference_tape.records, tape.records,
            "native twin must reproduce the same durable Tape prefix"
        );
        assert!(reference_session.execute_ready(
            &mut reference_core,
            &mut reference_tape,
            wal_at
        )?);
        assert_eq!(reference_session.committed_cuts(), 3);
        assert_eq!(reference_session.pending_count(), 0);
        expected_position = reference_session
            .checkpoint_position_checked(wal_at)?
            .clone();
    }
    let expected_chain = *reference.chain();
    let expected_summary = reference.state().build_summary();
    let expected_full = serde_json::to_vec(
        reference
            .capture_full_state(wal_at, limits().kernel.campaign)?
            .sections(),
    )?;
    drop(reference_core);
    drop(reference);
    tape.write_decision_cut(&reference_tape.records[durable_rows..])?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = reader.verify()?;
    let tape_reader = TapeReader::open(tape._root.path())?;
    let end = physical_end(&tape_reader)?;
    let input = recovery_input(root.path(), &reader, seq, &tape_reader, end);
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    assert!(recovered.awaiting_market_reconciliation());
    assert_eq!(recovered.completed_steps(), 2);
    assert_eq!(recovered.checkpoint_cut_count(), 1);
    assert_eq!(recovered.inputs().applied_cuts(), 1);
    assert_eq!(recovered.inputs().write_ahead_cuts(), 1);
    assert_eq!(recovered.inputs().checkpoint_pending_count(), 5);
    assert_eq!(recovered.inputs().consumed_pending_count(), 3);
    let original: Vec<_> = checkpoint_inputs
        .pending
        .iter()
        .filter(|pending| pending.close == Ts(SYNTH_START + 3 * MINUTE))
        .cloned()
        .collect();
    assert_eq!(original.len(), 2);
    assert!(original.iter().any(|pending| matches!(&pending.body,
        EventPayload::Bar(bar) if bar.open_time == Ts(SYNTH_START + 2 * MINUTE))));
    assert_eq!(
        recovered.inputs().remaining_pending_sequences(),
        original
            .iter()
            .map(|pending| pending.envelope.ingest_seq.ok_or("original sequence"))
            .collect::<Result<Vec<_>, _>>()?
    );
    let durable_inputs = recovered.durable_pending_snapshot(durable_at, limits().live)?;
    assert_eq!(durable_inputs.boundary, Ts(SYNTH_START + 3 * MINUTE));
    assert_eq!(durable_inputs.last_decision, Some(durable_at));
    assert_eq!(durable_inputs.pending.len(), 2);
    assert_pending_bar_sources(
        &durable_inputs,
        Symbol::BTC,
        Ts(SYNTH_START + 2 * MINUTE),
        Ts(SYNTH_START + 3 * MINUTE + Dur::SECOND.0),
    )?;
    assert_eq!(
        serde_json::to_vec(&durable_inputs.pending)?,
        serde_json::to_vec(&original)?,
        "WAL preserves the original raw body, sequence and receipt"
    );
    DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&durable_inputs)?)?,
        durable_at,
        Ts(SYNTH_START),
        policy(),
        limits().live,
    )?;
    assert_eq!(reader.verify()?, before);
    assert_eq!(physical_end(&tape_reader)?, end);
    let original_rows = tape_reader.records().collect::<Result<Vec<_>, _>>()?;
    let recovered = recovered.apply_write_ahead(&tape.writer, *writer(&path, &config)?)?;
    assert_eq!(recovered.completed_steps(), 3);
    assert_eq!(recovered.checkpoint_cut_count(), 1);
    assert!(recovered.awaiting_market_reconciliation());
    assert_eq!(recovered.last_cut(), Some(&expected_position));
    assert_eq!(recovered.kernel().chain(), &expected_chain);
    assert_eq!(recovered.kernel().state().build_summary(), expected_summary);
    assert_eq!(
        serde_json::to_vec(
            recovered
                .kernel()
                .capture_full_state(wal_at, limits().kernel.campaign)?
                .sections()
        )?,
        expected_full,
    );
    assert_eq!(recovered.kernel().confirmation().queued_rows, 0);
    assert_eq!(recovered.inputs().checkpoint_pending_count(), 5);
    assert_eq!(recovered.inputs().consumed_pending_count(), 5);
    assert!(recovered.inputs().remaining_pending_sequences().is_empty());
    assert_eq!(recovered.inputs().applied_cuts(), 2);
    assert_eq!(recovered.inputs().write_ahead_cuts(), 0);
    let adopted = recovered.durable_pending_snapshot(wal_at, limits().live)?;
    assert!(adopted.pending.is_empty());
    assert_eq!(adopted.boundary, Ts(SYNTH_START + 4 * MINUTE));
    assert_eq!(adopted.last_decision, Some(wal_at));
    assert_eq!(
        tape_reader.records().collect::<Result<Vec<_>, _>>()?,
        original_rows
    );
    assert_eq!(tape.writer.next_seq(), end + 1);
    let after = reader.verify()?;
    assert!(after.last_seq > before.last_seq);
    assert_eq!(after.chain.head, expected_chain.head());

    // B2 was already durable and B3 has now been confirmed; neither is applied again.
    let recovered = recovered.apply_write_ahead(&tape.writer, *writer(&path, &config)?)?;
    assert_eq!(recovered.completed_steps(), 3);
    assert_eq!(recovered.inputs().consumed_pending_count(), 5);
    assert_eq!(
        serde_json::to_vec(&recovered.durable_pending_snapshot(wal_at, limits().live)?)?,
        serde_json::to_vec(&adopted)?,
    );
    assert_eq!(reader.verify()?, after);
    assert_eq!(
        tape_reader.records().collect::<Result<Vec<_>, _>>()?,
        original_rows
    );
    Ok(())
}
