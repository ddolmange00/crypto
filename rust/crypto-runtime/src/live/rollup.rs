//! Capture-only 1m rollups of the recorder (ARCHITECTURE §3-3 R1 · R3 · R9; plan §1-8 "기록기의
//! 결정(capture-only)"). Nothing here decides anything; raw bookTicker and L2 frames are never
//! rolled into a stored row (§3-4 N7).
//!
//! - **R1 bars** ([`BarDeduper`]): confirmed REST klines → `crypto_store::lake::BarRow`, each
//!   open_time once per symbol (a per-minute `limit=2` poll returns the same closed bar twice).
//! - **R3 mark** ([`MarkMinuteBuilder`], [`MarkRowSelector`]): samples (S1 `markPrice@1s` or S2
//!   `premiumIndex`) fold into a 1m OHLC by source event time — first, max, min, last sample
//!   (STRATEGY EXEC-01 §5 S2 "샘플 극값"); an official S3 row replaces the sampled row of its minute
//!   when it arrives within close + 60 s (EXEC-01 "마감 +60초 안에 S3"); otherwise the sampled row
//!   is released at close + 60 s. One row per minute, tagged with its `mark_source`.
//! - **R9 trades** ([`TradeMinuteBuilder`]): aggTrades fold by trade time into taker buy / sell
//!   volume, aggregate-trade count and CVD (R9 "taker buy/sell·count·CVD"). Ids must continue the
//!   previous id exactly; a hole is refused and the caller marks the census GAPPED.
//!
//! `available_at` of an emitted row is the receipt instant that closed it (the first later frame,
//! or the evaluation instant after the close grace) — never before `open + 1m` (§5-3 invariant).
//!
//! Decisions (canon silent): the first minute a builder sees (after start, or after an aggTrades
//! gap reset) began before the builder did, so it is closed but never emitted (counted
//! `dropped_partial`); a sample or trade for a minute already emitted is dropped and counted
//! (`dropped_late`); the trade rollup is emitted to the sink as [`TradeMinute`], which the store
//! sink turns into a `trades_1m` lake row (`agg_trade_flow.v1`,
//! `crate::live::recorder::samples::build_trade_row`). The R5 / R6 minute samples live in
//! `crate::live::recorder::samples`.
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::num::{Dur, NumError, Px, Ts, Vol};
use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_store::lake::{BarRow, LakeRow, MarkRow};

use super::error::LiveError;
use super::normalize::{AggTrade, KlineBar, MarkKline};

fn minute_close(open_time: Ts) -> Result<Ts, LiveError> {
    Ok(open_time.checked_add(Dur::MINUTE)?)
}

fn check_row<R: LakeRow>(row: R) -> Result<R, LiveError> {
    row.validate_values()
        .map_err(|(rule, detail)| LiveError::RollupRow {
            detail: format!("{rule:?}: {detail}"),
        })?;
    Ok(row)
}

/// Emits each confirmed bar once per symbol (open_time strictly increasing).
#[derive(Debug, Clone, Default)]
pub struct BarDeduper {
    last_open: BTreeMap<Symbol, Ts>,
}

impl BarDeduper {
    /// `Ok(None)` for a forming bar or an open_time already emitted.
    pub fn build_bar_row(
        &mut self,
        symbol: Symbol,
        bar: &KlineBar,
        received_at: Ts,
    ) -> Result<Option<BarRow>, LiveError> {
        let close = minute_close(bar.open_time)?;
        let seen = self
            .last_open
            .get(&symbol)
            .is_some_and(|last| *last >= bar.open_time);
        if !bar.closed || seen || received_at < close {
            return Ok(None);
        }
        let row = check_row(BarRow {
            open_time_us: bar.open_time.0,
            revision: 0,
            available_at_us: received_at.0,
            open_e8: bar.open.0,
            high_e8: bar.high.0,
            low_e8: bar.low.0,
            close_e8: bar.close.0,
            volume_e8: bar.volume.0,
            quote_volume_e8: Some(bar.quote_volume.0),
            trade_count: Some(bar.trade_count),
            taker_buy_volume_e8: Some(bar.taker_buy_volume.0),
            taker_buy_quote_volume_e8: Some(bar.taker_buy_quote_volume.0),
        })?;
        self.last_open.insert(symbol, bar.open_time);
        Ok(Some(row))
    }
}

