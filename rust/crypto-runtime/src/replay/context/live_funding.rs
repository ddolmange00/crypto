//! Bounded native R4 observations beside the immutable seed. No inferred query coverage.
use std::collections::BTreeMap;

use crate::kernel::event::FundingEvent;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use serde::{Deserialize, Serialize};

use super::{ContextPolicy, ContextSeries, FundingPoint};

const SCHEMA: &str = "crypto.v3.LiveFundingTail.v1";

#[cfg(test)]
mod tests;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingEntry {
    pub event: FundingEvent,
    /// First actual consuming cut, distinct from the original HTTP receipt.
    pub admitted_cut: Ts,
}

impl FundingEntry {
    fn point(&self) -> FundingPoint {
        FundingPoint {
            funding_time: self.event.fact.funding_time,
            admitted_at: self.event.envelope.available_at,
            interval: self.event.fact.interval,
            rate: self.event.fact.rate,
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct FundingTail {
    rows: BTreeMap<Ts, FundingEntry>,
    /// Archived settlements cannot affect current costs or be selected economically again.
    sealed_through: Option<Ts>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingTailSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub sealed_through: Option<Ts>,
    pub rows: Vec<FundingEntry>,
}

impl FundingTailSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, String> {
        let mut bytes = self.schema.len();
        for row in &self.rows {
            bytes = bytes
                .checked_add(row.event.envelope.stream.as_str().len())
                .ok_or("live funding string budget overflow")?;
        }
        Ok(SnapshotLimits {
            max_entries: self.rows.len(),
            max_string_bytes: bytes,
        })
    }
}

impl FundingTail {
    /// Original native identities, without copying or advancing the consuming owner.
    pub fn entries(&self) -> impl Iterator<Item = &FundingEntry> {
        self.rows.values()
    }

    /// Only actual new funding observations prepare a bounded copy, never every tick.
    pub(crate) fn prepare(
        &self,
        events: &[FundingEvent],
        seed: &ContextSeries,
        symbol: Symbol,
        at: Ts,
    ) -> Result<Option<Self>, String> {
        if !events.iter().any(|e| e.envelope.symbol == Some(symbol)) {
            return Ok(None);
        }
        let mut prepared = self.clone();
        for event in events.iter().filter(|e| e.envelope.symbol == Some(symbol)) {
            prepared.insert(event.clone(), seed, symbol, at)?;
        }
        Ok(Some(prepared))
    }

    fn insert(
        &mut self,
        event: FundingEvent,
        seed: &ContextSeries,
        symbol: Symbol,
        at: Ts,
    ) -> Result<(), String> {
        event.fact.validate(&event.envelope, at)?;
        if event.envelope.symbol != Some(symbol) {
            return Err("foreign live funding symbol".into());
        }
        let fact = event.fact;
        if seed
            .funding
            .binary_search_by_key(&fact.funding_time, |point| point.funding_time)
            .ok()
            .is_some_and(|index| {
                seed.funding[index].rate != fact.rate
                    || seed.funding[index].interval != fact.interval
            })
        {
            return Err("live funding differs from immutable seed".into());
        }
        if let Some(original) = self.rows.get(&fact.funding_time) {
            if original.event.fact.rate != fact.rate
                || original.event.fact.interval != fact.interval
                || fact.received_at < original.event.fact.received_at
            {
                return Err("live funding correction or regressed receipt".into());
            }
            return Ok(());
        }
        if self
            .sealed_through
            .is_some_and(|floor| fact.funding_time <= floor)
        {
            return Ok(());
        }
        if self.rows.len() >= ContextPolicy::INITIAL.live_funding_max_points {
            return Err("live funding identity budget exceeded".into());
        }
        self.rows.insert(
            fact.funding_time,
            FundingEntry {
                event,
                admitted_cut: at,
            },
        );
        Ok(())
    }

    /// Prune only after a successful economic cut; retain the latest settled rate for costs.
    pub(crate) fn retain_after_settlement(&mut self, selected_through: Ts, at: Ts) {
        let Some(retained_from) = at.0.checked_sub(ContextPolicy::INITIAL.warmup.0).map(Ts) else {
            return;
        };
        let floor = selected_through.min(retained_from);
        let keep = self.rows.range(..=floor).next_back().map(|(&key, _)| key);
        let Some(keep) = keep else {
            return;
        };
        let Some(removed) = self.rows.range(..keep).next_back().map(|(&key, _)| key) else {
            return;
        };
        self.rows = self.rows.split_off(&keep);
        self.sealed_through = Some(self.sealed_through.map_or(removed, |old| old.max(removed)));
    }

    pub fn view<'a>(&'a self, seed: &'a ContextSeries) -> FundingView<'a> {
        FundingView {
            seed,
            tail: Some(self),
        }
    }

    pub fn capture_snapshot(&self, at: Ts) -> Result<FundingTailSnapshot, String> {
        if self.rows.values().any(|row| row.admitted_cut > at)
            || self.sealed_through.is_some_and(|floor| floor > at)
        {
            return Err("future live funding snapshot".into());
        }
        Ok(FundingTailSnapshot {
            schema: SCHEMA.into(),
            captured_at: at,
            sealed_through: self.sealed_through,
            rows: self.rows.values().cloned().collect(),
        })
    }

    pub fn restore_snapshot_checked(
        saved: FundingTailSnapshot,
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
            || saved.rows.len() > ContextPolicy::INITIAL.live_funding_max_points
            || saved.sealed_through.is_some_and(|floor| {
                at.0.checked_sub(ContextPolicy::INITIAL.warmup.0)
                    .is_none_or(|oldest| floor.0 > oldest)
            })
        {
            return Err("live funding snapshot identity or budget differs".into());
        }
        let mut owner = Self {
            rows: BTreeMap::new(),
            sealed_through: saved.sealed_through,
        };
        let mut previous = owner.sealed_through;
        for row in saved.rows {
            let time = row.event.fact.funding_time;
            if previous.is_some_and(|prior| time <= prior) || row.admitted_cut > at {
                return Err("live funding snapshot order or consuming cut differs".into());
            }
            owner.insert(row.event, seed, symbol, row.admitted_cut)?;
            previous = Some(time);
        }
        Ok(owner)
    }
}

#[derive(Clone, Copy)]
pub struct FundingView<'a> {
    seed: &'a ContextSeries,
    tail: Option<&'a FundingTail>,
}

impl<'a> FundingView<'a> {
    pub fn seed(seed: &'a ContextSeries) -> Self {
        Self { seed, tail: None }
    }

