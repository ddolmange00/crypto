//! Pure checked snapshot imports. The runtime verifies the durable owner/chain before import.
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Display;

/// Bound on the total entries in one imported owner, including nested histories.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SnapshotLimits {
    pub max_entries: usize,
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum SnapshotError {
    #[error("invalid campaign snapshot: {0}")]
    Invalid(&'static str),
    #[error("campaign snapshot exceeds its {max_entries} entry bound")]
    Capacity { max_entries: usize },
    #[error("campaign snapshot financial validation: {0}")]
    Financial(String),
}

pub(crate) fn financial(error: impl Display) -> SnapshotError {
    SnapshotError::Financial(error.to_string())
}

pub(crate) fn require(holds: bool, rule: &'static str) -> Result<(), SnapshotError> {
    if holds {
        Ok(())
    } else {
        Err(SnapshotError::Invalid(rule))
    }
}

pub(crate) struct SnapshotBudget {
    remaining: usize,
    maximum: usize,
}

impl SnapshotBudget {
    pub(crate) fn new(limits: SnapshotLimits) -> Result<Self, SnapshotError> {
        require(limits.max_entries > 0, "entry bound must be positive")?;
        Ok(Self {
            remaining: limits.max_entries,
            maximum: limits.max_entries,
        })
    }

    pub(crate) fn charge(&mut self, entries: usize) -> Result<(), SnapshotError> {
        self.remaining = self
            .remaining
            .checked_sub(entries)
            .ok_or(SnapshotError::Capacity {
                max_entries: self.maximum,
            })?;
        Ok(())
    }
}

/// Entries are already in canonical owner order; sorting would hide duplicate/cursor corruption.
pub(crate) fn ordered_map<K: Ord, V>(
    entries: Vec<(K, V)>,
) -> Result<BTreeMap<K, V>, SnapshotError> {
    require(
        entries.windows(2).all(|pair| pair[0].0 < pair[1].0),
        "map entries must be strictly ordered",
    )?;
    Ok(entries.into_iter().collect())
}

pub(crate) fn ordered_set<K: Ord>(entries: Vec<K>) -> Result<BTreeSet<K>, SnapshotError> {
    require(
        entries.windows(2).all(|pair| pair[0] < pair[1]),
        "set entries must be strictly ordered",
    )?;
    Ok(entries.into_iter().collect())
}
