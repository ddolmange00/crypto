//! Active Tape tests (ARCHITECTURE.md §3-2 row h · §5-5 "적용 전에 Tape에 기록" · §5-6; storage
//! policy row h). Every test works in its own temporary directory.
#[path = "tape/eof_boundary.rs"]
mod eof_boundary;
#[path = "tape/ingest_lease.rs"]
mod ingest_lease;
#[path = "tape/sealed.rs"]
mod sealed;
#[path = "tape/read_control.rs"]
mod read_control;
use std::error::Error;
use std::fs;
use std::path::Path;

use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::envelope::{EventClass, EventEnvelope, Provenance, StreamId, TapeOrderKey};
use crypto_domain::ids::{Digest32, EventId};
use crypto_domain::num::Ts;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::LockOwner;
use crypto_store::tape::{
    MAX_SEGMENT_INDEX, SegmentEnd, SegmentId, TapeError, TapeOptions, TapePolicy, TapeReader,
    TapeRecord, TapeWriter,
};
use serde_json::{Value, json};
use tempfile::TempDir;

type TestResult = Result<(), Box<dyn Error>>;

#[test]
fn archived_prefix_start_is_explicit_and_reopen_keeps_only_available_identity() -> TestResult {
    let dir = TempDir::new()?;
    let mut configured = options(TapePolicy::default(), 9 * GIB);
    configured.sealed_through = 100;
    let mut writer = TapeWriter::open(dir.path(), configured)?;
    assert_eq!(writer.next_seq(), 101);
    assert_eq!(writer.prefix()?.first_seq, 101);
    let receipt = writer.append(&records(H13, 1, 2)?)?;
    assert_eq!(receipt.seqs, Some((101, 102)));
    assert_eq!(receipt.prefix.first_seq, 101);
    writer.close()?;
    let mut configured = options(TapePolicy::default(), 9 * GIB);
    configured.sealed_through = 100;
    let reopened = TapeWriter::open(dir.path(), configured)?;
    assert_eq!(reopened.prefix()?, receipt.prefix);
    assert_eq!(reopened.next_seq(), 103);
    Ok(())
}

const GIB: u64 = 1 << 30;
/// 2026-09-25T13:00:00Z (an hour boundary).
const H13: i64 = 1_790_341_200_000_000;

fn options(policy: TapePolicy, cap_bytes: u64) -> TapeOptions {
    TapeOptions {
        owner: LockOwner::current("boot-test"),
        policy,
        zone: ZoneCap {
            zone: "Z2".to_string(),
            cap_bytes,
        },
        sealed_through: 0,
    }
}

fn open(root: &Path) -> Result<TapeWriter, TapeError> {
    TapeWriter::open(root, options(TapePolicy::default(), 9 * GIB))
}

/// A bar input received at `at` with dequeue sequence `ingest_seq`.
fn record(at: i64, ingest_seq: u64) -> Result<TapeRecord, Box<dyn Error>> {
    let stream = StreamId::from_registry("R1").ok_or("R1")?;
    let envelope = EventEnvelope {
        event_id: EventId(Digest32([ingest_seq as u8; 32])),
        venue: Venue::BinanceUm,
        symbol: Some(Symbol::ETH),
        stream,
        source_event_time: Some(Ts(at - 5_000)),
        received_at: Ts(at),
        available_at: Ts(at),
        venue_seq: None,
        ingest_seq: Some(ingest_seq),
        schema_version: 1,
        source_revision: 0,
        payload_hash: Digest32([7; 32]),
        provenance: Provenance::ADirect,
        quality: CapabilityState::Ready,
        capability_id: Some(Capability::Ohlcv1m),
    };
    let key = TapeOrderKey::new(
        Ts(at),
        EventClass::Bar,
        Some(Tf::M1),
        Some(Symbol::ETH),
        Some(Venue::BinanceUm),
        None,
        Some(ingest_seq),
    );
    Ok(TapeRecord {
        key,
        envelope,
        payload: json!({"close_e8": 100 + ingest_seq as i64, "note": "봉"}),
    })
}

fn records(start_at: i64, first_seq: u64, count: u64) -> Result<Vec<TapeRecord>, Box<dyn Error>> {
    (0..count)
        .map(|i| record(start_at + i as i64 * 1_000, first_seq + i))
        .collect()
}

fn read_all(root: &Path) -> Result<Vec<(u64, TapeRecord)>, TapeError> {
    TapeReader::open(root)?
        .records()
        .map(|r| r.map(|stored| (stored.tape_seq, stored.record)))
        .collect()
}