mod backfill;
mod publication;
mod state_snapshot;
pub use state_snapshot::{
    BarDeduperSnapshot, MarkRowSelectorSnapshot, MarkRowSnapshot, TradeMinuteBuilderSnapshot,
    TradeMinuteSnapshot,
};

pub mod mark_snapshot;
pub use mark_snapshot::MarkMinuteBuilderSnapshot;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct MinuteOhlc {
    open_time: Ts,
    open: Px,
    high: Px,
    low: Px,
    close: Px,
}

impl MinuteOhlc {
    fn to_row(self, source: MarkSource, available_at: Ts) -> Result<MarkRow, LiveError> {
        check_row(MarkRow {
            open_time_us: self.open_time.0,
            revision: 0,
            available_at_us: available_at.0,
            open_e8: self.open.0,
            high_e8: self.high.0,
            low_e8: self.low.0,
            close_e8: self.close.0,
            mark_source: source,
        })
    }
}

/// Folds one symbol's mark samples of one source into 1m OHLC rows.
#[derive(Debug, Clone)]
pub struct MarkMinuteBuilder {
    interrupted_through: Option<Ts>,
    source: MarkSource,
    open: Option<MinuteOhlc>,
    /// Open time of the last emitted minute; samples at or before it are late.
    last_emitted: Option<Ts>,
    /// The first minute after creation started mid-minute: it is closed but never emitted.
    first_is_partial: bool,
    dropped_late: u64,
    dropped_partial: u64,
}

impl MarkMinuteBuilder {
    /// `source` = `MARK_WS` (S1) or `MARK_SAMPLED` (S2).
    pub fn new(source: MarkSource) -> MarkMinuteBuilder {
        MarkMinuteBuilder {
            interrupted_through: None,
            source,
            open: None,
            last_emitted: None,
            first_is_partial: true,
            dropped_late: 0,
            dropped_partial: 0,
        }
    }

    pub fn dropped_late(&self) -> u64 {
        self.dropped_late
    }

    pub fn dropped_partial(&self) -> u64 {
        self.dropped_partial
    }

    pub(crate) fn read_interrupted_through(&self) -> Option<Ts> {
        self.interrupted_through
    }

    pub(crate) fn read_finalized_through(&self) -> Option<Ts> {
        self.last_emitted
    }

    pub(crate) fn interrupt_open(&mut self, at: Ts) -> Result<(), LiveError> {
        if self.interrupted_through.is_some_and(|old| at < old)
            || self.open.is_some_and(|open| at < open.open_time)
            || self
                .last_emitted
                .map(minute_close)
                .transpose()?
                .is_some_and(|close| at < close)
        {
            return Err(LiveError::frame("mark restart precedes observed state"));
        }
        let dropped_partial = self
            .dropped_partial
            .checked_add(u64::from(self.open.is_some()))
            .ok_or(NumError::Overflow {
                op: "mark restart dropped_partial",
            })?;
        self.open = None;
        self.dropped_partial = dropped_partial;
        self.first_is_partial = true;
        self.interrupted_through = Some(at);
        Ok(())
    }

    /// Row of a closed minute, or `None` for the partial first minute.
    fn emit(&mut self, done: MinuteOhlc, available_at: Ts) -> Result<Option<MarkRow>, LiveError> {
        self.last_emitted = Some(done.open_time);
        if std::mem::replace(&mut self.first_is_partial, false) {
            self.dropped_partial += 1;
            return Ok(None);
        }
        done.to_row(self.source, available_at).map(Some)
    }

