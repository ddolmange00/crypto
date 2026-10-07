//! Bounded admitted R12 rows beside the immutable seed; a row never proves query-wide coverage.
use super::{ContextPolicy, ContextSeries, PositioningPoint};
use crate::kernel::event::PositioningEvent;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

const SCHEMA: &str = "crypto.v3.LivePositioningTail.v1";
#[cfg(test)]
mod tests;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PositioningEntry {
    pub event: PositioningEvent,
    pub admitted_cut: Ts,
}
impl PositioningEntry {
    fn point(&self) -> PositioningPoint {
        PositioningPoint {
            snapshot_at: self.event.fact.snapshot_at,
            admitted_at: self.event.envelope.available_at,
            crowd: self.event.fact.crowd,
            top: self.event.fact.top,
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct PositioningTail {
    rows: BTreeMap<Ts, PositioningEntry>,
    sealed_through: Option<Ts>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PositioningTailSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub sealed_through: Option<Ts>,
    pub rows: Vec<PositioningEntry>,
}
impl PositioningTailSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, String> {
        let max_string_bytes = self.rows.iter().try_fold(self.schema.len(), |sum, row| {
            sum.checked_add(row.event.envelope.stream.as_str().len())
                .ok_or("positioning string budget overflow")
        })?;
        Ok(SnapshotLimits {
            max_entries: self.rows.len(),
            max_string_bytes,
        })
    }
}

impl PositioningTail {
    /// Original native identities, without copying or advancing the consuming owner.
    pub fn entries(&self) -> impl Iterator<Item = &PositioningEntry> {
        self.rows.values()
    }

    pub(crate) fn prepare(
        &self,
        events: &[PositioningEvent],
        seed: &ContextSeries,
        symbol: Symbol,
        at: Ts,
    ) -> Result<Option<Self>, String> {
        if !events
            .iter()
            .any(|event| event.envelope.symbol == Some(symbol))
        {
            return Ok(None);
        }
        let mut next = self.clone();
        next.retain(at)?;
        for event in events
            .iter()
            .filter(|event| event.envelope.symbol == Some(symbol))
        {
            next.insert(event.clone(), seed, symbol, at)?;
        }
        Ok(Some(next))
    }

    fn insert(
        &mut self,
        event: PositioningEvent,
        seed: &ContextSeries,
        symbol: Symbol,
        at: Ts,
    ) -> Result<(), String> {
        event.fact.validate(&event.envelope, at)?;
        if event.envelope.symbol != Some(symbol) {
            return Err("foreign positioning owner".into());
        }
        let fact = event.fact;
        if seed
            .positioning
            .binary_search_by_key(&fact.snapshot_at, |p| p.snapshot_at)
            .ok()
            .is_some_and(|index| {
                seed.positioning[index].crowd != fact.crowd
                    || seed.positioning[index].top != fact.top
            })
        {
            return Err("native positioning differs from immutable seed".into());
        }
        if let Some(old) = self.rows.get(&fact.snapshot_at) {
            if old.event.fact.crowd != fact.crowd
                || old.event.fact.top != fact.top
                || fact.received_at < old.event.fact.received_at
            {
                return Err("native positioning correction or regressed receipt".into());
            }
            return Ok(());
        }
        if self
            .sealed_through
            .is_some_and(|floor| fact.snapshot_at <= floor)
        {
            return Ok(());
        }
        if self.rows.len() >= ContextPolicy::INITIAL.live_positioning_max_points {
            return Err("native positioning identity capacity exceeded".into());
        }
        self.rows.insert(
            fact.snapshot_at,
            PositioningEntry {
                event,
                admitted_cut: at,
            },
        );
        Ok(())
    }

    fn retain(&mut self, at: Ts) -> Result<(), String> {
        let floor = at
            .checked_sub(ContextPolicy::INITIAL.warmup)
            .map_err(|e| e.to_string())?;
        if let Some((&oldest, _)) = self.rows.range(..floor).next_back() {
            self.rows = self.rows.split_off(&floor);
            self.sealed_through = Some(self.sealed_through.map_or(oldest, |old| old.max(oldest)));
        }
        Ok(())
    }

    pub fn view<'a>(&'a self, seed: &'a ContextSeries) -> PositioningView<'a> {
        PositioningView {
            seed,
            tail: Some(self),
        }
    }

    pub fn capture_snapshot(&self, at: Ts) -> Result<PositioningTailSnapshot, String> {
        if self.rows.values().any(|row| row.admitted_cut > at)
            || self.sealed_through.is_some_and(|floor| floor > at)
        {
            return Err("future positioning snapshot".into());
        }
        Ok(PositioningTailSnapshot {
            schema: SCHEMA.into(),
            captured_at: at,
            sealed_through: self.sealed_through,
            rows: self.rows.values().cloned().collect(),
        })
    }

    pub fn restore_snapshot_checked(
        saved: PositioningTailSnapshot,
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
            || saved.rows.len() > ContextPolicy::INITIAL.live_positioning_max_points
            || saved.sealed_through.is_some_and(|floor| {
                at.0.checked_sub(ContextPolicy::INITIAL.warmup.0)
                    .is_none_or(|oldest| floor.0 >= oldest)
            })
        {
            return Err("positioning snapshot identity or budget differs".into());
        }
        let mut owner = Self {
            rows: BTreeMap::new(),
            sealed_through: saved.sealed_through,
        };
        let mut previous = owner.sealed_through;
        for row in saved.rows {
            let time = row.event.fact.snapshot_at;
            if previous.is_some_and(|prior| time <= prior) || row.admitted_cut > at {
                return Err("positioning snapshot order or consuming cut differs".into());
            }
            owner.insert(row.event, seed, symbol, row.admitted_cut)?;
            previous = Some(time);
        }
        Ok(owner)
    }
}

#[derive(Clone, Copy)]
pub struct PositioningView<'a> {
    seed: &'a ContextSeries,
    tail: Option<&'a PositioningTail>,
}
impl<'a> PositioningView<'a> {
    pub fn seed(seed: &'a ContextSeries) -> Self {
        Self { seed, tail: None }
    }

