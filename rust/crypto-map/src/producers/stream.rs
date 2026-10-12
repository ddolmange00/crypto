//! Incremental counterpart of MapReplay, sharing the same producer formulas and ZoneBook.
//! Owns bounded confirmed TF history and advances only newly closed bars. Corrections and a
//! rolling history-origin change require explicit reconstruction, never silent stale output.
//!
//! 15m (STRATEGY D-50): [`MapStream::create_with_m15`] also accepts 15m bars and produces 15m
//! pivots (lifetime `map.m15.lookback` + one 15m bar, `super` module decision 7) for a run with a
//! 15m sTF. [`MapStream::new`] refuses 15m bars as before; its state and snapshot are unchanged.
mod series;
mod snapshot;
mod timeline;
pub use snapshot::MapStreamSnapshot;

use crypto_domain::bar::Bar;
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::Symbol;

use super::cluster::ZoneBook;
use super::{BookCounts, PitFacts, ProducerError, validate_policy};
use crate::policy::MapPolicy;
use series::OwnedSeriesSet;
use timeline::DeltaTimeline;

/// Caller-declared resource bounds; the resident history owner chooses a measured budget.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StreamLimits {
    pub max_bars_per_tf: usize,
    pub max_zones: usize,
    pub max_revisions: usize,
    pub max_live_members: usize,
}

pub struct MapStream<'a> {
    symbol: Symbol,
    tick: Px,
    policy: &'a MapPolicy,
    limits: StreamLimits,
    series: OwnedSeriesSet,
    timeline: DeltaTimeline,
    book: ZoneBook<'a>,
    at: Option<Ts>,
    unscaled: u32,
    refusal: Option<ProducerError>,
}

impl<'a> MapStream<'a> {
    pub fn new(
        symbol: Symbol,
        tick: Px,
        policy: &'a MapPolicy,
        limits: StreamLimits,
    ) -> Result<Self, ProducerError> {
        validate_policy(policy)?;
        let series = OwnedSeriesSet::new(policy.atr_period)?;
        Self::create(symbol, tick, policy, limits, series)
    }

    /// A stream that also owns a 15m series (module docs; 15m sTF only).
    pub fn create_with_m15(
        symbol: Symbol,
        tick: Px,
        policy: &'a MapPolicy,
        limits: StreamLimits,
    ) -> Result<Self, ProducerError> {
        validate_policy(policy)?;
        let series = OwnedSeriesSet::create_with_m15(policy.atr_period)?;
        Self::create(symbol, tick, policy, limits, series)
    }

    fn create(
        symbol: Symbol,
        tick: Px,
        policy: &'a MapPolicy,
        limits: StreamLimits,
        series: OwnedSeriesSet,
    ) -> Result<Self, ProducerError> {
        if tick.0 <= 0 {
            return Err(ProducerError::Tick { tick });
        }
        if [
            limits.max_bars_per_tf,
            limits.max_zones,
            limits.max_revisions,
            limits.max_live_members,
        ]
        .contains(&0)
        {
            return Err(ProducerError::Replay {
                rule: "stream resource limits must be nonzero",
            });
        }
        Ok(Self {
            symbol,
            tick,
            policy,
            limits,
            series,
            timeline: DeltaTimeline::default(),
            book: ZoneBook::new(symbol, policy),
            at: None,
            unscaled: 0,
            refusal: None,
        })
    }

    /// All newly closed map TF bars available in this cut. Every later cut must advance time.
    /// On failure this instance stays refused; reconstruct from validated history and retry there.
    pub fn apply_closed(
        &mut self,
        bars: &[Bar],
        decision_at: Ts,
    ) -> Result<PitFacts, ProducerError> {
        self.apply_closed_with_retention(bars, decision_at, false)
    }

    /// Current-cut owner: release historical revisions between every original producer batch,
    /// including a long initial seed. The same formulas/absolute identities are used, but newly
    /// returned facts expose only current revisions. Existing immutable readers remain valid.
    pub fn apply_closed_current(
        &mut self,
        bars: &[Bar],
        decision_at: Ts,
    ) -> Result<PitFacts, ProducerError> {
        self.apply_closed_with_retention(bars, decision_at, true)
    }

    fn apply_closed_with_retention(
        &mut self,
        bars: &[Bar],
        decision_at: Ts,
        current_only: bool,
    ) -> Result<PitFacts, ProducerError> {
        if let Some(error) = &self.refusal {
            return Err(error.clone());
        }
        let result = self.advance(bars, decision_at, current_only);
        if let Err(error) = &result {
            self.refusal = Some(error.clone());
            // A refused batch is never a readable resident state. Release the derived RAM,
            // including an over-budget tentative batch; prior caller-held facts remain immutable.
            self.book = ZoneBook::new(self.symbol, self.policy);
            self.series.release();
            self.timeline = DeltaTimeline::default();
        }
        result
    }

    fn advance(
        &mut self,
        bars: &[Bar],
        at: Ts,
        current_only: bool,
    ) -> Result<PitFacts, ProducerError> {
        if self.at.is_some_and(|last| at <= last) {
            return Err(ProducerError::Replay {
                rule: "stream decision time must advance",
            });
        }
        if current_only {
            self.book.retain_current_revisions();
        }
        self.series
            .append(bars, self.symbol, at, self.at, self.limits.max_bars_per_tf)?;
        let series = self.series.view(at);
        let batches = self
            .timeline
            .build(&series, self.tick, self.policy, self.at, at)?;
        for (due, batch) in batches {
            if self.at.is_some_and(|last| due <= last) || due > at {
                return Err(ProducerError::Replay {
                    rule: "delta batch outside the new decision interval",
                });
            }
            self.unscaled = self.unscaled.saturating_add(batch.unscaled);
            self.book.apply_batch(&series, due, batch)?;
            if current_only {
                self.book.retain_current_revisions();
            }
            let counts = self.book.measure();
            if counts.zones > self.limits.max_zones
                || counts.revisions > self.limits.max_revisions
                || counts.live_members > self.limits.max_live_members
            {
                return Err(ProducerError::Replay {
                    rule: "stream producer capacity reached; rebase required",
                });
            }
        }
        self.at = Some(at);
        let atrs = series.read_atrs(at);
        Ok(self.book.build_pit_facts(at, self.unscaled, atrs))
    }

    pub fn measure_book(&self) -> BookCounts {
        self.book.measure()
    }
    pub fn retained_bars(&self) -> usize {
        self.series.len()
    }

    /// The stream owns a 15m series (built with [`MapStream::create_with_m15`] or restored from a
    /// snapshot that held one).
    pub fn is_tracking_m15(&self) -> bool {
        self.series.is_tracking_m15()
    }

    /// Release rebuildable producer revision prefixes after the caller has finished old-cut
    /// queries. Current geometry, absolute revision identity, reactions, input and cursors stay.
    /// Previously handed-out immutable facts are unaffected. Older queries on newly returned
    /// facts become unavailable; the resident only asks for that facts object's current cut.
    pub fn retain_current_revisions(&mut self) -> Result<(), ProducerError> {
        if let Some(error) = &self.refusal {
            return Err(error.clone());
        }
        self.book.retain_current_revisions();
        Ok(())
    }
}
