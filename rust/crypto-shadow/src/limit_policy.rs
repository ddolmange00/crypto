//! Post-only limit order lifecycle: peg, time box, post-only rejection, cancel/replace (PLAN I31
//! C80-01; STRATEGY §9 EXEC-00 2 단계별 주문 가격·시간 상자 · 3 주문 위생 · EXEC-04 상태기계; §5
//! SC-CORE 「지정가 정책과 체결 모형」 · 「논지선 I와 비상선 E」 cancel/replace; D-31 taker 진입 0;
//! ARCHITECTURE §5-2 진입 지정가 rounding; T97). Pure, integer only. No IO.
//!
//! A [`WorkingOrder`] is opened from an admitted risk-increasing [`OrderIntent`] (effect gate ⑩)
//! and advanced once per step by [`WorkingOrder::evaluate_tick`], first match:
//! 1. terminal or closing → nothing;
//! 2. an upstream cancel (EXEC-00 2 취소 조건 column, [`UpstreamCancel`]) → cancel;
//! 3. kill: authority epoch ≠ the admission epoch or mode not CLEAR → cancel (RISK-06);
//! 4. `now ≥ time_box_end` → expire;
//! 5. mark through E → cancel (T97);
//! 6. sweep deeper than the sweep E was computed from → the campaign recomputes E·q and re-runs the
//!    gate (the `replan` callback, `crypto_campaign::sizing`); refusal → cancel; a new E the
//!    tick's mark already reached → cancel (mark through E, re-checked against the new E);
//!    otherwise replace with the new E, quantity and p* (T97);
//! 7. quote: long `min(best_bid, min(cap, p*))` floor, short `max(best_ask, max(floor, p*_short))`
//!    ceil ([`LimitPolicy::price_bound`]); without a book (or `peg_to_best = false`) the fixed edge
//!    `min(cap, p*)` (EXEC-00 BOOK 결손). A price that would cross is a post-only rejection and the
//!    order re-pegs on the next tick (EXEC-00 3 게시). A `touch_peg` order (D-57 ②) pegs to the
//!    touch itself with no cap / p* bound ([`WorkingOrder::read_touch_px`]); the campaign re-runs
//!    the room gate at that price before every tick and cancels the stage when it fails. Once it
//!    has booked a fill it stops re-pegging and rests at its price until the time box ends.
//!
//! Decisions (canon silent):
//! - Without a book the crossing test reads the last trade: a long post-only limit at or above
//!   the last trade (short: at or below) is treated as rejected — conservative, a maker fill above
//!   the market is not assumed.
//! - A cancel or expiry is `CANCEL_PENDING` until the fill model has evaluated every bar that
//!   opened before the request (EXEC-04 "취소 요청과 체결은 경쟁한다"; fills of those bars stand),
//!   then `CANCELED` / `EXPIRED` ([`crate::fills`]).
//! - A sweep replan never raises the quantity (the approval covers at most its quantity); a
//!   replanned quantity at or below the booked fill cancels the remainder.
//! - `time_box_end` is exclusive: the order may rest while `now < time_box_end`.
//! - The tick is the step (1m barrier) or a between-bar event; a price posted at `now` is
//!   fillable from the first bar opening at or after `now` (a bar whose price changed inside it is
//!   not fillable — [`crate::fills`]).
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

use crypto_domain::authority::AuthorityState;
use crypto_domain::ids::Digest32;
use crypto_domain::num::{NumError, Px, Qty, Ts, ceil_to_tick, floor_to_tick};
use crypto_domain::shadow::{FillArm, OrderIntent, OrderState, ShadowFill};
use crypto_domain::symbol::Side;
use crypto_domain::trigger::LimitPolicy;

use crate::arms::{ArmCumulative, BookSnapshot, FillPolicy, QueueOpenError, open_queue_arm};

/// Reference prices of a tick: a coherent book, or the last trade when BOOK is MISSING.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum QuoteBasis<'a> {
    Book(&'a BookSnapshot),
    LastTrade(Px),
}