    /// Adds a sample; returns the previous minute's row when this sample opens a later minute.
    pub fn record_sample(
        &mut self,
        event_time: Ts,
        mark: Px,
        received_at: Ts,
    ) -> Result<Option<MarkRow>, LiveError> {
        if self
            .interrupted_through
            .is_some_and(|fence| event_time <= fence)
        {
            self.dropped_late += 1;
            return Ok(None);
        }
        let minute = Tf::M1.bar_open(event_time)?;
        if self.last_emitted.is_some_and(|last| minute <= last) {
            self.dropped_late += 1;
            return Ok(None);
        }
        let fresh = MinuteOhlc {
            open_time: minute,
            open: mark,
            high: mark,
            low: mark,
            close: mark,
        };
        match self.open.as_mut() {
            None => {
                self.open = Some(fresh);
                Ok(None)
            }
            Some(acc) if minute == acc.open_time => {
                acc.high = acc.high.max(mark);
                acc.low = acc.low.min(mark);
                acc.close = mark;
                Ok(None)
            }
            Some(acc) if minute < acc.open_time => {
                self.dropped_late += 1;
                Ok(None)
            }
            Some(acc) => {
                let done = *acc;
                self.open = Some(fresh);
                let available_at = received_at.max(minute_close(done.open_time)?);
                self.emit(done, available_at)
            }
        }
    }

    /// Releases the open minute once `now ≥ close + grace` (no later sample came).
    pub fn close_due(&mut self, now: Ts, grace: Dur) -> Result<Option<MarkRow>, LiveError> {
        self.close_due_with_ceiling(now, grace, None)
    }
    pub fn close_due_before(
        &mut self,
        now: Ts,
        grace: Dur,
        close_ceiling: Ts,
    ) -> Result<Option<MarkRow>, LiveError> {
        self.close_due_with_ceiling(now, grace, Some(close_ceiling))
    }
    fn close_due_with_ceiling(
        &mut self,
        now: Ts,
        grace: Dur,
        close_ceiling: Option<Ts>,
    ) -> Result<Option<MarkRow>, LiveError> {
        let Some(acc) = self.open else {
            return Ok(None);
        };
        if let Some(ceiling) = close_ceiling
            && minute_close(acc.open_time)? > ceiling
        {
            return Ok(None);
        }
        if now < minute_close(acc.open_time)?.checked_add(grace)? {
            return Ok(None);
        }
        self.open = None;
        self.emit(acc, now)
    }
}

/// One mark row per minute: S3 official within close + `official_window`, else the sampled row.
#[derive(Debug, Clone)]
pub struct MarkRowSelector {
    official_window: Dur,
    pending: BTreeMap<Ts, MarkRow>,
    last_emitted: Option<Ts>,
    reconciled_published: BTreeSet<Ts>,
    backfill: Option<crate::live::ingest::MinuteBackfillProof>,
}

impl MarkRowSelector {
    pub(crate) fn pending_rows(&self) -> impl ExactSizeIterator<Item = &MarkRow> {
        self.pending.values()
    }

    /// Pending/emitted/backfill state by value (resident progress line).
    pub(crate) fn describe(&self) -> String {
        format!(
            "pending={} first={:?} last_emitted={:?} backfill={:?}",
            self.pending.len(),
            self.pending.keys().next().map(|t| t.0),
            self.last_emitted.map(|t| t.0),
            self.backfill.as_ref().map(|p| (
                p.start.0,
                p.through.0,
                p.finished,
                p.window.is_some()
            )),
        )
    }

    /// `official_window` = 60 s (STRATEGY EXEC-01 §5 "마감 +60초 안에 S3").
    pub fn new(official_window: Dur) -> MarkRowSelector {
        MarkRowSelector {
            official_window,
            pending: BTreeMap::new(),
            last_emitted: None,
            reconciled_published: BTreeSet::new(),
            backfill: None,
        }
    }

    fn is_emitted(&self, open_time: Ts) -> bool {
        self.last_emitted.is_some_and(|last| last >= open_time)
            || self.reconciled_published.contains(&open_time)
    }

