//! Canonical original task evidence survives real Tape reopen without a live-feature decoder.
use super::*;
use crypto_domain::ids::Digest32;
use crypto_runtime::decision_tape::{
    PositionedTapeItem, WORKER_FAULT_VERSION, WorkerFaultOwner, WorkerFaultRecord,
    WorkerTermination, decode_positioned_items, decode_recorder_steps, decode_worker_fault,
    encode_worker_fault,
};
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::LockOwner;
use crypto_store::tape::{
    IngestLease, TapeOptions, TapePolicy, TapeReader, TapeWriter, build_ingest_lease,
};

fn fault(sequence: u64) -> WorkerFaultRecord {
    WorkerFaultRecord {
        version: WORKER_FAULT_VERSION.into(),
        worker: WorkerFaultOwner::RestKlines1m,
        cause: WorkerTermination::Panicked,
        observed_at: Ts(MINUTE + 500),
        ingest_seq: sequence,
        census_policy_digest: Digest32([1; 32]),
        recorder_policy_digest: Digest32([2; 32]),
    }
}

#[test]
fn worker_fault_original_lease_capture_and_eof_prefix_survive_reopen() -> Fallible<()> {
    let directory = tempfile::tempdir()?;
    let mut writer = TapeWriter::open(
        directory.path(),
        TapeOptions {
            owner: LockOwner::current("worker-fault-codec"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?;
    let sequence = writer.allocate_ingest_sequence(0, Ts(MINUTE + 500))?;
    let original = fault(sequence);
    let record = encode_worker_fault(&original)?;
    writer.append(std::slice::from_ref(&record))?;
    writer.append(&encode_step(&build_step(MINUTE, 1000)?)?)?;
    let end = writer.next_seq() - 1;
    let prefix = writer.prefix()?;
    writer.close()?;
    let reader = TapeReader::open(directory.path())?;
    let stored = reader.records().collect::<Result<Vec<_>, _>>()?;
    assert_eq!(stored.first().ok_or("seq1")?.tape_seq, 1);
    assert_eq!(stored.last().ok_or("EOF")?.tape_seq, end);
    let mut items =
        PositionedTapeReader::new(stored.iter().cloned().map(Ok), Some((1, end)), true)?;
    assert!(matches!(
        items.next_item().transpose()?,
        Some(PositionedTapeItem::Capture(_))
    ));
    let Some(PositionedTapeItem::Capture(capture)) = items.next_item().transpose()? else {
        return Err("original worker fault capture disappeared".into());
    };
    assert_eq!(decode_worker_fault(&capture.record)?, Some(original));
    assert!(matches!(
        items.next_item().transpose()?,
        Some(PositionedTapeItem::Step(_))
    ));
    assert!(items.verified_prefix().is_none());
    assert!(items.next_item().is_none());
    assert_eq!(items.verified_prefix(), Some(prefix));
    assert!(decode_recorder_steps(&stored, Some((1, end))).is_err());
    assert!(decode_positioned_steps(&stored, Some((1, end)), true).is_err());
    let mut step_only =
        PositionedTapeReader::new(stored.into_iter().map(Ok), Some((1, end)), true)?;
    assert!(
        step_only
            .next()
            .ok_or("explicit metadata refusal")?
            .is_err()
    );
    assert!(step_only.verified_prefix().is_none());
    Ok(())
}

#[test]
fn worker_fault_unknown_owner_version_fields_lease_and_interleaved_chunk_are_refused()
-> Fallible<()> {
    let record = encode_worker_fault(&fault(0))?;
    for case in 0..6 {
        let mut bad = record.clone();
        match case {
            0 => bad.payload["worker"] = serde_json::json!("RestDepthSnapshot"),
            1 => bad.payload["cause"] = serde_json::json!("OrdinaryHttpError"),
            2 => bad.payload["version"] = serde_json::json!("crypto.v3.WorkerFault.v2"),
            3 => bad.payload["invented_permission"] = serde_json::json!(true),
            4 => bad.envelope.available_at = Ts(MINUTE + 501),
            _ => {
                bad.key = crypto_domain::envelope::TapeOrderKey::new(
                    Ts(MINUTE + 501),
                    crypto_domain::envelope::EventClass::ClockTick,
                    None,
                    None,
                    Some(Venue::BinanceUm),
                    None,
                    Some(0),
                )
            }
        }
        assert!(
            decode_worker_fault(&bad).is_err(),
            "malformed owner/canonical case {case}"
        );
    }
    let invalid = |records: Vec<TapeRecord>| -> Fallible<()> {
        let end = u64::try_from(records.len())?;
        assert!(decode_positioned_items(&store_rows(records), Some((1, end)), true).is_err());
        Ok(())
    };
    invalid(vec![record.clone()])?;
    invalid(vec![
        build_ingest_lease(
            IngestLease {
                first: 1,
                end_exclusive: 64,
            },
            Ts(MINUTE),
        )?,
        record,
    ])?;
    invalid(vec![
        build_ingest_lease(
            IngestLease {
                first: 0,
                end_exclusive: 64,
            },
            Ts(MINUTE),
        )?,
        encode_worker_fault(&fault(64))?,
    ])?;
    let mut chunks = encode_step_with_policy(&large_step(2 * MINUTE, 30)?, small_chunk_policy())?;
    assert!(chunks.len() > 2);
    chunks.insert(1, encode_worker_fault(&fault(0))?);
    chunks.insert(
        0,
        build_ingest_lease(
            IngestLease {
                first: 0,
                end_exclusive: 64,
            },
            Ts(MINUTE),
        )?,
    );
    invalid(chunks)?;
    Ok(())
}
