//! D-53 SCOUT ladder prices and order hygiene (정민님 2026-10-13 "무효화선·손절선 제대로 정하고 분할
//! 진입 제대로, 불타기도 물타기도 정해진 시나리오대로"; `session_20261013_pro_pipeline_v60.md` §7-2):
//! the deeper legs rest strictly inside the anchor zone, before I and short of E; AGAINST and the
//! one-leg arm reproduce today's SCOUT; TRIGGERED and mark-through-E cancel every leg.
mod trigger_fixture;

use crypto_domain::ids::Digest32;
use crypto_domain::num::{E8, Px, Rate};
use crypto_domain::scenario::{CardVariant, EntryStage, ScenarioLifecycle};
use crypto_domain::time::Tf;
use crypto_domain::trend::Alignment;
use crypto_domain::trigger::EntryIntent;
use crypto_scenario::cards::{ScenarioPolicy, ScoutLadder};
use crypto_scenario::intent::{
    BestQuote, CancelReason, IntentRequest, IntentRevision, OpenStageOrder, ScoutLeg,
    StageDecision, build_entry_intent, build_scout_ladder, evaluate_sweep_deepening,
    evaluate_triggered_cancels,
};
use crypto_scenario::trigger::{CardContext, TriggerHit, TriggerLedger};
use trigger_fixture::*;

/// Long leg 1 at the bid 100.8 inside the fixture zone `[100, 101]` (cap 101.3, p* 101.5).
fn long_leg1(ctx: &CardContext) -> Fallible<(EntryIntent, Px)> {
    let hit = sb_scout_hit(ctx)?;
    post(ctx, &hit, p("101.5"), ("100.8", "100.81"))
}

/// Short leg 1 at the ask 100.8 (RF card, p*_short 99.5).
fn short_leg1(ctx: &CardContext) -> Fallible<(EntryIntent, Px)> {
    let m1 = series(
        Tf::M1,
        62,
        &[
            ("100.8", "101.6", "100.7", "101.2"),
            ("101.2", "101.3", "100.6", "100.7"),
        ],
    )?;
    let m5 = flat(Tf::M5, 55, 1, "100.8")?;
    let m15 = flat(Tf::M15, 45, 1, "100.8")?;
    let hit = expect_hit(scout(ctx, 64, ready(&m1), ready(&m5), ready(&m15)))?;
    post(ctx, &hit, p("99.5"), ("100.79", "100.8"))
}

fn post(
    ctx: &CardContext,
    hit: &TriggerHit,
    room_limit: Px,
    (bid, ask): (&str, &str),
) -> Fallible<(EntryIntent, Px)> {
    let request = IntentRequest {
        ctx,
        hit,
        decision_at: hit.event.available_at,
        quote: Some(BestQuote {
            bid: p(bid),
            ask: p(ask),
        }),
        room_limit_px: room_limit,
        reference_px: None,
        open_orders: &[],
        btc_support_held: None,
    };
    match build_entry_intent(&request, &mut TriggerLedger::default(), |_| true, &policy())? {
        StageDecision::Post { intent, limit_px } => Ok((intent, limit_px)),
        other => Err(format!("expected a SCOUT post, got {other:?}").into()),
    }
}

fn rate(percent: i64) -> Rate {
    Rate(percent * 1_000_000)
}

