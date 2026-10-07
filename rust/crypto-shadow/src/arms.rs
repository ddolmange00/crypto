//! The three deterministic fill arms of a resting post-only order (PLAN I31 C80-02; STRATEGY §9
//! EXEC-00 3 체결 3-arm · BOOK 결손 · EXEC-03 "queue 앞쪽이라고 임의 가정하거나 touch=fill로 단정하지
//! 않는다"; §5 SC-CORE 「지정가 정책과 체결 모형」; ARCHITECTURE §5-8 난수 0). Pure, integer only.
//! No IO.
//!
//! | arm | fills when (long; short mirrored) | quantity |
//! |---|---|---|
//! | [`FillArm::Tob`] (price reached) | 1m low ≤ limit | whole remainder (optimistic reference) |
//! | [`FillArm::TradeThrough`] (보수 arm) | 1m low < limit | whole remainder: a print below the limit means every bid at the limit traded |
//! | [`FillArm::Queue`] (aggTrades READY only) | seller-taker prints at or below the limit beyond the queue ahead | print volume beyond the queue (partial fills) |
//!
//! Every arm fills at the order's own limit price (a maker gets no price improvement, even on a
//! gap-through open — Arm A `execution/queue_model.py` "Maker fills execute at *our own* limit
//! price").
//!
//! The queue arm ports `00_auto_trade/src/auto_trade/execution/queue_model.py`
//! (`open_passive_state` · `advance_passive_fill`): back of the queue behind the whole visible
//! depth at our exact price; cancellation credit a lower bound (policy, default 0); only
//! same-direction aggressors consume the queue (long bid: seller-taker `buyer_is_maker = true`,
//! short ask: buyer-taker); strict exceed (a print equal to the queue only clears it); a gap in
//! the aggregate-id tape cannot prove "no fill in the gap" and breaks the arm.
//!
//! Decisions (canon silent):
//! - A limit deeper than the deepest visible level of our side has an unknown queue: the queue
//!   arm is not opened (Arm A would count 0 ahead, the optimistic reading).
//! - A broken tape (id gap, time regression, print outside the bar) does not fail the step: the
//!   queue arm stops for this order ([`QueueStatus::Broken`]) and later bars read TOB and
//!   trade-through only, like a section without aggTrades READY (EXEC-00 BOOK 결손 row).
//! - Queue quantities are base `Qty` e8; the effective queue after the cancellation credit is
//!   ceiled (a larger queue is the conservative side).
use crypto_domain::num::{E8, NumError, Px, Qty, Rate, Ts};
use crypto_domain::shadow::FillArm;
use crypto_domain::symbol::Side;
use serde::{Deserialize, Serialize};

/// Closed last-trade 1m bar (ARCHITECTURE §3-3 R1), `[open_time, open_time + 1m)`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TradeBar {
    pub open_time: Ts,
    pub open: Px,
    pub high: Px,
    pub low: Px,
    pub close: Px,
}

impl TradeBar {
    /// `0 < low ≤ open, close ≤ high`.
    pub fn is_well_formed(&self) -> bool {
        self.low.0 > 0
            && self.low <= self.open.min(self.close)
            && self.high >= self.open.max(self.close)
    }
}

/// One price level of a coherent top-N book revision (ARCHITECTURE §3-3 R7).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BookLevel {
    pub px: Px,
    pub qty: Qty,
}

/// Coherent top-N book: bids descending, asks ascending, best first (OBS-07 "같은 coherent book
/// revision").
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BookSnapshot {
    pub bids: Vec<BookLevel>,
    pub asks: Vec<BookLevel>,
}

