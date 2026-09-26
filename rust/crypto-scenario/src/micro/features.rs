//! Flow and book features over 1m rollup windows (module doc of `micro` for states and windows).
use crypto_domain::capability::CapabilityState;
use crypto_domain::level::ApproachSide;
use crypto_domain::num::{Dur, Px, Qty, Ts, Vol};
use crypto_domain::scenario::ZoneBand;
use crypto_domain::time::Tf;

use super::rollup::{
    BookMinute, BookMinuteStats, BookRollup1m, BookTop, TapeMinute, TradeMinuteStats, TradeRollup1m,
};
use super::{FeatureState, MicroError, MicroPolicy, NotReady, input_error, validate_micro_policy};

/// Rollups and capabilities of one symbol at one decision.
#[derive(Debug, Clone, Copy)]
pub struct MicroInputs<'a> {
    pub decision_at: Ts,
    /// `TRADE` (aggTrades, R9).
    pub trade: CapabilityState,
    /// `ORDERBOOK_L2 · BOOK_TICKER` (`tags::SymbolCapabilities::book`).
    pub book: CapabilityState,
    /// Sealed trade minutes, oldest first (records not yet available are ignored).
    pub trades: &'a [TradeRollup1m],
    /// Sealed book minutes, oldest first.
    pub books: &'a [BookRollup1m],
}

/// Sum of a signed per-minute flow over the prior and the recent part of the flow window.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FlowSplit {
    pub prior_e8: i128,
    pub recent_e8: i128,
}

/// Taker volumes over the flow window.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TakerTotals {
    pub taker_buy: Vol,
    pub taker_sell: Vol,
}

/// OFI over the flow window and the last coherent revision it read.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OfiReading {
    pub split: FlowSplit,
    pub last_update_id: u64,
}

/// Book side under test, read from the book mid at the close of `start` (see [`ZoneDefense`]):
/// above `hi` → bids (the zone is support below price), below `lo` → asks, inside the zone → the
/// card's approach side (a = ABOVE → bids, a = BELOW → asks).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum BookSide {
    Bid,
    Ask,
}

/// Defense of the zone edge over the recent window (absorption and reload read it).
///
/// With `start` = the book minute before the window and the window's `recent_window_1m` minutes:
/// - `touched`: some window minute's best price reached the zone (bid side: `bid_low ≤ hi`; ask:
///   `ask_high ≥ lo`);
/// - `held`: every window minute closed with the best price not through the far edge (bid side:
///   close bid `≥ lo`; ask: close ask `≤ hi`);
/// - `traded_into`: taker volume hitting the tested side (bid: taker sells; ask: taker buys) in
///   the window minutes that touched the zone;
/// - `depth_start` / `depth_end`: the tested side's top-20 displayed quantity at the close of
///   `start` and of the last window minute.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ZoneDefense {
    pub side: BookSide,
    pub touched: bool,
    pub held: bool,
    pub traded_into: Vol,
    pub depth_start: Qty,
    pub depth_end: Qty,
    pub last_update_id: u64,
}

trait MinuteRecord {
    fn open_time(&self) -> Ts;
    fn available_at(&self) -> Ts;
}

impl MinuteRecord for TradeRollup1m {
    fn open_time(&self) -> Ts {
        self.open_time
    }
    fn available_at(&self) -> Ts {
        self.available_at
    }
}

impl MinuteRecord for BookRollup1m {
    fn open_time(&self) -> Ts {
        self.open_time
    }
    fn available_at(&self) -> Ts {
        self.available_at
    }
}

type Window<'a, T> = Result<&'a [T], NotReady>;

/// Records are 1m-aligned, strictly increasing in `open_time`, non-decreasing in `available_at`,
/// each available no earlier than its close.
fn validate_minutes<T: MinuteRecord>(records: &[T]) -> Result<(), MicroError> {
    let mut previous: Option<&T> = None;
    for record in records {
        if !Tf::M1.is_bar_open(record.open_time())? {
            return Err(input_error("a rollup minute opens on a 1m boundary"));
        }
        if record.available_at() < record.open_time().checked_add(Dur::MINUTE)? {
            return Err(input_error(
                "a rollup is available no earlier than its minute close",
            ));
        }
        if previous.is_some_and(|earlier| {
            earlier.open_time() >= record.open_time()
                || earlier.available_at() > record.available_at()
        }) {
            return Err(input_error(
                "rollups are ordered by open_time and available_at",
            ));
        }
        previous = Some(record);
    }
    Ok(())
}

