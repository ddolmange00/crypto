//! Book step inputs the scenario replay derives beside the map and the LSM (ScenarioBook
//! `StfStep` · `SymbolStep` fields). Decisions (canon silent; the book's contract names the input,
//! not how the runtime measures it):
//! - Approach origins (SB · RF T1 candidates, `targets::compute_approach_origin`): for every
//!   LEVEL_APPROACH / TOUCH of the step and each rejection kind, the opposite pivot is the last
//!   confirmed card-sTF swing of the opposite side (SB: swing low, RF: swing high) available by the
//!   event, from the card-sTF trend reading's swing structure (`map.pivot_k`); the window bars are
//!   that reading's sTF bars. A refused or empty window gives no origin.
//! - Confirmed leg (BLUE_SKY): the last swing of that structure and the latest earlier swing of the
//!   other side (start = the earlier price, end = the last price, confirmed at the last swing's
//!   `available_at`).
//! - Sweeps (`sweep_low/high_since_TOUCH`): a track's range restarts with the bar of each TOUCH
//!   (the 1m bar, or the sTF bar for a close-row TOUCH) and widens with every later 1m bar while the
//!   track holds a frozen geometry.
//! - Costs and capabilities: 1m, 5m, 15m, 1H, 4H and D1 bars READY (all are built from the lake's
//!   1m series); BOOK MISSING (no historical book: slip = 0.5·ATR_1m, tag BOOK_MISSING, `spread_p95`
//!   `None`); FUNDING from the context layer (`super::context`: READY with the settled rate where the
//!   lake's `funding_1m` covers the step, else MISSING / STALE → the fallback, tag
//!   FUNDING_ESTIMATED). `ATR_1m` = Wilder `map.atr` over the last [`RECENT_MINUTES`] confirmed 1m
//!   bars (`None` across a hole in that window → INCOMPLETE_PROFILE); `ATR_5m` = Wilder `map.atr`
//!   over the last [`RECENT_FIVE_MINUTES`] 5m bars of the bar SSOT aggregator (5m is READY, so the
//!   book's cost-input contract needs it: `book::CostInputMismatch` otherwise; PLAN I38-a).
use std::collections::BTreeMap;

use crypto_data::bars::{BarAggregator, BarStatus};
use crypto_domain::bar::{Bar, SeriesId, SeriesOrigin};
use crypto_domain::capability::CapabilityState;
use crypto_domain::ids::LevelTrackId;
use crypto_domain::level::{LevelEvent, LevelEventKind};
use crypto_domain::num::Rate;
use crypto_domain::scenario::CardKind;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::atr::compute_wilder_atr;
use crypto_map::targets::{
    ApproachOriginOutcome, ApproachWindow, ConfirmedLeg, compute_approach_origin,
};
use crypto_map::trend::TfTrend;
use crypto_map::views::ViewSet;
use crypto_scenario::book::{CostInputs, ProvisionalOrigin, TrackSweep};
use crypto_scenario::tags::SymbolCapabilities;

use crate::dump::DumpError;

mod snapshot;
pub use snapshot::{FiveMinuteBarsSnapshot, SweepBookSnapshot, TrackSweepSnapshot};

/// 1m bars kept for `ATR_1m` (Wilder `map.atr` = 14 needs 15; the rest absorbs the seed).
pub const RECENT_MINUTES: usize = 64;
/// 5m bars kept for `ATR_5m` (same reading as [`RECENT_MINUTES`]).
pub const RECENT_FIVE_MINUTES: usize = 64;

/// The capability mask of a book step (module docs): bars READY, BOOK MISSING, FUNDING as read.
/// TEXT/LLM FALLBACK is no capability input: an alert only (D-41, `super::context::text_ctx`).
pub fn build_capabilities(funding: CapabilityState) -> SymbolCapabilities {
    let ready = [Tf::M1, Tf::M5, Tf::M15, Tf::H1, Tf::H4, Tf::D1];
    SymbolCapabilities {
        bars: ready
            .into_iter()
            .map(|tf| (tf, CapabilityState::Ready))
            .collect(),
        book: CapabilityState::Missing,
        funding,
    }
}

/// Cost inputs from the last confirmed 1m and 5m bars and the context's funding estimate.
pub fn build_costs(
    recent: &[Bar],
    five: &[Bar],
    atr_period: u32,
    funding_per_interval: Option<Rate>,
) -> CostInputs {
    CostInputs {
        spread_p95: None,
        atr_1m: compute_wilder_atr(recent, atr_period).ok().flatten(),
        atr_5m: compute_wilder_atr(five, atr_period).ok().flatten(),
        funding_per_interval,
    }
}

/// Confirmed 5m bars derived from the 1m bars by the bar SSOT aggregator (ARCHITECTURE §3-10), the
/// last [`RECENT_FIVE_MINUTES`] kept; a GAPPED 5m interval is a hole (Wilder skips it).
pub struct FiveMinuteBars {
    aggregator: BarAggregator,
    bars: Vec<Bar>,
}

