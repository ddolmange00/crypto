//! Bounded actual R9 sealed-minute identities feeding the existing micro and RF3 calculations.
use super::{ContextPolicy, ContextSeries};
use crate::kernel::event::TradeMinuteEvent;
use crypto_domain::capability::CapabilityState;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_scenario::micro::TradeRollup1m;
use serde::{Deserialize, Serialize};
use std::borrow::Cow;
use std::collections::BTreeMap;
const SCHEMA: &str = "crypto.v3.LiveTradeTail.v1";
#[cfg(test)]
mod tests;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TradeEntry {
    pub event: TradeMinuteEvent,
    pub admitted_cut: Ts,
}
#[derive(Debug, Clone, Default)]
pub struct TradeTail {
    rows: BTreeMap<Ts, TradeEntry>,
    sealed_through: Option<Ts>,
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TradeTailSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub sealed_through: Option<Ts>,
    pub rows: Vec<TradeEntry>,
}
impl TradeTailSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, String> {
        let bytes = self.rows.iter().try_fold(self.schema.len(), |sum, row| {
            sum.checked_add(row.event.envelope.stream.as_str().len())
                .ok_or("trade tail text budget overflow")
        })?;
        Ok(SnapshotLimits {
            max_entries: self.rows.len(),
            max_string_bytes: bytes,
        })
    }
}
impl TradeTail {
    pub fn entries(&self) -> impl Iterator<Item = &TradeEntry> {
        self.rows.values()
    }

    pub(crate) fn prepare(
        &self,
        events: &[TradeMinuteEvent],
        seed: &ContextSeries,
        symbol: Symbol,
        at: Ts,
    ) -> Result<Option<Self>, String> {
        if !events.iter().any(|e| e.envelope.symbol == Some(symbol)) {
            return Ok(None);
        }
        let mut next = self.clone();
        let floor = at
            .checked_sub(ContextPolicy::INITIAL.warmup)
            .map_err(|e| e.to_string())?;
        if let Some((&oldest, _)) = next.rows.range(..floor).next_back() {
            next.rows = next.rows.split_off(&floor);
            next.sealed_through = Some(next.sealed_through.map_or(oldest, |old| old.max(oldest)));
        }
        for event in events.iter().filter(|e| e.envelope.symbol == Some(symbol)) {
            next.insert(event.clone(), seed, symbol, at)?;
        }
        Ok(Some(next))
    }

    fn insert(
        &mut self,
        event: TradeMinuteEvent,
        seed: &ContextSeries,
        symbol: Symbol,
        at: Ts,
    ) -> Result<(), String> {
        event.fact.validate(&event.envelope, at)?;
        if event.envelope.symbol != Some(symbol) {
            return Err("foreign native trade owner".into());
        }
        let fact = event.fact;
        if seed
            .trades
            .binary_search_by_key(&fact.open_time, |p| p.open_time)
            .ok()
            .is_some_and(|i| seed.trades[i].tape != fact.rollup().tape)
        {
            return Err("native trade minute differs from immutable seed".into());
        }
        if let Some(old) = self.rows.get(&fact.open_time) {
            if !old.event.fact.same_value(fact) || fact.available_at < old.event.fact.available_at {
                return Err("native trade correction or regressed publication".into());
            }
            return Ok(());
        }
        if self
            .sealed_through
            .is_some_and(|floor| fact.open_time <= floor)
        {
            return Ok(());
        }
        if self.rows.len() >= ContextPolicy::INITIAL.live_trade_max_points {
            return Err("native trade identity capacity exceeded".into());
        }
        self.rows.insert(
            fact.open_time,
            TradeEntry {
                event,
                admitted_cut: at,
            },
        );
        Ok(())
    }

