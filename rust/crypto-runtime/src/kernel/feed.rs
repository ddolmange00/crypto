//! Trigger-TF bar series of one symbol (1m · 5m · 15m) for the trigger grammar
//! (`crypto_scenario::trigger::TriggerFeed`; STRATEGY §5 SC-CORE 「창·결손에서의 진입」). The 5m and
//! 15m bars are derived by the bar SSOT aggregator (`crypto_data::bars::BarAggregator`, ARCHITECTURE
//! §3-10) from the Tape's 1m bars; a bar becomes available at its close (replay PIT).
//!
//! Decisions (canon silent):
//! - A READY slice must be contiguous (`FeedSlice` contract): a GAPPED interval empties its series
//!   and marks it MISSING until the next FINALIZED bar.
//! - Retention [`TriggerSeries::RETENTION`] = 6 days: the longest trigger search is the RB/SX
//!   SCOUT over one episode, bounded by the 4H card TTL (30 × 4H = 5 days, PARAM-00 `card.ttl`).
use crypto_data::bars::{BarAggregator, BarStatus};
use crypto_domain::bar::{Bar, SeriesId, SeriesOrigin};
use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_scenario::trigger::{FeedStatus, TriggerBar};

use super::KernelError;

mod snapshot;
pub use snapshot::{
    TRIGGER_SERIES_SNAPSHOT_VERSION, TriggerBarSnapshot, TriggerFeedStatusSnapshot,
    TriggerSeriesSnapshot, TriggerTfSnapshot,
};

/// One trigger TF series.
#[derive(Debug, Clone)]
pub struct Series {
    pub status: FeedStatus,
    pub bars: Vec<TriggerBar>,
}

impl Series {
    fn new() -> Series {
        Series {
            status: FeedStatus::Missing,
            bars: Vec::new(),
        }
    }

    fn push(&mut self, bar: Bar) -> Result<(), KernelError> {
        let available_at = bar.close_time()?;
        self.status = FeedStatus::Ready;
        self.bars.push(TriggerBar { bar, available_at });
        Ok(())
    }

    fn mark_gap(&mut self) {
        self.status = FeedStatus::Missing;
        self.bars.clear();
    }

    /// Drops bars opening before `from`, amortized: only once the stale prefix is as long as
    /// what remains (the slice stays contiguous).
    fn trim(&mut self, from: Ts) {
        let cut = self.bars.partition_point(|bar| bar.bar.open_time < from);
        if cut > 0 && cut * 2 >= self.bars.len() {
            self.bars.drain(..cut);
        }
    }

    /// The bars opening at or after `from` (retention applied lazily, module docs).
    pub fn read_from(&self, from: Ts) -> &[TriggerBar] {
        let start = self.bars.partition_point(|bar| bar.bar.open_time < from);
        &self.bars[start..]
    }
}

/// 1m · 5m · 15m series of a symbol (module docs).
pub struct TriggerSeries {
    aggregator: BarAggregator,
    pub m1: Series,
    pub m5: Series,
    pub m15: Series,
    /// S-3 (2026-10-14 pre-shadow review): every finalized 15m bar of the retention window, kept
    /// across gaps. The entry score's multi-day features read it, so one missing 1m bar no longer
    /// blanks six days of them; the trigger grammar keeps the contiguous `m15`.
    pub m15_history: Vec<TriggerBar>,
}

impl TriggerSeries {
    pub const RETENTION: Dur = Dur(6 * 24 * 3_600_000_000);

    pub fn new(venue: Venue, symbol: Symbol) -> Result<TriggerSeries, KernelError> {
        let source = SeriesId {
            venue,
            symbol,
            origin: SeriesOrigin::Native,
        };
        let aggregator = BarAggregator::new_intraday(source)
            .map_err(|error| KernelError::Batch(error.to_string()))?;
        Ok(TriggerSeries {
            aggregator,
            m1: Series::new(),
            m5: Series::new(),
            m15: Series::new(),
            m15_history: Vec::new(),
        })
    }

    /// The finalized 15m bars opening at or after `from`, across gaps (S-3; not a READY slice).
    pub fn read_m15_history_from(&self, from: Ts) -> &[TriggerBar] {
        let start = self
            .m15_history
            .partition_point(|bar| bar.bar.open_time < from);
        &self.m15_history[start..]
    }

    /// One confirmed 1m bar; derived 5m / 15m bars closing at its close are appended.
    pub fn apply_minute(&mut self, bar: &Bar) -> Result<(), KernelError> {
        let bar_error = |error: crypto_data::bars::BarError| KernelError::Batch(error.to_string());
        let close = bar.close_time()?;
        self.aggregator.retain_intraday_inputs();
        self.aggregator
            .apply_minute(bar.clone())
            .map_err(bar_error)?;
        if self
            .m1
            .bars
            .last()
            .is_some_and(|last| last.available_at != bar.open_time)
        {
            self.m1.mark_gap();
        }
        self.m1.push(bar.clone())?;
        for record in self
            .aggregator
            .materialize_through(close)
            .map_err(bar_error)?
        {
            let series = match record.tf() {
                Tf::M5 => &mut self.m5,
                Tf::M15 => &mut self.m15,
                _ => continue,
            };
            match (record.status(), record.bar()) {
                (BarStatus::Finalized, Some(bar)) => {
                    if record.tf() == Tf::M15 {
                        let available_at = bar.close_time()?;
                        self.m15_history.push(TriggerBar {
                            bar: bar.clone(),
                            available_at,
                        });
                    }
                    series.push(bar.clone())?;
                }
                _ => series.mark_gap(),
            }
        }
        self.aggregator.apply_retention().map_err(bar_error)?;
        let from = Ts(close.0 - Self::RETENTION.0);
        for series in [&mut self.m1, &mut self.m5, &mut self.m15] {
            series.trim(from);
        }
        // The amortized trim of `Series::trim` (only once the stale prefix is half of it).
        let cut = self
            .m15_history
            .partition_point(|bar| bar.bar.open_time < from);
        if cut > 0 && cut * 2 >= self.m15_history.len() {
            self.m15_history.drain(..cut);
        }
        Ok(())
    }
}