    fn advance_emitted(&mut self, open_time: Ts) {
        self.last_emitted = Some(open_time);
        self.reconciled_published.retain(|open| *open > open_time);
    }

    /// Holds a sampled row until its official row arrives or the window passes. An S1 (`MARK_WS`)
    /// row is kept over an S2 (`MARK_SAMPLED`) row of the same minute (EXEC-01 chain order).
    pub fn record_sampled(&mut self, row: MarkRow) {
        let open = Ts(row.open_time_us);
        if self.is_emitted(open) {
            return;
        }
        let keep_held = self
            .pending
            .get(&open)
            .is_some_and(|held| held.mark_source == MarkSource::MarkWs);
        if !keep_held {
            self.pending.insert(open, row);
        }
    }

    /// An official row received within close + `official_window` is emitted at once and replaces
    /// the sampled row of its minute; pending sampled rows of earlier minutes are emitted before
    /// it (their own official row can no longer come after a later one), in minute order. An
    /// official row received after the window is ignored: the sampled row of that minute stands
    /// (EXEC-01 "마감 +60초 안에 S3"), so a late official never rewrites an emitted minute.
    pub fn record_official(
        &mut self,
        bar: &MarkKline,
        received_at: Ts,
    ) -> Result<Vec<MarkRow>, LiveError> {
        let close = minute_close(bar.open_time)?;
        let late = received_at > close.checked_add(self.official_window)?;
        let admitted_backfill = self
            .backfill
            .as_ref()
            .is_some_and(|proof| proof.can_admit(bar.open_time, received_at));
        if self.is_emitted(bar.open_time) || received_at < close || late && !admitted_backfill {
            return Ok(Vec::new());
        }
        if self.backfill.as_ref().is_some_and(|proof| !proof.finished) && !admitted_backfill {
            return Err(LiveError::frame(
                "official mark lies outside current startup range",
            ));
        }
        let mut out = self.release_before(bar.open_time);
        let ohlc = MinuteOhlc {
            open_time: bar.open_time,
            open: bar.open,
            high: bar.high,
            low: bar.low,
            close: bar.close,
        };
        let row = ohlc.to_row(MarkSource::MarkOfficial, received_at)?;
        if admitted_backfill {
            self.backfill
                .as_mut()
                .ok_or_else(|| {
                    LiveError::frame("official mark lies outside current startup range")
                })?
                .record(bar.open_time, received_at)?;
        }
        self.pending.remove(&bar.open_time);
        self.advance_emitted(bar.open_time);
        out.push(row);
        Ok(out)
    }

    /// Pending sampled rows of minutes before `open_time`, removed and returned in minute order.
    fn release_before(&mut self, open_time: Ts) -> Vec<MarkRow> {
        let later = self.pending.split_off(&open_time);
        let earlier = std::mem::replace(&mut self.pending, later);
        earlier.into_values().collect()
    }

    /// Sampled rows whose window has passed at `now`, in minute order.
    pub fn release_due(&mut self, now: Ts) -> Result<Vec<MarkRow>, LiveError> {
        self.release_due_with_ceiling(now, None)
    }
    pub fn release_due_before(
        &mut self,
        now: Ts,
        close_ceiling: Ts,
    ) -> Result<Vec<MarkRow>, LiveError> {
        self.release_due_with_ceiling(now, Some(close_ceiling))
    }
    fn release_due_with_ceiling(
        &mut self,
        now: Ts,
        close_ceiling: Option<Ts>,
    ) -> Result<Vec<MarkRow>, LiveError> {
        let mut out = Vec::new();
        while let Some((open, _)) = self.pending.first_key_value() {
            let open = *open;
            if let Some(ceiling) = close_ceiling
                && minute_close(open)? > ceiling
            {
                break;
            }
            if self
                .backfill
                .as_ref()
                .is_some_and(|proof| !proof.finished && open >= proof.start)
            {
                break;
            }
            let due = minute_close(open)?.checked_add(self.official_window)?;
            if now < due {
                break;
            }
            if let Some(row) = self.pending.remove(&open) {
                self.advance_emitted(open);
                out.push(row);
            }
        }
        Ok(out)
    }
}

