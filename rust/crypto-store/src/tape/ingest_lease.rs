//! Typed durable input namespace reservation. Contains no market payload or executor state.
use crypto_domain::capability::CapabilityState;
use crypto_domain::envelope::{EventClass, EventEnvelope, Provenance, StreamId, TapeOrderKey};
use crypto_domain::ids::{EventId, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::symbol::Venue;
use serde::{Deserialize, Serialize};

use super::{TapeError, TapeRecord};

pub const INGEST_LEASE_VERSION: &str = "crypto.v3.IngestSequenceLease.v1";
const EVENT_TAG: &str = "crypto.v3.IngestSequenceLeaseEvent.v1";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct IngestLease {
    pub first: u64,
    pub end_exclusive: u64,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct LeasePayload {
    version: String,
    first: u64,
    end_exclusive: u64,
}

fn refuse(reason: impl std::fmt::Display) -> TapeError {
    TapeError::InvalidRecord {
        reason: format!("ingest lease: {reason}"),
    }
}

pub fn build_ingest_lease(lease: IngestLease, at: Ts) -> Result<TapeRecord, TapeError> {
    if lease.first >= lease.end_exclusive || lease.end_exclusive > i64::MAX as u64 {
        return Err(refuse("range is empty or outside Tape integer bounds"));
    }
    let payload = serde_json::to_value(LeasePayload {
        version: INGEST_LEASE_VERSION.into(),
        first: lease.first,
        end_exclusive: lease.end_exclusive,
    })
    .map_err(refuse)?;
    let payload_hash = canonical_digest(INGEST_LEASE_VERSION, &payload).map_err(refuse)?;
    let venue = Venue::BinanceUm;
    let envelope = EventEnvelope {
        event_id: EventId(canonical_digest(EVENT_TAG, &(venue, at, payload_hash)).map_err(refuse)?),
        venue,
        symbol: None,
        stream: StreamId::from_registry("R11").ok_or_else(|| refuse("R11 registry missing"))?,
        source_event_time: None,
        received_at: at,
        available_at: at,
        venue_seq: None,
        ingest_seq: None,
        schema_version: 1,
        source_revision: 0,
        payload_hash,
        provenance: Provenance::ADirect,
        quality: CapabilityState::Ready,
        capability_id: None,
    };
    Ok(TapeRecord {
        key: TapeOrderKey::new(
            at,
            EventClass::ClockTick,
            None,
            None,
            Some(venue),
            None,
            None,
        ),
        envelope,
        payload,
    })
}

pub fn decode_ingest_lease(record: &TapeRecord) -> Result<Option<IngestLease>, TapeError> {
    let version = record
        .payload
        .get("version")
        .and_then(|value| value.as_str());
    if version != Some(INGEST_LEASE_VERSION) {
        if version.is_some_and(|value| value.starts_with("crypto.v3.IngestSequenceLease.")) {
            return Err(refuse("unsupported reservation version"));
        }
        return Ok(None);
    }
    let payload = LeasePayload::deserialize(&record.payload).map_err(refuse)?;
    let lease = IngestLease {
        first: payload.first,
        end_exclusive: payload.end_exclusive,
    };
    if build_ingest_lease(lease, record.envelope.available_at)? != *record {
        return Err(refuse("canonical payload, envelope, key or digest differs"));
    }
    Ok(Some(lease))
}

#[cfg(test)]
mod tests {
    use super::*;
    type TestResult = Result<(), TapeError>;

    #[test]
    fn exact_identity_roundtrip_refuses_payload_and_outer_metadata_changes() -> TestResult {
        let lease = IngestLease {
            first: 0,
            end_exclusive: 1024,
        };
        let original = build_ingest_lease(lease, Ts(123))?;
        assert_eq!(decode_ingest_lease(&original)?, Some(lease));
        for change in 0..6 {
            let mut damaged = original.clone();
            match change {
                0 => damaged.payload["end_exclusive"] = serde_json::json!(1025),
                1 => damaged.payload["extra"] = serde_json::json!(true),
                2 => damaged.envelope.ingest_seq = Some(0),
                3 => damaged.envelope.received_at = Ts(124),
                4 => damaged.envelope.payload_hash.0[0] ^= 1,
                _ => {
                    damaged.payload["version"] =
                        serde_json::json!("crypto.v3.IngestSequenceLease.v2")
                }
            }
            assert!(decode_ingest_lease(&damaged).is_err());
        }
        let mut other = original;
        other.payload["version"] = serde_json::json!("other.v1");
        assert_eq!(decode_ingest_lease(&other)?, None);
        Ok(())
    }

    #[test]
    fn integer_bounds_and_empty_ranges_are_checked() -> TestResult {
        for lease in [
            IngestLease {
                first: 1,
                end_exclusive: 1,
            },
            IngestLease {
                first: 2,
                end_exclusive: 1,
            },
            IngestLease {
                first: 0,
                end_exclusive: u64::MAX,
            },
        ] {
            assert!(build_ingest_lease(lease, Ts(0)).is_err());
        }
        let lease = IngestLease {
            first: i64::MAX as u64 - 1,
            end_exclusive: i64::MAX as u64,
        };
        assert_eq!(
            decode_ingest_lease(&build_ingest_lease(lease, Ts(0))?)?,
            Some(lease)
        );
        Ok(())
    }
}