/// The last `len` visible minutes ending at the minute that closes at `decision_at`'s boundary.
fn select_window<T: MinuteRecord>(
    records: &[T],
    decision_at: Ts,
    len: u32,
) -> Result<Window<'_, T>, MicroError> {
    validate_minutes(records)?;
    let len = usize::try_from(len).map_err(|_| input_error("window fits usize"))?;
    let visible =
        &records[..records.partition_point(|record| record.available_at() <= decision_at)];
    let Some(newest) = visible.last() else {
        return Ok(Err(NotReady::Missing));
    };
    if newest.open_time().checked_add(Dur::MINUTE)? < Tf::M1.bar_open(decision_at)? {
        return Ok(Err(NotReady::Stale));
    }
    let tail = &visible[visible.len().saturating_sub(len)..];
    for pair in tail.windows(2) {
        if let [earlier, later] = pair
            && earlier.open_time().checked_add(Dur::MINUTE)? != later.open_time()
        {
            return Ok(Err(NotReady::Gapped));
        }
    }
    Ok(if tail.len() < len {
        Err(NotReady::Missing)
    } else {
        Ok(tail)
    })
}

/// Complete trade minutes of the window (with their `open_time`) and contiguous aggTrade ids.
fn read_tape(
    inputs: &MicroInputs<'_>,
    len: u32,
) -> Result<Result<Vec<(Ts, TradeMinuteStats)>, NotReady>, MicroError> {
    if let Some(state) = NotReady::from_capability(inputs.trade) {
        return Ok(Err(state));
    }
    let window = match select_window(inputs.trades, inputs.decision_at, len)? {
        Ok(window) => window,
        Err(state) => return Ok(Err(state)),
    };
    let mut stats = Vec::with_capacity(window.len());
    let mut last_id: Option<u64> = None;
    for record in window {
        let TapeMinute::Complete(minute) = record.tape else {
            return Ok(Err(NotReady::Gapped));
        };
        minute.validate()?;
        if let Some(range) = minute.agg_ids {
            if last_id.is_some_and(|last| last.checked_add(1) != Some(range.first)) {
                return Ok(Err(NotReady::Gapped));
            }
            last_id = Some(range.last);
        }
        stats.push((record.open_time, minute));
    }
    Ok(Ok(stats))
}

/// Coherent book minutes of the window (with their `open_time`); the newest non-coherent minute
/// names the state.
fn read_book(
    inputs: &MicroInputs<'_>,
    len: u32,
) -> Result<Result<Vec<(Ts, BookMinuteStats)>, NotReady>, MicroError> {
    if let Some(state) = NotReady::from_capability(inputs.book) {
        return Ok(Err(state));
    }
    let window = match select_window(inputs.books, inputs.decision_at, len)? {
        Ok(window) => window,
        Err(state) => return Ok(Err(state)),
    };
    let newest_broken = window.iter().rev().find_map(|record| match record.minute {
        BookMinute::Coherent(_) => None,
        BookMinute::Gapped => Some(NotReady::Gapped),
        BookMinute::Recovering => Some(NotReady::Recovering),
    });
    if let Some(state) = newest_broken {
        return Ok(Err(state));
    }
    Ok(Ok(window
        .iter()
        .filter_map(|record| match record.minute {
            BookMinute::Coherent(stats) => Some((record.open_time, stats)),
            BookMinute::Gapped | BookMinute::Recovering => None,
        })
        .collect()))
}

fn sum_split(values: &[i128], recent: u32) -> Result<FlowSplit, MicroError> {
    let recent = usize::try_from(recent).map_err(|_| input_error("window fits usize"))?;
    let (prior, latest) = values.split_at(values.len().saturating_sub(recent));
    let sum = |part: &[i128]| {
        part.iter()
            .try_fold(0i128, |acc, value| acc.checked_add(*value))
            .ok_or(input_error("flow sum fits i128"))
    };
    Ok(FlowSplit {
        prior_e8: sum(prior)?,
        recent_e8: sum(latest)?,
    })
}

/// CVD of the flow window split into prior and recent parts: Σ(taker buy − taker sell).
pub fn compute_cvd(
    inputs: &MicroInputs<'_>,
    policy: &MicroPolicy,
) -> Result<FeatureState<FlowSplit>, MicroError> {
    validate_micro_policy(policy)?;
    let stats = match read_tape(inputs, policy.flow_window_1m)? {
        Ok(stats) => stats,
        Err(state) => return Ok(FeatureState::NotReady(state)),
    };
    let deltas: Vec<i128> = stats
        .iter()
        .map(|(_, minute)| minute.taker_buy.0 - minute.taker_sell.0)
        .collect();
    Ok(FeatureState::Ready(sum_split(
        &deltas,
        policy.recent_window_1m,
    )?))
}

