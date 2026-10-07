use super::*;
use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::Digest32;
use crypto_runtime::decision_tape::{
    MINUTE_ADMISSION_VERSION, MinuteAdmission, MinuteAdmissionDirective, PositionedTapeItem,
    decode_minute_admission, decode_positioned_items, decode_stored_minute_admission,
    encode_minute_admission, minute_admission_for_receipt,
};
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::LockOwner;
use crypto_store::tape::{
    IngestLease, TapeOptions, TapePolicy, TapePrefix, TapeReceipt, TapeWriter, build_ingest_lease,
    physical_row_bytes,
};

fn admission(before_tape_seq: u64, before: TapePrefix, ingest_seq: u64) -> MinuteAdmission {
    MinuteAdmission {
        version: MINUTE_ADMISSION_VERSION.into(),
        run_key: RunKey(Digest32([1; 32])),
        genesis_at: Ts(0),
        last_cut: None,
        confirmed_through: Ts(0),
        chain_count: 0,
        chain_head: Digest32([2; 32]),
        holdout_head: Digest32([3; 32]),
        before_tape_seq,
        before,
        ingest_seq,
        observed_at: Ts(MINUTE + 500),
        directive: MinuteAdmissionDirective::Range {
            start: Ts(0),
            end: Ts(MINUTE),
            limit: 1,
            authorized_at: Ts(MINUTE + 500),
        },
    }
}

fn leased_rows() -> Fallible<Vec<StoredTapeRecord>> {
    Ok(store_rows(vec![build_ingest_lease(
        IngestLease {
            first: 0,
            end_exclusive: 64,
        },
        Ts(MINUTE - 100),
    )?]))
}

fn prefix(rows: &[StoredTapeRecord]) -> Fallible<TapePrefix> {
    let mut prefix = TapePrefix::new(1)?;
    for row in rows {
        prefix.append_canonical(&physical_row_bytes(row.tape_seq, &row.record)?);
    }
    Ok(prefix)
}

fn with_admission() -> Fallible<Vec<StoredTapeRecord>> {
    let mut rows = leased_rows()?;
    let marker = encode_minute_admission(&admission(1, prefix(&rows)?, 0))?;
    rows.push(StoredTapeRecord {
        tape_seq: 2,
        record: marker,
    });
    Ok(rows)
}

fn assert_item_refusal(rows: Vec<StoredTapeRecord>) -> Fallible<()> {
    let end = u64::try_from(rows.len())?;
    assert!(decode_positioned_items(&rows, Some((1, end)), true).is_err());
    let mut reader = PositionedTapeReader::new(rows.into_iter().map(Ok), Some((1, end)), true)?;
    let mut refused = false;
    while let Some(item) = reader.next_item() {
        if item.is_err() {
            refused = true;
            break;
        }
    }
    assert!(refused);
    assert!(reader.next_item().is_none());
    assert!(reader.verified_prefix().is_none());
    Ok(())
}

