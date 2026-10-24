//! CONFIRMATION and CONVICTION qualifiers and the invalidation-first rule (SC-CORE 진입 단계 × 카드
//! CONFIRMATION · CONVICTION rows; 상태 3축 표 TRIGGERED row; T11).
use crypto_domain::bar::Bar;
use crypto_domain::level::{ApproachSide, HeldShape, LevelEvent, LevelEventKind, LsmPhase};
use crypto_domain::num::Px;
use crypto_domain::time::Tf;
use crypto_domain::scenario::{Branch, EntryStage};
use crypto_domain::symbol::Side;
use crypto_domain::trigger::{TriggerEvent, TriggerEventKind};
use crypto_map::lsm::geometry::compute_a_multiple;
use crypto_map::producers::pivots::{ConfirmedPivot, compute_confirmed_pivots};

use super::series::{Lineage, build_trigger_event, compute_time_box_end, wide};
use super::{
    CardContext, EntryRules, FeedStatus, Found, NoTrigger, StageInputs, TriggerBar, TriggerError,
    TriggerHit, input_error,
};

/// CONFIRMATION = the card's TRIGGERED `LevelEvent`: SB · RF on HELD ∨ BREAK_FAIL, RB · SX on
/// ACCEPT. Time box `exec.time_box` 1 sTF bar from the event's `available_at`.
pub(super) fn qualify_confirmation(
    ctx: &CardContext,
    inputs: &StageInputs<'_>,
    policy: &EntryRules<'_>,
) -> Result<Found, TriggerError> {
    let Some(level_event) = inputs.triggered_by else {
        if policy.entry.confirmation_sub_tf {
            return qualify_sub_tf_confirmation(ctx, inputs, policy);
        }
        return Ok(Err(NoTrigger::NotTriggered));
    };
    if level_event.track_id != ctx.track_id || level_event.stf != ctx.stf {
        return Err(input_error(
            "the TRIGGERED event belongs to the card's track and sTF",
        ));
    }
    if level_event.available_at > inputs.decision_at {
        return Err(input_error(
            "no event is read before its available_at (lookahead)",
        ));
    }
    let Some(kind) = map_triggering_event(ctx, level_event) else {
        return Ok(Err(NoTrigger::NotTriggered));
    };
    let lineage = Lineage {
        episode_id: level_event.episode_id,
        touch_id: level_event.touch_id,
    };
    let event = build_trigger_event(
        ctx,
        kind,
        level_event.bar_ref,
        level_event.available_at,
        lineage,
    )?;
    let valid_until = compute_time_box_end(
        ctx.stf,
        level_event.available_at,
        policy.entry.stage_time_box_stf_bars,
    )?;
    // D-96 ⓑ: the sTF bar the TRIGGERED event closed (the confirmation bar).
    let retrace_px = inputs
        .feed
        .stf
        .bars
        .iter()
        .find(|item| item.bar.close_time().ok() == Some(level_event.bar_ref.close_time))
        .map(|item| compute_bar_middle(&item.bar))
        .transpose()?;
    Ok(Ok(TriggerHit {
        stage: EntryStage::Confirmation,
        event,
        valid_until: Some(valid_until),
        degraded: false,
        retrace_px,
    }))
}

/// D-96 ⓐ lower TF of a card sTF: 15m cards read 5m, 1H · 4H cards read 15m.
fn read_sub_tf(stf: Tf) -> Tf {
    if stf == Tf::M15 { Tf::M5 } else { Tf::M15 }
}

