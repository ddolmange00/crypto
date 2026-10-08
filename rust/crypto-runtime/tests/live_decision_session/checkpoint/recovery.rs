//! Cold joint recovery consumes only ledger-backed pending observations; WAL remains read-only.
#[path = "recovery/adoption.rs"]
mod adoption;
#[path = "recovery/adversarial.rs"]
mod adversarial;
#[path = "recovery/source_identity.rs"]
mod source_identity;
#[path = "recovery/wal_refusal.rs"]
mod wal_refusal;

use super::*;
use crypto_runtime::live::recorder::checkpoint::recovery::recover_recorder_from_checkpoint;
use crypto_runtime::recovery::full_state::CheckpointRecovery;

fn cutoff() -> Ts {
    Ts(SYNTH_START + 2 * MINUTE + 2 * Dur::SECOND.0)
}

fn final_at() -> Ts {
    Ts(SYNTH_START + 3 * MINUTE + 3 * Dur::SECOND.0)
}

fn physical_end(tape: &TapeReader) -> Fallible<u64> {
    Ok(tape
        .records()
        .collect::<Result<Vec<_>, _>>()?
        .last()
        .ok_or("physical Tape end")?
        .tape_seq)
}

fn recovery_input<'a>(
    root: &'a Path,
    ledger: &'a LedgerReader,
    seq: u64,
    tape: &'a TapeReader,
    end: u64,
) -> CheckpointRecovery<'a> {
    CheckpointRecovery {
        read_control: Default::default(),
        ledger,
        checkpoint_root: root,
        checkpoint_seq: seq,
        tape,
        tape_range: Some((1, end)),
        artifact_limits: limits().artifact,
        kernel_limits: limits().kernel,
    }
}

/// Builds only the original checkpoint cut and returns physical Tape plus diagnostic bytes.
/// The native kernel/session/core are destroyed here; later tests cannot reuse them.
fn checkpoint_only(root: &Path, config: &KernelConfig) -> Fallible<(AcceptCut, u64, Vec<u8>)> {
    std::fs::create_dir_all(root)?;
    let path = root.join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(config, sources()?, Some(writer(&path, config)?))?;
    let mut original_core = core();
    let mut tape = AcceptCut::new()?;
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        prefix(&mut original_core, &mut session, &mut tape)?;
        session.record_recorder_checkpoint(
            &mut original_core,
            root,
            "state",
            cutoff(),
            limits(),
        )?;
    }
    let bytes =
        serde_json::to_vec(&original_core.capture_snapshot_checked(cutoff(), limits().live)?)?;
    drop(original_core);
    drop(kernel);
    let seq = LedgerReader::open(&path, &LedgerPolicy::default())?
        .verify()?
        .last_seq;
    Ok((tape, seq, bytes))
}

