//! Native source identities for the existing pure map runner. No inferred bars, OI or venue samples.
use super::ContextPolicy;
use crate::kernel::event::{EventPayload, LiquidationEvent, LiquidationFact, PositioningEvent};
use crypto_domain::envelope::EventEnvelope;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_map::liquidation::{
    LiqInputs, LiqMapPolicy, LiqMinute, LiqOiPoint, LiqTopPoint, LiqVenuePoint,
};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
const SCHEMA: &str = "crypto.v3.LiveLiquidationTail.v1";
#[cfg(test)]
mod tests;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LiquidationEntry {
    pub envelope: EventEnvelope,
    pub body: EventPayload,
    pub admitted_cut: Ts,
}
impl LiquidationEntry {
    fn key(&self) -> Result<(u8, Ts), String> {
        match self.body {
            EventPayload::Liquidation(fact) => Ok(fact.key()),
            EventPayload::Positioning(fact) => Ok((2, fact.snapshot_at)),
            _ => Err("unsupported native liquidation body".into()),
        }
    }
    fn validate(&self, symbol: Symbol, at: Ts) -> Result<(), String> {
        if self.envelope.symbol != Some(symbol) || self.admitted_cut > at {
            return Err("foreign/future native map entry".into());
        }
        match self.body {
            EventPayload::Liquidation(f) => f.validate(&self.envelope, self.admitted_cut)?,
            EventPayload::Positioning(f) => f.validate(&self.envelope, self.admitted_cut)?,
            _ => return Err("unsupported map observation".into()),
        }
        Ok(())
    }
    fn same_value(&self, other: &Self) -> bool {
        match (&self.body, &other.body) {
            (EventPayload::Liquidation(a), EventPayload::Liquidation(b)) => a.same_value(*b),
            (EventPayload::Positioning(a), EventPayload::Positioning(b)) => {
                (a.snapshot_at, a.crowd, a.top) == (b.snapshot_at, b.crowd, b.top)
            }
            _ => false,
        }
    }
}
#[derive(Debug, Clone, Default)]
pub struct LiquidationTail {
    rows: BTreeMap<(u8, Ts), LiquidationEntry>,
    retained_from: Option<Ts>,
    /// v61 review #9: OI snapshots and kline minutes the map's retention dropped, kept for the
    /// D-65 entry-score readers only (`ContextPolicy::score_oi_window` ·
    /// `score_minute_window`); `inputs()` (the liquidation map) never reads them.
    score_rows: BTreeMap<(u8, Ts), LiquidationEntry>,
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LiquidationTailSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub retained_from: Option<Ts>,
    pub rows: Vec<LiquidationEntry>,
    /// v61 review #9 score-only rows; absent while empty.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub score_rows: Vec<LiquidationEntry>,
}
impl LiquidationTailSnapshot {
    pub fn budget_usage(&self) -> Result<SnapshotLimits, String> {
        let max_string_bytes = self
            .rows
            .iter()
            .chain(&self.score_rows)
            .try_fold(self.schema.len(), |n, row| {
                n.checked_add(row.envelope.stream.as_str().len())
                    .ok_or("map string budget overflow")
            })?;
        Ok(SnapshotLimits {
            max_entries: self
                .rows
                .len()
                .checked_add(self.score_rows.len())
                .ok_or("map entry budget overflow")?,
            max_string_bytes,
        })
    }
}

/// v61 review #9: the score window floor of a row kind (`0` kline minute, `1` OI snapshot);
/// `None` for a kind the score does not read.
fn read_score_floor(kind: u8, at: Ts) -> Option<Ts> {
    let window = match kind {
        0 => ContextPolicy::INITIAL.score_minute_window,
        1 => ContextPolicy::INITIAL.score_oi_window,
        _ => return None,
    };
    at.checked_sub(window).ok()
}
impl LiquidationTail {
    /// Original native identities, without copying or advancing the consuming owner.
    pub fn entries(&self) -> impl Iterator<Item = &LiquidationEntry> {
        self.rows.values()
    }

