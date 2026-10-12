//! Map replay: the producer facts of every decision time of a range from one timeline (the PIT
//! prefix property of the `super` module docs, OBS-04 "revision 시계열 재생 = 일괄 계산 결과").
//!
//! [`MapReplay::load`] validates the series of the whole range once (bars closed by the range end
//! `input.decision_at`) and records the producer timeline once; [`MapReplay::apply_through`] applies
//! the batches dated at or before a decision time `T` and returns the facts at `T`. Every timeline
//! entry is dated at the close that produced it, so the batches through `T` are exactly the batches
//! [`super::build_pit_facts`] replays over the same bars truncated to those closed by `T`: an anchor
//! of the range run whose `available_at <= T` is the anchor of the truncated run (the only field
//! that may differ is its retirement, which the range run dates after `T`), the ATR and pivot
//! windows are causal, and a GAPPED interval after `T` is invisible to both. The snapshot at `T` has
//! the same zones (the lineages with every revision `<= T`, the zones founded `<= T`), the same live
//! members and the same `unscaled` count (anchors dated `<= T` only); `producers_replay.rs` checks it
//! close by close.
//!
//! Decisions (canon silent; runtime-side performance contract, ARCHITECTURE §5-10):
//! 1. Snapshots share the lineage storage (`Arc`); the next [`MapReplay::apply_through`] copies it only
//!    while an older snapshot is still held (copy on write), so a caller that drops each snapshot
//!    before advancing pays the live members only.
//! 2. A decision time is at most the range end and not before the last batch applied (the replay
//!    never rewinds; a later range is a new replay). [`MapReplay::apply_before`] applies the history
//!    before a first decision time without a snapshot, so a caller can time it apart.
//! 3. A refusal while applying a batch ends the replay: that batch is part of every later decision
//!    time, whose [`super::build_pit_facts`] meets the same refusal, so every later call returns it.
//! 4. The tick is the one in force at the range end (`ProducerInput::tick`), fixed for the range.
use std::collections::btree_map;
use std::iter::Peekable;

use crypto_domain::num::Ts;
use serde::Serialize;

use super::cluster::ZoneBook;
use super::observation::Batch;
use super::series::SeriesSet;
use super::{PitFacts, ProducerError, ProducerInput, build_timeline, validate_policy};
use crate::policy::MapPolicy;

mod snapshot;
pub use snapshot::MapReplaySnapshot;

/// Sizes of the one-time build: input bars and timeline entries.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize)]
pub struct ReplayCounts {
    /// Bars of the five series.
    pub bars: usize,
    /// Distinct instants of the timeline.
    pub batches: usize,
    /// Pivot-timeframe bar closes that re-measure reactions.
    pub bar_closes: usize,
    pub arrivals: usize,
    pub retirements: usize,
    /// Anchors of the whole range dropped for lack of an ATR.
    pub unscaled: u32,
}

/// Sizes of the zone book after the batches applied so far.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize)]
pub struct BookCounts {
    pub zones: usize,
    pub live_zones: usize,
    pub revisions: usize,
    pub live_members: usize,
}

/// Producer replay of one symbol over one range (module docs).
pub struct MapReplay<'a> {
    input_binding: crypto_domain::ids::Digest32,
    series: SeriesSet<'a>,
    batches: Peekable<btree_map::IntoIter<Ts, Batch>>,
    book: ZoneBook<'a>,
    range_end: Ts,
    /// Instant of the last batch applied: no later snapshot may precede it.
    last_applied: Option<Ts>,
    unscaled: u32,
    refusal: Option<ProducerError>,
    counts: ReplayCounts,
}

impl<'a> MapReplay<'a> {
    /// Validates the series of `input` (every bar closed by `input.decision_at`, the range end)
    /// and records the timeline of the whole range; nothing is applied yet.
    pub fn load(
        input: &ProducerInput<'a>,
        policy: &'a MapPolicy,
    ) -> Result<MapReplay<'a>, ProducerError> {
        validate_policy(policy)?;
        if input.tick.0 <= 0 {
            return Err(ProducerError::Tick { tick: input.tick });
        }
        let series = SeriesSet::load(input, policy.atr_period)?;
        let timeline = build_timeline(&series, input.tick, policy)?;
        let measured = timeline.measure();
        let bars = input.bars;
        let counts = ReplayCounts {
            bars: [bars.mo1, bars.w1, bars.d1, bars.h4, bars.h1, bars.m15]
                .iter()
                .map(|tf_bars| tf_bars.len())
                .sum(),
            batches: measured.batches,
            bar_closes: measured.bar_closes,
            arrivals: measured.arrivals,
            retirements: measured.retirements,
            unscaled: measured.unscaled,
        };
        Ok(MapReplay {
            input_binding: snapshot::calculate_input_binding(input, policy)?,
            series,
            batches: timeline.into_batches().peekable(),
            book: ZoneBook::new(input.symbol, policy),
            range_end: input.decision_at,
            last_applied: None,
            unscaled: 0,
            refusal: None,
            counts,
        })
    }

    /// Applies every batch dated at or before `decision_at` and returns the facts at it: equal to
    /// [`super::build_pit_facts`] over the bars closed by `decision_at` (module docs).
    pub fn apply_through(&mut self, decision_at: Ts) -> Result<PitFacts, ProducerError> {
        self.apply_batches(decision_at, |at| at <= decision_at)?;
        let atrs = self.series.read_atrs(decision_at);
        Ok(self.book.build_pit_facts(decision_at, self.unscaled, atrs))
    }

    /// Applies every batch dated strictly before `before` without a snapshot (the history a first
    /// decision time at `before` or later needs, e.g. the one-time part of a warm-up).
    pub fn apply_before(&mut self, before: Ts) -> Result<(), ProducerError> {
        self.apply_batches(before, |at| at < before)
    }

    fn apply_batches(&mut self, bound: Ts, due: impl Fn(Ts) -> bool) -> Result<(), ProducerError> {
        if let Some(refusal) = &self.refusal {
            return Err(refusal.clone());
        }
        if bound > self.range_end {
            return Err(ProducerError::Replay {
                rule: "decision time after the end of the replayed range",
            });
        }
        if self.last_applied.is_some_and(|last| bound < last) {
            return Err(ProducerError::Replay {
                rule: "decision time before a batch already applied",
            });
        }
        while let Some((at, batch)) = self.batches.next_if(|(at, _)| due(*at)) {
            self.unscaled = self.unscaled.saturating_add(batch.unscaled);
            self.last_applied = Some(at);
            if let Err(refusal) = self.book.apply_batch(&self.series, at, batch) {
                self.refusal = Some(refusal.clone());
                return Err(refusal);
            }
        }
        Ok(())
    }

    /// Sizes of the one-time build.
    pub fn counts(&self) -> ReplayCounts {
        self.counts
    }

    /// Sizes of the zone book now.
    pub fn measure_book(&self) -> BookCounts {
        self.book.measure()
    }
}