impl BookSnapshot {
    /// Both sides non-empty, strictly ordered, positive quantities, `best_bid < best_ask`.
    pub fn is_coherent(&self) -> bool {
        let ordered = |levels: &[BookLevel], descending: bool| {
            levels.windows(2).all(|pair| {
                if descending {
                    pair[0].px > pair[1].px
                } else {
                    pair[0].px < pair[1].px
                }
            }) && levels.iter().all(|level| level.qty.0 > 0 && level.px.0 > 0)
        };
        match (self.bids.first(), self.asks.first()) {
            (Some(bid), Some(ask)) => {
                bid.px < ask.px && ordered(&self.bids, true) && ordered(&self.asks, false)
            }
            _ => false,
        }
    }

    /// `(best_bid, best_ask)` of a coherent book.
    pub fn best_quote(&self) -> Option<(Px, Px)> {
        match (self.bids.first(), self.asks.first()) {
            (Some(bid), Some(ask)) if self.is_coherent() => Some((bid.px, ask.px)),
            _ => None,
        }
    }
}

/// One public aggregate trade (ARCHITECTURE §3-3 R9 raw, order-active window).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AggTrade {
    pub agg_id: u64,
    pub px: Px,
    pub qty: Qty,
    /// `true` = the seller was the taker.
    pub buyer_is_maker: bool,
    pub event_time: Ts,
}

/// Fill-model policy.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FillPolicy {
    /// Share of the visible queue ahead credited as cancelled, `[0, 1)`: 0 `# unverified initial`
    /// (Arm A `execution/queue_model.py` "Cancellation credit is a lower bound — the default is
    /// 0.0", dial `execution.passive_cancellation_credit_ratio`).
    pub queue_cancel_credit: Rate,
}

impl FillPolicy {
    pub const INITIAL: FillPolicy = FillPolicy {
        queue_cancel_credit: Rate(0),
    };
}

/// Arm predicate: the bar reached the limit (TOB, long `low ≤ limit`).
pub fn is_price_reached(side: Side, limit: Px, bar: &TradeBar) -> bool {
    match side {
        Side::Long => bar.low <= limit,
        Side::Short => bar.high >= limit,
    }
}

/// Arm predicate: the bar traded through the limit (trade-through, long `low < limit`).
pub fn is_traded_through(side: Side, limit: Px, bar: &TradeBar) -> bool {
    match side {
        Side::Long => bar.low < limit,
        Side::Short => bar.high > limit,
    }
}

/// Whether the queue arm may still count fills.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum QueueStatus {
    Active,
    /// The tape could not prove continuity (module decisions); no further queue fills.
    Broken,
}

/// Queue-arm state of one order at its current resting price.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct QueueArm {
    /// Effective queue still ahead at the resting price.
    pub ahead: Qty,
    /// Cumulative queue-arm fill of the order (kept across re-quotes).
    pub filled: Qty,
    pub last_agg_id: Option<u64>,
    pub last_event_time: Option<Ts>,
    pub status: QueueStatus,
}

/// Why the queue arm could not be opened.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum QueueOpenError {
    #[error("book is not coherent")]
    IncoherentBook,
    #[error("a post-only limit crossing the opposite best is a taker, not a queue position")]
    Crossing,
    #[error("limit is deeper than the visible book: queue unknown")]
    BeyondVisibleDepth,
    #[error("cancellation credit outside [0, 1)")]
    CreditOutOfRange,
    #[error(transparent)]
    Num(#[from] NumError),
}