#[test]
fn cold_joint_recovery_matches_durable_native_suffix_and_consumes_original_pending_once()
-> Fallible<()> {
    let config = kernel_config()?;
    let root = tempfile::Builder::new()
        .prefix("joint_cold_suffix_")
        .tempdir()?;
    let path = root.path().join("ledger.sqlite3");
    let mut native = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut original_core = core();
    let mut tape = AcceptCut::new()?;
    let mut session = DecisionSession::new(&mut native, Ts(SYNTH_START), policy())?;
    prefix(&mut original_core, &mut session, &mut tape)?;
    session.record_recorder_checkpoint(
        &mut original_core,
        root.path(),
        "state",
        cutoff(),
        limits(),
    )?;
    let checkpoint_bytes =
        serde_json::to_vec(&original_core.capture_snapshot_checked(cutoff(), limits().live)?)?;
    let seq = LedgerReader::open(&path, &LedgerPolicy::default())?
        .verify()?
        .last_seq;
    suffix(&mut original_core, &mut session, &mut tape, cutoff())?;
    let expected_position = session.checkpoint_position_checked(final_at())?.clone();
    drop(session);
    let expected_chain = *native.chain();
    let expected_summary = native.state().build_summary();
    let expected_ledger = native.capture_ledger_snapshot(final_at())?;
    let expected_full = serde_json::to_vec(
        native
            .capture_full_state(final_at(), limits().kernel.campaign)?
            .sections(),
    )?;
    drop(original_core);
    drop(native);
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
    assert_eq!(recovered.completed_steps(), 3);
    assert_eq!(recovered.checkpoint_cut_count(), 1);
    assert!(recovered.awaiting_market_reconciliation());
    assert!(recovered.matched_suffix_rows() > 0);
    assert_eq!(recovered.last_cut(), Some(&expected_position));
    assert_eq!(recovered.kernel().chain(), &expected_chain);
    assert_eq!(recovered.kernel().state().build_summary(), expected_summary);
    assert_eq!(
        recovered.kernel().capture_ledger_snapshot(final_at())?,
        expected_ledger
    );
    assert_eq!(
        serde_json::to_vec(
            recovered
                .kernel()
                .capture_full_state(final_at(), limits().kernel.campaign)?
                .sections()
        )?,
        expected_full
    );
    assert_eq!(
        serde_json::to_vec(
            &recovered
                .checkpoint_core()
                .capture_snapshot_checked(cutoff(), limits().live)?
        )?,
        checkpoint_bytes
    );
    let inputs = recovered.inputs();
    assert_eq!(inputs.checkpoint_pending_count(), 3);
    assert_eq!(inputs.consumed_pending_count(), 3);
    assert!(inputs.remaining_pending_sequences().is_empty());
    assert_eq!(inputs.applied_cuts(), 2);
    assert_eq!(inputs.write_ahead_cuts(), 0);
    let durable_inputs = recovered.durable_pending_snapshot(final_at(), limits().live)?;
    assert!(durable_inputs.pending.is_empty());
    assert_eq!(durable_inputs.boundary, Ts(SYNTH_START + 4 * MINUTE));
    assert_eq!(durable_inputs.last_decision, Some(final_at()));
    assert_eq!(
        durable_inputs.marks.trimmed_before,
        Some(Ts(
            SYNTH_START + (4 - policy().retained_minutes as i64) * MINUTE
        ))
    );
    DecisionInputs::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&durable_inputs)?)?,
        final_at(),
        Ts(SYNTH_START),
        policy(),
        limits().live,
    )?;
    assert_eq!(
        serde_json::to_vec(&durable_inputs)?,
        serde_json::to_vec(&recovered.durable_pending_snapshot(final_at(), limits().live)?)?,
        "a read-only adoption snapshot cannot consume an input twice"
    );
    let observed = crypto_runtime::decision_tape::decode_steps(&tape.records)?
        .iter()
        .flat_map(|step| {
            step.batch
                .events
                .iter()
                .filter_map(|event| event.ingest_seq)
        })
        .max();
    assert_eq!(inputs.observed_sequence_lower_bound(), observed);
    assert_eq!(
        reader.verify()?,
        before,
        "recovery cannot write the current ledger"
    );
    assert_eq!(
        physical_end(&tape_reader)?,
        end,
        "recovery cannot append Tape rows"
    );
    Ok(())
}

