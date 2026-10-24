//! Entry intent: one stage's qualifying trigger → a sealed post-only `EntryIntent`, and the order
//! hygiene signals of resting stage orders (STRATEGY §5 SC-CORE 「진입 단계 × 카드」 · 「지정가
//! 정책과 체결 모형」 · 「논지선 I와 비상선 E」 · 「창·결손에서의 진입」 BOOK row · N2 · N13; §9
//! EXEC-00; PLAN I27 C50-07, T33 · T67 · T68 · T69 · T97c). Pure and deterministic. No IO; the
//! intent is a shadow-ledger request, never an exchange order.
//!
//! [`build_entry_intent`] checks, in order: the hit belongs to the card and is not read early;
//! RB-C / SX-C are disabled (D-31); the stage is one of the card's `stages`; SCOUT only while ARMED,
//! CONFIRMATION / CONVICTION only while TRIGGERED (T68: TRIGGERED ends SCOUT); SECONDARY has no
//! SCOUT except the T69 BTC-support exception; one SCOUT per `(card_id, episode_id)`; CONFIRMATION
//! waits until no unfilled SCOUT rests (T68: no 75% at one price); the card TTL and the hit's time
//! box have not ended; the trigger is not consumed. It then prices the stage — long
//! `min(best_bid, cap, p*)` pegged, BOOK MISSING `min(cap, p*)` fixed (short: `max(best_ask, floor,
//! p*_short)` / `max(floor, p*_short)`), cap = `hi + exec.peg_cap·A_s` (SCOUT, CONFIRMATION) or
//! `hi + card.build_zone·A_s` (CONVICTION), short mirrors on `lo` — consumes the trigger and runs the
//! caller's room gate at that exact price: failure is SKIPPED with no other price and no
//! reallocation (T67). T33: every intent is a post-only limit at or inside the retest-band / build
//! zone cap; there is no market or breakout-close price path. D-57 ② (`entry.confirmation_pricing
//! = TOUCH`): CONFIRMATION and CONVICTION rest at the touch at posting (long best_bid, short
//! best_ask, BOOK MISSING one tick inside the last 1m close) with no zone cap; the intent's
//! `touch_peg` tells the shadow order to keep pegging to the touch, and the room gate here (and
//! the kernel's at every re-peg) is the only price bound.
//!
//! [`build_scout_ladder`] (D-53) splits a posted SCOUT into the planned averaging ladder of
//! `card.scout_ladder` (module `ladder`); leg 1 is the intent priced here, unchanged.
//!
//! [`evaluate_triggered_cancels`] (T68), [`evaluate_sweep_deepening`] (T97c) and
//! [`evaluate_retest_failure`] (RB/SX SCOUT cancel "15m 종가 ≤ mid") return [`IntentRevision`]s the
//! caller applies; the E·q recomputation and the gate re-run of a T97 replace belong to
//! `risk_geometry` / `crypto-campaign::sizing`.
//!
//! Decisions (canon silent):
//! - **Stage cap computed here** ([`compute_stage_cap`], public for the book's creation gate) from
//!   the frozen geometry and `exec.peg_cap` / `card.build_zone`, so the cap has one definition.
//!   Both keys are declared once, in `cards::ScenarioPolicy` (`peg_cap_k`, `build_zone_k`), and
//!   reach the intent through the caller's [`EntryRules`].
//! - **Tick alignment**: long cap, p* and limit floor to tick, short ceil (a buy never rounds up, a
//!   sell never rounds down).
//! - **`zone_band` = the card's anchor zone.**
//! - **Expiry** = the hit's time box end capped by the card TTL; RB/SX SCOUT (no box) = the TTL.
//! - **A SKIPPED stage consumes its trigger** (and arms the episode SCOUT): re-polling the same bar
//!   must not retry the stage at another price (T67 · T06).
//! - **T69 recency**: the BTC MAJOR-support HELD must share the card's sTF, be available by the
//!   barrier (PIT) and not predate the alt card's episode start; the caller asserts MAJOR · support
//!   · HELD by passing it.
//! - **Mark through E** is `mark ≤ E` (long) / `mark ≥ E` (short); it cancels before any replace.
//! - **Sweep deepening** requests a replace only when the E input changes: long `min(I, new low)` <
//!   `min(I, low at post)` (short mirror).
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Px, Ts, ceil_to_tick, floor_to_tick};
use crypto_domain::scenario::{CardKind, CardVariant, EntryStage, ScenarioLifecycle};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::Rank;
use crypto_domain::trigger::{EntryIntent, EntryIntentBody, LimitPolicy};
use crypto_map::lsm::geometry::compute_a_multiple;