/// D-96 ⓐ: a rejection card (SB · RF) in TESTING qualifies CONFIRMATION on its lower TF when two
/// consecutive confirmed lower-TF bars of the episode both close beyond the zone on the entry
/// side (long `c > hi`, short `c < lo`). The event is a fresh hold: the latest two confirmed bars
/// are beyond and the bar before them (inside the episode) is not — one event per excursion, read
/// at the close that completes it (the first pair of the episode was usually long expired by the
/// time CONFIRMATION was the next stage, 2026-10-21 replay). Time box 1 sTF bar from that close.
fn qualify_sub_tf_confirmation(
    ctx: &CardContext,
    inputs: &StageInputs<'_>,
    policy: &EntryRules<'_>,
) -> Result<Found, TriggerError> {
    if ctx.kind.branch() != Branch::Rejection || ctx.phase != LsmPhase::Testing {
        return Ok(Err(NoTrigger::NotTriggered));
    }
    let tf = read_sub_tf(ctx.stf);
    let feed = if tf == Tf::M5 {
        inputs.feed.m5
    } else {
        inputs.feed.m15
    };
    if feed.status == FeedStatus::Missing {
        return Ok(Err(NoTrigger::NotTriggered));
    }
    let beyond = |item: &TriggerBar| match ctx.side() {
        Side::Long => item.bar.close > ctx.geometry.hi,
        Side::Short => item.bar.close < ctx.geometry.lo,
    };
    let mut episode = Vec::new();
    for item in feed.bars {
        if item.available_at > inputs.decision_at {
            break;
        }
        if item.bar.close_time()? > ctx.episode_start {
            episode.push(item);
        }
    }
    let n = episode.len();
    let fresh = n >= 2
        && beyond(episode[n - 2])
        && beyond(episode[n - 1])
        && (n == 2 || !beyond(episode[n - 3]));
    if !fresh {
        return Ok(Err(NoTrigger::NotTriggered));
    }
    let confirm = episode[n - 1];
    let event = build_trigger_event(
        ctx,
        TriggerEventKind::Depart,
        confirm.bar.bar_ref()?,
        confirm.available_at,
        Lineage::read_card(ctx),
    )?;
    let valid_until = compute_time_box_end(
        ctx.stf,
        confirm.available_at,
        policy.entry.stage_time_box_stf_bars,
    )?;
    Ok(Ok(TriggerHit {
        stage: EntryStage::Confirmation,
        event,
        valid_until: Some(valid_until),
        degraded: false,
        retrace_px: Some(compute_bar_middle(&confirm.bar)?),
    }))
}

/// `(high + low) / 2` of a bar, floored to the e8 unit (the intent aligns it to the tick).
fn compute_bar_middle(bar: &Bar) -> Result<Px, TriggerError> {
    let sum = i128::from(bar.high.0) + i128::from(bar.low.0);
    i64::try_from(sum / 2)
        .map(Px)
        .map_err(|_| input_error("bar middle fits Px"))
}

/// Grammar name of a TRIGGERED `LevelEvent` (PB-CORE table): `LEVEL_HELD{REJECT}` → REJECT,
/// `{SWEEP}` → SWEEP_RECLAIM (support) / SWEEP_RETURN (resistance), `{DEPART}` → DEPART;
/// BREAK_FAIL; `ACCEPT(RETEST_HOLD)` → RETEST_HOLD (RB) / RETEST_REJECT (SX, the old support
/// acting as resistance), plain ACCEPT → ACCEPT. Any other event does not trigger the card.
fn map_triggering_event(ctx: &CardContext, event: &LevelEvent) -> Option<TriggerEventKind> {
    use TriggerEventKind as T;
    let above = ctx.approach_side() == ApproachSide::Above;
    match (ctx.kind.branch(), event.kind) {
        (Branch::Rejection, LevelEventKind::LevelHeld) => match event.held_shape? {
            HeldShape::Reject => Some(T::Reject),
            HeldShape::Sweep if above => Some(T::SweepReclaim),
            HeldShape::Sweep => Some(T::SweepReturn),
            HeldShape::Depart => Some(T::Depart),
        },
        (Branch::Rejection, LevelEventKind::BreakFail) => Some(T::BreakFail),
        (Branch::Acceptance, LevelEventKind::Accept) if event.retest_hold && above => {
            Some(T::RetestReject)
        }
        (Branch::Acceptance, LevelEventKind::Accept) if event.retest_hold => Some(T::RetestHold),
        (Branch::Acceptance, LevelEventKind::Accept) => Some(T::Accept),
        _ => None,
    }
}