/// Long: leg 1 = the SCOUT post unchanged; legs 2, 3 at the middle and lower part of the zone
/// (`floor_tick(100.8 − k·0.8/3)`), strictly inside `(100, 101)`, above I 99.5 and E + ε, not
/// pegged, same room limit, resting until the card's TTL (D-2 ⓑ, engine v63: leg 1's SCOUT box
/// no longer ends them); weights 30 / 30 / 40.
#[test]
fn long_ladder_rests_inside_the_zone_above_e() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let (leg1, leg1_px) = long_leg1(&ctx)?;
    assert_eq!(leg1_px, p("100.8"));
    let e = p("99.0");
    let legs = build_scout_ladder(&ctx, &leg1, leg1_px, e, &ScoutLadder::INITIAL)?;
    let prices: Vec<Px> = legs.iter().map(|leg| leg.limit_px).collect();
    assert_eq!(prices, vec![p("100.8"), p("100.53"), p("100.26")]);
    let weights: Vec<Rate> = legs.iter().map(|leg| leg.weight).collect();
    assert_eq!(weights, vec![rate(30), rate(30), rate(40)]);
    assert_eq!(legs[0].intent, leg1);
    for (index, leg) in legs.iter().enumerate().skip(1) {
        assert_eq!(usize::from(leg.index), index);
        assert!(leg.limit_px < legs[index - 1].limit_px);
        assert!(leg.limit_px > ctx.anchor_zone.lo && leg.limit_px < ctx.anchor_zone.hi);
        assert!(leg.limit_px > ctx.thesis_px);
        assert!(leg.limit_px >= Px(e.0 + ctx.geometry.eps.0));
        let policy = leg.intent.body.limit_policy;
        assert!(policy.post_only && !policy.peg_to_best);
        assert_eq!(policy.cap_px, leg.limit_px);
        assert_eq!(policy.price_bound(), leg.limit_px);
        assert_eq!(policy.room_limit_px, leg1.body.limit_policy.room_limit_px);
        assert_eq!(leg.intent.body.expiry, ctx.ttl_end);
        assert_eq!(policy.time_box_end, ctx.ttl_end);
        assert!(leg1.body.limit_policy.time_box_end <= ctx.ttl_end);
        assert_eq!(leg.intent.body.stage, EntryStage::Scout);
        assert_eq!(EntryIntent::seal(leg.intent.body.clone())?, leg.intent);
    }
    let hashes: std::collections::BTreeSet<Digest32> =
        legs.iter().map(|leg| leg.intent.intent_hash).collect();
    assert_eq!(hashes.len(), legs.len(), "every leg is its own intent");
    Ok(())
}

/// Short mirrors on `hi`: legs ascend from 100.8 toward 101, below I 101.5 and E − ε.
#[test]
fn short_ladder_rests_inside_the_zone_below_e() -> TestResult {
    let ctx = card(CardVariant::RfR)?;
    let (leg1, leg1_px) = short_leg1(&ctx)?;
    assert_eq!(leg1_px, p("100.8"));
    let e = p("102.0");
    let legs = build_scout_ladder(&ctx, &leg1, leg1_px, e, &ScoutLadder::INITIAL)?;
    let prices: Vec<Px> = legs.iter().map(|leg| leg.limit_px).collect();
    assert_eq!(prices, vec![p("100.8"), p("100.87"), p("100.94")]);
    for leg in legs.iter().skip(1) {
        assert!(leg.limit_px > ctx.anchor_zone.lo && leg.limit_px < ctx.anchor_zone.hi);
        assert!(leg.limit_px < ctx.thesis_px);
        assert!(leg.limit_px <= Px(e.0 - ctx.geometry.eps.0));
        assert!(!leg.intent.body.limit_policy.peg_to_best);
    }
    Ok(())
}

/// The one-leg arm and AGAINST cards reproduce today's SCOUT exactly: one leg, the whole budget,
/// the posted intent and price unchanged.
#[test]
fn one_leg_arm_and_against_reproduce_the_scout_intent() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let (leg1, leg1_px) = long_leg1(&ctx)?;
    let only = |legs: Vec<ScoutLeg>| -> Fallible<()> {
        assert_eq!(
            legs,
            vec![ScoutLeg {
                index: 0,
                weight: Rate(E8),
                limit_px: leg1_px,
                intent: leg1.clone(),
            }]
        );
        Ok(())
    };
    only(build_scout_ladder(
        &ctx,
        &leg1,
        leg1_px,
        p("99.0"),
        &ScoutLadder::SINGLE,
    )?)?;
    let against = ScoutLadder::INITIAL.for_alignment(Alignment::Against);
    assert_eq!(against, ScoutLadder::SINGLE);
    only(build_scout_ladder(
        &ctx,
        &leg1,
        leg1_px,
        p("99.0"),
        &against,
    )?)?;
    assert_eq!(
        ScoutLadder::INITIAL.for_alignment(Alignment::With),
        ScoutLadder::INITIAL
    );
    // Leg 1 already at the zone's far edge: no deeper price, the SCOUT keeps its whole budget.
    let at_edge = build_scout_ladder(
        &ctx,
        &leg1,
        ctx.anchor_zone.lo,
        p("99.0"),
        &ScoutLadder::INITIAL,
    )?;
    assert_eq!(at_edge.len(), 1);
    assert_eq!(at_edge[0].weight, Rate(E8));
    Ok(())
}

