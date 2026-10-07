//! Allocation preflight and canonical wire bounds; this writer only counts bytes in memory.
use std::io::{self, Write};

use crypto_domain::canonical::encode_canonical;
use serde::Serialize;

use super::{DecisionTapeError, DecisionTapePolicy, TapePolicy, TapeRecord, invalid};

pub(super) fn validate_policy(policy: DecisionTapePolicy) -> Result<(), DecisionTapeError> {
    let tape = TapePolicy::default();
    let capacity = policy
        .max_record_bytes
        .checked_mul(policy.max_records_per_cut);
    if policy.max_record_bytes == 0
        || policy.max_record_bytes > tape.max_record_bytes
        || policy.max_records_per_cut == 0
        || policy.max_records_per_cut > tape.max_records_per_append
        || policy.max_cut_bytes == 0
        || capacity.is_none_or(|bytes| policy.max_cut_bytes > bytes)
    {
        return Err(invalid(
            "cut policy exceeds the Tape append/record capacity or is zero",
        ));
    }
    Ok(())
}

struct ByteCounter {
    bytes: usize,
    limit: usize,
}

impl Write for ByteCounter {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        let next = self
            .bytes
            .checked_add(bytes.len())
            .filter(|next| *next <= self.limit)
            .ok_or_else(|| io::Error::other("decision Tape serialization byte limit"))?;
        self.bytes = next;
        Ok(bytes.len())
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

/// Reject oversized typed input before cloning it into serde Values or hashing it. Compact
/// serde JSON has the same byte lengths as the canonical subset, regardless of key order.
pub(super) fn preflight<T: Serialize>(value: &T, limit: usize) -> Result<(), DecisionTapeError> {
    serde_json::to_writer(ByteCounter { bytes: 0, limit }, value).map_err(invalid)
}

pub(super) fn record_bytes(record: &TapeRecord, limit: usize) -> Result<usize, DecisionTapeError> {
    #[derive(Serialize)]
    struct Content<'a> {
        envelope: &'a crypto_domain::envelope::EventEnvelope,
        payload: &'a serde_json::Value,
    }
    let value = Content {
        envelope: &record.envelope,
        payload: &record.payload,
    };
    preflight(&value, limit)?;
    let canonical =
        encode_canonical(&serde_json::to_value(value).map_err(invalid)?).map_err(invalid)?;
    if canonical.len() > limit {
        return Err(invalid("canonical record exceeds byte limit"));
    }
    Ok(canonical.len())
}

pub(super) fn add_bytes(
    total: &mut usize,
    bytes: usize,
    limit: usize,
) -> Result<(), DecisionTapeError> {
    *total = total
        .checked_add(bytes)
        .filter(|sum| *sum <= limit)
        .ok_or_else(|| invalid("complete cut exceeds max_cut_bytes"))?;
    Ok(())
}