#[test]
fn appends_read_back_in_tape_seq_order_across_the_hour_roll() -> TestResult {
    let dir = TempDir::new()?;
    let mut writer = open(dir.path())?;
    let first = records(H13 - 2_000, 1, 2)?;
    let second = records(H13 + 500, 3, 3)?;
    let a = writer.append(&first)?;
    let b = writer.append(&second)?;
    assert_eq!(a.prefix.first_seq, 1);
    assert_eq!(writer.prefix()?, b.prefix);
    assert_ne!(a.prefix.digest, b.prefix.digest);
    assert_eq!(a.seqs, Some((1, 2)));
    assert_eq!(b.seqs, Some((3, 5)));
    assert_ne!(a.segment, b.segment, "the UTC hour changed");
    writer.close()?;

    let read = read_all(dir.path())?;
    let expected: Vec<(u64, TapeRecord)> = (1..=5).zip(first.into_iter().chain(second)).collect();
    assert_eq!(read, expected);
    let reader = TapeReader::open(dir.path())?;
    let names: Vec<String> = reader
        .segments()
        .iter()
        .map(|(_, path)| {
            path.strip_prefix(dir.path())
                .map(|p| p.display().to_string())
        })
        .collect::<Result<_, _>>()?;
    assert_eq!(
        names,
        vec![
            Path::new("20260925")
                .join("12-0000.arrows")
                .display()
                .to_string(),
            Path::new("20260925")
                .join("13-0000.arrows")
                .display()
                .to_string(),
        ]
    );
    let ends: Vec<SegmentEnd> = reader.scan()?.into_iter().map(|s| s.end).collect();
    assert_eq!(ends, vec![SegmentEnd::Terminated, SegmentEnd::Terminated]);
    let mut prefix = crypto_store::tape::TapePrefix::new(1)?;
    for (seq, record) in &read {
        prefix.append_canonical(&crypto_store::tape::physical_row_bytes(*seq, record)?);
    }
    assert_eq!(prefix, b.prefix);
    let reopened = open(dir.path())?;
    assert_eq!(reopened.prefix()?, b.prefix);
    Ok(())
}

#[test]
fn a_second_writer_is_refused_and_a_reopen_continues_in_a_new_segment() -> TestResult {
    let dir = TempDir::new()?;
    let mut writer = open(dir.path())?;
    writer.append(&records(H13, 1, 2)?)?;
    assert!(matches!(
        open(dir.path()),
        Err(TapeError::WriterBusy { .. })
    ));
    drop(writer); // no close: the segment stays unterminated, as after a crash between appends

    let mut reopened = open(dir.path())?;
    assert_eq!(reopened.next_seq(), 3);
    let receipt = reopened.append(&records(H13 + 10_000, 3, 1)?)?;
    assert_eq!(
        receipt.segment,
        Some(SegmentId {
            seg: 1,
            ..SegmentId::hour_of(Ts(H13))
        })
    );
    reopened.close()?;
    let scan = TapeReader::open(dir.path())?.scan()?;
    assert_eq!(scan[0].end, SegmentEnd::Unterminated);
    assert_eq!(read_all(dir.path())?.len(), 3);
    let mut smaller = TapeWriter::open(
        dir.path(),
        options(
            TapePolicy {
                max_record_bytes: 1,
                ..TapePolicy::default()
            },
            9 * GIB,
        ),
    )?;
    assert_eq!(
        smaller.prefix()?,
        receipt.prefix,
        "future append cap cannot reject historical prefix"
    );
    assert_eq!(smaller.next_seq(), 4);
    assert!(matches!(
        smaller.append(&records(H13 + 20_000, 4, 1)?),
        Err(TapeError::InvalidRecord { .. })
    ));
    assert_eq!(smaller.prefix()?, receipt.prefix);
    assert_eq!(smaller.next_seq(), 4);
    Ok(())
}

#[test]
fn a_torn_tail_loses_only_the_unacknowledged_append() -> TestResult {
    let dir = TempDir::new()?;
    let mut writer = open(dir.path())?;
    let first = writer.append(&records(H13, 1, 2)?)?;
    writer.append(&records(H13 + 5_000, 3, 2)?)?;
    drop(writer);
    let (_, path) = TapeReader::open(dir.path())?.segments()[0].clone();
    let bytes = fs::read(&path)?;
    fs::write(&path, &bytes[..bytes.len() - 20])?; // crash inside the second append

    let scan = TapeReader::open(dir.path())?.scan()?;
    assert!(
        matches!(scan[0].end, SegmentEnd::TornTail { .. }),
        "{:?}",
        scan[0].end
    );
    assert_eq!(scan[0].seqs, Some((1, 2)));
    let mut reopened = open(dir.path())?;
    assert_eq!(reopened.next_seq(), 3);
    assert_eq!(
        reopened.prefix()?,
        first.prefix,
        "torn unacknowledged rows do not enter restored prefix"
    );
    reopened.append(&records(H13 + 9_000, 3, 1)?)?;
    reopened.close()?;
    let seqs: Vec<u64> = read_all(dir.path())?
        .into_iter()
        .map(|(seq, _)| seq)
        .collect();
    assert_eq!(seqs, vec![1, 2, 3]);
    Ok(())
}