use crate::cards::policy::EntryPriceRule;

mod ladder;
pub use ladder::{ScoutLeg, build_scout_ladder};

use crate::trigger::{
    CardContext, ConfirmationPricing, Consumption, EntryRules, ScoutKey, TriggerBar, TriggerError,
    TriggerHit, TriggerLedger, validate_entry_rules,
};

/// Top of book at the barrier; `None` in a request = BOOK MISSING.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BestQuote {
    pub bid: Px,
    pub ask: Px,
}

/// BTC MAJOR-support HELD `LevelEvent` offered for the T69 exception.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BtcSupportHeld {
    pub stf: Tf,
    pub available_at: Ts,
}

/// A stage order of the card still resting in the shadow ledger.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OpenStageOrder {
    pub intent_hash: Digest32,
    pub stage: EntryStage,
    /// Some quantity is still unfilled.
    pub unfilled: bool,
    pub posted_at: Ts,
    /// E computed at the post.
    pub emergency_px: Px,
    /// `sweep_low_since_TOUCH` (short: high) that E used.
    pub sweep_extreme: Px,
}

/// One stage request at one barrier.
#[derive(Debug, Clone, Copy)]
pub struct IntentRequest<'a> {
    pub ctx: &'a CardContext,
    pub hit: &'a TriggerHit,
    pub decision_at: Ts,
    pub quote: Option<BestQuote>,
    /// Room-limit price of this stage (`risk_geometry`): long p*, short p*_short.
    pub room_limit_px: Px,
    /// Last 1m close at the decision: the SCOUT · CONFIRMATION cap under
    /// `EntryPriceRule::TriggerClose` (`None` = that rule refuses the stage input).
    pub reference_px: Option<Px>,
    pub open_orders: &'a [OpenStageOrder],
    pub btc_support_held: Option<BtcSupportHeld>,
}

