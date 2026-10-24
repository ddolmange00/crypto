//! SCOUT qualifiers on trigger-TF bars (SC-CORE 진입 단계 × 카드 SCOUT rows; SC-SB · SC-SX · SC-RB
//! · SC-RF SCOUT rows; PB-CORE REJECT · SWEEP_RECLAIM / SWEEP_RETURN · RECLAIM · CLOSE_BREAK rows).
use crypto_domain::level::{ApproachSide, LsmPhase};
use crypto_domain::num::{Px, Ts};
use crypto_domain::scenario::{CardVariant, EntryStage};
use crypto_domain::time::Tf;
use crypto_domain::trigger::TriggerEventKind;
use crypto_map::lsm::geometry::{PriceRange, compute_a_multiple, is_range_past_retest_band};

use super::series::{
    Lineage, build_trigger_event, compute_time_box_end, compute_trigger_eps, counts_for_episode,
    is_share_at_least, wide,
};
use super::{
    CardContext, EntryRules, FeedStatus, Found, NoTrigger, StageInputs, TriggerBar, TriggerError,
    TriggerFeed, TriggerHit,
};

/// SCOUT of `ctx.variant`. 15m or 5m GAPPED: no SCOUT, the card starts at CONFIRMATION
/// (창·결손에서의 진입).
pub(super) fn qualify_scout(
    ctx: &CardContext,
    inputs: &StageInputs<'_>,
    policy: &EntryRules<'_>,
) -> Result<Found, TriggerError> {
    let feed = &inputs.feed;
    if feed.m5.status == FeedStatus::Missing || feed.m15.status == FeedStatus::Missing {
        return Ok(Err(NoTrigger::ScoutFeedGapped));
    }
    match ctx.variant {
        CardVariant::SbR | CardVariant::SbF | CardVariant::RfR | CardVariant::RfF => {
            qualify_rejection_scout(ctx, feed, policy)
        }
        CardVariant::SbS | CardVariant::RfU => qualify_spring_scout(ctx, feed, policy),
        CardVariant::RbR | CardVariant::SxA => qualify_breakout_scout(ctx, feed, policy),
        CardVariant::RbC | CardVariant::SxC => Ok(Err(NoTrigger::VariantDisabled)),
    }
}

/// SB-R · SB-F · RF-R · RF-F: TESTING ∧ (5m R(bar) ∨ 1m SWEEP_RECLAIM / SWEEP_RETURN). 1m MISSING →
/// 5m only. Both on one barrier: the earlier `available_at`, then REJECT before SWEEP.
fn qualify_rejection_scout(
    ctx: &CardContext,
    feed: &TriggerFeed<'_>,
    policy: &EntryRules<'_>,
) -> Result<Found, TriggerError> {
    if ctx.phase != LsmPhase::Testing {
        return Ok(Err(NoTrigger::PhaseNotEligible));
    }
    let mut candidates: Vec<(&TriggerBar, TriggerEventKind)> = Vec::new();
    if let Some(bar) = find_bar_reject(ctx, feed.m5.bars, policy)? {
        candidates.push((bar, TriggerEventKind::Reject));
    }
    if feed.m1.status == FeedStatus::Ready
        && let Some(bar) = find_sweep_reclaim(ctx, feed.m1.bars, policy)?
    {
        let kind = match ctx.approach_side() {
            ApproachSide::Above => TriggerEventKind::SweepReclaim,
            ApproachSide::Below => TriggerEventKind::SweepReturn,
        };
        candidates.push((bar, kind));
    }
    candidates.sort_by_key(|(bar, kind)| (bar.available_at, *kind));
    let Some(&(bar, kind)) = candidates.first() else {
        return Ok(Err(NoTrigger::NoQualifyingEvent));
    };
    build_timed_scout(ctx, bar, kind, policy).map(Ok)
}

/// SB-S · RF-U: BROKEN_PROV ∧ the first 5m close back across the broken edge after the sTF break
/// (RECLAIM: SB `c > lo` after `c_prev ≤ lo`; RF-U `c < hi` after `c_prev ≥ hi`).
fn qualify_spring_scout(
    ctx: &CardContext,
    feed: &TriggerFeed<'_>,
    policy: &EntryRules<'_>,
) -> Result<Found, TriggerError> {
    if ctx.phase != LsmPhase::BrokenProv {
        return Ok(Err(NoTrigger::PhaseNotEligible));
    }
    let [.., previous, current] = feed.m5.bars else {
        return Ok(Err(NoTrigger::NoQualifyingEvent));
    };
    if current.bar.open_time < ctx.phase_since {
        return Ok(Err(NoTrigger::NoQualifyingEvent));
    }
    let (c, p) = (current.bar.close, previous.bar.close);
    let (lo, hi) = (ctx.geometry.lo, ctx.geometry.hi);
    let reclaimed = match ctx.approach_side() {
        ApproachSide::Above => c > lo && p <= lo,
        ApproachSide::Below => c < hi && p >= hi,
    };
    if !reclaimed {
        return Ok(Err(NoTrigger::NoQualifyingEvent));
    }
    build_timed_scout(ctx, current, TriggerEventKind::Reclaim, policy).map(Ok)
}

