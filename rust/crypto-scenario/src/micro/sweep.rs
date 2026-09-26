//! 1m sweep feature read through the trigger grammar (PB-CORE SWEEP_RECLAIM / SWEEP_RETURN; SC-CORE
//! 진입 단계 × 카드 SCOUT SB/RF rows): one definition, the trigger's.
use crypto_domain::bar::BarRef;
use crypto_domain::capability::CapabilityState;
use crypto_domain::level::{ApproachSide, LsmPhase};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{CardKind, CardVariant, EntryStage};
use crypto_domain::time::Tf;
use crypto_domain::trigger::TriggerEventKind;

use super::{FeatureState, MicroError, NotReady};
use crate::trigger::{
    CardContext, EntryRules, FeedSlice, FeedStatus, Qualification, StageInputs, TriggerBar,
    TriggerFeed, qualify_stage,
};

/// A 1m sweep on the card's zone edge: SWEEP_RECLAIM at `lo` (a = ABOVE) or SWEEP_RETURN at `hi`
/// (a = BELOW), on the latest 1m bar.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SweepEvent {
    pub kind: TriggerEventKind,
    pub bar: BarRef,
    pub available_at: Ts,
}

/// The 1m sweep of `ctx`'s episode on the latest of `m1` (visible bars only, oldest first).
/// OHLCV_1M not READY → its not-ready state; no bar → MISSING; the latest bar not closing at
/// `decision_at`'s 1m boundary → STALE. Otherwise `trigger::qualify_stage(SCOUT)` runs on a probe
/// copy of the card — SB-R (a = ABOVE) or RF-R (a = BELOW), phase TESTING, READY but empty 5m /
/// 15m / sTF slices so no other SCOUT event can compete — and its SWEEP hit is the reading.
pub fn evaluate_sweep(
    ctx: &CardContext,
    m1_state: CapabilityState,
    m1: &[TriggerBar],
    decision_at: Ts,
    policy: &EntryRules<'_>,
) -> Result<FeatureState<Option<SweepEvent>>, MicroError> {
    if let Some(state) = NotReady::from_capability(m1_state) {
        return Ok(FeatureState::NotReady(state));
    }
    let Some(latest) = m1.last() else {
        return Ok(FeatureState::NotReady(NotReady::Missing));
    };
    if latest.bar.close_time()? < Tf::M1.bar_open(decision_at)? {
        return Ok(FeatureState::NotReady(NotReady::Stale));
    }
    let mut probe = ctx.clone();
    (probe.kind, probe.variant) = match ctx.approach_side() {
        ApproachSide::Above => (CardKind::SB, CardVariant::SbR),
        ApproachSide::Below => (CardKind::RF, CardVariant::RfR),
    };
    probe.phase = LsmPhase::Testing;
    let empty = FeedSlice {
        status: FeedStatus::Ready,
        bars: &[],
    };
    let inputs = StageInputs {
        decision_at,
        feed: TriggerFeed {
            m1: FeedSlice {
                status: FeedStatus::Ready,
                bars: m1,
            },
            m5: empty,
            m15: empty,
            stf: empty,
            atr_15m_f64: None,
        },
        triggered_by: None,
        level_events: &[],
    };
    let reading = match qualify_stage(&probe, EntryStage::Scout, &inputs, policy)? {
        Qualification::Qualified(hit)
            if matches!(
                hit.event.event,
                TriggerEventKind::SweepReclaim | TriggerEventKind::SweepReturn
            ) =>
        {
            Some(SweepEvent {
                kind: hit.event.event,
                bar: hit.event.bar_ref,
                available_at: hit.event.available_at,
            })
        }
        Qualification::Qualified(_) | Qualification::NotQualified(_) => None,
    };
    Ok(FeatureState::Ready(reading))
}
