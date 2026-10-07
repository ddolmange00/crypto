//! 1m sample rollups of the recorder (ARCHITECTURE.md §3-3 R5 "OI 1m 샘플" · R6 "premiumIndex
//! 1m 샘플"): per symbol, the last sample of each UTC minute by source event time, turned into
//! the `open_interest_1m` / `premium_1m` lake rows.
//!
//! Decisions (canon silent): "1m sample" = the last sample whose source event time falls in the
//! minute (the value at the minute close, like a close price); unlike the mark OHLC the first
//! minute after start is emitted, because its last sample is complete whatever came before; a
//! sample for a minute already emitted is dropped and counted (`dropped_late`). A minute is emitted
//! when a sample of a later minute arrives (`available_at` = that receipt, never before the close)
//! or at close + grace (`available_at` = the evaluation instant).
mod snapshot;
pub use snapshot::{LastSampleBuilderSnapshot, OpenSampleSnapshot};

use crypto_domain::num::{Dur, Ts};
use crypto_domain::shadow::MarkSource;
use crypto_domain::time::Tf;
use crypto_store::lake::{LakeRow, OpenInterestRow, PremiumRow};

use crate::live::error::LiveError;
use crate::live::normalize::MarkSample;
use crate::live::rollup::TradeMinute;

/// A closed minute: its open, the kept sample and when it became available.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ClosedSample<S> {
    pub open_time: Ts,
    pub sample_time: Ts,
    pub sample: S,
    pub available_at: Ts,
}

#[derive(Debug, Clone)]
struct OpenMinute<S> {
    open_time: Ts,
    sample_time: Ts,
    sample: S,
}

/// Last-sample-per-minute builder of one symbol and one stream.
#[derive(Debug, Clone)]
pub struct LastSampleBuilder<S> {
    open: Option<OpenMinute<S>>,
    last_emitted: Option<Ts>,
    interrupted_through: Option<Ts>,
    dropped_late: u64,
}

impl<S> Default for LastSampleBuilder<S> {
    fn default() -> Self {
        LastSampleBuilder {
            open: None,
            last_emitted: None,
            interrupted_through: None,
            dropped_late: 0,
        }
    }
}

impl<S: Clone> LastSampleBuilder<S> {
    pub fn dropped_late(&self) -> u64 {
        self.dropped_late
    }

    /// Abandons the open sample without advancing the published-minute cursor. A newer sample
    /// in the same minute remains complete; delayed samples at or before this fence are dropped.
    pub fn interrupt_open(&mut self, at: Ts) -> Result<(), LiveError> {
        if self.interrupted_through.is_some_and(|fence| at < fence)
            || self.open.as_ref().is_some_and(|open| at < open.sample_time)
        {
            return Err(LiveError::frame(
                "sample interruption precedes observed state",
            ));
        }
        if let Some(last) = self.last_emitted
            && last.checked_add(Dur::MINUTE)? > at
        {
            return Err(LiveError::frame(
                "sample interruption precedes published close",
            ));
        }
        self.open = None;
        self.interrupted_through = Some(at);
        Ok(())
    }

    /// Adds a sample; returns the previous minute when this sample opens a later one.
    pub fn record_sample(
        &mut self,
        event_time: Ts,
        sample: S,
        received_at: Ts,
    ) -> Result<Option<ClosedSample<S>>, LiveError> {
        let minute = Tf::M1.bar_open(event_time)?;
        let late_open = self
            .open
            .as_ref()
            .is_some_and(|open| minute < open.open_time);
        if late_open
            || self.last_emitted.is_some_and(|last| minute <= last)
            || self
                .interrupted_through
                .is_some_and(|fence| event_time <= fence)
        {
            self.dropped_late += 1;
            return Ok(None);
        }
        let fresh = OpenMinute {
            open_time: minute,
            sample_time: event_time,
            sample,
        };
        match self.open.take() {
            Some(open) if open.open_time == minute => {
                let keep_newer = event_time >= open.sample_time;
                self.open = Some(if keep_newer { fresh } else { open });
                Ok(None)
            }
            Some(open) => {
                self.open = Some(fresh);
                let close = open.open_time.checked_add(Dur::MINUTE)?;
                Ok(Some(self.emit(open, received_at.max(close))))
            }
            None => {
                self.open = Some(fresh);
                Ok(None)
            }
        }
    }