/// A leg is never placed within `max(ε, tick)` of E: with E just under the zone every deeper
/// price is dropped, and the ladder collapses to today's one-leg SCOUT.
#[test]
fn ladder_never_rests_within_the_gap_to_e() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let (leg1, leg1_px) = long_leg1(&ctx)?;
    let e = p("100.2"); // E + ε = 100.7: above both deeper prices.
    let legs = build_scout_ladder(&ctx, &leg1, leg1_px, e, &ScoutLadder::INITIAL)?;
    assert_eq!(legs.len(), 1);
    assert_eq!(legs[0].weight, Rate(E8));
    let e = p("99.8"); // E + ε = 100.3: only the middle leg is far enough.
    let legs = build_scout_ladder(&ctx, &leg1, leg1_px, e, &ScoutLadder::INITIAL)?;
    let kept: Vec<(u8, Px)> = legs.iter().map(|leg| (leg.index, leg.limit_px)).collect();
    assert_eq!(kept, vec![(0, p("100.8")), (1, p("100.53"))]);
    Ok(())
}

fn open_leg(index: u8, emergency: &str) -> OpenStageOrder {
    OpenStageOrder {
        intent_hash: Digest32([index + 1; 32]),
        stage: EntryStage::Scout,
        unfilled: true,
        posted_at: at(79),
        emergency_px: p(emergency),
        sweep_extreme: p("99.8"),
    }
}

/// TRIGGERED cancels every unfilled SCOUT leg (CONFIRMATION takes over, T68); mark through E
/// cancels every leg on its own order.
#[test]
fn triggered_and_mark_through_e_cancel_every_leg() -> TestResult {
    let mut ctx = card(CardVariant::SbR)?;
    let legs = [
        open_leg(0, "99.0"),
        open_leg(1, "99.0"),
        open_leg(2, "99.0"),
    ];
    assert!(evaluate_triggered_cancels(&ctx, &legs).is_empty());
    for leg in &legs {
        assert_eq!(
            evaluate_sweep_deepening(&ctx, leg, p("98.8"), p("99.0")),
            Some(IntentRevision::Cancel {
                intent_hash: leg.intent_hash,
                reason: CancelReason::MarkThroughEmergency,
            })
        );
    }
    ctx.lifecycle = ScenarioLifecycle::Triggered;
    ctx.triggered_at = Some(at(120));
    let cancels = evaluate_triggered_cancels(&ctx, &legs);
    let expected: Vec<IntentRevision> = legs
        .iter()
        .map(|leg| IntentRevision::Cancel {
            intent_hash: leg.intent_hash,
            reason: CancelReason::TriggeredCancelsScout,
        })
        .collect();
    assert_eq!(cancels, expected);
    Ok(())
}

/// `card.scout_ladder`: 50 / 25 / 25 by default from engine v64 (D-90; hashed), 30 / 30 / 40 in
/// the v60..v63 arm and left out of the config hash there, validated (the one-leg arm is hashed).
#[test]
fn scout_ladder_policy_is_validated_and_hashed_only_off_default() -> TestResult {
    let v64 = ScenarioPolicy::v3_initial();
    assert_eq!(v64.scout_ladder, ScoutLadder::V64);
    assert!(v64.validate().is_ok());
    assert!(serde_json::to_string(&v64)?.contains("scout_ladder"));
    let policy = ScenarioPolicy::before_v64();
    assert_eq!(policy.scout_ladder, ScoutLadder::INITIAL);
    assert!(policy.validate().is_ok());
    let text = serde_json::to_string(&policy)?;
    assert!(!text.contains("scout_ladder"));
    let arm = ScenarioPolicy {
        scout_ladder: ScoutLadder::SINGLE,
        ..policy
    };
    assert!(arm.validate().is_ok());
    assert!(serde_json::to_string(&arm)?.contains("scout_ladder"));
    for bad in [
        ScoutLadder {
            legs: 0,
            weights: [Rate(0); 3],
        },
        ScoutLadder {
            legs: 3,
            weights: [rate(30), rate(30), rate(30)],
        },
        ScoutLadder {
            legs: 2,
            weights: [rate(50), rate(40), rate(10)],
        },
        ScoutLadder {
            legs: 4,
            weights: [rate(30), rate(30), rate(40)],
        },
    ] {
        assert!(bad.validate().is_err(), "{bad:?}");
        assert!(
            ScenarioPolicy {
                scout_ladder: bad,
                ..policy
            }
            .validate()
            .is_err()
        );
    }
    Ok(())
}
