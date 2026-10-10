//! Booked fills of working orders, partial fills, the cancel race and reduce-only exits (PLAN I31
//! C80-02; STRATEGY §9 EXEC-00 3 체결 3-arm · EXEC-03 · EXEC-04 "취소 요청과 체결은 경쟁한다. 늦은
//! 체결은 삭제하지 않고 실제 재고로 기장한 뒤 보호·정리한다" · 부분체결; §5 PB-CORE
//! `ORDER_AMBIGUOUS` "같은 1m 봉 안의 체결·stop 순서 … stop이 먼저 … 유리한 경로를 가정하지 않는다";
//! T10 T20 T21). Pure, integer only. No IO.
//!
//! [`evaluate_order_bar`] reads one closed 1m bar for one [`WorkingOrder`]:
//! - every arm advances its own cumulative fill ([`crate::arms`]);
//! - the **booked** fill (the one that becomes a [`ShadowFill`] and inventory) follows the
//!   trade-through arm — the canon's conservative arm — and, while the queue arm is valid for the
//!   bar (allowed by the route, aggTrades READY, tape continuous), is limited to the queue arm's
//!   cumulative fill. TOB (touch = fill) is never booked (EXEC-03). A booked fill below the
//!   remainder leaves the order PARTIAL;
//! - a fill in a bar whose mark also reached the stop line is `ORDER_AMBIGUOUS`, and the stop
//!   applies to the fill: the runtime evaluates fills of minute m **before**
//!   [`crate::protection::protection_eval`] of minute m, with the fill in the reduce-only
//!   inventory (T10 conservative branch);
//! - bars that opened before a cancel/expiry request still fill (the race), then the order is
//!   CANCELED / EXPIRED.
//!
//! [`WorkingOrder::record_late_fill`] adopts a fill reported after the order ended (EXEC-04, T20):
//! the inventory is real; a fill after FILLED or beyond the target is refused (no status
//! regression, no invented quantity).
//!
//! [`evaluate_exit_fill`] fills a reduce-only exit (the "다음 결정의 reduce-only 청산" of S_close,
//! thesis EXIT, TACTICAL) as a taker on the next closed 1m bar: its open moved `slip` against the
//! account.
//!
//! Decisions (canon silent):
//! - Booking needs a trade-through at the **current** resting price (a re-quote resets it; the
//!   trade-through arm's own cumulative path is kept for attribution). Once through, the booked
//!   cumulative is the queue arm's while it is valid for the bar, else the whole target: every
//!   ambiguity resolves against the account (Arm A queue model doctrine); a queue fill at the
//!   limit with no print through it books nothing.
//! - A bar is fillable only if the current price rested for the whole bar (`resting_since ≤ bar
//!   open`); a bar in which the order was re-quoted fills nothing.
//! - A booked fill is stamped at the bar close (the intra-bar instant is unknown).
//! - A reduce-only exit fills its whole quantity at the next bar's open ∓ slip (taker, no book
//!   depth model); inventory limits are the effect gate's.
//! - The domain `FillArm` has no taker arm: an exit fill carries `TradeThrough` and is recognised
//!   by its reduce-only intent.
//!
//! [`WorkingOrder::build_shadow_order`] writes the domain `ShadowOrder` record (fills, fees, queue
//! estimate `D_ESTIMATED`, counterfactuals).
use std::collections::BTreeSet;

use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Money, NumError, Px, Qty, Ts, Vol};
use crypto_domain::shadow::{
    Counterfactual, FillArm, OrderIntent, OrderState, QueueEstimate, ShadowFill, ShadowFillFields,
    ShadowOrder, ShadowOrderFields,
};
use crypto_domain::symbol::Side;
use crypto_domain::trigger::Ambiguity;

use crate::arms::{
    AggTrade, QueueStatus, TradeBar, advance_queue_arm, is_price_reached, is_traded_through,
};
use crate::costs::{
    CostError, Liquidity, ShadowFeeSchedule, TradeDirection, apply_adverse_slip, compute_fill_fee,
};
use crate::limit_policy::{ArmFill, WorkingOrder};
use crate::protection::MarkBar;