/// One symbol-minute of aggregate trades (R9 1m rollup).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TradeMinute {
    pub open_time: Ts,
    pub available_at: Ts,
    pub taker_buy_volume: Vol,
    pub taker_sell_volume: Vol,
    /// Aggregate-trade count (not venue trade count).
    pub agg_trade_count: u64,
    /// `taker_buy_volume − taker_sell_volume`.
    pub cvd: Vol,
    pub first_id: u64,
    pub last_id: u64,
}

/// Folds one symbol's aggregate trades into [`TradeMinute`]s with id continuity.
#[derive(Debug, Clone)]
pub struct TradeMinuteBuilder {
    catchup_until: Option<Ts>,
    poll_covered_through: Option<Ts>,
    poll_coverage_required: bool,
    symbol: Symbol,
    last_id: Option<u64>,
    last_trade_time: Option<Ts>,
    open: Option<TradeMinute>,
    /// Open time of the last emitted minute; trades at or before it are late.
    last_emitted: Option<Ts>,
    /// The first minute after creation or a gap reset starts mid-minute: never emitted.
    first_is_partial: bool,
    dropped_late: u64,
    dropped_partial: u64,
}

impl TradeMinuteBuilder {
    pub fn new(symbol: Symbol) -> TradeMinuteBuilder {
        TradeMinuteBuilder {
            catchup_until: None,
            poll_covered_through: None,
            poll_coverage_required: false,
            symbol,
            last_id: None,
            last_trade_time: None,
            open: None,
            last_emitted: None,
            first_is_partial: true,
            dropped_late: 0,
            dropped_partial: 0,
        }
    }

    /// `fromId` of the next REST page.
    pub fn next_from_id(&self) -> Option<u64> {
        self.last_id.map(|id| id.saturating_add(1))
    }

    pub(crate) fn read_last_id(&self) -> Option<u64> {
        self.last_id
    }

    pub(crate) fn read_last_trade_time(&self) -> Option<Ts> {
        self.last_trade_time
    }

    pub(crate) fn await_catchup(&mut self, at: Ts) -> Result<(), LiveError> {
        Tf::M1.bar_open(at)?;
        if self.catchup_until.is_some_and(|old| at < old)
            || self.last_trade_time.is_some_and(|last| at < last)
            || self
                .poll_covered_through
                .is_some_and(|covered| at < covered)
            || self
                .open
                .as_ref()
                .is_some_and(|open| at < open.open_time || at < open.available_at)
            || self
                .last_emitted
                .map(minute_close)
                .transpose()?
                .is_some_and(|close| at < close)
        {
            return Err(LiveError::frame("trade restart precedes observed state"));
        }
        self.catchup_until = Some(at);
        self.poll_coverage_required = true;
        self.poll_covered_through = None;
        Ok(())
    }

    pub(crate) fn require_poll_coverage(&mut self) {
        self.poll_coverage_required = true;
    }

    /// A checked, fully applied poll proves coverage through its query-start instant.
    pub(crate) fn record_poll_coverage(&mut self, at: Ts) -> Result<(), LiveError> {
        Tf::M1.bar_open(at)?;
        self.poll_coverage_required = true;
        self.poll_covered_through = Some(self.poll_covered_through.map_or(at, |old| old.max(at)));
        if self.catchup_until.is_some_and(|until| at >= until) {
            self.catchup_until = None;
        }
        Ok(())
    }

    pub fn dropped_late(&self) -> u64 {
        self.dropped_late
    }

    pub fn dropped_partial(&self) -> u64 {
        self.dropped_partial
    }