#[test]
fn cold_joint_recovery_keeps_pending_when_two_native_cuts_are_write_ahead_only() -> Fallible<()> {
    let config = kernel_config()?;
    let root = tempfile::Builder::new()
        .prefix("joint_cold_wal_")
        .tempdir()?;
    let base_root = root.path().join("base");
    let (mut base_tape, seq, checkpoint_bytes) = checkpoint_only(&base_root, &config)?;
    let prefix_rows = base_tape.records.len();
    let reference_root = root.path().join("reference");
    std::fs::create_dir_all(&reference_root)?;
    let mut reference = Kernel::create_owned(
        &config,
        sources()?,
        Some(writer(&reference_root.join("ledger.sqlite3"), &config)?),
    )?;
    let mut reference_core = core();
    let mut reference_tape = AcceptCut::new()?;
    let checkpoint_inputs;
    let expected_position;
    {
        let mut reference_session =
            DecisionSession::new(&mut reference, Ts(SYNTH_START), policy())?;
        prefix(
            &mut reference_core,
            &mut reference_session,
            &mut reference_tape,
        )?;
        assert_eq!(
            reference_tape.records, base_tape.records,
            "native reference must have the same original physical prefix"
        );
        checkpoint_inputs = reference_session
            .capture_snapshot_checked(&reference_core, cutoff(), limits().live)?
            .inputs;
        suffix(
            &mut reference_core,
            &mut reference_session,
            &mut reference_tape,
            cutoff(),
        )?;
        expected_position = reference_session
            .checkpoint_position_checked(final_at())?
            .clone();
    }
    let expected_chain = *reference.chain();
    let expected_summary = reference.state().build_summary();
    let expected_full = serde_json::to_vec(
        reference
            .capture_full_state(final_at(), limits().kernel.campaign)?
            .sections(),
    )?;
    drop(reference_core);
    drop(reference);
    let reader = LedgerReader::open(&base_root.join("ledger.sqlite3"), &LedgerPolicy::default())?;
    let before = reader.verify()?;
    let tape_reader = TapeReader::open(base_tape._root.path())?;
    let prefix_end = physical_end(&tape_reader)?;
    let empty_input = recovery_input(&base_root, &reader, seq, &tape_reader, prefix_end);
    let empty_recovery = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &empty_input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    assert_eq!(empty_recovery.completed_steps(), 1);
    assert_eq!(empty_recovery.checkpoint_cut_count(), 1);
    assert!(empty_recovery.awaiting_market_reconciliation());
    let unchanged = empty_recovery.durable_pending_snapshot(cutoff(), limits().live)?;
    assert_eq!(
        serde_json::to_vec(&unchanged)?,
        serde_json::to_vec(&checkpoint_inputs)?,
        "empty suffix preserves the original native pending owner"
    );
    assert_eq!(reader.verify()?, before);
    assert_eq!(physical_end(&tape_reader)?, prefix_end);
    drop(empty_recovery);
    drop(tape_reader);
    // Native reference decision rows are persisted to the original Tape without a kernel step.
    // The original ledger is kept intact at its checkpoint; no row is edited or removed.
    base_tape.write_decision_cut(&reference_tape.records[prefix_rows..])?;
    let reader = LedgerReader::open(&base_root.join("ledger.sqlite3"), &LedgerPolicy::default())?;
    let before = reader.verify()?;
    assert_eq!(before.last_seq, seq);
    let tape_reader = TapeReader::open(base_tape._root.path())?;
    let end = physical_end(&tape_reader)?;
    let input = recovery_input(&base_root, &reader, seq, &tape_reader, end);
    let recovered = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    assert_eq!(recovered.completed_steps(), 1);
    assert_eq!(recovered.checkpoint_cut_count(), 1);
    assert!(recovered.awaiting_market_reconciliation());
    assert_eq!(recovered.matched_suffix_rows(), 0);
    assert_eq!(
        recovered
            .last_cut()
            .ok_or("checkpoint position")?
            .decision_at,
        Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0)
    );
    let inputs = recovered.inputs();
    assert_eq!(inputs.checkpoint_pending_count(), 3);
    assert_eq!(inputs.consumed_pending_count(), 0);
    assert_eq!(inputs.remaining_pending_sequences().len(), 3);
    assert_eq!(inputs.applied_cuts(), 0);
    assert_eq!(inputs.write_ahead_cuts(), 2);
    assert_eq!(
        serde_json::to_vec(&recovered.durable_pending_snapshot(cutoff(), limits().live)?)?,
        serde_json::to_vec(&unchanged)?,
        "write-ahead cuts cannot advance or consume the quarantined durable owner"
    );
    assert_eq!(
        serde_json::to_vec(
            &recovered
                .checkpoint_core()
                .capture_snapshot_checked(cutoff(), limits().live)?
        )?,
        checkpoint_bytes
    );
    assert_eq!(reader.verify()?, before);
    assert_eq!(physical_end(&tape_reader)?, end);

    let original_rows = tape_reader.records().collect::<Result<Vec<_>, _>>()?;
    let recovered = recovered.apply_write_ahead(
        &base_tape.writer,
        *writer(&base_root.join("ledger.sqlite3"), &config)?,
    )?;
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
                .capture_full_state(final_at(), limits().kernel.campaign)?
                .sections()
        )?,
        expected_full,
    );
    assert_eq!(recovered.kernel().confirmation().queued_rows, 0);
    assert_eq!(recovered.inputs().consumed_pending_count(), 3);
    assert!(recovered.inputs().remaining_pending_sequences().is_empty());
    assert_eq!(recovered.inputs().applied_cuts(), 2);
    assert_eq!(recovered.inputs().write_ahead_cuts(), 0);
    let adopted = recovered.durable_pending_snapshot(final_at(), limits().live)?;
    assert!(adopted.pending.is_empty());
    assert_eq!(adopted.boundary, Ts(SYNTH_START + 4 * MINUTE));
    assert_eq!(adopted.last_decision, Some(final_at()));
    assert_eq!(
        tape_reader.records().collect::<Result<Vec<_>, _>>()?,
        original_rows
    );
    assert_eq!(base_tape.writer.next_seq(), end + 1);
    let after = reader.verify()?;
    assert!(after.last_seq > before.last_seq);
    assert_eq!(after.chain.head, expected_chain.head());

    // The successful owner releases its writer. With no remaining WAL it performs no IO.
    let recovered = recovered.apply_write_ahead(
        &base_tape.writer,
        *writer(&base_root.join("ledger.sqlite3"), &config)?,
    )?;
    assert_eq!(reader.verify()?, after);
    assert_eq!(
        tape_reader.records().collect::<Result<Vec<_>, _>>()?,
        original_rows
    );
    assert_eq!(
        serde_json::to_vec(&recovered.durable_pending_snapshot(final_at(), limits().live)?)?,
        serde_json::to_vec(&adopted)?,
    );
    drop(recovered);
    let second = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    assert_eq!(second.completed_steps(), 3);
    assert_eq!(second.last_cut(), Some(&expected_position));
    assert_eq!(second.inputs().consumed_pending_count(), 3);
    assert_eq!(second.inputs().write_ahead_cuts(), 0);
    assert_eq!(second.kernel().chain(), &expected_chain);
    assert_eq!(
        serde_json::to_vec(
            second
                .kernel()
                .capture_full_state(final_at(), limits().kernel.campaign)?
                .sections()
        )?,
        expected_full,
    );
    assert_eq!(reader.verify()?, after);
    assert_eq!(
        tape_reader.records().collect::<Result<Vec<_>, _>>()?,
        original_rows
    );
    Ok(())
}

