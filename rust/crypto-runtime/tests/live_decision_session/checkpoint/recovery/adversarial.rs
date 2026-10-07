//! Validly encoded WAL mutations must fail the pending auditor, not ledger suffix matching.
use super::*;
use crypto_domain::envelope::EventEnvelope;
use crypto_domain::step::StepBatch;
use crypto_runtime::decision_tape::{decode_steps, encode_step};
use crypto_runtime::kernel::event::{EnvelopeFacts, build_envelope};
use crypto_runtime::replay::kernel_run::TapeStep;

fn native_reference(
    config: &KernelConfig,
    root: &Path,
    prefix_rows: &[TapeRecord],
) -> Fallible<Vec<TapeStep>> {
    std::fs::create_dir_all(root)?;
    let mut kernel = Kernel::create_owned(
        config,
        sources()?,
        Some(writer(&root.join("ledger.sqlite3"), config)?),
    )?;
    let mut original_core = core();
    let mut tape = AcceptCut::new()?;
    {
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        prefix(&mut original_core, &mut session, &mut tape)?;
        assert_eq!(tape.records, prefix_rows);
        suffix(&mut original_core, &mut session, &mut tape, cutoff())?;
    }
    Ok(decode_steps(&tape.records)?[1..].to_vec())
}

fn facts(envelope: &EventEnvelope) -> EnvelopeFacts {
    EnvelopeFacts {
        venue: envelope.venue,
        symbol: envelope.symbol,
        source_event_time: envelope.source_event_time,
        available_at: envelope.available_at,
        ingest_seq: envelope.ingest_seq,
        provenance: envelope.provenance,
    }
}

fn damage_suffix(
    cuts: &mut [TapeStep],
    original: &EventEnvelope,
    original_body: &EventPayload,
    damage: usize,
) -> Fallible<()> {
    let target = if damage == 3 { 1 } else { 0 };
    let mut fields = cuts[target].batch.clone().into_fields();
    match damage {
        0 => {
            fields
                .events
                .retain(|event| event.event_id != original.event_id);
            cuts[target].payloads.remove(&original.event_id);
        }
        1 | 2 => {
            let mut body = original_body.clone();
            let mut changed = facts(original);
            if damage == 1 {
                let EventPayload::Mark(mark) = &mut body else {
                    return Err("pending mark required".into());
                };
                let ws = mark.ws.as_mut().ok_or("pending WS OHLC")?;
                ws.open.0 += 1;
                ws.high.0 += 1;
                ws.low.0 += 1;
                ws.close.0 += 1;
            } else {
                changed.available_at.0 += 1;
            }
            let envelope = build_envelope(changed, &body)?;
            let slot = fields
                .events
                .iter_mut()
                .find(|event| event.event_id == original.event_id)
                .ok_or("pending event missing from native suffix")?;
            *slot = envelope.clone();
            cuts[target].payloads.remove(&original.event_id);
            cuts[target].payloads.insert(envelope.event_id, body);
        }
        3 => {
            fields.events.push(original.clone());
            cuts[target]
                .payloads
                .insert(original.event_id, original_body.clone());
        }
        _ => return Err("unsupported WAL fixture damage".into()),
    }
    cuts[target].batch = StepBatch::try_from(fields)?;
    Ok(())
}

