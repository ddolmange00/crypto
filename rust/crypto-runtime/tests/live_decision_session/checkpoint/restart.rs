//! Native restart LATE is conservative metadata; authenticated mandatory LATE cannot vanish.
use super::*;
use crypto_runtime::live::recorder::checkpoint::recovery::recover_recorder_from_checkpoint;
use crypto_runtime::recovery::full_state::CheckpointRecovery;

fn cutoff() -> Ts {
    Ts(SYNTH_START + 2 * MINUTE + 2 * Dur::SECOND.0)
}
fn final_at() -> Ts {
    Ts(SYNTH_START + 3 * MINUTE + 3 * Dur::SECOND.0)
}
fn input<'a>(
    root: &'a Path,
    ledger: &'a LedgerReader,
    seq: u64,
    tape: &'a TapeReader,
) -> Fallible<CheckpointRecovery<'a>> {
    let end = tape
        .records()
        .collect::<Result<Vec<_>, _>>()?
        .last()
        .ok_or("Tape end")?
        .tape_seq;
    Ok(CheckpointRecovery {
        read_control: Default::default(),
        ledger,
        checkpoint_root: root,
        checkpoint_seq: seq,
        tape,
        tape_range: Some((1, end)),
        artifact_limits: limits().artifact,
        kernel_limits: limits().kernel,
    })
}

#[test]
fn checkpoint_before_restart_accepts_native_on_boundary_late_suffix_exactly() -> Fallible<()> {
    let config = kernel_config()?;
    let dir = tempfile::Builder::new()
        .prefix("joint_restart_late_")
        .tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    let mut tape = AcceptCut::new()?;
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
    prefix(&mut core, &mut session, &mut tape)?;
    session.record_recorder_checkpoint(&mut core, dir.path(), "state", cutoff(), limits())?;
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let seq = ledger.verify()?.last_seq;
    session.prepare_transport_restart(&mut core, cutoff())?;
    // Existing suffix's epoch-1 sample is now obsolete and must not amend the open minute.
    suffix(&mut core, &mut session, &mut tape, cutoff())?;
    let expected_position = session.checkpoint_position_checked(final_at())?.clone();
    drop(session);
    let expected_chain = *kernel.chain();
    let expected_summary = kernel.state().build_summary();
    let expected_sections = serde_json::to_vec(
        kernel
            .capture_full_state(final_at(), limits().kernel.campaign)?
            .sections(),
    )?;
    drop(kernel);
    drop(core);
    let steps = crypto_runtime::decision_tape::decode_steps(&tape.records)?;
    assert!(steps[1].payloads.values().any(|body|matches!(body,EventPayload::Bar(bar) if bar.series_id.symbol==Symbol::BTC && bar.close_time().ok()==Some(steps[1].batch.boundary) && bar.late)));
    let reader = TapeReader::open(tape._root.path())?;
    let before = ledger.verify()?;
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input(dir.path(), &ledger, seq, &reader)?,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    assert_eq!(recovered.completed_steps(), 3);
    assert_eq!(recovered.last_cut(), Some(&expected_position));
    assert_eq!(recovered.kernel().chain(), &expected_chain);
    assert_eq!(recovered.kernel().state().build_summary(), expected_summary);
    assert_eq!(
        serde_json::to_vec(
            recovered
                .kernel()
                .capture_full_state(final_at(), limits().kernel.campaign)?
                .sections()
        )?,
        expected_sections
    );
    assert_eq!(recovered.inputs().checkpoint_pending_count(), 3);
    assert_eq!(recovered.inputs().consumed_pending_count(), 3);
    assert!(recovered.inputs().remaining_pending_sequences().is_empty());
    assert_eq!(ledger.verify()?, before);
    Ok(())
}