#[test]
fn real_append_and_reopen_expose_permission_before_cuts_with_identical_after_prefix() -> Fallible<()>
{
    let directory = tempfile::TempDir::new()?;
    let options = || TapeOptions {
        owner: LockOwner::current("minute-admission-fixture"),
        policy: TapePolicy::default(),
        zone: ZoneCap {
            zone: "Z2".into(),
            cap_bytes: 9 << 30,
        },
        sealed_through: 0,
    };
    let mut writer = TapeWriter::open(directory.path(), options())?;
    let ingest = writer.allocate_ingest_sequence(0, Ts(MINUTE + 500))?;
    let value = admission(writer.next_seq() - 1, writer.prefix()?, ingest);
    let record = encode_minute_admission(&value)?;
    assert_eq!(decode_minute_admission(&record)?, Some(value.clone()));
    let physical = writer.append(std::slice::from_ref(&record))?;
    let acknowledgement = minute_admission_for_receipt(&record, physical)?;
    assert_eq!(acknowledgement.admission, value);
    assert_eq!(acknowledgement.receipt.tape_sequence, 2);
    assert_eq!(
        acknowledgement.receipt.prefix_digest,
        physical.prefix.digest
    );
    assert_eq!(
        acknowledgement.receipt.admission_digest,
        record.envelope.payload_hash
    );
    for invalid in [
        TapeReceipt {
            seqs: Some((2, 3)),
            ..physical
        },
        TapeReceipt {
            prefix: value.before,
            ..physical
        },
    ] {
        assert!(minute_admission_for_receipt(&record, invalid).is_err());
    }
    let step = build_step(MINUTE, 1000)?;
    let raw = raw_bar_record(&step)?;
    writer.append(std::slice::from_ref(&raw))?;
    let cut_receipt = writer.append(&encode_step(&step)?)?;
    let rows =
        writer.with_locked_reader(|source| source.records().collect::<Result<Vec<_>, _>>())??;
    let items = decode_positioned_items(&rows, Some((1, writer.next_seq() - 1)), true)?;
    let PositionedTapeItem::Step(last_cut) = items.last().ok_or("native cut position")? else {
        return Err("missing physical cut".into());
    };
    let mut finished = value.clone();
    finished.last_cut = Some(last_cut.position.clone());
    finished.before_tape_seq = writer.next_seq() - 1;
    finished.before = writer.prefix()?;
    finished.ingest_seq = writer.allocate_ingest_sequence(1, Ts(MINUTE + 2000))?;
    finished.observed_at = Ts(MINUTE + 2000);
    finished.confirmed_through = Ts(MINUTE);
    finished.chain_count = 1;
    finished.directive = MinuteAdmissionDirective::Finished {
        through: Ts(MINUTE),
    };
    let final_record = encode_minute_admission(&finished)?;
    let final_receipt = writer.append(std::slice::from_ref(&final_record))?;
    writer.close()?;
    let reopened = TapeWriter::open(directory.path(), options())?;
    let end = reopened.next_seq() - 1;
    let rows =
        reopened.with_locked_reader(|source| source.records().collect::<Result<Vec<_>, _>>())??;
    let mut reader =
        PositionedTapeReader::new(rows.clone().into_iter().map(Ok), Some((1, end)), true)?;
    let first = reader.next_item().ok_or("physical lease")??;
    assert!(matches!(first, PositionedTapeItem::Capture(_)));
    let first = reader.next_item().ok_or("first admission")??;
    let PositionedTapeItem::Admission(first) = first else {
        return Err("permission was skipped".into());
    };
    assert_eq!(first, acknowledgement);
    assert!(reader.verified_prefix().is_none());
    let PositionedTapeItem::Capture(capture) = reader.next_item().ok_or("original raw row")??
    else {
        return Err("original evidence was skipped".into());
    };
    assert_eq!(capture.record, raw);
    assert_eq!(capture.tape_seq, 3);
    let PositionedTapeItem::Step(restored) = reader.next_item().ok_or("cut")?? else {
        return Err("expected cut after permission".into());
    };
    assert_eq!(restored.step.batch, step.batch);
    assert_eq!(restored.position.prefix_digest, cut_receipt.prefix.digest);
    let PositionedTapeItem::Admission(finish) =
        reader.next_item().ok_or("finished permission")??
    else {
        return Err("finished permission was skipped".into());
    };
    assert_eq!(finish.admission, finished);
    assert_eq!(finish.receipt.prefix_digest, final_receipt.prefix.digest);
    assert!(reader.next_item().is_none());
    assert_eq!(reader.verified_prefix(), Some(final_receipt.prefix));
    let mut legacy = PositionedTapeReader::new(rows.into_iter().map(Ok), Some((1, end)), true)?;
    assert!(
        legacy
            .next()
            .ok_or("explicit old consumer refusal")?
            .is_err()
    );
    assert!(legacy.next().is_none());
    assert!(legacy.verified_prefix().is_none());
    Ok(())
}

#[test]
fn range_finish_and_original_seed_tail_are_bounded_without_inventing_live_permission()
-> Fallible<()> {
    let before = TapePrefix::new(1)?;
    let value = admission(0, before, 0);
    value.validate()?;
    let mut tail = value.clone();
    tail.genesis_at = Ts(MINUTE);
    tail.validate()?; // the sole native seed-tail reconstruction minute
    tail.genesis_at = Ts(2 * MINUTE);
    assert!(tail.validate().is_err());
    let mut finished = value.clone();
    finished.genesis_at = Ts(MINUTE);
    finished.confirmed_through = Ts(MINUTE);
    finished.directive = MinuteAdmissionDirective::Finished {
        through: Ts(MINUTE),
    };
    let record = encode_minute_admission(&finished)?;
    assert_eq!(decode_minute_admission(&record)?, Some(finished.clone()));
    finished.directive = MinuteAdmissionDirective::Finished { through: Ts(0) };
    assert!(encode_minute_admission(&finished).is_err());
    for index in 0..9 {
        let mut invalid = value.clone();
        match index {
            0 => invalid.before_tape_seq = u64::MAX,
            1 => invalid.ingest_seq = u64::MAX,
            2 => invalid.chain_count = u64::MAX,
            3 => invalid.observed_at = Ts(-1),
            4 => invalid.confirmed_through = Ts(1),
            5 => {
                invalid.directive = MinuteAdmissionDirective::Range {
                    start: Ts(0),
                    end: Ts(MINUTE),
                    limit: 0,
                    authorized_at: invalid.observed_at,
                }
            }
            6 => {
                invalid.directive = MinuteAdmissionDirective::Range {
                    start: Ts(0),
                    end: Ts(MINUTE),
                    limit: 1501,
                    authorized_at: invalid.observed_at,
                }
            }
            7 => {
                invalid.directive = MinuteAdmissionDirective::Range {
                    start: Ts(0),
                    end: Ts(2 * MINUTE),
                    limit: 2,
                    authorized_at: invalid.observed_at,
                }
            }
            _ => {
                invalid.directive = MinuteAdmissionDirective::Range {
                    start: Ts(0),
                    end: Ts(MINUTE),
                    limit: 1,
                    authorized_at: Ts(MINUTE),
                }
            }
        }
        assert!(encode_minute_admission(&invalid).is_err());
    }
    let mut oversized = value;
    oversized.version = "x".repeat(16 * 1024);
    assert!(encode_minute_admission(&oversized).is_err());
    Ok(())
}

