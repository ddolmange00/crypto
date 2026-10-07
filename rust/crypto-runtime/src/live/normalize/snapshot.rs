//! Exact dequeue cursor. The observed maximum must include every successfully consumed input.
use super::{IngestSequencer, LiveError};
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};
const SCHEMA: &str = "crypto.v3.IngestSequencerSnapshot.v1";
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct IngestSequencerSnapshot {
    pub schema: String,
    pub next: u64,
}
impl IngestSequencer {
    pub fn capture_snapshot(&self) -> IngestSequencerSnapshot {
        IngestSequencerSnapshot {
            schema: SCHEMA.into(),
            next: self.next,
        }
    }
    /// MAX is the native saturated/exhausted cursor. Refuse healthy restoration because native
    /// assign has no separate exhaustion latch and would repeat that sequence number.
    pub fn restore_snapshot_checked(
        s: IngestSequencerSnapshot,
        observed_max: Option<u64>,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        if s.schema != SCHEMA
            || s.schema.len() > limits.max_string_bytes
            || limits.max_entries < 1
            || s.next == u64::MAX
            || observed_max.is_some_and(|seen| s.next <= seen)
        {
            return Err(LiveError::frame(
                "ingest snapshot schema/budget/exhausted/observed cursor differs",
            ));
        }
        Ok(Self { next: s.next })
    }
}
