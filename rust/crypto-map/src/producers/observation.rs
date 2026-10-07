//! Producer anchors on the replay clock. An [`Observation`] is one anchor with its PIT times and
//! lifetime; the [`Timeline`] groups arrivals, retirements and the pivot-timeframe bar closes that
//! re-measure reactions by instant (OBS-04 "PIT 산출 시점"). Within one instant the zone book
//! applies bar closes, then arrivals (higher timeframe first, §5-5 Bar order), then retirements, so
//! a superseded anchor is still live when its successor looks for its zone.
use std::collections::BTreeMap;

use crypto_domain::ids::LevelId;
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::{Tf, tf_rank};
use serde::{Deserialize, Serialize};

use super::series::TfSeries;
use crate::member::{AnchorKind, MapMember, MemberSource};

/// Identity of one anchor within the supplied history; unique per member.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct MemberKey {
    pub source: MemberSource,
    pub tf: Tf,
    pub formed_at: Ts,
    pub kind: AnchorKind,
    /// Rank of an HVN among the peaks of its profile (ascending price); 0 for every other anchor.
    pub ordinal: u32,
}

impl MemberKey {
    /// Arrival order within one instant: higher timeframe first (§5-5), then source and time.
    pub fn arrival_order(&self) -> (u8, MemberSource, Ts, AnchorKind, u32) {
        (
            tf_rank(self.tf),
            self.source,
            self.formed_at,
            self.kind,
            self.ordinal,
        )
    }
}

/// Side of a confirmed pivot.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub(crate) enum PivotSide {
    High,
    Low,
}

/// Where a pivot member sits in its timeframe series.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct PivotTrack {
    pub side: PivotSide,
    /// Pivot bar.
    pub index: usize,
    /// k-th right confirming bar (`available_at` = its close).
    pub confirm_index: usize,
}

/// First-layer band rule of a member (OBS-03 "1층 구역 폭").
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) enum MemberBand {
    /// Pivot: the zone applies `max(cluster width, map.member_w × ATR_TF)`.
    Swing,
    /// VP bin, period width or POC bin, already on the e8 grid (lo floor, hi ceil).
    Fixed { lo: Px, hi: Px },
}

/// One producer anchor.
#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Observation {
    pub key: MemberKey,
    pub anchor: Px,
    pub available_at: Ts,
    /// When a later computation supersedes it (next window, session or period close, first
    /// visit of a naked POC); `None` = live through `decision_at`.
    pub retires_at: Option<Ts>,
    /// ATR of the member timeframe at `available_at`: reaction unit and join ruler.
    #[serde(with = "super::snapshot::exact_float")]
    pub atr: f64,
    pub band: MemberBand,
    /// Close of the last bar behind the anchor (initial role of a CENTER founder).
    pub reference_close: Px,
    pub pivot: Option<PivotTrack>,
}

impl Observation {
    pub fn to_member(self, parent: LevelId, symbol: Symbol) -> MapMember {
        MapMember {
            parent,
            symbol,
            tf: self.key.tf,
            source: self.key.source,
            kind: self.key.kind,
            anchor: self.anchor,
            formed_at: self.key.formed_at,
            available_at: self.available_at,
        }
    }
}

/// Everything that happens at one instant.
#[derive(Debug, Default)]
pub(crate) struct Batch {
    /// `(timeframe, bar index)` of pivot-timeframe bars closing now.
    pub bar_closes: Vec<(Tf, usize)>,
    pub arrivals: Vec<Observation>,
    pub retirements: Vec<MemberKey>,
    /// Anchors computed now but dropped for lack of an ATR (`PitFacts::unscaled`).
    pub unscaled: u32,
}

/// Sizes of one timeline (`super::replay::ReplayCounts`).
#[derive(Debug, Clone, Copy, Default)]
pub(crate) struct TimelineCounts {
    pub batches: usize,
    pub bar_closes: usize,
    pub arrivals: usize,
    pub retirements: usize,
    pub unscaled: u32,
}

/// The replay clock of one input.
#[derive(Debug, Default)]
pub(crate) struct Timeline {
    batches: BTreeMap<Ts, Batch>,
}

impl Timeline {
    pub fn record(&mut self, observation: Observation) {
        if let Some(retires_at) = observation.retires_at {
            self.batches
                .entry(retires_at)
                .or_default()
                .retirements
                .push(observation.key);
        }
        self.batches
            .entry(observation.available_at)
            .or_default()
            .arrivals
            .push(observation);
    }

    /// `count` anchors computed at `at` (their `available_at`) dropped for lack of an ATR.
    pub fn record_unscaled(&mut self, at: Ts, count: u32) {
        let batch = self.batches.entry(at).or_default();
        batch.unscaled = batch.unscaled.saturating_add(count);
    }

    pub fn record_bar_closes(&mut self, series: &TfSeries<'_>) {
        for (index, close) in series.closes.iter().enumerate() {
            self.batches
                .entry(*close)
                .or_default()
                .bar_closes
                .push((series.tf, index));
        }
    }

    pub fn measure(&self) -> TimelineCounts {
        let mut counts = TimelineCounts {
            batches: self.batches.len(),
            ..TimelineCounts::default()
        };
        for batch in self.batches.values() {
            counts.bar_closes += batch.bar_closes.len();
            counts.arrivals += batch.arrivals.len();
            counts.retirements += batch.retirements.len();
            counts.unscaled = counts.unscaled.saturating_add(batch.unscaled);
        }
        counts
    }

    /// Batches in time order.
    pub fn into_batches(self) -> std::collections::btree_map::IntoIter<Ts, Batch> {
        self.batches.into_iter()
    }
}
