//! Lossless fault-domain state. The enclosing artifact and ledger authenticate history;
//! validation here cannot prove permission to unfreeze a symbol.
use crypto_domain::error::ContractError;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

use super::{EventId, QUARANTINE_PANICS, QuarantineBook, Symbol};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct QuarantineBookSnapshot {
    /// Strict native key order; duplicate keys must not collapse on restore.
    pub panics: Vec<((Symbol, EventId), u8)>,
    pub frozen: Vec<Symbol>,
}

fn invalid(rule: &'static str) -> ContractError {
    ContractError::Invariant {
        object: "QuarantineBookSnapshot",
        rule,
    }
}

impl QuarantineBookSnapshot {
    pub fn capture(book: &QuarantineBook) -> Self {
        Self {
            panics: book
                .panics
                .iter()
                .map(|(key, count)| (*key, *count))
                .collect(),
            frozen: book.frozen.iter().copied().collect(),
        }
    }

    pub fn restore_checked(self, limits: SnapshotLimits) -> Result<QuarantineBook, ContractError> {
        let entries = self
            .panics
            .len()
            .checked_add(self.frozen.len())
            .ok_or_else(|| invalid("entry count overflow"))?;
        if entries > limits.max_entries {
            return Err(invalid("entry limit exceeded"));
        }
        if self.panics.windows(2).any(|pair| pair[0].0 >= pair[1].0)
            || self.frozen.windows(2).any(|pair| pair[0] >= pair[1])
        {
            return Err(invalid("maps and sets must be strictly ordered"));
        }
        let mut terminal = std::collections::BTreeSet::new();
        for ((symbol, _), count) in &self.panics {
            if !(1..=QUARANTINE_PANICS).contains(count) {
                return Err(invalid("panic count outside producer range"));
            }
            if *count == QUARANTINE_PANICS && !terminal.insert(*symbol) {
                return Err(invalid("symbol has multiple quarantine events"));
            }
        }
        let frozen = self.frozen.into_iter().collect();
        if terminal != frozen {
            return Err(invalid(
                "frozen symbols must exactly match terminal panic counts",
            ));
        }
        Ok(QuarantineBook {
            panics: self.panics.into_iter().collect(),
            frozen,
        })
    }
}

impl QuarantineBook {
    pub fn capture_snapshot(&self) -> QuarantineBookSnapshot {
        QuarantineBookSnapshot::capture(self)
    }
}
