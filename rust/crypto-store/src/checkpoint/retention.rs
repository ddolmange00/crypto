//! Read-only logical checkpoint retention selection (ARCHITECTURE §3-2 b). Physical copy
//! replacement is separate: keeping a logical checkpoint does not require two copies.
use super::{CheckpointError, Result};
use crate::ledger::CheckpointFile;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::time::civil_from_days;
use serde::Serialize;
use std::collections::BTreeMap;

#[derive(Debug, Clone, Copy, Serialize)]
pub struct CheckpointRetentionPolicy {
    pub recent_count: usize,
    pub daily_days: i64,
    pub alert_bytes: u64,
    /// Caller resource ceiling, not an automatic history truncation rule.
    pub max_pointers: usize,
}
impl CheckpointRetentionPolicy {
    /// Retention and alert values are the architecture contract. The inventory ceiling is an
    /// unverified initial resource limit; reaching it refuses the plan, never drops rows.
    pub const INITIAL: Self = Self {
        recent_count: 48,
        daily_days: 30,
        alert_bytes: 8 << 20,
        max_pointers: 65_536,
    };
}

#[derive(Debug, Clone, Serialize)]
pub struct DatedCheckpoint {
    pub seq: u64,
    pub available_at: Ts,
    pub file: CheckpointFile,
}

#[derive(Debug, Clone, Serialize)]
pub struct CheckpointRetentionSelection {
    #[serde(flatten)]
    pub checkpoint: DatedCheckpoint,
    pub recent: bool,
    pub daily: bool,
    /// Latest checkpoint in its UTC month; closed months stay permanent. The open month is
    /// protected conservatively too. Dependencies/seed pins are added by the native owner.
    pub monthly_sor: bool,
    /// Size of this logical file, before any byte-preserving physical replacement.
    pub logical_size_alert: bool,
}

/// Rows must be in original ledger order, but their event times may repeat or move backward
/// during recovery. Daily/monthly selection uses (event time, ledger seq); recency uses seq.
pub fn select_checkpoint_retention(
    checkpoints: Vec<DatedCheckpoint>,
    as_of: Ts,
    policy: CheckpointRetentionPolicy,
) -> Result<Vec<CheckpointRetentionSelection>> {
    if as_of.0 < 0
        || policy.recent_count == 0
        || policy.daily_days <= 0
        || policy.alert_bytes == 0
        || policy.max_pointers == 0
        || checkpoints.len() > policy.max_pointers
    {
        return Err(CheckpointError::Limit(
            "checkpoint retention inventory/policy",
        ));
    }
    let first_day = as_of.0.div_euclid(Dur::DAY.0) - (policy.daily_days - 1);
    let mut days = BTreeMap::new();
    let mut months = BTreeMap::new();
    let mut prior = 0;
    for row in &checkpoints {
        if row.seq <= prior
            || row.available_at.0 < 0
            || row.available_at > as_of
            || row.file.bytes == 0
        {
            return Err(CheckpointError::Format(
                "checkpoint retention order/time/identity".into(),
            ));
        }
        prior = row.seq;
        let day = row.available_at.0.div_euclid(Dur::DAY.0);
        let (year, month, _) =
            civil_from_days(day).map_err(|error| CheckpointError::Format(error.to_string()))?;
        let rank = (row.available_at.0, row.seq);
        if day >= first_day {
            days.entry(day)
                .and_modify(|old| *old = std::cmp::max(*old, rank))
                .or_insert(rank);
        }
        months
            .entry((year, month))
            .and_modify(|old| *old = std::cmp::max(*old, rank))
            .or_insert(rank);
    }
    let recent_start = checkpoints.len().saturating_sub(policy.recent_count);
    checkpoints
        .into_iter()
        .enumerate()
        .map(|(index, row)| {
            let day = row.available_at.0.div_euclid(Dur::DAY.0);
            let (year, month, _) =
                civil_from_days(day).map_err(|error| CheckpointError::Format(error.to_string()))?;
            let rank = (row.available_at.0, row.seq);
            Ok(CheckpointRetentionSelection {
                recent: index >= recent_start,
                daily: days.get(&day) == Some(&rank),
                monthly_sor: months.get(&(year, month)) == Some(&rank),
                logical_size_alert: row.file.bytes > policy.alert_bytes,
                checkpoint: row,
            })
        })
        .collect()
}