    pub(crate) fn prepare(
        &self,
        events: &[LiquidationEvent],
        positioning: &[PositioningEvent],
        symbol: Symbol,
        at: Ts,
        next_start: Option<Ts>,
    ) -> Result<Option<Self>, String> {
        if !events.iter().any(|e| e.envelope.symbol == Some(symbol))
            && !positioning
                .iter()
                .any(|e| e.envelope.symbol == Some(symbol))
        {
            return Ok(None);
        }
        let mut next = self.clone();
        let floor = if let Some(t) = next_start {
            t.checked_sub(crypto_domain::num::Dur(
                crypto_map::liquidation::interval::STEP_US,
            ))
            .and_then(|t| t.checked_sub(LiqMapPolicy::INITIAL.venue_sample_max_age))
        } else {
            at.checked_sub(ContextPolicy::INITIAL.warmup)
        }
        .map_err(|e| e.to_string())?;
        {
            if next.retained_from.is_some_and(|old| floor < old) {
                return Err("native map retention regressed".into());
            }
            let stale: Vec<((u8, Ts), LiquidationEntry)> = next
                .rows
                .iter()
                .filter(|((_, time), _)| *time < floor)
                .map(|(key, row)| (*key, row.clone()))
                .collect();
            next.rows.retain(|(_, time), _| *time >= floor);
            next.retained_from = Some(floor);
            // v61 review #9: OI and kline rows the map drops stay for the score readers.
            for (key, row) in stale {
                if read_score_floor(key.0, at).is_some_and(|score_floor| key.1 >= score_floor) {
                    next.score_rows.entry(key).or_insert(row);
                }
            }
            next.prune_score_rows(at);
        }
        for event in events.iter().filter(|e| e.envelope.symbol == Some(symbol)) {
            next.insert(
                LiquidationEntry {
                    envelope: event.envelope.clone(),
                    body: EventPayload::Liquidation(event.fact),
                    admitted_cut: at,
                },
                symbol,
                at,
            )?;
        }
        for event in positioning
            .iter()
            .filter(|e| e.envelope.symbol == Some(symbol))
        {
            next.insert(
                LiquidationEntry {
                    envelope: event.envelope.clone(),
                    body: EventPayload::Positioning(event.fact),
                    admitted_cut: at,
                },
                symbol,
                at,
            )?;
        }
        Ok(Some(next))
    }
    /// Score rows outside their window leave; beyond the cap the oldest leave first.
    fn prune_score_rows(&mut self, at: Ts) {
        self.score_rows
            .retain(|(kind, time), _| read_score_floor(*kind, at).is_some_and(|f| *time >= f));
        while self.score_rows.len() > ContextPolicy::INITIAL.score_tail_max_points {
            let Some(oldest) = self
                .score_rows
                .keys()
                .min_by_key(|(kind, time)| (*time, *kind))
                .copied()
            else {
                break;
            };
            self.score_rows.remove(&oldest);
        }
    }

    fn insert(&mut self, row: LiquidationEntry, symbol: Symbol, at: Ts) -> Result<(), String> {
        row.validate(symbol, at)?;
        let key = row.key()?;
        if let Some(old) = self.rows.get(&key) {
            if !old.same_value(&row) || row.envelope.received_at < old.envelope.received_at {
                return Err("native map source correction or receipt regression".into());
            }
            return Ok(());
        }
        if self.retained_from.is_some_and(|floor| key.1 < floor) {
            return Ok(());
        }
        if self.rows.len() >= ContextPolicy::INITIAL.live_liquidation_max_points {
            return Err("native map source capacity exceeded".into());
        }
        self.rows.insert(key, row);
        Ok(())
    }
    /// D-65 score (`kernel::campaign::entry::external`): the newest native OI snapshot taken in
    /// `[from, through]` and consumed by `at` (`admitted_cut ≤ at`), without copying the inputs.
    /// The map's rows and the score-only rows (v61 review #9) are read together.
    pub fn read_oi_point(&self, from: Ts, through: Ts, at: Ts) -> Option<LiqOiPoint> {
        if from > through {
            return None;
        }
        let range = (1u8, from)..=(1u8, through);
        let mut rows: BTreeMap<(u8, Ts), &LiquidationEntry> = self
            .score_rows
            .range(range.clone())
            .map(|(key, row)| (*key, row))
            .collect();
        rows.extend(self.rows.range(range).map(|(key, row)| (*key, row)));
        rows.into_values()
            .rev()
            .find_map(|row| match row.body {
                EventPayload::Liquidation(LiquidationFact::OpenInterest {
                    snapshot_at,
                    open_interest,
                    ..
                }) if row.admitted_cut <= at => Some(LiqOiPoint {
                    at: snapshot_at,
                    open_interest,
                    admitted_at: row.admitted_cut,
                }),
                _ => None,
            })
    }

    /// D-65 score: the native kline minutes opening in `[from, to)` consumed by `at` (map rows
    /// and score-only rows, v61 review #9; a minute in both reads the map's row).
    pub fn read_minutes(&self, from: Ts, to: Ts, at: Ts) -> Vec<LiqMinute> {
        if from >= to {
            return Vec::new();
        }
        let mut rows: BTreeMap<(u8, Ts), &LiquidationEntry> = self
            .score_rows
            .range((0u8, from)..(0u8, to))
            .map(|(key, row)| (*key, row))
            .collect();
        rows.extend(self.rows.range((0u8, from)..(0u8, to)).map(|(key, row)| (*key, row)));
        rows.into_values()
            .filter_map(|row| match row.body {
                EventPayload::Liquidation(LiquidationFact::Minute {
                    open_time,
                    high,
                    low,
                    volume,
                    quote_volume,
                    taker_buy_quote,
                    ..
                }) if row.admitted_cut <= at => Some(LiqMinute {
                    open_time,
                    high,
                    low,
                    volume,
                    quote_volume,
                    taker_buy_quote,
                    admitted_at: row.admitted_cut,
                }),
                _ => None,
            })
            .collect()
    }

