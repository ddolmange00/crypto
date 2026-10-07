//! Bounded original selections, including zero exposure. The durable B1 rows remain authoritative.
use std::collections::BTreeMap;

use crypto_domain::funding::FundingSource;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;

use super::funding_error;
use crate::kernel::KernelError;

mod snapshot;
pub use snapshot::{FundingHistorySnapshot, FundingSymbolHistorySnapshot};

#[derive(Debug, Clone, PartialEq, Eq)]
struct SymbolHistory {
    floor: Ts,
    through: Ts,
    sources: BTreeMap<Ts, FundingSource>,
}

/// Memory coverage is explicit. Dropped source intervals cannot be reconstructed from latest data.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct FundingHistory {
    symbols: BTreeMap<Symbol, SymbolHistory>,
}

impl FundingHistory {
    pub(super) fn restore_verified(
        &mut self,
        symbol: Symbol,
        floor: Ts,
        through: Ts,
        sources: &[FundingSource],
    ) {
        self.symbols.insert(
            symbol,
            SymbolHistory {
                floor,
                through,
                sources: sources
                    .iter()
                    .filter(|s| s.settlement_at > floor)
                    .map(|s| (s.settlement_at, s.clone()))
                    .collect(),
            },
        );
    }
    pub(super) fn record(
        &mut self,
        source: &FundingSource,
        previous: Ts,
    ) -> Result<(), KernelError> {
        let history = self
            .symbols
            .entry(source.symbol)
            .or_insert_with(|| SymbolHistory {
                floor: previous,
                through: previous,
                sources: BTreeMap::new(),
            });
        if history.through != previous || source.settlement_at <= previous {
            return Err(funding_error(
                "original selection history is not contiguous",
            ));
        }
        history.through = source.settlement_at;
        history.sources.insert(source.settlement_at, source.clone());
        Ok(())
    }

    pub(super) fn read_after(
        &self,
        symbol: Symbol,
        after: Ts,
        through: Ts,
    ) -> Option<Vec<FundingSource>> {
        let history = self.symbols.get(&symbol)?;
        if after < history.floor || through != history.through {
            return None;
        }
        Some(
            history
                .sources
                .range((
                    std::ops::Bound::Excluded(after),
                    std::ops::Bound::Included(through),
                ))
                .map(|(_, source)| source.clone())
                .collect(),
        )
    }

    pub(super) fn retain_from(&mut self, floor: Ts) {
        for history in self.symbols.values_mut() {
            // No selected settlement beyond `through` exists yet. Coverage still starts there.
            let floor = floor.min(history.through);
            if floor > history.floor {
                history.sources = history.sources.split_off(&floor);
                history.sources.remove(&floor);
                history.floor = floor;
            }
        }
    }
}