/// SB / RF SCOUT hit: time box `exec.time_box` 5m bars from the trigger's `available_at`.
fn build_timed_scout(
    ctx: &CardContext,
    bar: &TriggerBar,
    kind: TriggerEventKind,
    policy: &EntryRules<'_>,
) -> Result<TriggerHit, TriggerError> {
    let event = build_trigger_event(
        ctx,
        kind,
        bar.bar.bar_ref()?,
        bar.available_at,
        Lineage::read_card(ctx),
    )?;
    let valid_until = compute_time_box_end(
        Tf::M5,
        bar.available_at,
        policy.entry.scout_time_box_5m_bars,
    )?;
    Ok(TriggerHit {
        stage: EntryStage::Scout,
        event,
        valid_until: Some(valid_until),
        degraded: false,
        retrace_px: None,
    })
}

/// 5m R(bar) on the latest 5m bar (PB-CORE REJECT shape on the trigger TF): support `low ≤ hi ∧
/// c > hi ∧ (c − low) ≥ shape_k·(high − low)`; resistance mirror.
fn find_bar_reject<'b>(
    ctx: &CardContext,
    bars: &'b [TriggerBar],
    policy: &EntryRules<'_>,
) -> Result<Option<&'b TriggerBar>, TriggerError> {
    let Some(current) = bars.last() else {
        return Ok(None);
    };
    if !counts_for_episode(current, ctx.episode_start)? {
        return Ok(None);
    }
    let bar = &current.bar;
    let (low, high, c) = (wide(bar.low), wide(bar.high), wide(bar.close));
    let (lo, hi) = (wide(ctx.geometry.lo), wide(ctx.geometry.hi));
    let (span, k) = (high - low, policy.lsm.shape_k);
    let reject = match ctx.approach_side() {
        ApproachSide::Above => low <= hi && c > hi && is_share_at_least(c - low, span, k),
        ApproachSide::Below => high >= lo && c < lo && is_share_at_least(high - c, span, k),
    };
    Ok(reject.then_some(current))
}

/// 1m SWEEP_RECLAIM (support: a 1m low < lo, then a 1m close > lo within `trig.sweep_reclaim_bars`
/// bars, the sweep bar being bar 1) on the latest 1m bar, which must be the first close back
/// (it swept itself or the bar before closed ≤ lo). SWEEP_RETURN mirrors on `hi`.
fn find_sweep_reclaim<'b>(
    ctx: &CardContext,
    bars: &'b [TriggerBar],
    policy: &EntryRules<'_>,
) -> Result<Option<&'b TriggerBar>, TriggerError> {
    let Some((current, earlier)) = bars.split_last() else {
        return Ok(None);
    };
    if !counts_for_episode(current, ctx.episode_start)? {
        return Ok(None);
    }
    let window_len = usize::try_from(policy.entry.sweep_reclaim_bars)
        .map_err(|_| super::input_error("sweep window fits usize"))?;
    let start = bars.len().saturating_sub(window_len);
    let mut window = Vec::with_capacity(window_len);
    for item in &bars[start..] {
        if counts_for_episode(item, ctx.episode_start)? {
            window.push(item);
        }
    }
    let previous_close = earlier.last().map(|item| item.bar.close);
    let (lo, hi) = (ctx.geometry.lo, ctx.geometry.hi);
    let bar = &current.bar;
    let reclaimed = match ctx.approach_side() {
        ApproachSide::Above => {
            bar.close > lo
                && window.iter().any(|item| item.bar.low < lo)
                && (bar.low < lo || previous_close.is_some_and(|close| close <= lo))
        }
        ApproachSide::Below => {
            bar.close < hi
                && window.iter().any(|item| item.bar.high > hi)
                && (bar.high > hi || previous_close.is_some_and(|close| close >= hi))
        }
    };
    Ok(reclaimed.then_some(current))
}

