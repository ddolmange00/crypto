//! Ledger records: the transition a caller appends, the stored row, checkpoint and digest-path
//! payloads, and the chain input `H(canonical(transition_n))` (ARCHITECTURE.md §5-6 · §5-7).
//!
//! Chain input (decision, canon silent on the envelope): transition_n = the canonical JSON object
//! `{"available_at": <µs>, "kind": "<DurableTransitionKind>", "payload": <payload>}`, hashed with
//! [`crypto_domain::fingerprint::TRANSITION_TAG`] — the kind is inside the hash so equal payloads
//! of two kinds never share a chain step, and `available_at` is part of the durable fact.
use crypto_domain::canonical::{encode_canonical, encode_i64_into, encode_str_into, tagged_hash};
use crypto_domain::fingerprint::TRANSITION_TAG;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::error::LedgerError;

/// Top-level key of a digest-path payload (the only key of that object).
pub const EXTERNAL_PAYLOAD_KEY: &str = "external_payload";

/// One durable transition handed to [`super::LedgerWriter::append`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TransitionRecord {
    pub kind: DurableTransitionKind,
    pub available_at: Ts,
    /// Canonical-JSON-compatible object (no floats, integers within i64).
    pub payload: Value,
}

impl TransitionRecord {
    /// Deterministic wire representation of a large payload, without IO. The writer must make
    /// its CAS bytes durable before appending this reference. Replay uses the identical record.
    pub fn storage_record(&self) -> Result<Self, LedgerError> {
        let bytes = encode_payload(self.kind, &self.payload)?;
        if bytes.len() <= super::schema::ROW_PAYLOAD_LIMIT_BYTES {
            return Ok(self.clone());
        }
        let reference = super::blob::reference_of(bytes.as_bytes());
        let reference =
            serde_json::to_value(reference).map_err(|error| LedgerError::InvalidRecord {
                kind: self.kind,
                reason: error.to_string(),
            })?;
        let mut payload = serde_json::Map::new();
        payload.insert(EXTERNAL_PAYLOAD_KEY.into(), reference);
        Ok(Self {
            kind: self.kind,
            available_at: self.available_at,
            payload: Value::Object(payload),
        })
    }

    /// Serializes a typed payload (a domain transition object).
    pub fn from_payload<T: Serialize>(
        kind: DurableTransitionKind,
        available_at: Ts,
        payload: &T,
    ) -> Result<TransitionRecord, LedgerError> {
        let payload =
            serde_json::to_value(payload).map_err(|error| LedgerError::InvalidRecord {
                kind,
                reason: error.to_string(),
            })?;
        Ok(TransitionRecord {
            kind,
            available_at,
            payload,
        })
    }
}

/// A stored ledger row, in seq order.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LedgerRow {
    pub seq: u64,
    pub kind: DurableTransitionKind,
    pub available_at: Ts,
    /// Canonical JSON bytes of the payload (≤ 16 KiB).
    pub payload: String,
    /// Chained ordinal: `n` of `h_n` for a transition (1, 2, … over non-checkpoint rows only),
    /// the running ordinal for a `Checkpoint` row (§5-7, independent of the ledger `seq`).
    pub chain_seq: u64,
    /// Chain head after this row: `h_n` for a transition, the unchanged head for a `Checkpoint`.
    pub chain_head: Digest32,
}

impl LedgerRow {
    pub fn payload_value(&self) -> Result<Value, serde_json::Error> {
        serde_json::from_str(&self.payload)
    }

    /// `true` for rows that enter the DecisionHash chain (every kind except `Checkpoint`).
    pub fn is_chained(&self) -> bool {
        self.kind != DurableTransitionKind::Checkpoint
    }

    /// The digest-path reference when this row's payload was externalized.
    pub fn external_payload(&self) -> Option<ExternalPayloadRef> {
        parse_external_ref(&self.payload_value().ok()?)
    }

