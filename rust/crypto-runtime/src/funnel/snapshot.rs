//! Lossless audit state, including recorded violations. Artifact/ledger verification belongs
//! to the outer checkpoint; this DTO does not certify that the run's identity holds.
use crypto_domain::error::ContractError;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

use super::FunnelLedger;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FunnelLedgerSnapshot {
    pub dropped: Vec<(String, u64)>,
    pub created: Vec<String>,
    pub closed: Vec<String>,
    pub violations: Vec<String>,
    pub stage_reasons: Vec<((String, String), u64)>,
    pub kinds: Vec<(String, u64)>,
}

fn invalid(rule: &'static str) -> ContractError {
    ContractError::Invariant {
        object: "FunnelLedgerSnapshot",
        rule,
    }
}

fn ordered<T: Ord>(values: impl Iterator<Item = T>) -> bool {
    let mut previous = None;
    for value in values {
        if previous.as_ref().is_some_and(|prior| prior >= &value) {
            return false;
        }
        previous = Some(value);
    }
    true
}

impl FunnelLedgerSnapshot {
    pub fn capture(ledger: &FunnelLedger) -> Self {
        Self {
            dropped: ledger
                .dropped
                .iter()
                .map(|(key, value)| (key.clone(), *value))
                .collect(),
            created: ledger.created.iter().cloned().collect(),
            closed: ledger.closed.iter().cloned().collect(),
            violations: ledger.violations.clone(),
            stage_reasons: ledger
                .stage_reasons
                .iter()
                .map(|(key, value)| (key.clone(), *value))
                .collect(),
            kinds: ledger
                .kinds
                .iter()
                .map(|(key, value)| (key.clone(), *value))
                .collect(),
        }
    }

    pub fn restore_checked(self, limits: SnapshotLimits) -> Result<FunnelLedger, ContractError> {
        let entries = [
            self.dropped.len(),
            self.created.len(),
            self.closed.len(),
            self.violations.len(),
            self.stage_reasons.len(),
            self.kinds.len(),
        ]
        .into_iter()
        .try_fold(0usize, |sum, count| sum.checked_add(count))
        .ok_or_else(|| invalid("entry count overflow"))?;
        let bytes = {
            let mut strings = self
                .dropped
                .iter()
                .map(|(key, _)| key)
                .chain(self.created.iter())
                .chain(self.closed.iter())
                .chain(self.violations.iter())
                .chain(
                    self.stage_reasons
                        .iter()
                        .flat_map(|((stage, reason), _)| [stage, reason]),
                )
                .chain(self.kinds.iter().map(|(key, _)| key));
            strings
                .try_fold(0usize, |sum, text| sum.checked_add(text.len()))
                .ok_or_else(|| invalid("string byte count overflow"))?
        };
        if entries > limits.max_entries || bytes > limits.max_string_bytes {
            return Err(invalid("snapshot limits exceeded"));
        }
        if !ordered(self.dropped.iter().map(|(key, _)| key))
            || !ordered(self.created.iter())
            || !ordered(self.closed.iter())
            || !ordered(self.stage_reasons.iter().map(|(key, _)| key))
            || !ordered(self.kinds.iter().map(|(key, _)| key))
        {
            return Err(invalid("maps and sets must be strictly ordered"));
        }
        let total = self
            .dropped
            .iter()
            .try_fold(0u64, |sum, (_, count)| sum.checked_add(*count))
            .ok_or_else(|| invalid("dropped counter overflow"))?;
        let created =
            u64::try_from(self.created.len()).map_err(|_| invalid("created count overflow"))?;
        let closed =
            u64::try_from(self.closed.len()).map_err(|_| invalid("closed count overflow"))?;
        let in_progress = u64::try_from(
            self.created
                .iter()
                .filter(|card| self.closed.binary_search(card).is_err())
                .count(),
        )
        .map_err(|_| invalid("in-progress count overflow"))?;
        total
            .checked_add(created)
            .ok_or_else(|| invalid("observed counter overflow"))?;
        total
            .checked_add(closed)
            .and_then(|sum| sum.checked_add(in_progress))
            .ok_or_else(|| invalid("identity counter overflow"))?;
        Ok(FunnelLedger {
            dropped: self.dropped.into_iter().collect(),
            created: self.created.into_iter().collect(),
            closed: self.closed.into_iter().collect(),
            violations: self.violations,
            stage_reasons: self.stage_reasons.into_iter().collect(),
            kinds: self.kinds.into_iter().collect(),
        })
    }
}

impl FunnelLedger {
    pub fn capture_snapshot(&self) -> FunnelLedgerSnapshot {
        FunnelLedgerSnapshot::capture(self)
    }
}
