//! Entry intent and order hygiene (STRATEGY §5 SC-CORE 진입 단계 × 카드 · 지정가 정책 · 논지선 I와
//! 비상선 E · BOOK 결손; PLAN I27 C50-07, T33 · T67 · T68 · T69 · T97c).
mod trigger_fixture;

use std::cell::Cell;

use crypto_domain::ids::{CardId, Digest32};
use crypto_domain::level::LevelEventKind;
use crypto_domain::num::Px;
use crypto_domain::scenario::{CardVariant, EntryStage, ScenarioLifecycle};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::Rank;
use crypto_domain::trigger::EntryIntent;
use crypto_scenario::intent::{
    BestQuote, BtcSupportHeld, CancelReason, IntentRequest, IntentRevision, OpenStageOrder,
    Refusal, SkipReason, StageDecision, build_entry_intent, evaluate_retest_failure,
    evaluate_sweep_deepening, evaluate_triggered_cancels,
};
use crypto_scenario::trigger::{CardContext, TriggerHit, TriggerLedger};
use trigger_fixture::*;

fn request<'a>(
    ctx: &'a CardContext,
    hit: &'a TriggerHit,
    quote: Option<BestQuote>,
) -> IntentRequest<'a> {
    IntentRequest {
        ctx,
        hit,
        decision_at: hit.event.available_at,
        quote,
        room_limit_px: p("101.5"),
        reference_px: None,
        open_orders: &[],
        btc_support_held: None,
    }
}

fn quote(bid: &str, ask: &str) -> Option<BestQuote> {
    Some(BestQuote {
        bid: p(bid),
        ask: p(ask),
    })
}

fn decide(req: &IntentRequest<'_>) -> Fallible<StageDecision> {
    Ok(build_entry_intent(
        req,
        &mut TriggerLedger::default(),
        |_| true,
        &policy(),
    )?)
}

fn expect_post(decision: StageDecision) -> Fallible<(EntryIntent, Px)> {
    match decision {
        StageDecision::Post { intent, limit_px } => Ok((intent, limit_px)),
        other => Err(format!("expected a post, got {other:?}").into()),
    }
}

fn expect_refused(decision: StageDecision) -> Fallible<Refusal> {
    match decision {
        StageDecision::Refused(refusal) => Ok(refusal),
        other => Err(format!("expected a refusal, got {other:?}").into()),
    }
}

fn open_scout(unfilled: bool) -> OpenStageOrder {
    OpenStageOrder {
        intent_hash: Digest32([7; 32]),
        stage: EntryStage::Scout,
        unfilled,
        posted_at: at(79),
        emergency_px: p("99.0"),
        sweep_extreme: p("99.8"),
    }
}

fn triggered(variant: CardVariant) -> Fallible<CardContext> {
    let mut ctx = card(variant)?;
    ctx.lifecycle = ScenarioLifecycle::Triggered;
    ctx.triggered_at = Some(at(120));
    Ok(ctx)
}

fn confirmation_hit(ctx: &CardContext) -> Fallible<TriggerHit> {
    let held = level_event(LevelEventKind::LevelHeld, 60)?;
    expect_hit(qualify(ctx, EntryStage::Confirmation, &with_event(&held)))
}

/// Long SCOUT limit = `min(best_bid, hi + 0.15·A_s, p*)` pegged; BOOK MISSING = `min(cap, p*)`
/// fixed; the intent is post-only, sealed, and expires with the SCOUT time box.
#[test]
fn scout_limit_pegs_inside_cap_and_room_limit() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let hit = sb_scout_hit(&ctx)?;

    let (intent, limit) = expect_post(decide(&request(&ctx, &hit, quote("101.6", "101.61")))?)?;
    assert_eq!(limit, p("101.3")); // cap hi + 0.3
    let body = &intent.body;
    assert_eq!((body.stage, body.side), (EntryStage::Scout, Side::Long));
    assert!(body.limit_policy.post_only && body.limit_policy.peg_to_best);
    assert_eq!(body.limit_policy.cap_px, p("101.3"));
    assert_eq!(body.limit_policy.room_limit_px, p("101.5"));
    assert_eq!(body.expiry, at(85));
    assert_eq!(EntryIntent::seal(body.clone())?, intent);

    let (_, limit) = expect_post(decide(&request(&ctx, &hit, quote("101.2", "101.21")))?)?;
    assert_eq!(limit, p("101.2"));

    let mut tight = request(&ctx, &hit, None);
    tight.room_limit_px = p("101.1");
    let (intent, limit) = expect_post(decide(&tight)?)?;
    assert_eq!(limit, p("101.1"));
    assert!(!intent.body.limit_policy.peg_to_best);
    Ok(())
}