    /// Releases the open minute once `now >= close + grace`.
    pub fn close_due(&mut self, now: Ts, grace: Dur) -> Result<Option<ClosedSample<S>>, LiveError> {
        let Some(open) = self.open.as_ref() else {
            return Ok(None);
        };
        if now
            < open
                .open_time
                .checked_add(Dur::MINUTE)?
                .checked_add(grace)?
        {
            return Ok(None);
        }
        let open = self.open.take();
        Ok(open.map(|open| self.emit(open, now)))
    }

    fn emit(&mut self, open: OpenMinute<S>, available_at: Ts) -> ClosedSample<S> {
        self.last_emitted = Some(open.open_time);
        ClosedSample {
            open_time: open.open_time,
            sample_time: open.sample_time,
            sample: open.sample,
            available_at,
        }
    }
}

fn check_row<R: LakeRow>(row: R) -> Result<R, LiveError> {
    row.validate_values()
        .map_err(|(rule, detail)| LiveError::RollupRow {
            detail: format!("{rule:?}: {detail}"),
        })?;
    Ok(row)
}

/// `open_interest_1m` row of a closed OI minute (open interest in base × 1e8).
pub fn build_open_interest_row(closed: &ClosedSample<i64>) -> Result<OpenInterestRow, LiveError> {
    check_row(OpenInterestRow {
        open_time_us: closed.open_time.0,
        revision: 0,
        available_at_us: closed.available_at.0,
        sample_time_us: closed.sample_time.0,
        open_interest_e8: i128::from(closed.sample),
    })
}

/// `premium_1m` row of a closed mark/index/funding minute; `basis = mark − index`.
pub fn build_premium_row(
    closed: &ClosedSample<(MarkSample, MarkSource)>,
) -> Result<PremiumRow, LiveError> {
    let (sample, source) = &closed.sample;
    let basis = sample
        .mark
        .0
        .checked_sub(sample.index.0)
        .ok_or(crypto_domain::num::NumError::Overflow { op: "basis" })?;
    check_row(PremiumRow {
        open_time_us: closed.open_time.0,
        revision: 0,
        available_at_us: closed.available_at.0,
        sample_time_us: closed.sample_time.0,
        mark_e8: sample.mark.0,
        index_e8: sample.index.0,
        basis_e8: basis,
        last_funding_rate_e8: sample.funding_rate.0,
        next_funding_time_us: sample.next_funding_time.0,
        sample_source: *source,
    })
}

/// `trades_1m` row of a closed trade minute (ids and count must fit i64).
pub fn build_trade_row(minute: &TradeMinute) -> Result<crypto_store::lake::TradeRow, LiveError> {
    let to_i64 = |value: u64, what: &str| {
        i64::try_from(value).map_err(|_| LiveError::RollupRow {
            detail: format!("{what} {value} exceeds i64"),
        })
    };
    check_row(crypto_store::lake::TradeRow {
        open_time_us: minute.open_time.0,
        revision: 0,
        available_at_us: minute.available_at.0,
        taker_buy_volume_e8: minute.taker_buy_volume.0,
        taker_sell_volume_e8: minute.taker_sell_volume.0,
        cvd_e8: minute.cvd.0,
        agg_trade_count: to_i64(minute.agg_trade_count, "agg_trade_count")?,
        first_agg_trade_id: to_i64(minute.first_id, "first_id")?,
        last_agg_trade_id: to_i64(minute.last_id, "last_id")?,
    })
}