    pub fn inputs(&self) -> LiqInputs {
        let mut inputs = LiqInputs::default();
        for row in self.rows.values() {
            match row.body {
                EventPayload::Liquidation(LiquidationFact::Minute {
                    open_time,
                    high,
                    low,
                    volume,
                    quote_volume,
                    taker_buy_quote,
                    ..
                }) => inputs.minutes.push(LiqMinute {
                    open_time,
                    high,
                    low,
                    volume,
                    quote_volume,
                    taker_buy_quote,
                    admitted_at: row.admitted_cut,
                }),
                EventPayload::Liquidation(LiquidationFact::OpenInterest {
                    snapshot_at,
                    open_interest,
                    ..
                }) => inputs.oi.push(LiqOiPoint {
                    at: snapshot_at,
                    open_interest,
                    admitted_at: row.admitted_cut,
                }),
                EventPayload::Positioning(f) => inputs.top.push(LiqTopPoint {
                    at: f.snapshot_at,
                    ratio: f.top,
                    admitted_at: row.admitted_cut,
                }),
                EventPayload::Liquidation(LiquidationFact::Hyperliquid {
                    sample_time,
                    open_interest,
                    max_leverage,
                    ..
                }) => inputs.hyperliquid.push(LiqVenuePoint {
                    sample_time,
                    open_interest,
                    max_leverage,
                    admitted_at: row.admitted_cut,
                }),
                _ => {}
            }
        }
        inputs
    }
    pub fn capture_snapshot(&self, at: Ts) -> Result<LiquidationTailSnapshot, String> {
        if self.rows.values().any(|r| r.admitted_cut > at)
            || self.retained_from.is_some_and(|floor| floor > at)
        {
            return Err("future native map snapshot".into());
        }
        if self.score_rows.values().any(|r| r.admitted_cut > at) {
            return Err("future native score snapshot".into());
        }
        Ok(LiquidationTailSnapshot {
            schema: SCHEMA.into(),
            captured_at: at,
            retained_from: self.retained_from,
            rows: self.rows.values().cloned().collect(),
            score_rows: self.score_rows.values().cloned().collect(),
        })
    }
    pub fn restore_snapshot_checked(
        saved: LiquidationTailSnapshot,
        symbol: Symbol,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, String> {
        let usage = saved.budget_usage()?;
        if saved.schema != SCHEMA
            || saved.captured_at != at
            || usage.max_entries > limits.max_entries
            || usage.max_string_bytes > limits.max_string_bytes
            || saved.rows.len() > ContextPolicy::INITIAL.live_liquidation_max_points
            || saved.score_rows.len() > ContextPolicy::INITIAL.score_tail_max_points
            || saved.retained_from.is_some_and(|f| f > at)
        {
            return Err("native map snapshot identity/budget differs".into());
        }
        let mut score_rows = BTreeMap::new();
        for row in saved.score_rows {
            row.validate(symbol, at)?;
            let key = row.key()?;
            let in_window = read_score_floor(key.0, at).is_some_and(|f| key.1 >= f);
            if !in_window || score_rows.last_key_value().is_some_and(|(old, _)| key <= *old) {
                return Err("native score snapshot kind/order/window differs".into());
            }
            score_rows.insert(key, row);
        }
        let mut owner = Self {
            rows: BTreeMap::new(),
            retained_from: saved.retained_from,
            score_rows,
        };
        let mut previous = None;
        for row in saved.rows {
            let key = row.key()?;
            if previous.is_some_and(|old| key <= old)
                || owner.retained_from.is_some_and(|f| key.1 < f)
            {
                return Err("native map snapshot source order/retention differs".into());
            }
            owner.insert(row, symbol, at)?;
            previous = Some(key);
        }
        Ok(owner)
    }

    pub(crate) fn validate_retention(&self, next_start: Ts) -> Result<(), String> {
        let required = next_start
            .checked_sub(crypto_domain::num::Dur(
                crypto_map::liquidation::interval::STEP_US,
            ))
            .and_then(|t| t.checked_sub(LiqMapPolicy::INITIAL.venue_sample_max_age))
            .map_err(|e| e.to_string())?;
        if self.retained_from.is_some_and(|floor| floor > required) {
            return Err("native map retention omits processed interval sources".into());
        }
        Ok(())
    }
}