/// Cancel conditions decided upstream (EXEC-00 2 취소 조건 column · EXEC-04 EXIT 내부 순서).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum UpstreamCancel {
    StfRisk,
    PairTriggered,
    Ttl,
    MacroWindow,
    /// RB/SX: 15m close ≤ mid.
    CloseAtOrBelowMid,
    /// RB/SX: sTF BREAK_FAIL / HELD.
    BreakFailOrHeld,
    /// Stage room re-check failed.
    StageRecheckFailed,
    /// PYRAMID condition lost (MGMT-03).
    PyramidCondition,
    /// Thesis EXIT: increases are cancelled first (EXEC-04, T99).
    Exit,
    /// TRIGGERED: the unfilled SCOUT is cancelled, CONFIRMATION alone is posted (T68).
    Triggered,
    /// One-way account (SC-CORE 「위·아래 레벨 동시 ARMED」, D-27): the symbol already holds booked
    /// inventory on the other side. The first fill occupied it, so this side's resting increase is
    /// cancelled before it can book opposite inventory.
    OppositeInventory,
}

/// Why an order was cancelled.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum CancelCause {
    Upstream(UpstreamCancel),
    Kill,
    /// T97: mark traded through E.
    MarkThroughEmergency,
    /// T97: the recomputed E·q failed the gate.
    SweepGateFailed,
    /// The replanned quantity does not exceed the booked fill.
    ReplanBelowFilled,
}

/// The campaign's recomputation after a deeper sweep (sizing + gate, T97).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SweepReplan {
    pub emergency_px: Px,
    pub qty: Qty,
    pub room_limit_px: Px,
}

/// Inputs of one tick.
#[derive(Debug, Clone, Copy)]
pub struct LimitTick<'a> {
    pub now: Ts,
    pub tick: Px,
    pub quote: QuoteBasis<'a>,
    pub authority: &'a AuthorityState,
    /// Adverse mark extreme since the previous tick (long: low, short: high).
    pub mark_extreme: Option<Px>,
    /// Adverse last-trade extreme since posting (long: lowest low, short: highest high).
    pub sweep_extreme: Option<Px>,
    pub cancel: Option<UpstreamCancel>,
    /// Arms allowed for the symbol (`crypto_scenario::micro::ScoutRoute::fill_arms`).
    pub fill_arms: &'a BTreeSet<FillArm>,
}

/// What a tick did.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LimitAction {
    Keep,
    Post {
        px: Px,
    },
    Requote {
        from: Px,
        to: Px,
    },
    /// The quote would cross: nothing rests, re-peg next tick.
    PostOnlyRejected {
        px: Px,
    },
    /// T97 cancel/replace; `px = None` when the new quote was rejected as crossing.
    ReplaceOnSweep {
        emergency_px: Px,
        qty: Qty,
        px: Option<Px>,
    },
    Cancel(CancelCause),
    Expire,
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum LimitError {
    #[error("a working order needs a risk-increasing intent with a post-only limit policy (D-31)")]
    NotPostOnlyIncrease,
    #[error("book is not coherent")]
    IncoherentBook,
    /// D-57 ②: a touch re-peg stays within the approved quantity and above the booked fill.
    #[error("a quantity replace must stay within the approved quantity and above the booked fill")]
    TargetNotResizable,
    #[error(transparent)]
    Num(#[from] NumError),
}

/// Pending end of an order (cancel or expiry awaiting the fill race).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Closing {
    pub requested_at: Ts,
    /// `Canceled` or `Expired`.
    pub outcome: OrderState,
}

/// One arm's fill in one bar (booked or not), for counterfactual attribution.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArmFill {
    pub arm: FillArm,
    pub qty: Qty,
    pub px: Px,
    pub bar_open: Ts,
}

/// A post-only risk-increasing order in the shadow (module doc).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WorkingOrder {
    pub(crate) intent: OrderIntent,
    pub(crate) kill_epoch: u64,
    pub(crate) policy: LimitPolicy,
    pub(crate) emergency_px: Px,
    pub(crate) sweep_basis: Px,
    pub(crate) target: Qty,
    pub(crate) state: OrderState,
    pub(crate) resting_px: Option<Px>,
    pub(crate) resting_since: Ts,
    /// A bar traded through the current resting price (reset on every post / re-quote).
    pub(crate) through_at_rest: bool,
    pub(crate) closing: Option<Closing>,
    pub(crate) next_bar_open: Ts,
    pub(crate) arms: ArmCumulative,
    pub(crate) booked: Qty,
    pub(crate) fills: Vec<ShadowFill>,
    pub(crate) arm_fills: Vec<ArmFill>,
}

/// Next order and the action of one tick.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LimitStep {
    pub order: WorkingOrder,
    pub action: LimitAction,
}

enum Quote {
    Rest(Px),
    Crossing(Px),
}

