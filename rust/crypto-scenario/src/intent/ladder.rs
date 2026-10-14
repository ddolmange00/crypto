//! SCOUT ladder (D-53, 정민님 2026-10-13 "무효화선·손절선 제대로 정하고 분할 진입 제대로, 불타기도
//! 물타기도 정해진 시나리오대로"; `session_20261013_pro_pipeline_v60.md` §7-2 분할 진입 row). Pure,
//! deterministic, no IO; the legs are shadow-ledger requests, never exchange orders.
//!
//! [`build_scout_ladder`] turns the one posted SCOUT intent (leg 1, priced by
//! [`super::build_entry_intent`] unchanged) into the planned averaging ladder of `card.scout_ladder`:
//! legs 2..n rest deeper in the card's anchor zone toward the invalidation side. Each leg is its own
//! post-only intent and, in the kernel, its own `CapitalRequest` sized against E for its own share
//! of the SCOUT budget, so the total loss at E stays the SCOUT budget however many legs fill.
//! Adding below the invalidation line or outside the zone stays forbidden (N4).
//!
//! Prices (long; short mirrors on `hi`): origin `o = min(leg1, zone.hi)`, span `o − zone.lo`, leg
//! `k` (k = 1..n−1) at `floor_tick(o − k·span/n)` — the upper, middle and lower part of the zone,
//! the deepest leg still strictly inside it. A leg is dropped (its share is not redistributed, T83)
//! unless it is strictly deeper than the previous kept leg, strictly inside the zone, strictly
//! before the thesis line I, and at least `max(ε, tick)` short of E.
//!
//! Decisions (canon silent):
//! - **No deeper price → today's SCOUT**: when the geometry leaves no valid deeper leg (leg 1 already
//!   at the zone's far edge, or a zone narrower than the tick grid), the ladder is not formed and
//!   leg 1 keeps the whole SCOUT budget — the 1-leg arm, not a 30 % stub.
//! - **Deeper legs do not peg**: `peg_to_best = false`, `cap_px` = the leg price and the room limit
//!   of leg 1 (T33 post-only at or inside the cap). A pegged deep leg would rest at the best bid
//!   like leg 1.
//! - **Deeper legs rest until the card's TTL** (D-53 body: card invalid · emergency through ·
//!   TRIGGERED · TTL · kill end them; 2026-10-14 pre-shadow review D-2 ⓑ). Leg 1's box (5m × 3)
//!   expired the whole ladder before price reached the deeper part of the zone.
//! - **Spacing origin inside the zone**: leg 1 may rest above `hi` (cap `hi + exec.peg_cap·A_s`);
//!   the deeper legs are spaced from `min(leg1, hi)` so every one of them lies in the zone.
use crypto_domain::num::{E8, Px, Rate, ceil_to_tick, floor_to_tick};
use crypto_domain::scenario::EntryStage;
use crypto_domain::symbol::Side;
use crypto_domain::trigger::EntryIntent;

use crate::cards::policy::ScoutLadder;
use crate::trigger::{CardContext, TriggerError};

/// Share 1 (the whole SCOUT budget) in the `Rate` unit.
const WHOLE: Rate = Rate(E8);

/// One SCOUT leg: index 0 = leg 1 (the existing SCOUT post), its share of the SCOUT budget, its
/// limit and its sealed post-only intent.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ScoutLeg {
    pub index: u8,
    pub weight: Rate,
    pub limit_px: Px,
    pub intent: EntryIntent,
}

/// The SCOUT legs of one posted SCOUT intent (module doc). `ladder` is the card's effective ladder
/// (`ScoutLadder::for_alignment` already applied by the caller). A one-leg result carries leg 1
/// unchanged with the whole SCOUT budget.
pub fn build_scout_ladder(
    ctx: &CardContext,
    leg1: &EntryIntent,
    leg1_px: Px,
    emergency_px: Px,
    ladder: &ScoutLadder,
) -> Result<Vec<ScoutLeg>, TriggerError> {
    ladder
        .validate()
        .map_err(|error| TriggerError::Input { rule: error.rule })?;
    let single = || {
        vec![ScoutLeg {
            index: 0,
            weight: WHOLE,
            limit_px: leg1_px,
            intent: leg1.clone(),
        }]
    };
    if leg1.body.stage != EntryStage::Scout || ladder.legs <= 1 {
        return Ok(single());
    }
    let deeper = compute_ladder_prices(ctx, leg1_px, emergency_px, ladder.legs)?;
    if deeper.is_empty() {
        return Ok(single());
    }
    let weights = ladder.weights();
    let mut legs = Vec::with_capacity(deeper.len() + 1);
    legs.push(ScoutLeg {
        index: 0,
        weight: weights[0],
        limit_px: leg1_px,
        intent: leg1.clone(),
    });
    for (index, px) in deeper {
        let mut body = leg1.body.clone();
        body.limit_policy.peg_to_best = false;
        body.limit_policy.cap_px = px;
        body.limit_policy.time_box_end = ctx.ttl_end;
        body.expiry = ctx.ttl_end;
        legs.push(ScoutLeg {
            index,
            weight: weights[usize::from(index)],
            limit_px: px,
            intent: EntryIntent::seal(body)?,
        });
    }
    Ok(legs)
}

/// `(leg index, price)` of the kept deeper legs (module doc rule).
fn compute_ladder_prices(
    ctx: &CardContext,
    leg1_px: Px,
    emergency_px: Px,
    legs: u8,
) -> Result<Vec<(u8, Px)>, TriggerError> {
    let (zone, tick) = (ctx.anchor_zone, ctx.tick);
    let gap = ctx.geometry.eps.max(tick);
    let n = i128::from(legs);
    let side = ctx.side();
    let (origin, far) = match side {
        Side::Long => (leg1_px.min(zone.hi), zone.lo),
        Side::Short => (leg1_px.max(zone.lo), zone.hi),
    };
    let span = match side {
        Side::Long => i128::from(origin.0) - i128::from(far.0),
        Side::Short => i128::from(far.0) - i128::from(origin.0),
    };
    if span <= 0 {
        return Ok(Vec::new());
    }
    let mut kept = Vec::new();
    let mut previous = leg1_px;
    for k in 1..legs {
        let step = span * i128::from(k) / n;
        let raw = match side {
            Side::Long => i128::from(origin.0) - step,
            Side::Short => i128::from(origin.0) + step,
        };
        let raw = Px(i64::try_from(raw).map_err(|_| TriggerError::Input {
            rule: "ladder price fits the price grid",
        })?);
        let px = match side {
            Side::Long => floor_to_tick(raw, tick)?,
            Side::Short => ceil_to_tick(raw, tick)?,
        };
        if is_valid_leg(ctx, px, previous, emergency_px, gap)? {
            kept.push((k, px));
            previous = px;
        }
    }
    Ok(kept)
}

/// Strictly deeper than the previous kept leg, strictly inside the anchor zone, strictly before the
/// thesis line I and at least `gap` short of E (long `px ≥ E + gap`; short mirrored).
fn is_valid_leg(
    ctx: &CardContext,
    px: Px,
    previous: Px,
    emergency_px: Px,
    gap: Px,
) -> Result<bool, TriggerError> {
    let zone = ctx.anchor_zone;
    Ok(match ctx.side() {
        Side::Long => {
            px < previous
                && px > zone.lo
                && px < zone.hi
                && px > ctx.thesis_px
                && px >= emergency_px.checked_add(gap)?
        }
        Side::Short => {
            px > previous
                && px > zone.lo
                && px < zone.hi
                && px < ctx.thesis_px
                && px <= emergency_px.checked_sub(gap)?
        }
    })
}