#[test]
fn encoded_wal_missing_changed_or_repeated_checkpoint_pending_is_refused_read_only() -> Fallible<()>
{
    let config = kernel_config()?;
    let root = tempfile::Builder::new()
        .prefix("joint_wal_pending_damage_")
        .tempdir()?;
    let base_root = root.path().join("base");
    let (base_tape, seq, _) = checkpoint_only(&base_root, &config)?;
    let reader = LedgerReader::open(&base_root.join("ledger.sqlite3"), &LedgerPolicy::default())?;
    let before_ledger = reader.verify()?;
    assert_eq!(
        before_ledger.last_seq, seq,
        "base ledger stops exactly at the checkpoint"
    );
    let original_tape = TapeReader::open(base_tape._root.path())?;
    let original_input = recovery_input(
        &base_root,
        &reader,
        seq,
        &original_tape,
        physical_end(&original_tape)?,
    );
    let baseline = recover_recorder_from_checkpoint(
        &config,
        sources()?,
        &original_input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    let pending = baseline.inputs().remaining_pending_sequences();
    assert_eq!(pending.len(), 3);
    let suffix = native_reference(&config, &root.path().join("reference"), &base_tape.records)?;
    assert_eq!(suffix.len(), 2);
    let known = suffix[0]
        .batch
        .events
        .iter()
        .find(|event| {
            event
                .ingest_seq
                .is_some_and(|sequence| pending.contains(&sequence))
                && matches!(
                    suffix[0].payloads.get(&event.event_id),
                    Some(EventPayload::Mark(_))
                )
        })
        .ok_or("authenticated pending mark in native suffix")?
        .clone();
    let body = suffix[0]
        .payloads
        .get(&known.event_id)
        .ok_or("known pending body")?
        .clone();
    for damage in 0..4 {
        let mut cuts = suffix.clone();
        damage_suffix(&mut cuts, &known, &body, damage)?;
        let mut modified = AcceptCut::new()?;
        modified.write_decision_cut(&base_tape.records)?;
        for cut in &cuts {
            // Recompute legitimate event/cut hashes using the normal public Tape codec.
            modified.write_decision_cut(&encode_step(cut)?)?;
        }
        let tape = TapeReader::open(modified._root.path())?;
        let before_tape = tape.records().collect::<Result<Vec<_>, _>>()?;
        let end = before_tape
            .last()
            .ok_or("mutated physical Tape end")?
            .tape_seq;
        let input = recovery_input(&base_root, &reader, seq, &tape, end);
        let error = recover_recorder_from_checkpoint(
            &config,
            sources()?,
            &input,
            Ts(SYNTH_START),
            &resident_policy(),
            limits().live,
        )
        .err()
        .ok_or("damaged pending WAL unexpectedly recovered")?;
        assert!(
            error
                .to_string()
                .contains("checkpoint pending reconciliation"),
            "damage {damage}: {error}"
        );
        assert_eq!(
            reader.verify()?,
            before_ledger,
            "damage {damage} changed the ledger"
        );
        assert_eq!(
            tape.records().collect::<Result<Vec<_>, _>>()?,
            before_tape,
            "damage {damage} changed Tape"
        );
    }
    Ok(())
}

#[test]
fn encoded_wal_refuses_reused_post_checkpoint_sequence_read_only() -> Fallible<()> {
    let config = kernel_config()?;
    let root = tempfile::Builder::new()
        .prefix("joint_wal_reused_sequence_")
        .tempdir()?;
    let base_root = root.path().join("base");
    let (base_tape, seq, _) = checkpoint_only(&base_root, &config)?;
    let reader = LedgerReader::open(&base_root.join("ledger.sqlite3"), &LedgerPolicy::default())?;
    let before_ledger = reader.verify()?;
    let suffix = native_reference(&config, &root.path().join("reference"), &base_tape.records)?;
    let original = suffix[0]
        .batch
        .events
        .iter()
        .find(|event| {
            matches!(
                suffix[0].payloads.get(&event.event_id),
                Some(EventPayload::Capability(_))
            )
        })
        .ok_or("first suffix capability")?;
    let reused = original.ingest_seq.ok_or("capability sequence")?;
    {
        let sequence = reused;
        let mut cuts = suffix.clone();
        let second = &mut cuts[1];
        assert!(
            !second
                .batch
                .events
                .iter()
                .any(|event| event.ingest_seq == Some(sequence))
        );
        let mut fields = second.batch.clone().into_fields();
        let event = fields
            .events
            .iter_mut()
            .find(|event| {
                matches!(
                    second.payloads.get(&event.event_id),
                    Some(EventPayload::Capability(_))
                )
            })
            .ok_or("second suffix capability")?;
        let body = second
            .payloads
            .remove(&event.event_id)
            .ok_or("second capability body")?;
        let mut changed = facts(event);
        changed.ingest_seq = Some(sequence);
        *event = build_envelope(changed, &body)?;
        second.payloads.insert(event.event_id, body);
        second.batch = StepBatch::try_from(fields)?;
        let mut modified = AcceptCut::new()?;
        modified.write_decision_cut(&base_tape.records)?;
        for cut in &cuts {
            modified.write_decision_cut(&encode_step(cut)?)?;
        }
        let tape = TapeReader::open(modified._root.path())?;
        let before_tape = tape.records().collect::<Result<Vec<_>, _>>()?;
        let input = recovery_input(&base_root, &reader, seq, &tape, physical_end(&tape)?);
        let error = recover_recorder_from_checkpoint(
            &config,
            sources()?,
            &input,
            Ts(SYNTH_START),
            &resident_policy(),
            limits().live,
        )
        .err()
        .ok_or("reused WAL sequence unexpectedly recovered")?;
        assert!(
            error.to_string().contains("sequence already consumed"),
            "{error}"
        );
        assert_eq!(reader.verify()?, before_ledger);
        assert_eq!(tape.records().collect::<Result<Vec<_>, _>>()?, before_tape);
    }
    Ok(())
}