/// Short SCOUT mirrors: `max(best_ask, lo − 0.15·A_s, p*_short)`.
#[test]
fn short_scout_limit_mirrors_the_long_rule() -> TestResult {
    let ctx = card(CardVariant::RfR)?;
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
    let hit = expect_hit(scout(&ctx, 64, ready(&m1), ready(&m5), ready(&m15)))?;
    let mut req = request(&ctx, &hit, quote("99.59", "99.6"));
    req.room_limit_px = p("99.5");
    let (intent, limit) = expect_post(decide(&req)?)?;
    assert_eq!(limit, p("99.7")); // floor lo − 0.3
    assert_eq!(intent.body.side, Side::Short);
    req.quote = quote("100.79", "100.8");
    assert_eq!(expect_post(decide(&req)?)?.1, p("100.8"));
    Ok(())
}

/// T33: after a 15m breakout close at 101.6 the RB SCOUT rests post-only at or below the retest
/// band cap 101.3 even with the bid above it — no market or breakout-close price; RB-C is disabled.
#[test]
fn t33_breakout_scout_never_chases_the_breakout_close() -> TestResult {
    let ctx = card(CardVariant::RbR)?;
    let [m1, m5, m15] = rb_feed_bars()?;
    let hit = expect_hit(scout(&ctx, 79, ready(&m1), ready(&m5), ready(&m15)))?;
    let (intent, limit) = expect_post(decide(&request(&ctx, &hit, quote("101.7", "101.71")))?)?;
    assert_eq!(limit, p("101.3"));
    assert!(limit < p("101.6"));
    assert!(intent.body.limit_policy.post_only);
    assert_eq!(intent.body.expiry, ctx.ttl_end); // rests until TRIGGERED · BREAK_FAIL · TTL

    let mut no_retest = ctx.clone();
    no_retest.variant = CardVariant::RbC;
    let refusal = expect_refused(decide(&request(
        &no_retest,
        &hit,
        quote("101.7", "101.71"),
    ))?)?;
    assert_eq!(refusal, Refusal::VariantDisabled);
    Ok(())
}

/// T67: the CONVICTION room gate runs at the actual limit price; failure = SKIPPED, the trigger is
/// consumed, and a later request cannot retry the stage at another price.
#[test]
fn t67_room_gate_failure_skips_the_stage_without_adjustment() -> TestResult {
    let mut ctx = triggered(CardVariant::SbR)?;
    ctx.triggered_at = Some(at(360));
    let stf = conviction_stf_bars()?;
    let mut stage_feed = feed(ready(&[]), ready(&[]), ready(&[]));
    stage_feed.stf = ready(&stf);
    let hit = expect_hit(qualify(
        &ctx,
        EntryStage::Conviction,
        &inputs(at(480), stage_feed),
    ))?;

    let mut req = request(&ctx, &hit, quote("101.8", "101.81"));
    req.room_limit_px = p("103");
    let mut ledger = TriggerLedger::default();
    let seen = Cell::new(None);
    let gate = |price: Px| {
        seen.set(Some(price));
        false
    };
    let decision = build_entry_intent(&req, &mut ledger, gate, &policy())?;
    assert_eq!(
        decision,
        StageDecision::Skipped {
            stage: EntryStage::Conviction,
            limit_px: p("101.8"),
            reason: SkipReason::RoomGate,
        }
    );
    assert_eq!(seen.get(), Some(p("101.8")));

    req.quote = quote("101.5", "101.51");
    let retry = build_entry_intent(&req, &mut ledger, |_| true, &policy())?;
    assert_eq!(expect_refused(retry)?, Refusal::TriggerConsumed);
    Ok(())
}

/// CONVICTION cap is the build zone edge `hi + 0.5·A_s` (zone arm, D-57 ② off).
#[test]
fn conviction_cap_is_the_build_zone_edge() -> TestResult {
    let mut ctx = triggered(CardVariant::SbR)?;
    ctx.triggered_at = Some(at(360));
    let stf = conviction_stf_bars()?;
    let mut stage_feed = feed(ready(&[]), ready(&[]), ready(&[]));
    stage_feed.stf = ready(&stf);
    let hit = expect_hit(qualify(
        &ctx,
        EntryStage::Conviction,
        &inputs(at(480), stage_feed),
    ))?;
    let mut req = request(&ctx, &hit, quote("102.4", "102.41"));
    req.room_limit_px = p("103");
    let zone = build_entry_intent(&req, &mut TriggerLedger::default(), |_| true, &zone_policy())?;
    let (intent, limit) = expect_post(zone)?;
    assert_eq!(limit, p("102"));
    assert_eq!(intent.body.expiry, at(540));
    assert!(!intent.body.limit_policy.touch_peg);
    Ok(())
}