/// Facts of one closed 1m bar for the fill model.
#[derive(Debug, Clone, Copy)]
pub struct BarFacts<'a> {
    pub bar: TradeBar,
    /// Aggregate trades of the bar; `None` = aggTrades not READY for the bar.
    pub trades: Option<&'a [AggTrade]>,
    /// Arms allowed for the symbol this bar (`ScoutRoute::fill_arms`).
    pub fill_arms: &'a BTreeSet<FillArm>,
    /// Mark 1m bar of the same minute and the stop line that will protect a fill (the campaign's
    /// `E_rt`, or the order's E before the first fill), for `ORDER_AMBIGUOUS`.
    pub mark: Option<MarkBar>,
    pub stop_line: Px,
}

/// Result of one bar for one order.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OrderBarOutcome {
    pub order: WorkingOrder,
    pub booked: Option<ShadowFill>,
    /// Every arm's new fill in this bar (booked or not).
    pub arm_fills: Vec<ArmFill>,
    pub ambiguity: Option<Ambiguity>,
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum FillError {
    #[error("bar opening {bar_open:?} was already evaluated (next {next:?})")]
    BarOutOfOrder { bar_open: Ts, next: Ts },
    #[error("bar is not well formed")]
    MalformedBar,
    #[error("fill {qty:?} exceeds the unfilled target {open:?}")]
    ExceedsTarget { qty: Qty, open: Qty },
    #[error("order is FILLED: no further fill (no status regression)")]
    AlreadyFilled,
    #[error("fill belongs to another intent")]
    ForeignFill,
    #[error("different fill content for the same order and native bar close {filled_at:?}")]
    ConflictingFill { filled_at: Ts },
    #[error("a reduce-only exit needs a reduce-only intent")]
    NotReduceOnly,
    #[error(transparent)]
    Contract(#[from] crypto_domain::error::ContractError),
    #[error(transparent)]
    Cost(#[from] CostError),
    #[error(transparent)]
    Num(#[from] NumError),
}

fn build_fill(
    intent_hash: crypto_domain::ids::Digest32,
    qty: Qty,
    px: Px,
    arm: FillArm,
    filled_at: Ts,
    liquidity: Liquidity,
    fees: &ShadowFeeSchedule,
) -> Result<ShadowFill, FillError> {
    Ok(ShadowFill::try_from(ShadowFillFields {
        intent_hash,
        qty,
        px,
        fee: compute_fill_fee(px, qty, liquidity, fees)?,
        arm,
        filled_at,
        late: false,
    })?)
}

fn is_stop_reached(side: Side, stop: Px, mark: &MarkBar) -> bool {
    match side {
        Side::Long => mark.low <= stop,
        Side::Short => mark.high >= stop,
    }
}

/// Whether the order's current price rested through the whole bar and may fill in it.
fn is_fillable(order: &WorkingOrder, bar_open: Ts) -> bool {
    let live = matches!(
        order.state,
        OrderState::Working | OrderState::Partial | OrderState::CancelPending
    );
    let before_close = order
        .closing
        .is_none_or(|closing| bar_open < closing.requested_at);
    live && before_close && order.resting_px.is_some() && order.resting_since <= bar_open
}

/// Arms after the bar; returns the new cumulative fills and whether the queue arm counted.
fn advance_arms(
    order: &WorkingOrder,
    limit: Px,
    facts: &BarFacts<'_>,
    bar_close: Ts,
) -> Result<(crate::arms::ArmCumulative, bool), NumError> {
    let side = order.side();
    let target = order.target;
    let bar = &facts.bar;
    let mut arms = order.arms;
    if is_price_reached(side, limit, bar) {
        arms.tob = target;
    }
    if is_traded_through(side, limit, bar) {
        arms.trade_through = target;
    }
    arms.tob = arms.tob.min(target);
    arms.trade_through = arms.trade_through.min(target);
    let mut queue_valid = false;
    if let (Some(queue), Some(trades)) = (arms.queue, facts.trades)
        && facts.fill_arms.contains(&FillArm::Queue)
        && queue.status == QueueStatus::Active
    {
        let next = advance_queue_arm(
            &queue,
            side,
            limit,
            target,
            bar.open_time,
            bar_close,
            trades,
        )?;
        queue_valid = next.status == QueueStatus::Active;
        arms.queue = Some(next);
    }
    Ok((arms, queue_valid))
}

fn record_arm_deltas(
    before: &crate::arms::ArmCumulative,
    after: &crate::arms::ArmCumulative,
    limit: Px,
    bar_open: Ts,
) -> Result<Vec<ArmFill>, NumError> {
    let mut fills = Vec::new();
    for arm in [FillArm::Tob, FillArm::TradeThrough, FillArm::Queue] {
        let old = before.filled(arm).unwrap_or(Qty(0));
        if let Some(new) = after.filled(arm)
            && new > old
        {
            fills.push(ArmFill {
                arm,
                qty: new.checked_sub(old)?,
                px: limit,
                bar_open,
            });
        }
    }
    Ok(fills)
}

/// Books the bar's fill of a fillable order resting at `limit` into `next` / `outcome`.
fn book_bar(
    order: &WorkingOrder,
    facts: &BarFacts<'_>,
    limit: Px,
    fees: &ShadowFeeSchedule,
    next: &mut WorkingOrder,
    outcome: &mut OrderBarOutcome,
) -> Result<(), FillError> {
    let bar_open = facts.bar.open_time;
    let bar_close = bar_open.checked_add(Dur::MINUTE)?;
    let (arms, queue_valid) = advance_arms(order, limit, facts, bar_close)?;
    outcome.arm_fills = record_arm_deltas(&order.arms, &arms, limit, bar_open)?;
    let queue_filled = arms.queue.map_or(Qty(0), |queue| queue.filled);
    let through = order.through_at_rest || is_traded_through(order.side(), limit, &facts.bar);
    let bound = match (through, queue_valid) {
        (false, _) => order.booked,
        (true, true) => queue_filled,
        (true, false) => order.target,
    };
    let booked = order.booked.max(bound).min(order.target);
    next.through_at_rest = through;
    next.arms = arms;
    next.arm_fills.extend(outcome.arm_fills.iter().copied());
    if booked <= order.booked {
        return Ok(());
    }
    let arm = if queue_valid && queue_filled < order.target {
        FillArm::Queue
    } else {
        FillArm::TradeThrough
    };
    let qty = booked.checked_sub(order.booked)?;
    let fill = build_fill(
        order.intent_hash(),
        qty,
        limit,
        arm,
        bar_close,
        Liquidity::Maker,
        fees,
    )?;
    next.booked = booked;
    next.fills.push(fill);
    outcome.booked = Some(fill);
    let stopped = facts
        .mark
        .is_some_and(|mark| is_stop_reached(order.side(), facts.stop_line, &mark));
    outcome.ambiguity = stopped.then_some(Ambiguity::OrderAmbiguous);
    Ok(())
}

/// Order state after a bar closing at `bar_close`.
fn transition_after_bar(next: &WorkingOrder, bar_close: Ts) -> OrderState {
    match (next.booked == next.target, next.closing) {
        (true, _) => OrderState::Filled,
        (false, Some(closing)) if bar_close >= closing.requested_at => closing.outcome,
        (false, _) if next.booked.0 > 0 && next.state != OrderState::CancelPending => {
            OrderState::Partial
        }
        _ => next.state,
    }
}

/// One closed 1m bar for one order (module doc).
pub fn evaluate_order_bar(
    order: &WorkingOrder,
    facts: &BarFacts<'_>,
    fees: &ShadowFeeSchedule,
) -> Result<OrderBarOutcome, FillError> {
    let bar = &facts.bar;
    if !bar.is_well_formed() {
        return Err(FillError::MalformedBar);
    }
    if bar.open_time < order.next_bar_open {
        return Err(FillError::BarOutOfOrder {
            bar_open: bar.open_time,
            next: order.next_bar_open,
        });
    }
    let bar_close = bar.open_time.checked_add(Dur::MINUTE)?;
    let mut next = order.clone();
    next.next_bar_open = bar_close;
    let mut outcome = OrderBarOutcome {
        order: order.clone(),
        booked: None,
        arm_fills: Vec::new(),
        ambiguity: None,
    };
    if let (true, Some(limit)) = (is_fillable(order, bar.open_time), order.resting_px) {
        book_bar(order, facts, limit, fees, &mut next, &mut outcome)?;
    }
    next.state = transition_after_bar(&next, bar_close);
    outcome.order = next;
    Ok(outcome)
}

impl WorkingOrder {
    /// Adopts a fill reported after cancel / expiry (EXEC-04, T20): booked as inventory, the
    /// terminal state kept; refused after FILLED or beyond the target. The native producer books
    /// one fill per order/bar close. Re-delivery is a no-op before terminal checks; `late` is
    /// arrival metadata, not another economic identity. Changed content for that key is refused.
    pub fn record_late_fill(&self, fill: ShadowFill) -> Result<WorkingOrder, FillError> {
        if fill.intent_hash != self.intent_hash() {
            return Err(FillError::ForeignFill);
        }
        if let Some(recorded) = self
            .fills
            .iter()
            .find(|old| old.filled_at == fill.filled_at)
        {
            let mut original = recorded.into_fields();
            let mut delivered = fill.into_fields();
            original.late = false;
            delivered.late = false;
            return if original == delivered {
                Ok(self.clone())
            } else {
                Err(FillError::ConflictingFill {
                    filled_at: fill.filled_at,
                })
            };
        }
        if self.state == OrderState::Filled {
            return Err(FillError::AlreadyFilled);
        }
        let open = self.target.checked_sub(self.booked)?;
        if fill.qty > open {
            return Err(FillError::ExceedsTarget {
                qty: fill.qty,
                open,
            });
        }
        let mut next = self.clone();
        next.booked = self.booked.checked_add(fill.qty)?;
        next.fills.push(fill);
        if next.booked == next.target {
            next.state = OrderState::Filled;
        } else if !self.is_terminal() && self.state != OrderState::CancelPending {
            next.state = OrderState::Partial;
        }
        Ok(next)
    }
}

/// Reduce-only exit filled as a taker at `bar.open` moved `slip` against the account (module
/// doc). `position_side` is the side of the inventory being reduced; `qty` is the gate-clamped
/// quantity.
pub fn evaluate_exit_fill(
    intent: &OrderIntent,
    position_side: Side,
    qty: Qty,
    bar: &TradeBar,
    slip: Px,
    tick: Px,
    fees: &ShadowFeeSchedule,
) -> Result<ShadowFill, FillError> {
    if !intent.body.reduce_only {
        return Err(FillError::NotReduceOnly);
    }
    if !bar.is_well_formed() {
        return Err(FillError::MalformedBar);
    }
    evaluate_exit_quote(
        intent,
        position_side,
        qty,
        bar.open,
        bar.open_time,
        slip,
        tick,
        fees,
    )
}

/// The same reduce-only taker model at an actual public last-trade quote.
#[allow(clippy::too_many_arguments)]
pub fn evaluate_exit_quote(
    intent: &OrderIntent,
    position_side: Side,
    qty: Qty,
    price: Px,
    at: Ts,
    slip: Px,
    tick: Px,
    fees: &ShadowFeeSchedule,
) -> Result<ShadowFill, FillError> {
    if !intent.body.reduce_only {
        return Err(FillError::NotReduceOnly);
    }
    if price.0 <= 0 {
        return Err(FillError::MalformedBar);
    }
    let direction = TradeDirection::of(position_side, true);
    let px = apply_adverse_slip(price, slip, direction, tick)?;
    build_fill(
        intent.intent_hash,
        qty,
        px,
        FillArm::TradeThrough,
        at,
        Liquidity::Taker,
        fees,
    )
}

impl WorkingOrder {
    /// The domain order record (ARCHITECTURE §2 `ShadowOrder`). `funding` stays 0: funding
    /// settles on campaign inventory (`CampaignLedger::record_funding`), not on an order.
    pub fn build_shadow_order(
        &self,
        counterfactuals: Vec<Counterfactual>,
    ) -> Result<ShadowOrder, crypto_domain::error::ContractError> {
        let mut fees = Money(0);
        for fill in &self.fills {
            fees = fees.checked_add(fill.fee)?;
        }
        let queue_estimate = self.arms.queue.map(|queue| QueueEstimate {
            ahead: Vol(i128::from(queue.ahead.0)),
            provenance: Provenance::DEstimated,
        });
        ShadowOrder::try_from(ShadowOrderFields {
            intent_hash: self.intent.intent_hash,
            approval_id: self.intent.body.approval_id,
            state: self.state,
            limit_policy: Some(self.policy),
            queue_estimate,
            fills: self.fills.clone(),
            fees,
            funding: Money(0),
            counterfactuals,
        })
    }
}