#[test]
fn prefix_foreign_owner_mutation_missing_lease_and_outer_identity_fail_closed() -> Fallible<()> {
    let rows = with_admission()?;
    let before = prefix(&rows[..1])?;
    let checked = decode_stored_minute_admission(&rows[1], 1, before)?.ok_or("checked marker")?;
    assert_eq!(checked.receipt.prefix_digest, prefix(&rows)?.digest);
    let mut different_prefix = before;
    different_prefix.digest.0[0] ^= 1;
    assert!(decode_stored_minute_admission(&rows[1], 1, different_prefix).is_err());
    assert!(decode_stored_minute_admission(&rows[1], 0, before).is_err());
    for index in 0..9 {
        let mut invalid = rows.clone();
        let marker = &mut invalid[1].record;
        match index {
            0 => marker.payload["run_key"] = serde_json::to_value(RunKey(Digest32([9; 32])))?,
            1 => marker.payload["holdout_head"] = serde_json::to_value(Digest32([9; 32]))?,
            2 => marker.payload["extra"] = serde_json::json!(true),
            3 => marker.payload["directive"]["extra"] = serde_json::json!(true),
            4 => marker.envelope.received_at = Ts(MINUTE + 501),
            5 => marker.envelope.venue = Venue::Kraken,
            6 => marker.envelope.ingest_seq = Some(1),
            7 => marker.payload["version"] = serde_json::json!("crypto.v3.MinuteAdmission.v2"),
            _ => marker.key.class_rank = 0,
        }
        assert_item_refusal(invalid)?;
    }
    let mut changed_original = rows.clone();
    changed_original[0].record = build_ingest_lease(
        IngestLease {
            first: 0,
            end_exclusive: 65,
        },
        Ts(MINUTE - 100),
    )?;
    assert_item_refusal(changed_original)?;
    let value = admission(0, TapePrefix::new(1)?, 0);
    assert_item_refusal(store_rows(vec![encode_minute_admission(&value)?]))?;
    let mut unreserved = rows;
    let mut value = checked.admission;
    value.ingest_seq = 64;
    unreserved[1].record = encode_minute_admission(&value)?;
    assert_item_refusal(unreserved)?;
    Ok(())
}

#[test]
fn admission_cannot_interrupt_atomic_cut_and_yield_does_not_authenticate_eof() -> Fallible<()> {
    let rows = with_admission()?;
    let mut incomplete =
        PositionedTapeReader::new(rows.clone().into_iter().map(Ok), Some((1, 3)), true)?;
    assert!(matches!(
        incomplete.next_item().ok_or("lease")??,
        PositionedTapeItem::Capture(_)
    ));
    assert!(matches!(
        incomplete.next_item().ok_or("admission")??,
        PositionedTapeItem::Admission(_)
    ));
    assert!(incomplete.verified_prefix().is_none());
    assert!(
        incomplete
            .next_item()
            .ok_or("missing physical final row")?
            .is_err()
    );
    assert!(incomplete.verified_prefix().is_none());
    let mut chunks = vec![rows[0].record.clone()];
    chunks.extend(encode_step_with_policy(
        &large_step(MINUTE, 30)?,
        small_chunk_policy(),
    )?);
    chunks.insert(2, rows[1].record.clone());
    assert_item_refusal(store_rows(chunks))?;
    let mut unknown = rows;
    unknown[1].record.payload["version"] = serde_json::json!("crypto.v3.Unrecognized.v1");
    assert_item_refusal(unknown)?;
    Ok(())
}