/// D-57 ②: CONFIRMATION and CONVICTION rest at the touch (long best_bid, short best_ask), above
/// the zone cap / build zone edge, with a touch-pegged policy; BOOK MISSING = one tick inside the
/// last 1m close; the room gate is run at exactly that price and a failure SKIPS the stage.
#[test]
fn d57_confirmation_and_conviction_rest_at_the_touch() -> TestResult {
    let ctx = triggered(CardVariant::SbR)?;
    let hit = confirmation_hit(&ctx)?;
    let mut req = request(&ctx, &hit, quote("102.4", "102.41"));
    req.room_limit_px = p("103");
    let (intent, limit) = expect_post(decide(&req)?)?;
    assert_eq!(limit, p("102.4"), "best bid, above the zone cap 101.3");
    let policy_body = intent.body.limit_policy;
    assert!(policy_body.touch_peg && policy_body.post_only && policy_body.peg_to_best);
    assert_eq!(policy_body.room_limit_px, p("103"));

    let mut no_book = request(&ctx, &hit, None);
    no_book.room_limit_px = p("103");
    no_book.reference_px = Some(p("102.4"));
    let (intent, limit) = expect_post(decide(&no_book)?)?;
    assert_eq!(limit, p("102.39"), "one tick inside the last close");
    assert!(intent.body.limit_policy.touch_peg && !intent.body.limit_policy.peg_to_best);
    no_book.reference_px = None;
    assert!(decide(&no_book).is_err(), "no quote and no close, no touch");

    let seen = Cell::new(None);
    let gate = |price: Px| {
        seen.set(Some(price));
        false
    };
    let skipped = build_entry_intent(&req, &mut TriggerLedger::default(), gate, &policy())?;
    assert_eq!(
        skipped,
        StageDecision::Skipped {
            stage: EntryStage::Confirmation,
            limit_px: p("102.4"),
            reason: SkipReason::RoomGate,
        }
    );
    assert_eq!(seen.get(), Some(p("102.4")));

    let mut conviction_ctx = triggered(CardVariant::SbR)?;
    conviction_ctx.triggered_at = Some(at(360));
    let stf = conviction_stf_bars()?;
    let mut stage_feed = feed(ready(&[]), ready(&[]), ready(&[]));
    stage_feed.stf = ready(&stf);
    let conviction = expect_hit(qualify(
        &conviction_ctx,
        EntryStage::Conviction,
        &inputs(at(480), stage_feed),
    ))?;
    let mut req = request(&conviction_ctx, &conviction, quote("102.4", "102.41"));
    req.room_limit_px = p("103");
    let (_, limit) = expect_post(decide(&req)?)?;
    assert_eq!(limit, p("102.4"), "best bid, above the build zone edge 102");

    let scout_hit = sb_scout_hit(&card(CardVariant::SbR)?)?;
    let scout_ctx = card(CardVariant::SbR)?;
    let (intent, limit) = expect_post(decide(&request(
        &scout_ctx,
        &scout_hit,
        quote("101.6", "101.61"),
    ))?)?;
    assert_eq!(limit, p("101.3"), "SCOUT keeps the zone cap");
    assert!(!intent.body.limit_policy.touch_peg);
    Ok(())
}