    /// Merge only the bounded RF3 baseline. Visible seed rows keep their historical identity.
    pub fn points(self, at: Ts, limit: usize) -> std::borrow::Cow<'a, [PositioningPoint]> {
        let end = self
            .seed
            .positioning
            .partition_point(|p| p.admitted_at <= at);
        let original = &self.seed.positioning[end.saturating_sub(limit)..end];
        if self
            .tail
            .is_none_or(|tail| !tail.rows.values().any(|p| p.admitted_cut <= at))
        {
            return std::borrow::Cow::Borrowed(original);
        }
        let mut points: BTreeMap<_, _> = original.iter().map(|p| (p.snapshot_at, *p)).collect();
        if let Some(tail) = self.tail {
            for row in tail
                .rows
                .values()
                .rev()
                .filter(|p| p.admitted_cut <= at)
                .take(limit)
            {
                points
                    .entry(row.event.fact.snapshot_at)
                    .or_insert_with(|| row.point());
            }
        }
        let mut selected: Vec<_> = points.into_values().rev().take(limit).collect();
        selected.reverse();
        std::borrow::Cow::Owned(selected)
    }

    pub fn has_native_point(self, point: PositioningPoint, at: Ts) -> bool {
        self.tail.is_some_and(|tail| {
            tail.rows.get(&point.snapshot_at).is_some_and(|row| {
                row.admitted_cut <= at
                    && row.event.fact.crowd == point.crowd
                    && row.event.fact.top == point.top
            })
        })
    }

    pub fn is_covered(self, at: Ts) -> bool {
        super::is_covered(&self.seed.positioning_coverage, at)
    }
}
