//! Preserve consumed event/condition and SCOUT keys without silently collapsing duplicates.
use super::*;
use crypto_domain::error::ContractError;

fn ensure(ok: bool, object: &'static str, rule: &'static str) -> Result<(), ContractError> {
    if ok {
        Ok(())
    } else {
        Err(ContractError::Invariant { object, rule })
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TriggerLedgerSnapshot {
    pub consumed: Vec<Digest32>,
    pub scouts: Vec<ScoutKey>,
    pub conditions: Vec<Digest32>,
}

impl TriggerLedger {
    pub fn capture_snapshot(&self) -> TriggerLedgerSnapshot {
        TriggerLedgerSnapshot {
            consumed: self.consumed.iter().copied().collect(),
            scouts: self.scouts.iter().copied().collect(),
            conditions: self.conditions.iter().copied().collect(),
        }
    }

    pub fn restore_snapshot_checked(
        s: TriggerLedgerSnapshot,
        max_entries: usize,
    ) -> Result<Self, ContractError> {
        const OBJECT: &str = "TriggerLedgerSnapshot";
        let count = s
            .consumed
            .len()
            .checked_add(s.scouts.len())
            .and_then(|n| n.checked_add(s.conditions.len()));
        ensure(
            count.is_some_and(|n| n <= max_entries),
            OBJECT,
            "trigger snapshot entry budget",
        )?;
        ensure(
            s.consumed.windows(2).all(|w| w[0] < w[1])
                && s.scouts.windows(2).all(|w| w[0] < w[1])
                && s.conditions.windows(2).all(|w| w[0] < w[1]),
            OBJECT,
            "strict ordered trigger keys",
        )?;
        Ok(Self {
            consumed: s.consumed.into_iter().collect(),
            scouts: s.scouts.into_iter().collect(),
            conditions: s.conditions.into_iter().collect(),
        })
    }
}