/// Taker buy and sell volume over the flow window.
pub fn compute_taker_totals(
    inputs: &MicroInputs<'_>,
    policy: &MicroPolicy,
) -> Result<FeatureState<TakerTotals>, MicroError> {
    validate_micro_policy(policy)?;
    let stats = match read_tape(inputs, policy.flow_window_1m)? {
        Ok(stats) => stats,
        Err(state) => return Ok(FeatureState::NotReady(state)),
    };
    let mut totals = TakerTotals {
        taker_buy: Vol(0),
        taker_sell: Vol(0),
    };
    for (_, minute) in &stats {
        totals.taker_buy = totals.taker_buy.checked_add(minute.taker_buy)?;
        totals.taker_sell = totals.taker_sell.checked_add(minute.taker_sell)?;
    }
    Ok(FeatureState::Ready(totals))
}

/// OFI of the flow window split into prior and recent parts (coherent minutes only, T03).
pub fn compute_ofi(
    inputs: &MicroInputs<'_>,
    policy: &MicroPolicy,
) -> Result<FeatureState<OfiReading>, MicroError> {
    validate_micro_policy(policy)?;
    let stats = match read_book(inputs, policy.flow_window_1m)? {
        Ok(stats) => stats,
        Err(state) => return Ok(FeatureState::NotReady(state)),
    };
    let Some((_, newest)) = stats.last() else {
        return Ok(FeatureState::NotReady(NotReady::Missing));
    };
    let values: Vec<i128> = stats.iter().map(|(_, minute)| minute.ofi_e8).collect();
    Ok(FeatureState::Ready(OfiReading {
        split: sum_split(&values, policy.recent_window_1m)?,
        last_update_id: newest.last_update_id,
    }))
}

/// [`ZoneDefense`] of `zone` over the recent window (book minutes: one more, for `start`).
pub fn compute_zone_defense(
    inputs: &MicroInputs<'_>,
    zone: ZoneBand,
    approach: ApproachSide,
    policy: &MicroPolicy,
) -> Result<FeatureState<ZoneDefense>, MicroError> {
    validate_micro_policy(policy)?;
    let recent = policy.recent_window_1m;
    let book = match read_book(inputs, recent.saturating_add(1))? {
        Ok(book) => book,
        Err(state) => return Ok(FeatureState::NotReady(state)),
    };
    let tape = match read_tape(inputs, recent)? {
        Ok(tape) => tape,
        Err(state) => return Ok(FeatureState::NotReady(state)),
    };
    let (Some(((_, start), window)), Some((_, last))) = (book.split_first(), book.last()) else {
        return Ok(FeatureState::NotReady(NotReady::Missing));
    };
    let aligned = window.len() == tape.len()
        && window
            .iter()
            .zip(&tape)
            .all(|((book_open, _), (tape_open, _))| book_open == tape_open);
    if !aligned {
        return Err(input_error(
            "book and trade windows pair minute by minute (same open_time)",
        ));
    }
    let side = select_tested_side(&start.close, zone, approach);
    let mut defense = ZoneDefense {
        side,
        touched: false,
        held: true,
        traded_into: Vol(0),
        depth_start: side_depth(&start.close, side),
        depth_end: side_depth(&last.close, side),
        last_update_id: last.last_update_id,
    };
    for ((_, minute), (_, trades)) in window.iter().zip(&tape) {
        let (touched, held, hitting) = match side {
            BookSide::Bid => (
                minute.bid_low <= zone.hi,
                minute.close.bid >= zone.lo,
                trades.taker_sell,
            ),
            BookSide::Ask => (
                minute.ask_high >= zone.lo,
                minute.close.ask <= zone.hi,
                trades.taker_buy,
            ),
        };
        defense.held &= held;
        if touched {
            defense.touched = true;
            defense.traded_into = defense.traded_into.checked_add(hitting)?;
        }
    }
    Ok(FeatureState::Ready(defense))
}

/// [`BookSide`] rule on twice the mid (exact integers).
fn select_tested_side(top: &BookTop, zone: ZoneBand, approach: ApproachSide) -> BookSide {
    let wide = |px: Px| i128::from(px.0);
    let mid_twice = wide(top.bid) + wide(top.ask);
    if mid_twice > 2 * wide(zone.hi) {
        BookSide::Bid
    } else if mid_twice < 2 * wide(zone.lo) {
        BookSide::Ask
    } else {
        match approach {
            ApproachSide::Above => BookSide::Bid,
            ApproachSide::Below => BookSide::Ask,
        }
    }
}

fn side_depth(top: &BookTop, side: BookSide) -> Qty {
    match side {
        BookSide::Bid => top.bid_depth,
        BookSide::Ask => top.ask_depth,
    }
}
