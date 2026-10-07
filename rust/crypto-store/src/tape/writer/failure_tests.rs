//! An actual Arrow writer error cannot acknowledge another healthy physical prefix.
use super::*;
use crypto_domain::capability::CapabilityState;
use crypto_domain::envelope::{EventClass, EventEnvelope, Provenance, StreamId, TapeOrderKey};
use crypto_domain::ids::{Digest32, EventId};
use crypto_domain::num::Ts;
use crypto_domain::symbol::Venue;

#[test]
fn failed_durable_write_requires_reopen_before_prefix_ack() -> Result<(), Box<dyn std::error::Error>>
{
    let root = tempfile::tempdir()?;
    let options = || TapeOptions {
        owner: LockOwner::current("prefix-failure-fixture"),
        policy: TapePolicy::default(),
        zone: ZoneCap {
            zone: "Z2".into(),
            cap_bytes: 128 << 20,
        },
        sealed_through: 0,
    };
    let mut writer = TapeWriter::open(root.path(), options())?;
    let record = TapeRecord {
        key: TapeOrderKey::new(
            Ts(0),
            EventClass::ClockTick,
            None,
            None,
            Some(Venue::BinanceUm),
            None,
            None,
        ),
        envelope: EventEnvelope {
            event_id: EventId(Digest32([1; 32])),
            venue: Venue::BinanceUm,
            symbol: None,
            stream: StreamId::from_registry("R11").ok_or("R11")?,
            source_event_time: None,
            received_at: Ts(0),
            available_at: Ts(0),
            venue_seq: None,
            ingest_seq: None,
            schema_version: 1,
            source_revision: 0,
            payload_hash: Digest32([2; 32]),
            provenance: Provenance::ADirect,
            quality: CapabilityState::Ready,
            capability_id: None,
        },
        payload: serde_json::json!({"fixture":"actual Arrow error"}),
    };
    let first = writer.append(std::slice::from_ref(&record))?;
    // Closing the private Arrow stream makes its next native write return an error. No
    // mocked durability receipt, filesystem permissions, or operational data are involved.
    writer
        .current
        .as_mut()
        .ok_or("open segment")?
        .writer
        .finish()?;
    assert!(writer.append(std::slice::from_ref(&record)).is_err());
    assert_eq!(writer.next_seq(), 2);
    assert!(writer.prefix().is_err());
    assert!(writer.append(&[]).is_err());
    assert!(writer.append(std::slice::from_ref(&record)).is_err());
    drop(writer);
    let mut reopened = TapeWriter::open(root.path(), options())?;
    assert_eq!(reopened.prefix()?, first.prefix);
    assert_eq!(reopened.next_seq(), 2);
    assert_eq!(reopened.append(&[record])?.seqs, Some((2, 2)));
    Ok(())
}

#[test]
fn native_arrow_lease_write_failure_blocks_old_unused_grants_until_reopen()
-> Result<(), Box<dyn std::error::Error>> {
    use crate::tape::{IngestLease, decode_ingest_lease};
    let root = tempfile::tempdir()?;
    let options = || TapeOptions {
        owner: LockOwner::current("lease-arrow-failure-fixture"),
        policy: TapePolicy::default(),
        zone: ZoneCap {
            zone: "Z2".into(),
            cap_bytes: 128 << 20,
        },
        sealed_through: 0,
    };
    let block = TapePolicy::default().ingest_sequence_block_size;
    let mut writer = TapeWriter::open(root.path(), options())?;
    assert_eq!(writer.allocate_ingest_sequence(0, Ts(0))?, 0);
    let first_prefix = writer.prefix()?;
    assert_eq!(writer.reserved_ingest_end()?, Some(block));
    writer
        .current
        .as_mut()
        .ok_or("open lease segment")?
        .writer
        .finish()?;
    // The next range requires a native Arrow write. Its failed acknowledgement cannot
    // authorize either that range or unused numbers from the previous acknowledged range.
    assert!(writer.allocate_ingest_sequence(block, Ts(1)).is_err());
    assert_eq!(writer.next_seq(), 2);
    assert!(writer.prefix().is_err());
    assert!(writer.reserved_ingest_end().is_err());
    assert!(writer.allocate_ingest_sequence(1, Ts(2)).is_err());
    drop(writer);
    let rows = TapeReader::open(root.path())?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(rows.len(), 1);
    assert_eq!(
        decode_ingest_lease(&rows[0].record)?,
        Some(IngestLease {
            first: 0,
            end_exclusive: block
        })
    );
    let mut reopened = TapeWriter::open(root.path(), options())?;
    assert_eq!(reopened.prefix()?, first_prefix);
    assert_eq!(reopened.reserved_ingest_end()?, Some(block));
    assert_eq!(reopened.allocate_ingest_sequence(1, Ts(3))?, block);
    reopened.close()?;
    let rows = TapeReader::open(root.path())?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(rows.len(), 2);
    assert_eq!(
        decode_ingest_lease(&rows[1].record)?,
        Some(IngestLease {
            first: block,
            end_exclusive: 2 * block
        })
    );
    Ok(())
}