/// T68: TRIGGERED cancels the unfilled SCOUT, CONFIRMATION waits until it is gone (no 75% at one
/// price), and SCOUT can no longer be posted.
#[test]
fn t68_triggered_cancels_scout_and_posts_confirmation_only() -> TestResult {
    let ctx = triggered(CardVariant::SbR)?;
    let scout = [open_scout(true)];
    assert_eq!(
        evaluate_triggered_cancels(&ctx, &scout),
        vec![IntentRevision::Cancel {
            intent_hash: Digest32([7; 32]),
            reason: CancelReason::TriggeredCancelsScout,
        }]
    );
    assert!(evaluate_triggered_cancels(&card(CardVariant::SbR)?, &scout).is_empty());

    let hit = confirmation_hit(&ctx)?;
    let mut req = request(&ctx, &hit, quote("101.2", "101.21"));
    req.open_orders = &scout;
    assert_eq!(expect_refused(decide(&req)?)?, Refusal::UnfilledScoutOpen);

    let filled = [open_scout(false)];
    req.open_orders = &filled;
    let (intent, _) = expect_post(decide(&req)?)?;
    assert_eq!(intent.body.stage, EntryStage::Confirmation);

    let scout_hit = sb_scout_hit(&card(CardVariant::SbR)?)?;
    let late_scout = request(&ctx, &scout_hit, quote("101.2", "101.21"));
    assert_eq!(
        expect_refused(decide(&late_scout)?)?,
        Refusal::LifecycleNotEligible
    );
    Ok(())
}

/// T69: a SECONDARY card has no SCOUT, except an alt SB card after BTC confirmed a MAJOR-support
/// HELD on the same sTF, available by the barrier.
#[test]
fn t69_secondary_scout_only_with_the_btc_support_exception() -> TestResult {
    let mut ctx = card(CardVariant::SbR)?;
    ctx.rank = Rank::Secondary;
    let hit = sb_scout_hit(&ctx)?;
    let held = |stf, minute| {
        Some(BtcSupportHeld {
            stf,
            available_at: at(minute),
        })
    };
    let mut req = request(&ctx, &hit, quote("101.2", "101.21"));
    assert_eq!(expect_refused(decide(&req)?)?, Refusal::SecondaryNoScout);

    req.btc_support_held = held(Tf::H1, 65);
    expect_post(decide(&req)?)?;

    for offered in [held(Tf::H4, 65), held(Tf::H1, 75)] {
        req.btc_support_held = offered;
        assert_eq!(expect_refused(decide(&req)?)?, Refusal::SecondaryNoScout);
    }

    let mut btc = ctx.clone();
    btc.symbol = Symbol::BTC;
    let mut btc_req = request(&btc, &hit, quote("101.2", "101.21"));
    btc_req.btc_support_held = held(Tf::H1, 65);
    assert_eq!(
        expect_refused(decide(&btc_req)?)?,
        Refusal::SecondaryNoScout
    );
    Ok(())
}

/// SCOUT is armed once per (card_id, episode_id): a second SCOUT trigger in the episode is refused.
#[test]
fn scout_is_armed_once_per_episode() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let mut ledger = TriggerLedger::default();
    let first = sb_scout_hit(&ctx)?;
    let posted = build_entry_intent(
        &request(&ctx, &first, None),
        &mut ledger,
        |_| true,
        &policy(),
    );
    expect_post(posted?)?;

    let m5 = series(
        Tf::M5,
        110,
        &[
            ("101.5", "101.6", "101.2", "101.4"),
            ("101.4", "102.0", "100.5", "101.8"),
        ],
    )?;
    let m1 = flat(Tf::M1, 115, 5, "101.8")?;
    let m15 = flat(Tf::M15, 90, 1, "101.5")?;
    let second = expect_hit(scout(&ctx, 120, ready(&m1), ready(&m5), ready(&m15)))?;
    assert_ne!(second.event.consume_key, first.event.consume_key);
    let again = build_entry_intent(
        &request(&ctx, &second, None),
        &mut ledger,
        |_| true,
        &policy(),
    );
    assert_eq!(expect_refused(again?)?, Refusal::ScoutAlreadyArmed);
    Ok(())
}

/// The intent never outlives the card TTL.
#[test]
fn expiry_is_capped_by_the_card_ttl() -> TestResult {
    let mut ctx = card(CardVariant::SbR)?;
    ctx.ttl_end = at(80);
    let hit = sb_scout_hit(&ctx)?;
    let (intent, _) = expect_post(decide(&request(&ctx, &hit, None))?)?;
    assert_eq!(intent.body.expiry, at(80));
    assert_eq!(intent.body.limit_policy.time_box_end, at(80));
    Ok(())
}