/// CONVICTION on the latest sTF close: TRIGGERED ∧ a new sTF swing confirmed there with
/// `mgmt.k_trail` bars (long: a pivot low above the previous pivot low and above I; short: a pivot
/// high below the previous pivot high and below I) ∧ that close inside the build zone (long
/// `[hi, hi + card.build_zone·A_s]`, short `[lo − card.build_zone·A_s, lo]`). Time box 1 sTF bar.
pub(super) fn qualify_conviction(
    ctx: &CardContext,
    inputs: &StageInputs<'_>,
    policy: &EntryRules<'_>,
) -> Result<Found, TriggerError> {
    let Some(triggered_at) = ctx.triggered_at else {
        return Ok(Err(NoTrigger::NotTriggered));
    };
    let bars = inputs.feed.stf.bars;
    let Some(confirm) = bars.last() else {
        return Ok(Err(NoTrigger::NoQualifyingEvent));
    };
    if confirm.bar.close_time()? <= triggered_at {
        return Ok(Err(NoTrigger::NoQualifyingEvent));
    }
    let plain: Vec<Bar> = bars.iter().map(|item| item.bar.clone()).collect();
    let k = usize::try_from(policy.entry.k_trail).map_err(|_| input_error("k_trail fits usize"))?;
    if !is_new_trail_swing(ctx, &compute_confirmed_pivots(&plain, k), plain.len(), k) {
        return Ok(Err(NoTrigger::NoQualifyingEvent));
    }
    if !is_in_build_zone(ctx, confirm.bar.close, policy)? {
        return Ok(Err(NoTrigger::NoQualifyingEvent));
    }
    let event = build_trigger_event(
        ctx,
        TriggerEventKind::NewSwingConfirmed,
        confirm.bar.bar_ref()?,
        confirm.available_at,
        Lineage::read_card(ctx),
    )?;
    let valid_until = compute_time_box_end(
        ctx.stf,
        confirm.available_at,
        policy.entry.stage_time_box_stf_bars,
    )?;
    Ok(Ok(TriggerHit {
        stage: EntryStage::Conviction,
        event,
        valid_until: Some(valid_until),
        degraded: false,
        retrace_px: Some(compute_bar_middle(&confirm.bar)?),
    }))
}

/// The pivot confirmed by the last of `len` bars is a higher low (long) / lower high (short)
/// beyond I; without an earlier pivot of that side there is nothing to be higher than.
fn is_new_trail_swing(ctx: &CardContext, pivots: &[ConfirmedPivot], len: usize, k: usize) -> bool {
    let long = ctx.side() == Side::Long;
    let Some(target) = len.checked_sub(k + 1) else {
        return false;
    };
    let mut same_side = pivots.iter().filter(|pivot| pivot.high != long);
    let Some(current) = same_side.clone().find(|pivot| pivot.index == target) else {
        return false;
    };
    let Some(previous) = same_side.rfind(|pivot| pivot.index < target) else {
        return false;
    };
    if long {
        current.price > previous.price && current.price > ctx.thesis_px
    } else {
        current.price < previous.price && current.price < ctx.thesis_px
    }
}

fn is_in_build_zone(
    ctx: &CardContext,
    price: crypto_domain::num::Px,
    policy: &EntryRules<'_>,
) -> Result<bool, TriggerError> {
    let zone = wide(compute_a_multiple(
        policy.card.build_zone_k,
        ctx.geometry.a_f64,
    )?);
    let (p, lo, hi) = (wide(price), wide(ctx.geometry.lo), wide(ctx.geometry.hi));
    Ok(match ctx.side() {
        Side::Long => hi <= p && p <= hi + zone,
        Side::Short => lo - zone <= p && p <= lo,
    })
}

/// sTF events that end a stage's eligibility (stage table 취소 조건): SB · RF, and RB · SX after
/// their ACCEPT (the flipped zone is then defended like a rejection card), stop on RISK
/// (CLOSE_BREAK against) or the pair firing (ACCEPT); RB · SX before ACCEPT stop on HELD,
/// BREAK_FAIL and BREAK_VOID (L13 돌파형 미체결 취소). LEVEL_EXPIRE stops every card (L18).
fn is_entry_invalidator(ctx: &CardContext, kind: LevelEventKind) -> bool {
    use LevelEventKind as K;
    let rejection_like = ctx.kind.branch() == Branch::Rejection || ctx.triggered_at.is_some();
    match kind {
        K::LevelExpire => true,
        K::CloseBreak | K::Accept => rejection_like,
        K::LevelHeld | K::BreakFail | K::BreakVoid => !rejection_like,
        _ => false,
    }
}

/// T11: an invalidating event of the card's track decided on a bar closing no earlier than the
/// trigger bar (the same barrier included) beats the trigger. The event a CONFIRMATION was built
/// from is not its own invalidator.
pub(super) fn is_invalidated_since(
    ctx: &CardContext,
    trigger: &TriggerEvent,
    inputs: &StageInputs<'_>,
) -> bool {
    inputs.level_events.iter().any(|event| {
        event.track_id == ctx.track_id
            && event.available_at <= inputs.decision_at
            && event.bar_ref.close_time >= trigger.bar_ref.close_time
            && inputs.triggered_by != Some(event)
            && is_entry_invalidator(ctx, event.kind)
    })
}
