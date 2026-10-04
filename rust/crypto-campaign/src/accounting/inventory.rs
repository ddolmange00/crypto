//! Economic inventory and surviving entry cohorts. Memory projection only; fills remain evidence.
//! Queries are logarithmic in retained change points. Runtime folds the settled prefix, retaining
//! the existing protection backlog and unsettled funding interval, rather than appending per tick.
use std::collections::BTreeMap;

use crypto_domain::ids::LayerId;
use crypto_domain::num::{Qty, Ts};

use super::{AccountingError, ReduceScope};

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub(super) struct InventoryHistory {
    floor: Option<Ts>,
    before_floor: Qty,
    economic: BTreeMap<Ts, Qty>,
    cohorts: BTreeMap<LayerId, BTreeMap<Ts, Qty>>,
    /// Cumulative surviving quantities, by entry instant (not historical holdings after exits).
    surviving: BTreeMap<Ts, Qty>,
}

impl InventoryHistory {
    pub(super) fn floor(&self) -> Option<Ts> {
        self.floor
    }

    pub(super) fn before(&self, at: Ts) -> Result<Qty, AccountingError> {
        self.validate_time(at)?;
        Ok(self
            .economic
            .range(..at)
            .next_back()
            .map_or(self.before_floor, |(_, q)| *q))
    }

    pub(super) fn surviving(&self) -> &BTreeMap<Ts, Qty> {
        &self.surviving
    }

    pub(super) fn layer_at(&self, layer: LayerId, through: Ts) -> Result<Qty, AccountingError> {
        self.validate_time(through)?;
        self.cohorts
            .get(&layer)
            .into_iter()
            .flat_map(|lots| lots.range(..=through))
            .try_fold(Qty(0), |sum, (_, q)| {
                sum.checked_add(*q).map_err(Into::into)
            })
    }

    pub(super) fn increase(
        &mut self,
        layer: LayerId,
        at: Ts,
        qty: Qty,
    ) -> Result<(), AccountingError> {
        self.record_delta(at, qty)?;
        let entry = self
            .cohorts
            .entry(layer)
            .or_default()
            .entry(at)
            .or_insert(Qty(0));
        *entry = entry.checked_add(qty)?;
        self.rebuild_surviving()
    }

    pub(super) fn reduce(
        &mut self,
        shares: &[(LayerId, Qty)],
        scope: ReduceScope,
        at: Ts,
        qty: Qty,
    ) -> Result<(), AccountingError> {
        self.record_delta(at, Qty(-qty.0))?;
        for (layer, qty) in shares {
            self.reduce_layer(*layer, *qty, scope)?;
        }
        self.rebuild_surviving()
    }

    fn reduce_layer(
        &mut self,
        layer: LayerId,
        qty: Qty,
        scope: ReduceScope,
    ) -> Result<(), AccountingError> {
        let lots = self
            .cohorts
            .get_mut(&layer)
            .ok_or(AccountingError::UnknownLayer(layer))?;
        let eligible: Vec<_> = lots
            .iter()
            .filter(|(at, _)| !matches!(scope, ReduceScope::Through(through) if **at > through))
            .map(|(at, q)| (*at, *q))
            .collect();
        let total = eligible
            .iter()
            .try_fold(Qty(0), |sum, (_, q)| sum.checked_add(*q))?;
        if qty > total || total.0 == 0 {
            return Err(AccountingError::ReduceExceedsInventory {
                qty,
                inventory: total,
            });
        }
        // Round cumulative reductions towards the earlier entry. Each cohort's share is the
        // difference between adjacent rounded prefixes, so folding an old prefix cannot change
        // its aggregate share or any later cohort. The per-layer allocation stays unchanged.
        let mut prefix = Qty(0);
        let mut removed_before = Qty(0);
        for (at, open) in eligible {
            prefix = prefix.checked_add(open)?;
            // Positive i64 quantities: their product fits i128 (at most (2^63 - 1)^2).
            let product = i128::from(qty.0) * i128::from(prefix.0);
            let denominator = i128::from(total.0);
            let through = product / denominator + i128::from(product % denominator != 0);
            let through = i64::try_from(through)
                .map_err(|_| crypto_domain::num::NumError::OutOfRange { target: "Qty" })?;
            let removed = Qty(through);
            let share = removed.checked_sub(removed_before)?;
            removed_before = removed;
            let remaining = open.checked_sub(share)?;
            if remaining.0 == 0 {
                lots.remove(&at);
            } else {
                lots.insert(at, remaining);
            }
        }
        Ok(())
    }

    fn validate_time(&self, at: Ts) -> Result<(), AccountingError> {
        if self.floor.is_some_and(|floor| at < floor) {
            return Err(AccountingError::InventoryHistoryExpired(at));
        }
        Ok(())
    }

    fn record_delta(&mut self, at: Ts, delta: Qty) -> Result<(), AccountingError> {
        self.validate_time(at)?;
        let prior = self
            .economic
            .range(..=at)
            .next_back()
            .map_or(self.before_floor, |(_, q)| *q);
        let after = prior.checked_add(delta)?;
        if after.0 < 0 {
            return Err(AccountingError::NegativeHistoricalInventory(at));
        }
        for (instant, qty) in self
            .economic
            .range_mut((std::ops::Bound::Excluded(at), std::ops::Bound::Unbounded))
        {
            *qty = qty.checked_add(delta)?;
            if qty.0 < 0 {
                return Err(AccountingError::NegativeHistoricalInventory(*instant));
            }
        }
        self.economic.insert(at, after);
        Ok(())
    }

    fn rebuild_surviving(&mut self) -> Result<(), AccountingError> {
        let mut points = BTreeMap::<Ts, Qty>::new();
        for lots in self.cohorts.values() {
            for (at, qty) in lots {
                let entry = points.entry(*at).or_insert(Qty(0));
                *entry = entry.checked_add(*qty)?;
            }
        }
        let mut sum = Qty(0);
        for qty in points.values_mut() {
            sum = sum.checked_add(*qty)?;
            *qty = sum;
        }
        self.surviving = points;
        Ok(())
    }

    /// Fold only the memory prefix. Durable fill/ledger evidence is never modified or deleted.
    pub(super) fn retain_from(&mut self, at: Ts) -> Result<(), AccountingError> {
        if self.floor.is_some_and(|floor| at <= floor) {
            return Ok(());
        }
        let before = self.before(at)?;
        self.economic = self.economic.split_off(&at);
        self.before_floor = before;
        self.floor = Some(at);
        for lots in self.cohorts.values_mut() {
            let mut retained = lots.split_off(&at);
            let old = lots
                .values()
                .try_fold(Qty(0), |sum, q| sum.checked_add(*q))?;
            if old.0 > 0 {
                let entry = retained.entry(at).or_insert(Qty(0));
                *entry = entry.checked_add(old)?;
            }
            *lots = retained;
        }
        self.rebuild_surviving()
    }

    pub(super) fn validate_current(&self, qty: Qty) -> Result<(), AccountingError> {
        let economic = self
            .economic
            .last_key_value()
            .map_or(self.before_floor, |(_, q)| *q);
        let surviving = self.surviving.last_key_value().map_or(Qty(0), |(_, q)| *q);
        if economic != qty || surviving != qty {
            return Err(AccountingError::InventoryHistoryMismatch {
                qty,
                economic,
                surviving,
            });
        }
        Ok(())
    }
}