/// T97c: a sweep deeper than the extreme E used (and past I) asks for E·q recomputation; mark
/// through E cancels first; a sweep that leaves E unchanged or a filled order asks nothing.
#[test]
fn t97c_sweep_deepening_requests_recompute_and_mark_through_e_cancels() -> TestResult {
    let ctx = card(CardVariant::SbR)?; // I = 99.5
    let order = open_scout(true); // E 99.0, sweep low at post 99.8
    assert_eq!(
        evaluate_sweep_deepening(&ctx, &order, p("99.6"), p("99.7")),
        None
    );
    assert_eq!(
        evaluate_sweep_deepening(&ctx, &order, p("99.2"), p("99.3")),
        Some(IntentRevision::RecomputeEmergency {
            intent_hash: order.intent_hash,
            sweep_extreme: p("99.2"),
        })
    );
    assert_eq!(
        evaluate_sweep_deepening(&ctx, &order, p("98.8"), p("99.0")),
        Some(IntentRevision::Cancel {
            intent_hash: order.intent_hash,
            reason: CancelReason::MarkThroughEmergency,
        })
    );
    assert_eq!(
        evaluate_sweep_deepening(&ctx, &open_scout(false), p("98.8"), p("99.0")),
        None
    );
    Ok(())
}

/// RB resting SCOUT: a 15m close back to mid after the post cancels it; bars closed before the
/// post do not.
#[test]
fn rb_resting_scout_cancels_on_a_15m_close_back_to_mid() -> TestResult {
    let ctx = card(CardVariant::RbR)?;
    let order = open_scout(true); // posted 01:19
    let before = [bar(Tf::M15, 60, ("100.9", "101.0", "100.3", "100.4"))?]; // closes 01:15
    assert_eq!(evaluate_retest_failure(&ctx, &order, &before)?, None);
    let after = [bar(Tf::M15, 75, ("101.2", "101.3", "100.3", "100.4"))?]; // closes 01:30
    assert_eq!(
        evaluate_retest_failure(&ctx, &order, &after)?,
        Some(IntentRevision::Cancel {
            intent_hash: order.intent_hash,
            reason: CancelReason::RetestFailed,
        })
    );
    Ok(())
}

/// A hit of another card or read before its available_at is an input error, not a decision.
#[test]
fn foreign_or_early_hit_is_refused_as_input() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let hit = sb_scout_hit(&ctx)?;
    let mut other = ctx.clone();
    other.card_id = CardId(22);
    let foreign = request(&other, &hit, None);
    assert!(
        build_entry_intent(&foreign, &mut TriggerLedger::default(), |_| true, &policy()).is_err()
    );
    let mut early = request(&ctx, &hit, None);
    early.decision_at = at(69);
    assert!(
        build_entry_intent(&early, &mut TriggerLedger::default(), |_| true, &policy()).is_err()
    );
    Ok(())
}

/// Hypothesis row 101 (`exec.entry_price = TRIGGER_CLOSE`): SCOUT · CONFIRMATION rest post-only at
/// the decision's last 1m close bounded by p* (not at the zone edge cap `hi + 0.15·A_s`), and the
/// stage refuses without that close. The canon ZONE_CAP rule ignores the close.
#[test]
fn trigger_close_rule_rests_at_the_decision_close_bounded_by_p_star() -> TestResult {
    use crypto_scenario::cards::policy::EntryPriceRule;
    use crypto_scenario::trigger::EntryRules;
    let base = zone_policy();
    let mut card_policy = *base.card;
    card_policy.entry_price = EntryPriceRule::TriggerClose;
    let rules = EntryRules {
        card: &card_policy,
        ..base
    };
    let decide_with = |req: &IntentRequest<'_>, rules: &EntryRules<'_>| {
        build_entry_intent(req, &mut TriggerLedger::default(), |_| true, rules)
    };
    let ctx = triggered(CardVariant::SbR)?;
    let hit = confirmation_hit(&ctx)?;
    let mut req = request(&ctx, &hit, None);
    req.room_limit_px = p("103.0");
    req.reference_px = Some(p("102.4"));
    let (intent, limit) = expect_post(decide_with(&req, &rules)?)?;
    assert_eq!(limit, p("102.4"), "the close, above the zone cap 101.3");
    assert_eq!(intent.body.limit_policy.cap_px, p("102.4"));
    assert!(intent.body.limit_policy.post_only);
    req.reference_px = Some(p("103.4"));
    let (_, limit) = expect_post(decide_with(&req, &rules)?)?;
    assert_eq!(limit, p("103.0"), "bounded by p*");
    req.reference_px = None;
    assert!(decide_with(&req, &rules).is_err(), "no close, no TRIGGER_CLOSE price");
    req.reference_px = Some(p("102.4"));
    let (_, limit) = expect_post(decide_with(&req, &base)?)?;
    assert_eq!(limit, p("101.3"), "ZONE_CAP keeps the edge cap");
    Ok(())
}