/// RB-R · SX-A: sTF ∈ {TESTING, BROKEN_PROV} ∧ 15m close ≥ hi + ε_trig (pre-state: the previous
/// 15m close was not) ∧ `departure_ok` after that break, before any 15m close back to mid. Resting
/// in the retest band until TRIGGERED · BREAK_FAIL · TTL (`valid_until = None`). A GAP_THROUGH
/// episode has no breakout SCOUT (T95).
fn qualify_breakout_scout(
    ctx: &CardContext,
    feed: &TriggerFeed<'_>,
    policy: &EntryRules<'_>,
) -> Result<Found, TriggerError> {
    if !matches!(ctx.phase, LsmPhase::Testing | LsmPhase::BrokenProv) {
        return Ok(Err(NoTrigger::PhaseNotEligible));
    }
    if ctx.gapped_episode {
        return Ok(Err(NoTrigger::GappedEpisode));
    }
    let Some(eps_trig) = compute_trigger_eps(feed.atr_15m_f64, ctx.tick, policy)? else {
        return Ok(Err(NoTrigger::TriggerAtrMissing));
    };
    let departure = DepartureFeed::read(feed, policy);
    let band = compute_a_multiple(policy.lsm.retest_band_k, ctx.geometry.a_f64)?;
    let m15 = feed.m15.bars;
    for index in 1..m15.len() {
        let (previous, broke) = (&m15[index - 1], &m15[index]);
        let is_break = counts_for_episode(broke, ctx.episode_start)?
            && is_beyond_trigger(ctx, broke.bar.close, eps_trig)
            && !is_beyond_trigger(ctx, previous.bar.close, eps_trig);
        if !is_break {
            continue;
        }
        let break_close = broke.bar.close_time()?;
        let Some(departed) = find_departure(ctx, &departure, break_close, band)? else {
            continue;
        };
        if is_break_failed(ctx, &m15[index + 1..], departed.bar.close_time()?)? {
            continue;
        }
        let available_at = broke.available_at.max(departed.available_at);
        let event = build_trigger_event(
            ctx,
            TriggerEventKind::CloseBreak,
            broke.bar.bar_ref()?,
            available_at,
            Lineage::read_card(ctx),
        )?;
        return Ok(Ok(TriggerHit {
            stage: EntryStage::Scout,
            event,
            valid_until: None,
            degraded: departure.degraded,
            retrace_px: None,
        }));
    }
    Ok(Err(NoTrigger::NoQualifyingEvent))
}

/// Trigger-TF CLOSE_BREAK area: a = BELOW `c ≥ hi + ε_trig`; a = ABOVE `c ≤ lo − ε_trig`.
fn is_beyond_trigger(ctx: &CardContext, close: Px, eps_trig: Px) -> bool {
    let (c, eps) = (wide(close), wide(eps_trig));
    match ctx.approach_side() {
        ApproachSide::Below => c >= wide(ctx.geometry.hi) + eps,
        ApproachSide::Above => c <= wide(ctx.geometry.lo) - eps,
    }
}

/// Bars of the `departure_ok` run: `lsm.sep_1m` 1m bars, or `lsm.sep_5m` 5m bars when 1m is
/// MISSING (tagged `degraded`).
struct DepartureFeed<'b> {
    bars: &'b [TriggerBar],
    run: u32,
    degraded: bool,
}

impl<'b> DepartureFeed<'b> {
    fn read(feed: &TriggerFeed<'b>, policy: &EntryRules<'_>) -> DepartureFeed<'b> {
        match feed.m1.status {
            FeedStatus::Ready => DepartureFeed {
                bars: feed.m1.bars,
                run: policy.lsm.sep_1m,
                degraded: false,
            },
            FeedStatus::Missing => DepartureFeed {
                bars: feed.m5.bars,
                run: policy.lsm.sep_5m,
                degraded: true,
            },
        }
    }
}

/// First bar completing `run` consecutive bars wholly past the retest band after the break close
/// (SC-CORE 단계표 note: `departure_ok`).
fn find_departure<'b>(
    ctx: &CardContext,
    departure: &DepartureFeed<'b>,
    break_close: Ts,
    band: Px,
) -> Result<Option<&'b TriggerBar>, TriggerError> {
    let mut count = 0u32;
    for item in departure.bars {
        if item.bar.open_time < break_close {
            continue;
        }
        let range = PriceRange {
            low: item.bar.low,
            high: item.bar.high,
            close: item.bar.close,
        };
        if is_range_past_retest_band(&range, &ctx.geometry, ctx.approach_side(), band) {
            count = count.saturating_add(1);
            if count >= departure.run {
                return Ok(Some(item));
            }
        } else {
            count = 0;
        }
    }
    Ok(None)
}

/// RB/SX SCOUT cancel condition read as the trigger's failure condition: a 15m close back to mid
/// (RB `c ≤ mid`, SX `c ≥ mid`) closing no later than the departure bar (same instant: failure
/// first, T11).
fn is_break_failed(
    ctx: &CardContext,
    later: &[TriggerBar],
    departed_close: Ts,
) -> Result<bool, TriggerError> {
    for item in later {
        if item.bar.close_time()? > departed_close {
            break;
        }
        if ctx.is_back_to_mid(item.bar.close) {
            return Ok(true);
        }
    }
    Ok(false)
}
