//! Checked owner checkpoint; retains lazy-trim prefixes and aggregator cursors exactly.
use crypto_data::bars::{BarAggregator, BarAggregatorSnapshot};
use crypto_domain::bar::{Bar, BarFields, SeriesId};
use crypto_domain::num::Ts;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_scenario::trigger::{FeedStatus, TriggerBar};
use serde::{Deserialize, Serialize};

use super::{KernelError, Series, TriggerSeries};

pub const TRIGGER_SERIES_SNAPSHOT_VERSION: u32 = 1;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum TriggerFeedStatusSnapshot {
    Ready,
    Missing,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TriggerBarSnapshot {
    pub bar: BarFields,
    pub available_at: Ts,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TriggerTfSnapshot {
    pub status: TriggerFeedStatusSnapshot,
    pub bars: Vec<TriggerBarSnapshot>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TriggerSeriesSnapshot {
    pub schema_version: u32,
    pub captured_at: Ts,
    pub aggregator: BarAggregatorSnapshot,
    pub m1: TriggerTfSnapshot,
    pub m5: TriggerTfSnapshot,
    pub m15: TriggerTfSnapshot,
    /// S-3 15m history across gaps; absent in older snapshots (rebuilt from `m15` then).
    #[serde(default)]
    pub m15_history: Vec<TriggerBarSnapshot>,
}

fn require(condition: bool, reason: &'static str) -> Result<(), KernelError> {
    if condition {
        Ok(())
    } else {
        Err(KernelError::Batch(format!(
            "invalid trigger feed snapshot: {reason}"
        )))
    }
}

impl TriggerSeries {
    /// Captures only the owner's current working set, without advancing the feed.
    pub fn capture_snapshot_checked(&self, at: Ts) -> Result<TriggerSeriesSnapshot, KernelError> {
        let aggregator = self.aggregator.capture_snapshot();
        require(
            aggregator.boundary.is_none_or(|boundary| boundary <= at),
            "future cursor",
        )?;
        require(
            aggregator.first_minute.is_none_or(|first| first <= at),
            "future first minute",
        )?;
        for minute in &aggregator.minutes {
            require(
                Tf::M1.bar_close(minute.open_time)? <= at,
                "future source minute",
            )?;
        }
        for series in [&self.m1, &self.m5, &self.m15] {
            for entry in &series.bars {
                require(
                    entry.bar.close_time()? <= at && entry.available_at <= at,
                    "future feed bar",
                )?;
            }
        }
        for entry in &self.m15_history {
            require(
                entry.bar.close_time()? <= at && entry.available_at <= at,
                "future history bar",
            )?;
        }
        Ok(TriggerSeriesSnapshot {
            schema_version: TRIGGER_SERIES_SNAPSHOT_VERSION,
            captured_at: at,
            aggregator,
            m1: TriggerTfSnapshot::capture(&self.m1),
            m5: TriggerTfSnapshot::capture(&self.m5),
            m15: TriggerTfSnapshot::capture(&self.m15),
            m15_history: self
                .m15_history
                .iter()
                .map(|entry| TriggerBarSnapshot {
                    bar: entry.bar.clone().into_fields(),
                    available_at: entry.available_at,
                })
                .collect(),
        })
    }

    /// Restores a fresh owner atomically at the enclosing checkpoint's exact barrier.
    pub fn restore_snapshot_checked(
        snapshot: TriggerSeriesSnapshot,
        venue: Venue,
        symbol: Symbol,
        at: Ts,
        max_entries: usize,
    ) -> Result<Self, KernelError> {
        let total = [
            snapshot.m1.bars.len(),
            snapshot.m5.bars.len(),
            snapshot.m15.bars.len(),
            snapshot.m15_history.len(),
            snapshot.aggregator.minutes.len(),
            snapshot.aggregator.pending.len(),
            snapshot.aggregator.materialized.len(),
            snapshot.aggregator.sealed.len(),
        ]
        .into_iter()
        .try_fold(0usize, |total, count| total.checked_add(count));
        require(
            total.is_some_and(|total| total <= max_entries),
            "retained entries exceed caller bound",
        )?;
        require(
            snapshot.schema_version == TRIGGER_SERIES_SNAPSHOT_VERSION,
            "schema version",
        )?;
        require(snapshot.captured_at == at, "checkpoint barrier differs")?;
        let owner = Self::new(venue, symbol)?;
        let expected = owner.aggregator.capture_snapshot();
        require(
            snapshot.aggregator.source == expected.source,
            "source owner differs",
        )?;
        require(
            snapshot
                .aggregator
                .boundary
                .is_none_or(|boundary| boundary <= at),
            "future cursor",
        )?;
        for minute in &snapshot.aggregator.minutes {
            require(
                Tf::M1.bar_close(minute.open_time)? <= at,
                "future source minute",
            )?;
        }
        require(
            snapshot
                .aggregator
                .first_minute
                .is_none_or(|first| first <= at),
            "future first minute",
        )?;
        let m1 = snapshot.m1.restore(expected.source, Tf::M1, at)?;
        let m5 = snapshot.m5.restore(expected.derived_series, Tf::M5, at)?;
        let m15 = snapshot.m15.restore(expected.derived_series, Tf::M15, at)?;
        require(
            m1.bars.last().map(|bar| bar.available_at) == snapshot.aggregator.boundary,
            "minute feed and aggregator cursor differ",
        )?;
        for entry in &m1.bars {
            if let Ok(index) = snapshot
                .aggregator
                .minutes
                .binary_search_by_key(&entry.bar.open_time, |minute| minute.open_time)
            {
                require(
                    snapshot.aggregator.minutes[index] == entry.bar.clone().into_fields(),
                    "minute feed disagrees with retained source",
                )?;
            } else {
                require(
                    snapshot.aggregator.sealed.iter().any(|range| {
                        range.start <= entry.bar.open_time && entry.available_at <= range.end
                    }),
                    "minute feed has no retained or sealed source",
                )?;
            }
        }
        for (tf, series) in [(Tf::M5, &m5), (Tf::M15, &m15)] {
            for entry in &series.bars {
                if let Ok(index) = snapshot
                    .aggregator
                    .materialized
                    .binary_search_by_key(&(tf, entry.bar.open_time), |record| {
                        (record.tf, record.open_time)
                    })
                {
                    require(
                        snapshot.aggregator.materialized[index].bar.as_ref()
                            == Some(&entry.bar.clone().into_fields()),
                        "derived feed disagrees with materialized source",
                    )?;
                } else {
                    require(
                        snapshot.aggregator.sealed.iter().any(|range| {
                            range.start < entry.available_at && entry.bar.open_time < range.end
                        }),
                        "derived feed has no materialized or sealed source",
                    )?;
                }
            }
        }
        for series in [&m1, &m5, &m15] {
            if let Some(last) = series.bars.last() {
                require(
                    snapshot
                        .aggregator
                        .boundary
                        .is_some_and(|boundary| last.available_at <= boundary),
                    "feed exceeds aggregator cursor",
                )?;
            }
        }
        let m15_history = if snapshot.m15_history.is_empty() {
            m15.bars.clone()
        } else {
            restore_history(snapshot.m15_history, expected.derived_series, at)?
        };
        let aggregator = BarAggregator::restore_intraday_snapshot_checked(snapshot.aggregator)
            .map_err(|error| KernelError::Batch(error.to_string()))?;
        Ok(Self {
            aggregator,
            m1,
            m5,
            m15,
            m15_history,
        })
    }
}

/// The S-3 15m history: finalized 15m bars of the derived series, available at their close by the
/// barrier, in strictly increasing open time (gaps allowed).
fn restore_history(
    entries: Vec<TriggerBarSnapshot>,
    owner: SeriesId,
    at: Ts,
) -> Result<Vec<TriggerBar>, KernelError> {
    let mut previous_open = None;
    let mut bars = Vec::with_capacity(entries.len());
    for entry in entries {
        let bar = Bar::try_from(entry.bar)?;
        let close = bar.close_time()?;
        require(
            bar.series_id == owner && bar.tf == Tf::M15 && bar.finalized,
            "history owner/timeframe/finality",
        )?;
        require(
            entry.available_at == close && close <= at,
            "history availability or future bar",
        )?;
        require(
            previous_open.is_none_or(|previous| previous < bar.open_time),
            "history order",
        )?;
        previous_open = Some(bar.open_time);
        bars.push(TriggerBar {
            bar,
            available_at: entry.available_at,
        });
    }
    Ok(bars)
}

impl TriggerTfSnapshot {
    fn capture(series: &Series) -> Self {
        Self {
            status: match series.status {
                FeedStatus::Ready => TriggerFeedStatusSnapshot::Ready,
                FeedStatus::Missing => TriggerFeedStatusSnapshot::Missing,
            },
            bars: series
                .bars
                .iter()
                .map(|entry| TriggerBarSnapshot {
                    bar: entry.bar.clone().into_fields(),
                    available_at: entry.available_at,
                })
                .collect(),
        }
    }

    fn restore(self, owner: SeriesId, tf: Tf, at: Ts) -> Result<Series, KernelError> {
        let status = match self.status {
            TriggerFeedStatusSnapshot::Ready => FeedStatus::Ready,
            TriggerFeedStatusSnapshot::Missing => FeedStatus::Missing,
        };
        require(
            (status == FeedStatus::Missing) == self.bars.is_empty(),
            "status and bars differ",
        )?;
        let mut previous_close = None;
        let mut bars = Vec::with_capacity(self.bars.len());
        for entry in self.bars {
            let bar = Bar::try_from(entry.bar)?;
            let close = bar.close_time()?;
            require(
                bar.series_id == owner && bar.tf == tf && bar.finalized,
                "bar owner/timeframe/finality",
            )?;
            require(
                entry.available_at == close && close <= at,
                "availability or future bar",
            )?;
            require(
                previous_close.is_none_or(|previous| previous == bar.open_time),
                "feed is not contiguous",
            )?;
            previous_close = Some(close);
            bars.push(TriggerBar {
                bar,
                available_at: entry.available_at,
            });
        }
        Ok(Series { status, bars })
    }
}
