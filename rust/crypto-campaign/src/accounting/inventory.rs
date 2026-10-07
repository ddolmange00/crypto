//! Economic inventory and surviving entry cohorts. Memory projection only; fills remain evidence.
//! Queries are logarithmic in retained change points. Runtime folds the settled prefix, retaining
//! the existing protection backlog and unsettled funding interval, rather than appending per tick.
use std::collections::BTreeMap;

use crypto_domain::ids::LayerId;
use crypto_domain::num::{Qty, Ts};

use super::{AccountingError, ReduceScope};
use crate::snapshot::{SnapshotBudget, SnapshotError, financial, ordered_map, require};

#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InventoryHistorySnapshot {
    pub floor: Option<Ts>,
    pub before_floor: Qty,
    pub economic: Vec<(Ts, Qty)>,
    pub cohorts: Vec<(LayerId, Vec<(Ts, Qty)>)>,
    pub surviving: Vec<(Ts, Qty)>,
}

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
    pub(super) fn capture_snapshot(&self) -> InventoryHistorySnapshot {
        InventoryHistorySnapshot {
            floor: self.floor,
            before_floor: self.before_floor,
            economic: self.economic.iter().map(|(at, qty)| (*at, *qty)).collect(),
            cohorts: self
                .cohorts
                .iter()
                .map(|(id, lots)| (*id, lots.iter().map(|(at, qty)| (*at, *qty)).collect()))
                .collect(),
            surviving: self.surviving.iter().map(|(at, qty)| (*at, *qty)).collect(),
        }
    }

    pub(super) fn restore_snapshot_checked(
        snapshot: InventoryHistorySnapshot,
        budget: &mut SnapshotBudget,
    ) -> Result<Self, SnapshotError> {
        budget.charge(snapshot.economic.len())?;
        budget.charge(snapshot.cohorts.len())?;
        budget.charge(snapshot.surviving.len())?;
        for (_, lots) in &snapshot.cohorts {
            budget.charge(lots.len())?;
        }
        require(
            snapshot.before_floor.0 >= 0,
            "negative inventory before history floor",
        )?;
        require(
            snapshot.floor.is_some() || snapshot.before_floor.0 == 0,
            "unbounded history has nonzero prior inventory",
        )?;
        let economic = ordered_map(snapshot.economic)?;
        let surviving = ordered_map(snapshot.surviving)?;
        let cohorts = ordered_map(snapshot.cohorts)?
            .into_iter()
            .map(|(id, lots)| Ok((id, ordered_map(lots)?)))
            .collect::<Result<BTreeMap<_, _>, SnapshotError>>()?;
        let inside = |at: Ts| snapshot.floor.is_none_or(|floor| at >= floor);
        require(
            economic.iter().all(|(at, qty)| inside(*at) && qty.0 >= 0),
            "invalid economic inventory point",
        )?;
        require(
            cohorts
                .values()
                .all(|lots| lots.iter().all(|(at, qty)| inside(*at) && qty.0 > 0)),
            "invalid surviving cohort",
        )?;
        require(
            surviving.iter().all(|(at, qty)| inside(*at) && qty.0 > 0),
            "invalid cumulative surviving inventory",
        )?;
        let mut restored = Self {
            floor: snapshot.floor,
            before_floor: snapshot.before_floor,
            economic,
            cohorts,
            surviving: BTreeMap::new(),
        };
        restored.rebuild_surviving().map_err(financial)?;
        require(
            restored.surviving == surviving,
            "surviving curve differs from entry cohorts",
        )?;
        restored.validate_surviving_economic_curve()?;
        Ok(restored)
    }

    // Through(t) includes entry cohorts at t; compare with economic holdings after all changes
    // at t. Folded pre-floor cohorts sit at floor and use before_floor plus any floor changes.
    fn validate_surviving_economic_curve(&self) -> Result<(), SnapshotError> {
        let mut economic = self.economic.iter().peekable();
        let mut surviving = self.surviving.iter().peekable();
        let mut held = self.before_floor;
        let mut eligible = Qty(0);
        loop {
            let next = match (economic.peek(), surviving.peek()) {
                (Some((at, _)), Some((entry, _))) => **at.min(entry),
                (Some((at, _)), None) | (None, Some((at, _))) => **at,
                (None, None) => break,
            };
            if economic.peek().is_some_and(|(at, _)| **at == next)
                && let Some((_, qty)) = economic.next()
            {
                held = *qty;
            }
            if surviving.peek().is_some_and(|(at, _)| **at == next)
                && let Some((_, qty)) = surviving.next()
            {
                eligible = *qty;
            }
            require(
                eligible <= held,
                "surviving cohorts precede economic inventory",
            )?;
        }
        Ok(())
    }

    pub(super) fn validate_layers(
        &self,
        layers: &BTreeMap<LayerId, super::LayerBook>,
    ) -> Result<(), SnapshotError> {
        require(
            self.cohorts.keys().all(|id| layers.contains_key(id)),
            "inventory cohort names an unknown layer",
        )?;
        let filled = layers.values().try_fold(0_i128, |sum, layer| {
            sum.checked_add(i128::from(layer.filled_qty.0))
                .ok_or(SnapshotError::Invalid("cumulative entry quantity overflow"))
        })?;
        require(
            i128::from(self.before_floor.0) <= filled
                && self
                    .economic
                    .values()
                    .all(|qty| i128::from(qty.0) <= filled),
            "historical inventory exceeds all recorded entry fills",
        )?;
        for (id, layer) in layers {
            let total = self
                .cohorts
                .get(id)
                .into_iter()
                .flat_map(|lots| lots.values())
                .try_fold(Qty(0), |sum, qty| sum.checked_add(*qty))
                .map_err(financial)?;
            require(
                total == layer.open_qty,
                "layer inventory differs from surviving cohorts",
            )?;
        }
        Ok(())
    }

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