    /// The checkpoint payload of a `Checkpoint` row.
    pub fn checkpoint(&self) -> Option<CheckpointRecord> {
        if self.kind != DurableTransitionKind::Checkpoint {
            return None;
        }
        serde_json::from_str(&self.payload).ok()
    }
}

/// Partial chain point `(seq, h)` (§5-7): `seq` = chained ordinal of the last transition (not
/// its ledger seq), `head` = `h_seq`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ChainMark {
    pub seq: u64,
    pub head: Digest32,
}

/// Checkpoint body written outside the ledger (ARCHITECTURE.md §3-2 row b): the pointer row
/// records its content address, repository-relative path and size.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CheckpointFile {
    pub sha256: Digest32,
    pub path: String,
    pub bytes: u64,
}

/// Payload of a `Checkpoint` row: the chain value (the row itself is outside the chain, §5-7)
/// and the state checkpoint it points to (`None` = a partial-chain mark only).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CheckpointRecord {
    pub chain: ChainMark,
    pub state: Option<CheckpointFile>,
}

/// Digest-path reference: plain SHA-256 and length of the canonical payload bytes stored as the
/// content-addressed file `<sha256>.json` in the ledger's blob directory.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExternalPayloadRef {
    pub sha256: Digest32,
    pub bytes: u64,
}

/// `{"external_payload": {...}}` with nothing else → the reference.
pub(crate) fn parse_external_ref(value: &Value) -> Option<ExternalPayloadRef> {
    let object = value.as_object()?;
    if object.len() != 1 {
        return None;
    }
    serde_json::from_value(object.get(EXTERNAL_PAYLOAD_KEY)?.clone()).ok()
}

/// Whether the payload object claims the digest-path key at all (then it must parse).
pub(crate) fn claims_external_key(value: &Value) -> bool {
    value
        .as_object()
        .is_some_and(|object| object.contains_key(EXTERNAL_PAYLOAD_KEY))
}

/// Serde name of a kind (`"OrderIntent"`).
pub(crate) fn kind_name(kind: DurableTransitionKind) -> Result<String, LedgerError> {
    match serde_json::to_value(kind) {
        Ok(Value::String(name)) => Ok(name),
        _ => Err(LedgerError::InvalidRecord {
            kind,
            reason: "kind does not serialize to a string".to_string(),
        }),
    }
}

pub(crate) fn parse_kind(name: &str) -> Option<DurableTransitionKind> {
    serde_json::from_value(Value::String(name.to_string())).ok()
}

/// Canonical bytes of a payload object; floats, out-of-range integers and non-objects refused.
pub(crate) fn encode_payload(
    kind: DurableTransitionKind,
    payload: &Value,
) -> Result<String, LedgerError> {
    if !payload.is_object() {
        return Err(LedgerError::InvalidRecord {
            kind,
            reason: "payload is not a JSON object".to_string(),
        });
    }
    let bytes = encode_canonical(payload).map_err(|error| LedgerError::InvalidRecord {
        kind,
        reason: error.to_string(),
    })?;
    String::from_utf8(bytes).map_err(|error| LedgerError::InvalidRecord {
        kind,
        reason: error.to_string(),
    })
}

/// `H(canonical(transition_n))` of the module docs, built from already canonical payload bytes
/// (keys `available_at` < `kind` < `payload` are in canonical order).
pub(crate) fn compute_transition_digest(
    kind_name: &str,
    available_at: Ts,
    canonical_payload: &str,
) -> Digest32 {
    let mut bytes = Vec::with_capacity(canonical_payload.len() + 64);
    bytes.extend_from_slice(b"{\"available_at\":");
    encode_i64_into(&mut bytes, available_at.0);
    bytes.extend_from_slice(b",\"kind\":");
    encode_str_into(&mut bytes, kind_name);
    bytes.extend_from_slice(b",\"payload\":");
    bytes.extend_from_slice(canonical_payload.as_bytes());
    bytes.push(b'}');
    Digest32(tagged_hash(TRANSITION_TAG, &bytes))
}