impl WorkingOrder {
    /// Losing BOOK or individual TRADE continuity invalidates this resting generation.
    /// Recovery cannot invent a new ahead position at an unchanged resting price.
    pub fn invalidate_queue(&mut self) {
        if let Some(queue) = self.arms.queue.as_mut() {
            queue.status = crate::arms::QueueStatus::Broken;
        }
    }
    /// Opens an admitted increase: `kill_epoch` is the approval's epoch, `emergency_px` and
    /// `sweep_basis` the E the order was sized with and the sweep extreme it came from.
    pub fn open(
        intent: OrderIntent,
        kill_epoch: u64,
        emergency_px: Px,
        sweep_basis: Px,
    ) -> Result<WorkingOrder, LimitError> {
        let policy = match intent.body.limit_policy {
            Some(policy) if policy.post_only && !intent.body.reduce_only => policy,
            _ => return Err(LimitError::NotPostOnlyIncrease),
        };
        let created_at = intent.body.created_at;
        let target = intent.body.qty;
        Ok(WorkingOrder {
            intent,
            kill_epoch,
            policy,
            emergency_px,
            sweep_basis,
            target,
            state: OrderState::Approved,
            resting_px: None,
            resting_since: created_at,
            through_at_rest: false,
            closing: None,
            next_bar_open: created_at,
            arms: ArmCumulative::EMPTY,
            booked: Qty(0),
            fills: Vec::new(),
            arm_fills: Vec::new(),
        })
    }

    /// Kill epoch of the approval the order was admitted under.
    pub fn kill_epoch(&self) -> u64 {
        self.kill_epoch
    }

    pub fn intent(&self) -> &OrderIntent {
        &self.intent
    }
    pub fn intent_hash(&self) -> Digest32 {
        self.intent.intent_hash
    }
    pub fn side(&self) -> Side {
        self.intent.body.side
    }
    pub fn state(&self) -> OrderState {
        self.state
    }
    pub fn resting_px(&self) -> Option<Px> {
        self.resting_px
    }
    pub fn resting_since(&self) -> Ts {
        self.resting_since
    }
    pub fn emergency_px(&self) -> Px {
        self.emergency_px
    }
    pub fn target(&self) -> Qty {
        self.target
    }
    pub fn booked(&self) -> Qty {
        self.booked
    }
    pub fn fills(&self) -> &[ShadowFill] {
        &self.fills
    }
    pub fn arm_fills(&self) -> &[ArmFill] {
        &self.arm_fills
    }
    pub fn arms(&self) -> &ArmCumulative {
        &self.arms
    }
    pub fn closing(&self) -> Option<Closing> {
        self.closing
    }
    pub fn limit_policy(&self) -> &LimitPolicy {
        &self.policy
    }

    /// `true` for FILLED, CANCELED, EXPIRED.
    pub fn is_terminal(&self) -> bool {
        matches!(
            self.state,
            OrderState::Filled | OrderState::Canceled | OrderState::Expired
        )
    }

    /// Advances the order by one tick (module doc order). `replan` is called only on a deeper
    /// sweep; `None` = the gate refused the recomputed E·q.
    pub fn evaluate_tick(
        &self,
        tick: &LimitTick<'_>,
        replan: impl FnOnce(Px) -> Option<SweepReplan>,
        fill_policy: &FillPolicy,
    ) -> Result<LimitStep, LimitError> {
        if self.is_terminal() || self.closing.is_some() {
            return Ok(self.step(LimitAction::Keep));
        }
        if let Some(cause) = tick.cancel {
            return Ok(self.close(tick.now, LimitAction::Cancel(CancelCause::Upstream(cause))));
        }
        let authority = tick.authority;
        if authority.kill_epoch != self.kill_epoch || !authority.mode.allows_new_risk() {
            return Ok(self.close(tick.now, LimitAction::Cancel(CancelCause::Kill)));
        }
        if tick.now >= self.policy.time_box_end {
            return Ok(self.close(tick.now, LimitAction::Expire));
        }
        if tick
            .mark_extreme
            .is_some_and(|mark| self.is_beyond(mark, self.emergency_px, true))
        {
            let action = LimitAction::Cancel(CancelCause::MarkThroughEmergency);
            return Ok(self.close(tick.now, action));
        }
        if let Some(sweep) = tick
            .sweep_extreme
            .filter(|sweep| self.is_beyond(*sweep, self.sweep_basis, false))
        {
            return self.replace_on_sweep(tick, sweep, replan(sweep), fill_policy);
        }
        self.requote(tick, fill_policy)
    }

