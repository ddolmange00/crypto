//! Actual single-writer reservation durability, including frames that are never archived.
use super::*;
use crypto_store::tape::{IngestLease, build_ingest_lease, decode_ingest_lease};

#[test]
fn unused_namespace_is_burned_on_unclosed_reopen_without_any_capture_rows() -> TestResult {
    let root = TempDir::new()?;
    let block = TapePolicy::default().ingest_sequence_block_size;
    let mut writer = open(root.path())?;
    assert_eq!(writer.allocate_ingest_sequence(0, Ts(H13))?, 0);
    assert_eq!(writer.allocate_ingest_sequence(0, Ts(H13 + 1))?, 1);
    assert_eq!(writer.reserved_ingest_end()?, Some(block));
    assert_eq!(
        writer.next_seq(),
        2,
        "two grants share one physical lease row"
    );
    drop(writer);
    let rows = read_all(root.path())?;
    assert_eq!(rows.len(), 1);
    assert_eq!(
        decode_ingest_lease(&rows[0].1)?,
        Some(IngestLease {
            first: 0,
            end_exclusive: block
        })
    );
    let mut writer = open(root.path())?;
    assert_eq!(writer.allocate_ingest_sequence(2, Ts(H13 + 2))?, block);
    drop(writer);
    let mut writer = open(root.path())?;
    assert_eq!(writer.allocate_ingest_sequence(0, Ts(H13 + 3))?, 2 * block);
    writer.close()?;
    assert_eq!(read_all(root.path())?.len(), 3);
    Ok(())
}

#[test]
fn requested_minimum_opens_nonoverlapping_range_and_overlap_is_atomic_refusal() -> TestResult {
    let root = TempDir::new()?;
    let mut writer = open(root.path())?;
    writer.allocate_ingest_sequence(0, Ts(H13))?;
    let previous_end = writer.reserved_ingest_end()?.ok_or("first range")?;
    let minimum = previous_end + 50;
    assert_eq!(
        writer.allocate_ingest_sequence(minimum, Ts(H13 + 1))?,
        minimum
    );
    let end = writer.reserved_ingest_end()?.ok_or("second range")?;
    let prefix = writer.prefix()?;
    let physical_next = writer.next_seq();
    let overlap = build_ingest_lease(
        IngestLease {
            first: minimum,
            end_exclusive: end + 1,
        },
        Ts(H13 + 2),
    )?;
    assert!(writer.append(&[overlap]).is_err());
    assert_eq!(writer.prefix()?, prefix);
    assert_eq!(writer.next_seq(), physical_next);
    assert_eq!(writer.reserved_ingest_end()?, Some(end));
    assert_eq!(
        writer.allocate_ingest_sequence(0, Ts(H13 + 3))?,
        minimum + 1
    );
    writer.close()?;
    let rows = read_all(root.path())?;
    assert_eq!(rows.len(), 2);
    assert_eq!(
        decode_ingest_lease(&rows[1].1)?
            .ok_or("second lease")?
            .first,
        previous_end
    );
    Ok(())
}

#[test]
fn failed_reservation_never_grants_or_changes_highwater_or_prefix() -> TestResult {
    for small_record in [true, false] {
        let root = TempDir::new()?;
        let mut policy = TapePolicy::default();
        if small_record {
            policy.max_record_bytes = 1;
        }
        let mut writer = TapeWriter::open(
            root.path(),
            options(policy, if small_record { 9 * GIB } else { 1 }),
        )?;
        let before = writer.prefix()?;
        assert!(writer.allocate_ingest_sequence(0, Ts(H13)).is_err());
        assert_eq!(writer.reserved_ingest_end()?, None);
        assert_eq!(writer.next_seq(), 1);
        assert_eq!(writer.prefix()?, before);
        assert!(read_all(root.path())?.is_empty());
    }
    Ok(())
}

#[test]
fn legacy_and_archived_origins_refuse_allocator_but_keep_generic_tape_writes() -> TestResult {
    for archived in [true, false] {
        let root = TempDir::new()?;
        let mut configured = options(TapePolicy::default(), 9 * GIB);
        if archived {
            configured.sealed_through = 100;
        }
        let mut writer = TapeWriter::open(root.path(), configured)?;
        if !archived {
            writer.append(&[record(H13, 1)?])?;
        }
        let before = writer.prefix()?;
        let next = writer.next_seq();
        assert!(writer.allocate_ingest_sequence(0, Ts(H13 + 1)).is_err());
        assert_eq!(writer.prefix()?, before);
        assert_eq!(writer.next_seq(), next);
        assert_eq!(writer.reserved_ingest_end()?, None);
        writer.append(&[record(H13 + 2, 2)?])?;
        assert_eq!(writer.next_seq(), next + 1);
        writer.close()?;
    }
    Ok(())
}

#[test]
fn final_representable_identity_is_granted_once_and_reopen_remains_exhausted() -> TestResult {
    let root = TempDir::new()?;
    let mut writer = open(root.path())?;
    let limit = i64::MAX as u64;
    assert_eq!(
        writer.allocate_ingest_sequence(limit - 1, Ts(H13))?,
        limit - 1
    );
    assert_eq!(writer.reserved_ingest_end()?, Some(limit));
    let before = writer.prefix()?;
    assert!(writer.allocate_ingest_sequence(0, Ts(H13 + 1)).is_err());
    assert_eq!(writer.prefix()?, before);
    writer.close()?;
    let mut writer = open(root.path())?;
    assert!(writer.allocate_ingest_sequence(0, Ts(H13 + 2)).is_err());
    assert_eq!(writer.reserved_ingest_end()?, Some(limit));
    Ok(())
}