/// Why a stage request produced no order and consumed nothing.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Refusal {
    VariantDisabled,
    StageNotPlanned,
    LifecycleNotEligible,
    /// SECONDARY card without the T69 exception (N13).
    SecondaryNoScout,
    /// SCOUT was already armed in this episode.
    ScoutAlreadyArmed,
    /// An unfilled SCOUT rests: cancel it first (T68).
    UnfilledScoutOpen,
    TtlElapsed,
    TriggerExpired,
    TriggerConsumed,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SkipReason {
    /// The room gate failed at the stage's actual limit price (T67).
    RoomGate,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum StageDecision {
    Post {
        intent: EntryIntent,
        /// Limit price at the post (the room gate passed here).
        limit_px: Px,
    },
    /// The stage is SKIPPED: no price adjustment, no reallocation.
    Skipped {
        stage: EntryStage,
        limit_px: Px,
        reason: SkipReason,
    },
    Refused(Refusal),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum CancelReason {
    /// TRIGGERED cancels the unfilled SCOUT (T68).
    TriggeredCancelsScout,
    /// Mark reached E (T97).
    MarkThroughEmergency,
    /// RB/SX resting SCOUT: a 15m close back to mid.
    RetestFailed,
}

/// Order hygiene request the caller acts on.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IntentRevision {
    Cancel {
        intent_hash: Digest32,
        reason: CancelReason,
    },
    /// T97c: the sweep deepened past what E used — recompute E and q from `sweep_extreme`, re-run the
    /// room gate, then cancel/replace (gate failure → cancel).
    RecomputeEmergency {
        intent_hash: Digest32,
        sweep_extreme: Px,
    },
}

/// Worst allowed price edge of `stage` before p*: long `hi + k·A_s`, short `lo − k·A_s`, with
/// `k = exec.peg_cap` (SCOUT, CONFIRMATION) or `card.build_zone` (CONVICTION); tick-aligned
/// inward (long floor, short ceil).
pub fn compute_stage_cap(
    ctx: &CardContext,
    stage: EntryStage,
    policy: &EntryRules<'_>,
) -> Result<Px, TriggerError> {
    let k = match stage {
        EntryStage::Scout | EntryStage::Confirmation => policy.card.peg_cap_k,
        EntryStage::Conviction => policy.card.build_zone_k,
    };
    let offset = compute_a_multiple(k, ctx.geometry.a_f64)?;
    Ok(match ctx.side() {
        Side::Long => floor_to_tick(ctx.geometry.hi.checked_add(offset)?, ctx.tick)?,
        Side::Short => ceil_to_tick(ctx.geometry.lo.checked_sub(offset)?, ctx.tick)?,
    })
}

/// Decision for one stage request (module doc order). A post or a skip consumes the trigger.
pub fn build_entry_intent(
    req: &IntentRequest<'_>,
    ledger: &mut TriggerLedger,
    room_gate: impl Fn(Px) -> bool,
    policy: &EntryRules<'_>,
) -> Result<StageDecision, TriggerError> {
    validate_entry_rules(policy)?;
    req.ctx.validate()?;
    validate_request(req)?;
    if let Some(refusal) = evaluate_refusal(req, ledger) {
        return Ok(StageDecision::Refused(refusal));
    }
    let (ctx, stage) = (req.ctx, req.hit.stage);
    let touch = is_touch_priced(stage, policy);
    let retrace = is_retrace_priced(stage, policy);
    let cap = match (policy.card.entry_price, stage) {
        _ if touch => compute_touch_px(ctx, req)?,
        // D-96 ⓑ: the qualifying bar's middle; a hit without its bar (the sTF bar left the feed)
        // rests at the zone cap — never at the touch.
        _ if retrace => match req.hit.retrace_px {
            Some(middle) => match ctx.side() {
                Side::Long => floor_to_tick(middle, ctx.tick)?,
                Side::Short => ceil_to_tick(middle, ctx.tick)?,
            },
            None => compute_stage_cap(ctx, stage, policy)?,
        },
        (EntryPriceRule::TriggerClose, EntryStage::Scout | EntryStage::Confirmation) => {
            let reference = req.reference_px.ok_or(TriggerError::Input {
                rule: "TRIGGER_CLOSE entry needs the decision's last 1m close",
            })?;
            match ctx.side() {
                Side::Long => floor_to_tick(reference, ctx.tick)?,
                Side::Short => ceil_to_tick(reference, ctx.tick)?,
            }
        }
        _ => compute_stage_cap(ctx, stage, policy)?,
    };
    let (room_limit, limit_px) = if touch {
        // D-57 ②: the touch itself, no cap and no p* clamp; the room gate below decides.
        (align_room_limit(ctx, req.room_limit_px)?, cap)
    } else {
        compute_limit(ctx, cap, req.room_limit_px, req.quote)?
    };
    match ledger.record_consumption(req.hit, req.decision_at) {
        Consumption::Recorded => {}
        Consumption::AlreadyConsumed => {
            return Ok(StageDecision::Refused(Refusal::TriggerConsumed));
        }
        Consumption::Expired => return Ok(StageDecision::Refused(Refusal::TriggerExpired)),
    }
    if stage == EntryStage::Scout {
        ledger.record_scout_armed(scout_key(ctx));
    }
    // p* only guarantees the target side of E; a limit past the thesis line I would fill only
    // after the zone already failed, so that stage is skipped as a room failure too.
    if !room_gate(limit_px) || !is_before_thesis(ctx, limit_px) {
        return Ok(StageDecision::Skipped {
            stage,
            limit_px,
            reason: SkipReason::RoomGate,
        });
    }
    let expiry = req
        .hit
        .valid_until
        .map_or(ctx.ttl_end, |end| end.min(ctx.ttl_end));
    let body = EntryIntentBody {
        package: ctx.package.clone(),
        card_id: ctx.card_id,
        symbol: ctx.symbol,
        stage,
        side: ctx.side(),
        zone_band: ctx.anchor_zone,
        limit_policy: LimitPolicy {
            side: ctx.side(),
            post_only: true,
            peg_to_best: req.quote.is_some(),
            cap_px: cap,
            room_limit_px: room_limit,
            time_box_end: expiry,
            touch_peg: touch,
        },
        expiry,
    };
    Ok(StageDecision::Post {
        intent: EntryIntent::seal(body)?,
        limit_px,
    })
}

/// D-96 ⓑ: CONFIRMATION and CONVICTION rest at the qualifying bar's middle under
/// `entry.confirmation_pricing = RETRACE`.
fn is_retrace_priced(stage: EntryStage, policy: &EntryRules<'_>) -> bool {
    policy.entry.confirmation_pricing == ConfirmationPricing::Retrace
        && matches!(stage, EntryStage::Confirmation | EntryStage::Conviction)
}

/// D-57 ②: CONFIRMATION and CONVICTION rest at the touch under
/// `entry.confirmation_pricing = TOUCH`; SCOUT keeps its zone price.
fn is_touch_priced(stage: EntryStage, policy: &EntryRules<'_>) -> bool {
    policy.entry.confirmation_pricing == ConfirmationPricing::Touch
        && matches!(stage, EntryStage::Confirmation | EntryStage::Conviction)
}

/// The touch at posting: long best_bid / short best_ask; BOOK MISSING = one tick inside the last 1m
/// close (long `close − tick`, short `close + tick`: a post-only price at the last trade would be
/// read as crossing, `crypto_shadow::limit_policy`). Same rule as
/// `crypto_shadow::limit_policy::WorkingOrder::read_touch_px`, so the post and every re-peg agree.
fn compute_touch_px(ctx: &CardContext, req: &IntentRequest<'_>) -> Result<Px, TriggerError> {
    if let Some(quote) = req.quote {
        return Ok(match ctx.side() {
            Side::Long => quote.bid,
            Side::Short => quote.ask,
        });
    }
    let last = req.reference_px.ok_or(TriggerError::Input {
        rule: "TOUCH entry needs the best quote or the decision's last 1m close",
    })?;
    Ok(match ctx.side() {
        Side::Long => floor_to_tick(last, ctx.tick)?.checked_sub(ctx.tick)?,
        Side::Short => ceil_to_tick(last, ctx.tick)?.checked_add(ctx.tick)?,
    })
}

/// p* aligned inward (long floor, short ceil), as [`compute_limit`] aligns it.
fn align_room_limit(ctx: &CardContext, room_limit_px: Px) -> Result<Px, TriggerError> {
    Ok(match ctx.side() {
        Side::Long => floor_to_tick(room_limit_px, ctx.tick)?,
        Side::Short => ceil_to_tick(room_limit_px, ctx.tick)?,
    })
}

fn validate_request(req: &IntentRequest<'_>) -> Result<(), TriggerError> {
    let rule = |rule| Err(TriggerError::Input { rule });
    if req.hit.event.card_id != req.ctx.card_id {
        return rule("the hit belongs to the card");
    }
    if req.decision_at < req.hit.event.available_at {
        return rule("no trigger is used before its available_at (lookahead)");
    }
    if req
        .quote
        .is_some_and(|quote| quote.bid >= quote.ask || quote.bid.0 <= 0)
    {
        return rule("best quote is 0 < bid < ask");
    }
    Ok(())
}

fn scout_key(ctx: &CardContext) -> ScoutKey {
    ScoutKey {
        card_id: ctx.card_id,
        episode_id: ctx.episode_id,
    }
}

fn evaluate_refusal(req: &IntentRequest<'_>, ledger: &TriggerLedger) -> Option<Refusal> {
    let (ctx, stage, at) = (req.ctx, req.hit.stage, req.decision_at);
    let required = match stage {
        EntryStage::Scout => ScenarioLifecycle::Armed,
        EntryStage::Confirmation | EntryStage::Conviction => ScenarioLifecycle::Triggered,
    };
    let refusal = if matches!(ctx.variant, CardVariant::RbC | CardVariant::SxC) {
        Refusal::VariantDisabled
    } else if !ctx.stages.contains(&stage) {
        Refusal::StageNotPlanned
    } else if ctx.lifecycle != required {
        Refusal::LifecycleNotEligible
    } else if stage == EntryStage::Scout && ctx.rank == Rank::Secondary && !is_t69_exception(req) {
        Refusal::SecondaryNoScout
    } else if stage == EntryStage::Scout && ledger.is_scout_armed(scout_key(ctx)) {
        Refusal::ScoutAlreadyArmed
    } else if stage == EntryStage::Confirmation && has_unfilled_scout(req.open_orders) {
        Refusal::UnfilledScoutOpen
    } else if at >= ctx.ttl_end {
        Refusal::TtlElapsed
    } else if req.hit.valid_until.is_some_and(|end| at >= end) {
        Refusal::TriggerExpired
    } else if ledger.is_consumed(&req.hit.event.consume_key) {
        Refusal::TriggerConsumed
    } else {
        return None;
    };
    Some(refusal)
}

/// T69: a SECONDARY alt SB card may SCOUT after BTC confirmed a MAJOR-support HELD on the same sTF
/// (PIT `available_at ≤ decision_at`, not before the alt episode start — module doc).
fn is_t69_exception(req: &IntentRequest<'_>) -> bool {
    let ctx = req.ctx;
    ctx.symbol != Symbol::BTC
        && ctx.kind == CardKind::SB
        && req.btc_support_held.is_some_and(|held| {
            held.stf == ctx.stf
                && held.available_at <= req.decision_at
                && held.available_at >= ctx.episode_start
        })
}

fn is_before_thesis(ctx: &CardContext, limit: Px) -> bool {
    match ctx.side() {
        Side::Long => limit > ctx.thesis_px,
        Side::Short => limit < ctx.thesis_px,
    }
}

fn has_unfilled_scout(orders: &[OpenStageOrder]) -> bool {
    orders
        .iter()
        .any(|order| order.stage == EntryStage::Scout && order.unfilled)
}

/// `(aligned p*, limit)`: long `floor(min(best_bid, cap, p*))`, BOOK MISSING `floor(min(cap, p*))`;
/// short `ceil(max(best_ask, floor, p*_short))` / `ceil(max(floor, p*_short))`.
fn compute_limit(
    ctx: &CardContext,
    cap: Px,
    room_limit_px: Px,
    quote: Option<BestQuote>,
) -> Result<(Px, Px), TriggerError> {
    Ok(match ctx.side() {
        Side::Long => {
            let room = floor_to_tick(room_limit_px, ctx.tick)?;
            let bound = cap.min(room);
            let limit = quote.map_or(bound, |quote| quote.bid.min(bound));
            (room, floor_to_tick(limit, ctx.tick)?)
        }
        Side::Short => {
            let room = ceil_to_tick(room_limit_px, ctx.tick)?;
            let bound = cap.max(room);
            let limit = quote.map_or(bound, |quote| quote.ask.max(bound));
            (room, ceil_to_tick(limit, ctx.tick)?)
        }
    })
}

/// T68: once the card is TRIGGERED every unfilled SCOUT is cancelled (before CONFIRMATION posts).
pub fn evaluate_triggered_cancels(
    ctx: &CardContext,
    open_orders: &[OpenStageOrder],
) -> Vec<IntentRevision> {
    if ctx.lifecycle != ScenarioLifecycle::Triggered {
        return Vec::new();
    }
    open_orders
        .iter()
        .filter(|order| order.stage == EntryStage::Scout && order.unfilled)
        .map(|order| IntentRevision::Cancel {
            intent_hash: order.intent_hash,
            reason: CancelReason::TriggeredCancelsScout,
        })
        .collect()
}

/// T97c for one unfilled order: mark through E → cancel; else a sweep deeper than the extreme E
/// used (and past I, so E moves) → recompute request.
pub fn evaluate_sweep_deepening(
    ctx: &CardContext,
    order: &OpenStageOrder,
    sweep_extreme: Px,
    mark_px: Px,
) -> Option<IntentRevision> {
    if !order.unfilled {
        return None;
    }
    let (through, deeper) = match ctx.side() {
        Side::Long => (
            mark_px <= order.emergency_px,
            sweep_extreme.min(ctx.thesis_px) < order.sweep_extreme.min(ctx.thesis_px),
        ),
        Side::Short => (
            mark_px >= order.emergency_px,
            sweep_extreme.max(ctx.thesis_px) > order.sweep_extreme.max(ctx.thesis_px),
        ),
    };
    if through {
        Some(IntentRevision::Cancel {
            intent_hash: order.intent_hash,
            reason: CancelReason::MarkThroughEmergency,
        })
    } else if deeper {
        Some(IntentRevision::RecomputeEmergency {
            intent_hash: order.intent_hash,
            sweep_extreme,
        })
    } else {
        None
    }
}

/// RB/SX resting SCOUT: a 15m bar closing after the post back to mid (RB `c ≤ mid`, SX `c ≥ mid`)
/// cancels it.
pub fn evaluate_retest_failure(
    ctx: &CardContext,
    order: &OpenStageOrder,
    m15: &[TriggerBar],
) -> Result<Option<IntentRevision>, TriggerError> {
    let breakout = matches!(ctx.kind, CardKind::RB | CardKind::SX);
    if !breakout || order.stage != EntryStage::Scout || !order.unfilled {
        return Ok(None);
    }
    for item in m15 {
        if item.bar.close_time()? > order.posted_at && ctx.is_back_to_mid(item.bar.close) {
            return Ok(Some(IntentRevision::Cancel {
                intent_hash: order.intent_hash,
                reason: CancelReason::RetestFailed,
            }));
        }
    }
    Ok(None)
}
