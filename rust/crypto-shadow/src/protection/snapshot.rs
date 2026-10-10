//! Complete owned protection snapshots. Runtime owns wire-byte caps and checkpoint admission;
//! these producer APIs check explicit collection limits before cloning/building ordered state.
use crypto_domain::ids::CampaignId;
use crypto_domain::num::{NumError, Ts};
use crypto_domain::shadow::{MarkSource, StopLine};
use serde::{Deserialize, Serialize};

use super::mark::JudgeBasis;

pub const PROTECTION_BOOK_SNAPSHOT_SCHEMA: &str = "crypto.v3.ProtectionBookSnapshot.v1";
pub const STOP_LINE_HISTORY_SNAPSHOT_SCHEMA: &str = "crypto.v3.StopLineHistorySnapshot.v1";
pub const MARK_SOURCE_TRACKER_SNAPSHOT_SCHEMA: &str = "crypto.v3.MarkSourceTrackerSnapshot.v1";

/// Caller-owned resource budget; no arbitrary fixture limit becomes production policy.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProtectionSnapshotLimits {
    pub max_pending_minutes: usize,
    pub max_line_history: usize,
    pub max_filled_versions: usize,
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ProtectionSnapshotError {
    #[error("protection snapshot: {0}")]
    Invariant(&'static str),
    #[error("protection snapshot {section}: {count} entries exceed limit {limit}")]
    Capacity {
        section: &'static str,
        count: usize,
        limit: usize,
    },
    #[error(transparent)]
    Num(#[from] NumError),
}

pub(super) fn require(holds: bool, rule: &'static str) -> Result<(), ProtectionSnapshotError> {
    if holds {
        Ok(())
    } else {
        Err(ProtectionSnapshotError::Invariant(rule))
    }
}

pub(super) fn check_bound(
    section: &'static str,
    count: usize,
    limit: usize,
) -> Result<(), ProtectionSnapshotError> {
    if count > limit {
        Err(ProtectionSnapshotError::Capacity {
            section,
            count,
            limit,
        })
    } else {
        Ok(())
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PendingMinuteSnapshot {
    pub open_time: Ts,
    pub provisional: Option<JudgeBasis>,
    pub unavailable_reported: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProtectionBookSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub campaign_id: CampaignId,
    pub next_minute: Ts,
    /// Strict minute order; duplicate keys cannot be silently collapsed into a BTreeMap.
    pub pending: Vec<PendingMinuteSnapshot>,
    /// Strict version order; every version belongs to the retained line history.
    pub filled_versions: Vec<u64>,
    pub lines: StopLineHistorySnapshot,
    pub judged_through: Option<Ts>,
    pub evicted_minutes: u64,
    /// Actual current-quote receipt clocks; these fills do not imply judged minutes.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub quote_fills: Vec<(u64, Ts)>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StopLineAtSnapshot {
    pub effective_from: Ts,
    pub line: StopLine,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StopLineHistorySnapshot {
    pub schema: String,
    pub captured_at: Ts,
    /// Versions strictly increase; effective times may coincide, as in the existing producer.
    pub entries: Vec<StopLineAtSnapshot>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarkSourceCandidateSnapshot {
    pub source: MarkSource,
    pub since: Ts,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarkSourceTrackerSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub recorded: Option<MarkSource>,
    pub candidate: Option<MarkSourceCandidateSnapshot>,
}
