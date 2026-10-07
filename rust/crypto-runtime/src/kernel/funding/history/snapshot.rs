//! Exact retained first selections and their memory coverage, without release proofs or authority.
use crypto_domain::fingerprint::RunKey;
use crypto_domain::funding::{FundingSource, FundingSourceFields};
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

use super::{FundingHistory, SymbolHistory};
use crate::kernel::KernelError;
use crate::kernel::funding::funding_error;

const SCHEMA: &str = "crypto.v3.FundingHistorySnapshot.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingSymbolHistorySnapshot {
    pub symbol: Symbol,
    pub floor: Ts,
    pub through: Ts,
    /// Strict settlement-time order; full selected provenance, including explicit missing marks.
    pub sources: Vec<FundingSourceFields>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingHistorySnapshot {
    pub schema: String,
    /// Strict Rust `Symbol` order, matching the owner's BTreeMap.
    pub symbols: Vec<FundingSymbolHistorySnapshot>,
}

fn require(condition: bool, reason: &'static str) -> Result<(), KernelError> {
    if condition {
        Ok(())
    } else {
        Err(funding_error(reason))
    }
}

impl FundingHistory {
    /// Copies only the existing retained projection. No durable source interval is reread.
    pub fn capture_snapshot(&self) -> FundingHistorySnapshot {
        FundingHistorySnapshot {
            schema: SCHEMA.into(),
            symbols: self
                .symbols
                .iter()
                .map(|(&symbol, history)| FundingSymbolHistorySnapshot {
                    symbol,
                    floor: history.floor,
                    through: history.through,
                    sources: history
                        .sources
                        .values()
                        .map(|source| source.clone().into_fields())
                        .collect(),
                })
                .collect(),
        }
    }

    /// The caller binds the checkpoint file and clock, and enforces its decode-byte budget.
    /// `max_sources` is the aggregate retained-source budget; zero accepts an empty projection.
    /// This projection is not a `VerifiedFundingInterval` and cannot release a funding hold.
    pub fn restore_snapshot_checked(
        snapshot: FundingHistorySnapshot,
        expected_run_key: &RunKey,
        captured_at: Ts,
        max_sources: usize,
    ) -> Result<Self, KernelError> {
        require(
            snapshot.schema == SCHEMA,
            "unsupported funding history snapshot schema",
        )?;
        let source_count = snapshot.symbols.iter().try_fold(0_usize, |count, symbol| {
            count
                .checked_add(symbol.sources.len())
                .ok_or_else(|| funding_error("funding history source count overflow"))
        })?;
        require(
            source_count <= max_sources,
            "funding history exceeds caller source budget",
        )?;
        let mut symbols = BTreeMap::new();
        let mut previous_symbol = None;
        for entry in snapshot.symbols {
            require(
                previous_symbol.is_none_or(|previous| previous < entry.symbol),
                "funding symbols must be ordered without duplicates",
            )?;
            previous_symbol = Some(entry.symbol);
            let symbol = entry.symbol;
            let history = entry.restore(expected_run_key, captured_at)?;
            symbols.insert(symbol, history);
        }
        Ok(Self { symbols })
    }
}

impl FundingSymbolHistorySnapshot {
    fn restore(self, run_key: &RunKey, captured_at: Ts) -> Result<SymbolHistory, KernelError> {
        require(
            self.floor <= self.through && self.through <= captured_at,
            "funding history floor/through is invalid or future",
        )?;
        require(
            self.sources.is_empty() == (self.floor == self.through),
            "funding coverage has no retained terminal selection",
        )?;
        let mut sources = BTreeMap::new();
        let mut previous_at = self.floor;
        let mut previous_decided = None;
        for fields in self.sources {
            let source = FundingSource::try_from(fields).map_err(funding_error)?;
            require(
                source.symbol == self.symbol && source.run_key == *run_key,
                "funding source belongs to another symbol or run",
            )?;
            require(
                source.settlement_at > previous_at && source.settlement_at <= self.through,
                "funding sources must be ordered inside retained coverage",
            )?;
            require(
                source.decided_at <= captured_at
                    && previous_decided.is_none_or(|previous| previous <= source.decided_at),
                "funding selection knowledge is future or regressed",
            )?;
            previous_at = source.settlement_at;
            previous_decided = Some(source.decided_at);
            sources.insert(source.settlement_at, source);
        }
        require(
            previous_at == self.through,
            "funding history through differs from its final selection",
        )?;
        Ok(SymbolHistory {
            floor: self.floor,
            through: self.through,
            sources,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::funding::FundingBasis;
    use crypto_domain::ids::Digest32;
    use crypto_domain::num::{Dur, Rate};

    type TestResult = Result<(), Box<dyn std::error::Error>>;

    fn source(
        run_key: RunKey,
        at: Ts,
    ) -> Result<FundingSource, crypto_domain::error::ContractError> {
        FundingSource::seal(FundingSourceFields {
            source_id: Digest32([0; 32]),
            run_key,
            symbol: Symbol::BTC,
            settlement_at: at,
            decided_at: at,
            rate: Rate(10_000),
            basis: FundingBasis::FallbackAssumed,
            rate_available_at: None,
            rate_interval: Dur::HOUR,
            mark: None,
        })
    }

    #[test]
    fn compacted_original_sources_continue_and_read_identically() -> TestResult {
        let run_key = RunKey(Digest32([7; 32]));
        let mut original = FundingHistory::default();
        let a = source(run_key, Ts(10))?;
        let b = source(run_key, Ts(20))?;
        original.record(&a, Ts(0))?;
        original.record(&b, Ts(10))?;
        original.retain_from(Ts(15));
        let snapshot = original.capture_snapshot();
        assert_eq!(snapshot.symbols[0].floor, Ts(15));
        assert_eq!(snapshot.symbols[0].sources.len(), 1);
        let mut restored = FundingHistory::restore_snapshot_checked(snapshot, &run_key, Ts(20), 1)?;
        for after in [Ts(0), Ts(15), Ts(19), Ts(20)] {
            assert_eq!(
                original.read_after(Symbol::BTC, after, Ts(20)),
                restored.read_after(Symbol::BTC, after, Ts(20))
            );
        }
        let next = source(run_key, Ts(30))?;
        original.record(&next, Ts(20))?;
        restored.record(&next, Ts(20))?;
        assert_eq!(
            original.read_after(Symbol::BTC, Ts(15), Ts(30)),
            restored.read_after(Symbol::BTC, Ts(15), Ts(30))
        );
        assert_eq!(original.capture_snapshot(), restored.capture_snapshot());
        original.retain_from(Ts(100));
        let empty_tail = original.capture_snapshot();
        let mut restored =
            FundingHistory::restore_snapshot_checked(empty_tail.clone(), &run_key, Ts(100), 0)?;
        assert_eq!(restored.capture_snapshot(), empty_tail);
        assert_eq!(
            original.read_after(Symbol::BTC, Ts(30), Ts(30)),
            restored.read_after(Symbol::BTC, Ts(30), Ts(30))
        );
        let next = source(run_key, Ts(110))?;
        original.record(&next, Ts(30))?;
        restored.record(&next, Ts(30))?;
        assert_eq!(
            original.read_after(Symbol::BTC, Ts(30), Ts(110)),
            restored.read_after(Symbol::BTC, Ts(30), Ts(110))
        );
        Ok(())
    }
}