    /// Forgets the cursor and the open minute after a refused gap; the next page starts a new
    /// cursor and its first minute is partial again. The open minute is counted in
    /// `dropped_partial`, not emitted: the missing ids lie between its last trade and the gap
    /// trade, so their trade times may fall inside it (aggTrade times only grow with the id) —
    /// the minute is not provably complete. Minutes before it were already emitted.
    pub fn reset_after_gap(&mut self) {
        self.poll_covered_through = None;
        self.poll_coverage_required = true;
        self.last_id = None;
        self.last_trade_time = None;
        if self.open.take().is_some() {
            self.dropped_partial += 1;
        }
        self.first_is_partial = true;
    }

    /// A closed minute, or `None` for a partial first minute.
    fn emit(&mut self, mut done: TradeMinute, available_at: Ts) -> Option<TradeMinute> {
        self.open = None;
        self.last_emitted = Some(done.open_time);
        if std::mem::replace(&mut self.first_is_partial, false) {
            self.dropped_partial += 1;
            return None;
        }
        done.available_at = available_at;
        Some(done)
    }

    /// Adds `trade`; returns the previous minute when `trade` opens a later one. An id that does
    /// not continue the cursor is refused ([`LiveError::TradeIdGap`]); an id at or below the
    /// cursor is a duplicate and ignored.
    pub fn record_trade(
        &mut self,
        trade: &AggTrade,
        received_at: Ts,
    ) -> Result<Option<TradeMinute>, LiveError> {
        if let Some(last) = self.last_id {
            if trade.id <= last {
                return Ok(None);
            }
            if trade.id != last.saturating_add(1) {
                return Err(LiveError::TradeIdGap {
                    symbol: self.symbol.code(),
                    expected: last.saturating_add(1),
                    got: trade.id,
                });
            }
        }
        self.last_id = Some(trade.id);
        self.last_trade_time = Some(trade.trade_time);
        let minute = Tf::M1.bar_open(trade.trade_time)?;
        let late_open = self.open.as_ref().is_some_and(|acc| minute < acc.open_time);
        if late_open || self.last_emitted.is_some_and(|last| minute <= last) {
            self.dropped_late += 1;
            return Ok(None);
        }
        let emitted = match self.open.as_ref() {
            Some(acc) if minute > acc.open_time => {
                let done = acc.clone();
                let available_at = received_at.max(minute_close(done.open_time)?);
                self.emit(done, available_at)
            }
            _ => None,
        };
        let acc = self.open.get_or_insert(TradeMinute {
            open_time: minute,
            available_at: received_at,
            taker_buy_volume: Vol(0),
            taker_sell_volume: Vol(0),
            agg_trade_count: 0,
            cvd: Vol(0),
            first_id: trade.id,
            last_id: trade.id,
        });
        let qty = Vol(i128::from(trade.qty.0));
        if trade.buyer_is_maker {
            acc.taker_sell_volume = acc.taker_sell_volume.checked_add(qty)?;
            acc.cvd = acc
                .cvd
                .0
                .checked_sub(qty.0)
                .map(Vol)
                .ok_or(NumError::Overflow { op: "cvd" })?;
        } else {
            acc.taker_buy_volume = acc.taker_buy_volume.checked_add(qty)?;
            acc.cvd = acc.cvd.checked_add(qty)?;
        }
        acc.agg_trade_count += 1;
        acc.last_id = trade.id;
        Ok(emitted)
    }

    /// Releases the open minute once `now ≥ close + grace`.
    pub fn close_due(&mut self, now: Ts, grace: Dur) -> Result<Option<TradeMinute>, LiveError> {
        if self.catchup_until.is_some() {
            return Ok(None);
        }
        let Some(acc) = self.open.as_ref() else {
            return Ok(None);
        };
        let due = minute_close(acc.open_time)?.checked_add(grace)?;
        if now < due
            || self.poll_coverage_required
                && self
                    .poll_covered_through
                    .is_none_or(|covered| covered < due)
        {
            return Ok(None);
        }
        let done = acc.clone();
        Ok(self.emit(done, now))
    }
}