impl FiveMinuteBars {
    pub fn new(venue: Venue, symbol: Symbol) -> Result<FiveMinuteBars, DumpError> {
        let source = SeriesId {
            venue,
            symbol,
            origin: SeriesOrigin::Native,
        };
        Ok(FiveMinuteBars {
            aggregator: BarAggregator::new_intraday(source)?,
            bars: Vec::with_capacity(RECENT_FIVE_MINUTES + 1),
        })
    }

    /// One confirmed 1m bar; the 5m bar closing at its close is appended when FINALIZED.
    pub fn apply_minute(&mut self, bar: &Bar) -> Result<(), DumpError> {
        let close = bar.close_time()?;
        self.aggregator.retain_intraday_inputs();
        self.aggregator.apply_minute(bar.clone())?;
        for record in self.aggregator.materialize_through(close)? {
            if record.tf() != Tf::M5 || record.status() != BarStatus::Finalized {
                continue;
            }
            if let Some(five) = record.bar() {
                self.bars.push(five.clone());
            }
        }
        if self.bars.len() > RECENT_FIVE_MINUTES {
            let excess = self.bars.len() - RECENT_FIVE_MINUTES;
            self.bars.drain(..excess);
        }
        self.aggregator.apply_retention()?;
        Ok(())
    }

    pub fn read(&self) -> &[Bar] {
        &self.bars
    }
}

/// Approach origins of the step's LEVEL_APPROACH / TOUCH events (module docs); `card` and `bars` =
/// the card-sTF trend reading and the bars it read.
pub fn build_origins(
    views: &ViewSet,
    events: &[LevelEvent],
    card: &TfTrend,
    bars: &[Bar],
) -> Vec<ProvisionalOrigin> {
    let mut origins: Vec<ProvisionalOrigin> = Vec::new();
    let candidates = events.iter().filter(|event| {
        matches!(
            event.kind,
            LevelEventKind::LevelApproach | LevelEventKind::Touch
        )
    });
    for event in candidates {
        for kind in [CardKind::SB, CardKind::RF] {
            let known = origins
                .iter()
                .any(|origin| origin.anchor == event.view_id && origin.origin.kind == kind);
            if known {
                continue;
            }
            let pivot_low = kind == CardKind::SB;
            let opposite =
                card.structure.swings.iter().rev().find(|swing| {
                    swing.high != pivot_low && swing.available_at <= event.available_at
                });
            let Some(pivot) = opposite else {
                continue;
            };
            let Some(pivot_bar) = bars.get(pivot.index) else {
                continue;
            };
            let window = ApproachWindow {
                kind,
                opposite_pivot_bar_open: pivot_bar.open_time,
                opposite_pivot_available_at: pivot.available_at,
                approach_at: event.available_at,
                stf_bars: bars,
            };
            if let Ok(ApproachOriginOutcome::Candidate(origin)) =
                compute_approach_origin(views, &window)
            {
                origins.push(ProvisionalOrigin {
                    anchor: event.view_id,
                    origin,
                });
            }
        }
    }
    origins
}

/// The last confirmed card-sTF leg (module docs).
pub fn build_leg(card: &TfTrend) -> Option<ConfirmedLeg> {
    let swings = &card.structure.swings;
    let last = swings.last()?;
    let start = swings
        .iter()
        .rev()
        .skip(1)
        .find(|swing| swing.high != last.high)?;
    Some(ConfirmedLeg {
        start_px: start.price,
        end_px: last.price,
        confirmed_at: last.available_at,
    })
}

/// `sweep_low / high_since_TOUCH` per (sTF, track) (module docs).
#[derive(Debug, Default)]
pub struct SweepBook {
    sweeps: BTreeMap<(Tf, LevelTrackId), TrackSweep>,
}

impl SweepBook {
    /// Widens every open sweep with one 1m bar.
    pub fn apply_minute(&mut self, bar: &Bar) {
        for sweep in self.sweeps.values_mut() {
            sweep.low = sweep.low.min(bar.low);
            sweep.high = sweep.high.max(bar.high);
        }
    }

    /// TOUCH events of `stf` restart their track's sweep with `bar`.
    pub fn record_touches(&mut self, stf: Tf, events: &[LevelEvent], bar: &Bar) {
        for event in events
            .iter()
            .filter(|event| event.kind == LevelEventKind::Touch)
        {
            self.sweeps.insert(
                (stf, event.track_id),
                TrackSweep {
                    track_id: event.track_id,
                    low: bar.low,
                    high: bar.high,
                },
            );
        }
    }

    /// Keeps the sweeps of `stf` tracks that still hold a frozen geometry.
    pub fn retain_tracks(&mut self, stf: Tf, frozen: &[LevelTrackId]) {
        self.sweeps
            .retain(|(tf, track), _| *tf != stf || frozen.contains(track));
    }

    pub fn read(&self, stf: Tf) -> Vec<TrackSweep> {
        self.sweeps
            .iter()
            .filter(|((tf, _), _)| *tf == stf)
            .map(|(_, sweep)| *sweep)
            .collect()
    }
}