fn remove_pending_bar_late(
    step: &mut crypto_runtime::replay::kernel_run::TapeStep,
) -> Fallible<()> {
    use crypto_runtime::kernel::event::{EnvelopeFacts, build_envelope};
    let old=step.batch.events.iter().find(|event|matches!(&step.payloads[&event.event_id],EventPayload::Bar(bar) if bar.series_id.symbol==Symbol::BTC && bar.open_time==Ts(SYNTH_START+MINUTE))).ok_or("pending bar")?.clone();
    let EventPayload::Bar(bar) = step.payloads.remove(&old.event_id).ok_or("pending body")? else {
        return Err("expected bar".into());
    };
    assert!(bar.late);
    let mut fields = bar.into_fields();
    fields.late = false;
    let body = EventPayload::Bar(crypto_domain::bar::Bar::try_from(fields)?);
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: old.venue,
            symbol: old.symbol,
            source_event_time: old.source_event_time,
            available_at: old.available_at,
            ingest_seq: old.ingest_seq,
            provenance: old.provenance,
        },
        &body,
    )?;
    step.payloads.insert(envelope.event_id, body);
    let mut fields = step.batch.clone().into_fields();
    for event in &mut fields.events {
        if event.event_id == old.event_id {
            *event = envelope.clone();
        }
    }
    step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
    Ok(())
}

#[test]
fn checkpoint_after_restart_refuses_validly_encoded_wal_that_removes_mandatory_late() -> Fallible<()>
{
    let config = kernel_config()?;
    let dir = tempfile::Builder::new()
        .prefix("joint_mandatory_late_")
        .tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    let mut tape = AcceptCut::new()?;
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
    prefix(&mut core, &mut session, &mut tape)?;
    session.prepare_transport_restart(&mut core, cutoff())?;
    session.record_recorder_checkpoint(&mut core, dir.path(), "state", cutoff(), limits())?;
    drop(session);
    drop(kernel);
    drop(core);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = ledger.verify()?;
    let prefix_rows = tape.records.clone();
    let mut reference = Kernel::create_owned(&config, sources()?, None)?;
    let mut reference_core = super::core();
    let mut reference_tape = AcceptCut::new()?;
    {
        let mut reference_session =
            DecisionSession::new(&mut reference, Ts(SYNTH_START), policy())?;
        prefix(
            &mut reference_core,
            &mut reference_session,
            &mut reference_tape,
        )?;
        reference_session.prepare_transport_restart(&mut reference_core, cutoff())?;
        assert_eq!(reference_tape.records, prefix_rows);
        suffix(
            &mut reference_core,
            &mut reference_session,
            &mut reference_tape,
            cutoff(),
        )?;
    }
    let suffix_steps =
        crypto_runtime::decision_tape::decode_steps(&reference_tape.records[prefix_rows.len()..])?;
    for removed in [false, true] {
        let mut steps = suffix_steps.clone();
        if removed {
            remove_pending_bar_late(&mut steps[0])?;
        }
        let mut wal = AcceptCut::new()?;
        wal.write_decision_cut(&prefix_rows)?;
        for step in &steps {
            wal.write_decision_cut(&crypto_runtime::decision_tape::encode_step(step)?)?;
        }
        let reader = TapeReader::open(wal._root.path())?;
        let result = recover_recorder_from_checkpoint(
            &config,
            sources()?,
            &input(dir.path(), &ledger, before.last_seq, &reader)?,
            Ts(SYNTH_START),
            &resident_policy(),
            limits().live,
        );
        if removed {
            let error = result.err().ok_or("mandatory late was removed")?;
            assert!(
                error.to_string().contains("pending"),
                "wrong refusal boundary: {error}"
            );
        } else {
            let recovered = result?;
            assert_eq!(recovered.completed_steps(), 1);
            assert_eq!(recovered.matched_suffix_rows(), 0);
            assert_eq!(recovered.inputs().write_ahead_cuts(), 2);
            assert_eq!(recovered.inputs().consumed_pending_count(), 0);
        }
        assert_eq!(&wal.records[..prefix_rows.len()], prefix_rows.as_slice());
        assert_eq!(ledger.verify()?, before);
    }
    assert_eq!(
        tape.records, prefix_rows,
        "original physical prefix remains untouched"
    );
    Ok(())
}
