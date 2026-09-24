//! PIT fact store for bars (STRATEGY §3 OBS-01 "판단은 `available_at ≤ decision_at`인 사실만",
//! invariant I1; ARCHITECTURE.md §5-3 available_at; T01 · T115). No IO.
//!
//! - A fact is one bar revision keyed by `(series_id, tf, open_time)` with its `available_at`
//!   (history: `open + interval + publish_lag`, live: `received_at`, §5-3). Revisions are kept side
//!   by side, never overwritten: a live bar and the official backfill that corrects it are two
//!   facts (lake `bar_ohlcv.v1` column `revision`, T115).
//! - A read at `decision_at` returns per key the highest revision with
//!   `available_at ≤ decision_at`; a fact available later is invisible, however old its bar (T01).
//! - Recording checks: finalized bars only (OBS-02 확정봉); `available_at ≥ open + interval`
//!   ([`check_bar_available_at`], so a Binance closeTime is never an available_at); per key one
//!   value per revision, and `available_at` strictly increasing in revision order. A correction is
//!   never available before or together with what it corrects: with equal instants the version a
//!   decision saw would depend on recording order instead of time. The visible revisions are
//!   therefore a prefix.
use std::collections::BTreeMap;

use crypto_domain::bar::{Bar, SeriesId};
use crypto_domain::num::Ts;
use crypto_domain::time::{Tf, TimeError, check_bar_available_at};

/// Fact key: one bar interval of one series.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct BarKey {
    pub series_id: SeriesId,
    pub tf: Tf,
    pub open_time: Ts,
}

impl BarKey {
    pub fn of(bar: &Bar) -> BarKey {
        BarKey {
            series_id: bar.series_id,
            tf: bar.tf,
            open_time: bar.open_time,
        }
    }
}

/// One recorded revision of a bar and the instant it became usable.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PitVersion {
    available_at: Ts,
    bar: Bar,
}

impl PitVersion {
    pub fn available_at(&self) -> Ts {
        self.available_at
    }

    pub fn bar(&self) -> &Bar {
        &self.bar
    }

    pub fn revision(&self) -> u32 {
        self.bar.bar_source_revision
    }
}

/// Effect of [`PitStore::record`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PitRecorded {
    Recorded,
    /// The same revision with the same bar and `available_at` was already recorded.
    Duplicate,
}

/// Why a fact was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum PitError {
    #[error("{key:?}: only finalized bars are PIT facts")]
    NotFinalized { key: BarKey },
    #[error(transparent)]
    Time(#[from] TimeError),
    #[error("{key:?}: revision {revision} is already recorded with another bar or available_at")]
    RevisionConflict { key: BarKey, revision: u32 },
    #[error("{key:?}: revision {revision} breaks available_at order across revisions")]
    AvailabilityOrder { key: BarKey, revision: u32 },
}

/// Revisioned bar facts, readable as of any `decision_at`.
#[derive(Debug, Clone, Default)]
pub struct PitStore {
    /// Versions per key, strictly ascending by revision and by `available_at`.
    facts: BTreeMap<BarKey, Vec<PitVersion>>,
}

impl PitStore {
    pub fn new() -> PitStore {
        PitStore::default()
    }

    /// Records `bar` (its `bar_source_revision`) as usable from `available_at`.
    pub fn record(&mut self, bar: Bar, available_at: Ts) -> Result<PitRecorded, PitError> {
        let key = BarKey::of(&bar);
        if !bar.finalized {
            return Err(PitError::NotFinalized { key });
        }
        check_bar_available_at(bar.open_time, bar.tf, available_at)?;
        let revision = bar.bar_source_revision;
        let versions = self.facts.entry(key).or_default();
        let index = versions.partition_point(|version| version.revision() < revision);
        if let Some(held) = versions
            .get(index)
            .filter(|held| held.revision() == revision)
        {
            return if held.bar == bar && held.available_at == available_at {
                Ok(PitRecorded::Duplicate)
            } else {
                Err(PitError::RevisionConflict { key, revision })
            };
        }
        let after_earlier = index
            .checked_sub(1)
            .and_then(|earlier| versions.get(earlier))
            .is_none_or(|earlier| earlier.available_at < available_at);
        let before_later = versions
            .get(index)
            .is_none_or(|later| available_at < later.available_at);
        if !(after_earlier && before_later) {
            return Err(PitError::AvailabilityOrder { key, revision });
        }
        versions.insert(index, PitVersion { available_at, bar });
        Ok(PitRecorded::Recorded)
    }

    /// The version of `key` visible at `decision_at`.
    pub fn read_key_as_of(&self, key: &BarKey, decision_at: Ts) -> Option<&PitVersion> {
        self.facts
            .get(key)
            .and_then(|versions| read_visible(versions, decision_at))
    }

    /// The visible version of every key, by key.
    pub fn read_as_of(&self, decision_at: Ts) -> Vec<&PitVersion> {
        self.facts
            .values()
            .filter_map(|versions| read_visible(versions, decision_at))
            .collect()
    }

    /// The visible versions of the `(series_id, tf)` series, by open time.
    pub fn read_series_as_of(
        &self,
        series_id: SeriesId,
        tf: Tf,
        decision_at: Ts,
    ) -> Vec<&PitVersion> {
        let first = BarKey {
            series_id,
            tf,
            open_time: Ts(i64::MIN),
        };
        let last = BarKey {
            series_id,
            tf,
            open_time: Ts(i64::MAX),
        };
        self.facts
            .range(first..=last)
            .filter_map(|(_, versions)| read_visible(versions, decision_at))
            .collect()
    }
}

/// Highest revision with `available_at ≤ decision_at` (the visible versions form a prefix).
fn read_visible(versions: &[PitVersion], decision_at: Ts) -> Option<&PitVersion> {
    let visible = versions.partition_point(|version| version.available_at <= decision_at);
    visible.checked_sub(1).and_then(|last| versions.get(last))
}