#[test]
fn a_missing_segment_breaks_continuity_and_segments_are_size_bounded() -> TestResult {
    let dir = TempDir::new()?;
    let policy = TapePolicy {
        max_segment_bytes: 8192,
        ..TapePolicy::default()
    };
    let mut writer = TapeWriter::open(dir.path(), options(policy, 9 * GIB))?;
    for i in 0..3u64 {
        let mut row = record(H13 + i as i64 * 1_000, i + 1)?;
        row.payload = json!({"blob": "x".repeat(4096)});
        writer.append(&[row])?;
    }
    writer.close()?;
    let reader = TapeReader::open(dir.path())?;
    assert_eq!(reader.segments().len(), 3, "one full segment per append");
    assert!(
        reader
            .segments()
            .iter()
            .all(|(_, path)| fs::metadata(path).is_ok_and(|m| m.len() <= policy.max_segment_bytes))
    );
    fs::remove_file(&reader.segments()[1].1)?;
    let broken = read_all(dir.path());
    assert!(
        matches!(broken, Err(TapeError::Corrupt { .. })),
        "{broken:?}"
    );
    Ok(())
}

#[test]
fn refused_records_and_a_full_zone_write_nothing() -> TestResult {
    let dir = TempDir::new()?;
    let mut writer = open(dir.path())?;
    let before = writer.prefix()?;
    let mut mismatch = record(H13, 1)?;
    mismatch.key.available_at = Ts(H13 + 1);
    let mut float = record(H13, 1)?;
    float.payload = json!({"px": 1.5});
    let mut large = record(H13, 1)?;
    large.payload = json!({"blob": "x".repeat(70 * 1024)});
    let mut not_object = record(H13, 1)?;
    not_object.payload = Value::Array(Vec::new());
    for bad in [mismatch, float, large, not_object] {
        let result = writer.append(&[record(H13, 1)?, bad]);
        assert!(
            matches!(result, Err(TapeError::InvalidRecord { .. })),
            "{result:?}"
        );
    }
    assert_eq!(writer.next_seq(), 1);
    assert_eq!(writer.prefix()?, before);
    assert_eq!(writer.append(&[])?.prefix, before);
    assert!(TapeReader::open(dir.path())?.segments().is_empty());

    let full_dir = TempDir::new()?;
    let mut full = TapeWriter::open(full_dir.path(), options(TapePolicy::default(), 1024))?;
    let full_before = full.prefix()?;
    let refused = full.append(&records(H13, 1, 1)?);
    assert!(
        matches!(refused, Err(TapeError::ZoneFull { .. })),
        "{refused:?}"
    );
    assert_eq!(full.prefix()?, full_before);
    Ok(())
}

#[test]
fn a_missing_first_segment_is_detected_unless_the_seal_names_it() -> TestResult {
    let dir = TempDir::new()?;
    let policy = TapePolicy {
        max_segment_bytes: 8192,
        ..TapePolicy::default()
    };
    let mut writer = TapeWriter::open(dir.path(), options(policy, 9 * GIB))?;
    for i in 0..3u64 {
        let mut row = record(H13 + i as i64 * 1_000, i + 1)?;
        row.payload = json!({"blob": "x".repeat(4096)});
        writer.append(&[row])?;
    }
    writer.close()?;
    fs::remove_file(&TapeReader::open(dir.path())?.segments()[0].1)?;
    let broken = read_all(dir.path());
    assert!(
        matches!(broken, Err(TapeError::Corrupt { .. })),
        "{broken:?}"
    );
    let sealed: Vec<u64> = TapeReader::open_after(dir.path(), 1)?
        .records()
        .map(|r| r.map(|stored| stored.tape_seq))
        .collect::<Result<_, _>>()?;
    assert_eq!(sealed, vec![2, 3]);
    Ok(())
}

#[test]
fn the_writer_refuses_a_segment_index_beyond_four_digits() -> TestResult {
    let dir = TempDir::new()?;
    let mut writer = open(dir.path())?;
    writer.append(&records(H13, 1, 1)?)?;
    writer.close()?;
    let (_, path) = TapeReader::open(dir.path())?.segments()[0].clone();
    let last = path.with_file_name(format!("13-{MAX_SEGMENT_INDEX}.arrows"));
    fs::rename(&path, &last)?;
    let mut reopened = open(dir.path())?;
    let refused = reopened.append(&records(H13 + 1_000, 2, 1)?);
    assert!(matches!(refused, Err(TapeError::Policy(_))), "{refused:?}");
    assert_eq!(TapeReader::open(dir.path())?.segments().len(), 1);
    Ok(())
}