#[test]
fn cold_joint_recovery_refuses_actual_checkpoint_with_wrong_policy_or_live_budget() -> Fallible<()>
{
    let config = kernel_config()?;
    let root = tempfile::Builder::new()
        .prefix("joint_cold_refusal_")
        .tempdir()?;
    let (tape, seq, _) = checkpoint_only(root.path(), &config)?;
    let reader = LedgerReader::open(
        &root.path().join("ledger.sqlite3"),
        &LedgerPolicy::default(),
    )?;
    let before = reader.verify()?;
    let tape_reader = TapeReader::open(tape._root.path())?;
    let end = physical_end(&tape_reader)?;
    let input = recovery_input(root.path(), &reader, seq, &tape_reader, end);
    for damage in 0..3 {
        let mut policy = resident_policy();
        let mut live_limits = limits().live;
        match damage {
            0 => policy.live.census.recover_hold.0 += 1,
            1 => policy.inputs.max_pending_events += 1,
            _ => live_limits.max_entries = 1,
        }
        assert!(
            recover_recorder_from_checkpoint(
                &config,
                sources()?,
                &input,
                Ts(SYNTH_START),
                &policy,
                live_limits
            )
            .is_err(),
            "recovery policy/budget damage {damage}"
        );
    }
    assert_eq!(reader.verify()?, before);
    assert_eq!(physical_end(&tape_reader)?, end);
    Ok(())
}
#[path = "recovery/minute_admission.rs"]
pub(super) mod minute_admission;