/// Opens the queue arm at `limit` behind the whole visible depth at that exact price (Arm A
/// `open_passive_state`); `filled` carries the order's earlier queue-arm fill across a re-quote.
pub fn open_queue_arm(
    side: Side,
    limit: Px,
    book: &BookSnapshot,
    filled: Qty,
    policy: &FillPolicy,
) -> Result<QueueArm, QueueOpenError> {
    let credit = policy.queue_cancel_credit.0;
    if !(0..E8).contains(&credit) {
        return Err(QueueOpenError::CreditOutOfRange);
    }
    let (best_bid, best_ask) = book.best_quote().ok_or(QueueOpenError::IncoherentBook)?;
    let (levels, crossing) = match side {
        Side::Long => (&book.bids, limit >= best_ask),
        Side::Short => (&book.asks, limit <= best_bid),
    };
    if crossing {
        return Err(QueueOpenError::Crossing);
    }
    let deepest = levels
        .last()
        .map(|level| level.px)
        .ok_or(QueueOpenError::IncoherentBook)?;
    let beyond = match side {
        Side::Long => limit < deepest,
        Side::Short => limit > deepest,
    };
    if beyond {
        return Err(QueueOpenError::BeyondVisibleDepth);
    }
    let visible: i128 = levels
        .iter()
        .filter(|level| level.px == limit)
        .map(|level| i128::from(level.qty.0))
        .sum();
    let keep = i128::from(E8 - credit);
    let effective = (visible * keep + i128::from(E8) - 1).div_euclid(i128::from(E8));
    let ahead = i64::try_from(effective).map_err(|_| NumError::Overflow { op: "queue ahead" })?;
    Ok(QueueArm {
        ahead: Qty(ahead),
        filled,
        last_agg_id: None,
        last_event_time: None,
        status: QueueStatus::Active,
    })
}

fn consumes_queue(side: Side, limit: Px, trade: &AggTrade) -> bool {
    match side {
        Side::Long => trade.buyer_is_maker && trade.px <= limit,
        Side::Short => !trade.buyer_is_maker && trade.px >= limit,
    }
}

fn is_continuous(arm: &QueueArm, trade: &AggTrade, bar_open: Ts, bar_close: Ts) -> bool {
    let id_ok = arm
        .last_agg_id
        .is_none_or(|last| last.checked_add(1) == Some(trade.agg_id));
    let time_ok = arm
        .last_event_time
        .is_none_or(|last| trade.event_time >= last);
    id_ok && time_ok && trade.event_time >= bar_open && trade.event_time < bar_close
}

/// Advances the queue arm over the prints of one bar `[bar_open, bar_close)` toward `target`
/// (Arm A `advance_passive_fill`, module doc). A broken arm is returned unchanged.
pub fn advance_queue_arm(
    arm: &QueueArm,
    side: Side,
    limit: Px,
    target: Qty,
    bar_open: Ts,
    bar_close: Ts,
    trades: &[AggTrade],
) -> Result<QueueArm, NumError> {
    let mut next = *arm;
    if next.status == QueueStatus::Broken {
        return Ok(next);
    }
    for trade in trades {
        if !is_continuous(&next, trade, bar_open, bar_close) || trade.qty.0 <= 0 {
            next.status = QueueStatus::Broken;
            return Ok(next);
        }
        next.last_agg_id = Some(trade.agg_id);
        next.last_event_time = Some(trade.event_time);
        if !consumes_queue(side, limit, trade) {
            continue;
        }
        let consumed = next.ahead.min(trade.qty);
        next.ahead = next.ahead.checked_sub(consumed)?;
        let rest = trade.qty.checked_sub(consumed)?;
        if rest.0 > 0 && next.ahead.0 == 0 && next.filled < target {
            let take = rest.min(target.checked_sub(next.filled)?);
            next.filled = next.filled.checked_add(take)?;
        }
    }
    Ok(next)
}

/// Cumulative fill of each arm for one order (each arm is its own deterministic hypothesis).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArmCumulative {
    pub tob: Qty,
    pub trade_through: Qty,
    /// `None`: the queue arm was never opened for this order (not allowed or no book).
    pub queue: Option<QueueArm>,
}

impl ArmCumulative {
    pub const EMPTY: ArmCumulative = ArmCumulative {
        tob: Qty(0),
        trade_through: Qty(0),
        queue: None,
    };

    /// Cumulative fill of `arm`, if that arm exists for the order.
    pub fn filled(&self, arm: FillArm) -> Option<Qty> {
        match arm {
            FillArm::Tob => Some(self.tob),
            FillArm::TradeThrough => Some(self.trade_through),
            FillArm::Queue => self.queue.map(|queue| queue.filled),
        }
    }
}