    pub fn view<'a>(&'a self, seed: &'a ContextSeries) -> TradeView<'a> {
        TradeView {
            seed,
            tail: Some(self),
        }
    }
    pub fn capture_snapshot(&self, at: Ts) -> Result<TradeTailSnapshot, String> {
        if self.rows.values().any(|r| r.admitted_cut > at)
            || self.sealed_through.is_some_and(|t| t > at)
        {
            return Err("future trade tail snapshot".into());
        }
        Ok(TradeTailSnapshot {
            schema: SCHEMA.into(),
            captured_at: at,
            sealed_through: self.sealed_through,
            rows: self.rows.values().cloned().collect(),
        })
    }
    pub fn restore_snapshot_checked(
        saved: TradeTailSnapshot,
        seed: &ContextSeries,
        symbol: Symbol,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, String> {
        let usage = saved.budget_usage()?;
        if saved.schema != SCHEMA
            || saved.captured_at != at
            || usage.max_entries > limits.max_entries
            || usage.max_string_bytes > limits.max_string_bytes
            || saved.rows.len() > ContextPolicy::INITIAL.live_trade_max_points
            || saved.sealed_through.is_some_and(|floor| {
                at.0.checked_sub(ContextPolicy::INITIAL.warmup.0)
                    .is_none_or(|oldest| floor.0 >= oldest)
            })
        {
            return Err("trade tail schema/cut/budget differs".into());
        }
        let mut owner = Self {
            rows: BTreeMap::new(),
            sealed_through: saved.sealed_through,
        };
        let mut previous = owner.sealed_through;
        for row in saved.rows {
            let time = row.event.fact.open_time;
            if previous.is_some_and(|prior| time <= prior) || row.admitted_cut > at {
                return Err("trade tail order/consuming cut differs".into());
            }
            owner.insert(row.event, seed, symbol, row.admitted_cut)?;
            previous = Some(time);
        }
        Ok(owner)
    }
}

#[derive(Clone, Copy)]
pub struct TradeView<'a> {
    seed: &'a ContextSeries,
    tail: Option<&'a TradeTail>,
}
impl<'a> TradeView<'a> {
    pub fn seed(seed: &'a ContextSeries) -> Self {
        Self { seed, tail: None }
    }
    /// Immutable archive coverage remains distinct from one proven native sealed minute.
    pub fn state(self, at: Ts) -> CapabilityState {
        if super::is_covered(&self.seed.trade_coverage, at) {
            return CapabilityState::Ready;
        }
        let Some(entry) = self
            .tail
            .and_then(|tail| tail.rows.values().rev().find(|r| r.admitted_cut <= at))
        else {
            return CapabilityState::Missing;
        };
        if entry.event.fact.economic_close().ok() != Tf::M1.bar_open(at).ok() {
            return CapabilityState::Stale;
        }
        if entry.event.fact.stats.is_none() {
            CapabilityState::Gapped
        } else {
            CapabilityState::Ready
        }
    }
    /// Merge only the bounded existing consumer horizon; historical seed identity wins once visible.
    pub fn points(self, at: Ts, limit: usize) -> Cow<'a, [TradeRollup1m]> {
        let end = self.seed.trades.partition_point(|m| m.available_at <= at);
        let original = &self.seed.trades[end.saturating_sub(limit)..end];
        if self
            .tail
            .is_none_or(|tail| !tail.rows.values().any(|r| r.admitted_cut <= at))
        {
            return Cow::Borrowed(original);
        }
        let mut rows: BTreeMap<_, _> = original.iter().map(|p| (p.open_time, *p)).collect();
        if let Some(tail) = self.tail {
            for row in tail
                .rows
                .values()
                .rev()
                .filter(|r| r.admitted_cut <= at)
                .take(limit)
            {
                rows.entry(row.event.fact.open_time)
                    .or_insert_with(|| row.event.fact.rollup());
            }
        }
        let mut selected: Vec<_> = rows.into_values().rev().take(limit).collect();
        selected.reverse();
        Cow::Owned(selected)
    }
}