    pub fn points_after(self, from: Ts, at: Ts) -> impl Iterator<Item = FundingPoint> + 'a {
        let start = self
            .seed
            .funding
            .partition_point(|point| point.funding_time <= from);
        let originals = self.seed.funding[start..]
            .iter()
            .copied()
            .filter(move |point| point.admitted_at <= at);
        let live = self
            .tail
            .into_iter()
            .flat_map(move |tail| {
                tail.rows
                    .range((std::ops::Bound::Excluded(from), std::ops::Bound::Unbounded))
                    .map(|(_, row)| row)
            })
            .filter(move |entry| entry.admitted_cut <= at)
            .filter(move |entry| {
                !self
                    .seed
                    .funding
                    .binary_search_by_key(&entry.event.fact.funding_time, |point| {
                        point.funding_time
                    })
                    .ok()
                    .is_some_and(|index| self.seed.funding[index].admitted_at <= at)
            })
            .map(FundingEntry::point);
        originals.chain(live)
    }

    pub fn latest(self, at: Ts) -> Option<FundingPoint> {
        let visible = self
            .seed
            .funding
            .partition_point(|point| point.admitted_at <= at);
        let original = visible.checked_sub(1).map(|index| self.seed.funding[index]);
        let live = self.tail.and_then(|tail| {
            tail.rows
                .values()
                .rev()
                .find(|entry| entry.admitted_cut <= at)
                .map(FundingEntry::point)
        });
        match (original, live) {
            (Some(original), Some(live)) if original.funding_time < live.funding_time => Some(live),
            (Some(original), _) => Some(original),
            (None, live) => live,
        }
    }

    pub fn is_covered(self, at: Ts) -> bool {
        // A single settled row is not a whole query interval coverage proof.
        super::is_covered(&self.seed.funding_coverage, at)
    }

    /// An admitted original row proves this rate observation, not a complete query interval.
    pub fn has_native_rate(self, point: FundingPoint, at: Ts) -> bool {
        self.tail.is_some_and(|tail| {
            tail.rows.get(&point.funding_time).is_some_and(|entry| {
                entry.admitted_cut <= at
                    && entry.event.fact.rate == point.rate
                    && entry.event.fact.interval == point.interval
            })
        })
    }
}