    /// `px` is beyond `line` on the loss side (long below; `touch` counts the line itself).
    fn is_beyond(&self, px: Px, line: Px, touch: bool) -> bool {
        match (self.side(), touch) {
            (Side::Long, true) => px <= line,
            (Side::Long, false) => px < line,
            (Side::Short, true) => px >= line,
            (Side::Short, false) => px > line,
        }
    }

    fn step(&self, action: LimitAction) -> LimitStep {
        LimitStep {
            order: self.clone(),
            action,
        }
    }

    fn close(&self, now: Ts, action: LimitAction) -> LimitStep {
        let mut order = self.clone();
        let outcome = match action {
            LimitAction::Expire => OrderState::Expired,
            _ => OrderState::Canceled,
        };
        order.state = OrderState::CancelPending;
        order.closing = Some(Closing {
            requested_at: now,
            outcome,
        });
        LimitStep { order, action }
    }

    fn replace_on_sweep(
        &self,
        tick: &LimitTick<'_>,
        sweep: Px,
        replan: Option<SweepReplan>,
        fill_policy: &FillPolicy,
    ) -> Result<LimitStep, LimitError> {
        let Some(replan) = replan else {
            return Ok(self.close(tick.now, LimitAction::Cancel(CancelCause::SweepGateFailed)));
        };
        let qty = replan.qty.min(self.target);
        if qty <= self.booked {
            let action = LimitAction::Cancel(CancelCause::ReplanBelowFilled);
            return Ok(self.close(tick.now, action));
        }
        let mut order = self.clone();
        order.emergency_px = replan.emergency_px;
        order.sweep_basis = sweep;
        order.target = qty;
        order.policy.room_limit_px = replan.room_limit_px;
        if tick
            .mark_extreme
            .is_some_and(|mark| order.is_beyond(mark, order.emergency_px, true))
        {
            let action = LimitAction::Cancel(CancelCause::MarkThroughEmergency);
            return Ok(order.close(tick.now, action));
        }
        let requoted = order.requote(tick, fill_policy)?;
        let px = requoted.order.resting_px;
        Ok(LimitStep {
            order: requoted.order,
            action: LimitAction::ReplaceOnSweep {
                emergency_px: replan.emergency_px,
                qty,
                px,
            },
        })
    }

    /// D-57 ② quantity-only replace of an unfilled touch-pegged order on the same reservation (lead
    /// decision 2026-10-13: total risk fixed at the invalidation line): the target becomes `qty`,
    /// above the booked fill and never above the approved intent quantity — it grows back toward
    /// it when the touch returns (2026-10-14 pre-shadow review E-6; before, it only shrank and a
    /// pullback after a spike filled the reduced quantity). Price, E, time box and intent stay.
    pub fn resize_target(&self, qty: Qty) -> Result<WorkingOrder, LimitError> {
        if qty > self.intent.body.qty || qty <= self.booked || qty.0 <= 0 {
            return Err(LimitError::TargetNotResizable);
        }
        let mut order = self.clone();
        order.target = qty;
        Ok(order)
    }

    /// D-57 ② touch price of a `touch_peg` order at this tick: long best_bid / short best_ask;
    /// without a BOOK one tick inside the last trade (long `last − tick`, short `last + tick`),
    /// so the post-only order rests instead of being read as crossing (module doc decision).
    /// `None` for a zone-capped order. The caller gates this price before the tick.
    /// v61 review #4: once the order has booked a fill its price is frozen (one `u` per layer) —
    /// the touch is its resting price for the rest of the time box, `None` when it rests nowhere.
    pub fn read_touch_px(&self, quote: QuoteBasis<'_>, tick: Px) -> Result<Option<Px>, LimitError> {
        if !self.policy.touch_peg {
            return Ok(None);
        }
        if self.booked.0 > 0 {
            return Ok(self.resting_px);
        }
        if self.state == OrderState::Approved && matches!(quote, QuoteBasis::LastTrade(_)) {
            // v61 review #5: without a BOOK the first post rests at the intent's limit (`cap_px`
            // of a touch intent), the price its sizing `u` and room gate used; later re-pegs sit
            // one tick inside the last trade.
            return Ok(Some(self.policy.cap_px));
        }
        let px = match quote {
            QuoteBasis::Book(book) => {
                let (bid, ask) = book.best_quote().ok_or(LimitError::IncoherentBook)?;
                match self.side() {
                    Side::Long => bid,
                    Side::Short => ask,
                }
            }
            QuoteBasis::LastTrade(last) => match self.side() {
                Side::Long => floor_to_tick(last, tick)?.checked_sub(tick)?,
                Side::Short => ceil_to_tick(last, tick)?.checked_add(tick)?,
            },
        };
        Ok(Some(px))
    }

    fn compute_quote(&self, tick: &LimitTick<'_>) -> Result<Quote, LimitError> {
        let side = self.side();
        if self.policy.touch_peg && self.booked.0 > 0 {
            // v61 review #4: a partly filled touch order keeps its price (the remainder's `u` is
            // the layer's); one that rests nowhere is never re-posted at another price.
            return Ok(match self.resting_px {
                Some(px) => Quote::Rest(px),
                None => Quote::Crossing(self.policy.room_limit_px),
            });
        }
        if let Some(px) = self.read_touch_px(tick.quote, tick.tick)? {
            let crossing = match tick.quote {
                QuoteBasis::Book(book) => {
                    let (bid, ask) = book.best_quote().ok_or(LimitError::IncoherentBook)?;
                    match side {
                        Side::Long => px >= ask,
                        Side::Short => px <= bid,
                    }
                }
                QuoteBasis::LastTrade(last) => match side {
                    Side::Long => px >= last,
                    Side::Short => px <= last,
                },
            };
            return Ok(if crossing || px.0 <= 0 {
                Quote::Crossing(px)
            } else {
                Quote::Rest(px)
            });
        }
        let bound = self.policy.price_bound();
        let aligned = match side {
            Side::Long => floor_to_tick(bound, tick.tick)?,
            Side::Short => ceil_to_tick(bound, tick.tick)?,
        };
        let (px, crossing) = match tick.quote {
            QuoteBasis::Book(book) => {
                let (bid, ask) = book.best_quote().ok_or(LimitError::IncoherentBook)?;
                let px = match (side, self.policy.peg_to_best) {
                    (Side::Long, true) => bid.min(aligned),
                    (Side::Short, true) => ask.max(aligned),
                    (_, false) => aligned,
                };
                let crossing = match side {
                    Side::Long => px >= ask,
                    Side::Short => px <= bid,
                };
                (px, crossing)
            }
            QuoteBasis::LastTrade(last) => {
                let crossing = match side {
                    Side::Long => aligned >= last,
                    Side::Short => aligned <= last,
                };
                (aligned, crossing)
            }
        };
        Ok(if crossing || px.0 <= 0 {
            Quote::Crossing(px)
        } else {
            Quote::Rest(px)
        })
    }

    fn requote(
        &self,
        tick: &LimitTick<'_>,
        fill_policy: &FillPolicy,
    ) -> Result<LimitStep, LimitError> {
        let mut order = self.clone();
        let px = match self.compute_quote(tick)? {
            Quote::Crossing(px) => {
                order.resting_px = None;
                order.state = if self.booked.0 > 0 {
                    OrderState::Partial
                } else {
                    OrderState::SubmitPending
                };
                return Ok(LimitStep {
                    order,
                    action: LimitAction::PostOnlyRejected { px },
                });
            }
            Quote::Rest(px) => px,
        };
        let action = match self.resting_px {
            Some(from) if from == px => return Ok(self.step(LimitAction::Keep)),
            Some(from) => LimitAction::Requote { from, to: px },
            None => LimitAction::Post { px },
        };
        order.resting_px = Some(px);
        order.resting_since = tick.now;
        order.through_at_rest = false;
        order.state = if self.booked.0 > 0 {
            OrderState::Partial
        } else {
            OrderState::Working
        };
        order.arms.queue = self.open_queue_at(px, tick, fill_policy)?;
        Ok(LimitStep { order, action })
    }

    /// Queue arm at the new price: only with a coherent book and the arm allowed; an unknown
    /// queue (beyond the visible depth) leaves the arm closed.
    fn open_queue_at(
        &self,
        px: Px,
        tick: &LimitTick<'_>,
        fill_policy: &FillPolicy,
    ) -> Result<Option<crate::arms::QueueArm>, LimitError> {
        let QuoteBasis::Book(book) = tick.quote else {
            return Ok(None);
        };
        if !tick.fill_arms.contains(&FillArm::Queue) {
            return Ok(None);
        }
        let filled = self.arms.queue.map_or(Qty(0), |queue| queue.filled);
        match open_queue_arm(self.side(), px, book, filled, fill_policy) {
            Ok(queue) => Ok(Some(queue)),
            Err(QueueOpenError::Num(error)) => Err(LimitError::Num(error)),
            Err(_) => Ok(None),
        }
    }
}
