//! Trigger grammar (STRATEGY §5 PB-CORE 공통 트리거 문법 · SC-CORE 진입 단계 × 카드 · 창·결손에서의
//! 진입; PLAN I27 C50-06, T06 · T10 · T11 · T18 · T95).
mod trigger_fixture;

use crypto_domain::ids::CardId;
use crypto_domain::level::{HeldShape, LevelEvent, LevelEventFields, LevelEventKind, LsmPhase};
use crypto_domain::scenario::{CardVariant, EntryStage, ScenarioLifecycle};
use crypto_domain::time::Tf;
use crypto_domain::trigger::{Ambiguity, TriggerEventKind};
use crypto_scenario::trigger::{
    Consumption, NoTrigger, SameBarReach, StageInputs, TriggerLedger, evaluate_same_bar_order,
};
use trigger_fixture::*;

/// SB-R SCOUT on a 5m R(bar): event REJECT on the 5m bar, available at its close, time box 3 5m
/// bars (exec.time_box), price basis = bar.
#[test]
fn sb_scout_qualifies_on_a_5m_reject_bar() -> TestResult {
    let hit = sb_scout_hit(&card(CardVariant::SbR)?)?;
    assert_eq!(hit.stage, EntryStage::Scout);
    assert_eq!(hit.event.event, TriggerEventKind::Reject);
    assert_eq!(hit.event.trigger_tf, Tf::M5);
    assert_eq!(hit.event.bar_ref.open_time, at(65));
    assert_eq!(hit.event.available_at, at(70));
    assert_eq!(hit.valid_until, Some(at(85)));
    assert_eq!(hit.event.ambiguity, None);
    Ok(())
}

/// SB-R SCOUT on a 1m SWEEP_RECLAIM: 1m low < lo, then a 1m close > lo within 5 1m bars (the sweep
/// bar is bar 1). A reclaim on the 6th bar is too late.
#[test]
fn sweep_reclaim_needs_the_close_back_within_five_1m_bars() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let below = ("100", "100.05", "100", "100"); // closes at lo, low not below it
    let reclaim = ("100", "100.3", "100", "100.2");
    let rows = [
        ("100.4", "100.5", "99.5", "99.8"), // 01:02 sweep, bar 1
        below,                              // 01:03
        below,                              // 01:04
        below,                              // 01:05
    ];
    let m5 = flat(Tf::M5, 60, 1, "99.9")?;
    let m15 = flat(Tf::M15, 45, 1, "100.4")?;

    let mut in_time = series(Tf::M1, 62, &rows)?;
    in_time.push(bar(Tf::M1, 66, reclaim)?); // bar 5
    let hit = expect_hit(scout(&ctx, 67, ready(&in_time), ready(&m5), ready(&m15)))?;
    assert_eq!(hit.event.event, TriggerEventKind::SweepReclaim);
    assert_eq!(hit.event.trigger_tf, Tf::M1);
    assert_eq!(hit.event.bar_ref.open_time, at(66));

    let mut late = series(Tf::M1, 62, &rows)?;
    late.push(bar(Tf::M1, 66, below)?); // bar 5
    late.push(bar(Tf::M1, 67, reclaim)?); // bar 6
    let reason = expect_none(scout(&ctx, 68, ready(&late), ready(&m5), ready(&m15)))?;
    assert_eq!(reason, NoTrigger::NoQualifyingEvent);
    Ok(())
}

/// SB-S SCOUT: BROKEN_PROV and the first 5m close back above lo after the sTF break (RECLAIM).
#[test]
fn sb_spring_scout_qualifies_on_the_first_5m_close_back_above_lo() -> TestResult {
    let mut ctx = card(CardVariant::SbS)?;
    ctx.phase = LsmPhase::BrokenProv;
    ctx.phase_since = at(120);
    let m5 = series(
        Tf::M5,
        115,
        &[
            ("99.6", "99.7", "99.3", "99.4"),   // 01:55, closes the break hour
            ("99.4", "100.0", "99.4", "99.9"),  // 02:00 still ≤ lo
            ("99.9", "100.4", "99.8", "100.3"), // 02:05 back above lo
        ],
    )?;
    let m15 = flat(Tf::M15, 105, 1, "99.4")?;
    let m1 = flat(Tf::M1, 125, 5, "100.3")?;
    let hit = expect_hit(scout(&ctx, 130, ready(&m1), ready(&m5), ready(&m15)))?;
    assert_eq!(hit.event.event, TriggerEventKind::Reclaim);
    assert_eq!(hit.event.bar_ref.open_time, at(125));

    // Same close in TESTING (no break): not a spring.
    ctx.phase = LsmPhase::Testing;
    ctx.phase_since = at(61);
    let reason = expect_none(scout(&ctx, 130, ready(&m1), ready(&m5), ready(&m15)))?;
    assert_eq!(reason, NoTrigger::PhaseNotEligible);
    Ok(())
}

/// RF-R SCOUT mirrors SB: 1m high > hi, then a 1m close < hi (SWEEP_RETURN).
#[test]
fn rf_scout_qualifies_on_a_1m_sweep_return() -> TestResult {
    let ctx = card(CardVariant::RfR)?;
    let m1 = series(
        Tf::M1,
        62,
        &[
            ("100.8", "101.6", "100.7", "101.2"), // sweep above hi
            ("101.2", "101.3", "100.6", "100.7"), // close back < hi
        ],
    )?;
    let m5 = flat(Tf::M5, 55, 1, "100.8")?;
    let m15 = flat(Tf::M15, 45, 1, "100.8")?;
    let hit = expect_hit(scout(&ctx, 64, ready(&m1), ready(&m5), ready(&m15)))?;
    assert_eq!(hit.event.event, TriggerEventKind::SweepReturn);
    Ok(())
}

/// RF-U SCOUT: BROKEN_PROV upward and the first 5m close back below hi.
#[test]
fn rf_upthrust_scout_qualifies_on_the_first_5m_close_back_below_hi() -> TestResult {
    let mut ctx = card(CardVariant::RfU)?;
    ctx.phase = LsmPhase::BrokenProv;
    ctx.phase_since = at(120);
    let m5 = series(
        Tf::M5,
        115,
        &[
            ("101.4", "101.7", "101.3", "101.6"),
            ("101.6", "101.6", "100.7", "100.8"),
        ],
    )?;
    let m15 = flat(Tf::M15, 105, 1, "101.6")?;
    let m1 = flat(Tf::M1, 120, 5, "100.8")?;
    let hit = expect_hit(scout(&ctx, 125, ready(&m1), ready(&m5), ready(&m15)))?;
    assert_eq!(hit.event.event, TriggerEventKind::Reclaim);
    Ok(())
}

/// RB-R SCOUT = 15m CLOSE_BREAK + departure_ok: the event is keyed on the 15m break bar, becomes
/// available when the 3rd consecutive 1m bar wholly above the retest band closes, and rests until
/// TRIGGERED · BREAK_FAIL · TTL (no bar-count box).
#[test]
fn rb_scout_qualifies_on_15m_close_break_and_departure() -> TestResult {
    let ctx = card(CardVariant::RbR)?;
    let [m1, m5, m15] = rb_feed_bars()?;
    let hit = expect_hit(scout(&ctx, 79, ready(&m1), ready(&m5), ready(&m15)))?;
    assert_eq!(hit.event.event, TriggerEventKind::CloseBreak);
    assert_eq!(hit.event.trigger_tf, Tf::M15);
    assert_eq!(hit.event.bar_ref.open_time, at(60));
    assert_eq!(hit.event.available_at, at(79));
    assert_eq!(hit.valid_until, None);
    assert!(!hit.degraded);

    // Only two departure bars so far: no trigger yet.
    let reason = expect_none(scout(&ctx, 78, ready(&m1[..3]), ready(&m5), ready(&m15)))?;
    assert_eq!(reason, NoTrigger::NoQualifyingEvent);
    Ok(())
}

/// A 15m close back to mid before departure completes fails the break (RB SCOUT cancel condition).
#[test]
fn rb_break_fails_on_a_15m_close_back_to_mid_before_departure() -> TestResult {
    let ctx = card(CardVariant::RbR)?;
    let mut m15 = rb_feed_bars()?[2].clone();
    m15.push(bar(Tf::M15, 75, ("101.6", "101.6", "100.3", "100.4"))?); // closes 01:30 ≤ mid
    let mut m1 = flat(Tf::M1, 75, 15, "100.9")?;
    m1.extend(flat(Tf::M1, 90, 3, "101.5")?); // departure completes 01:33
    let m5 = flat(Tf::M5, 85, 1, "101.0")?;
    let reason = expect_none(scout(&ctx, 93, ready(&m1), ready(&m5), ready(&m15)))?;
    assert_eq!(reason, NoTrigger::NoQualifyingEvent);
    Ok(())
}

/// CLOSE_BREAK needs the pre-state: a 15m close beyond hi + ε_trig after a close already beyond
/// it is not a break (PB-CORE "이미 밖에 있던 가격의 가짜 돌파").
#[test]
fn rb_close_break_needs_the_previous_close_inside() -> TestResult {
    let ctx = card(CardVariant::RbR)?;
    let [m1, m5, _] = rb_feed_bars()?;
    let m15 = series(
        Tf::M15,
        45,
        &[
            ("101.4", "101.6", "101.3", "101.5"),
            ("101.5", "101.7", "101.4", "101.6"),
        ],
    )?;
    let reason = expect_none(scout(&ctx, 79, ready(&m1), ready(&m5), ready(&m15)))?;
    assert_eq!(reason, NoTrigger::NoQualifyingEvent);
    Ok(())
}

/// SX-A mirrors RB: 15m close ≤ lo − ε_trig, then 1m bars wholly below lo − band.
#[test]
fn sx_scout_mirrors_the_breakout_rule() -> TestResult {
    let ctx = card(CardVariant::SxA)?;
    let m15 = series(
        Tf::M15,
        45,
        &[
            ("100.3", "100.4", "100.05", "100.1"),
            ("100.1", "100.2", "99.3", "99.4"),
        ],
    )?;
    let m1 = flat(Tf::M1, 75, 3, "99.5")?;
    let m5 = flat(Tf::M5, 70, 1, "99.5")?;
    let hit = expect_hit(scout(&ctx, 78, ready(&m1), ready(&m5), ready(&m15)))?;
    assert_eq!(hit.event.event, TriggerEventKind::CloseBreak);
    assert_eq!(hit.event.available_at, at(78));
    Ok(())
}

/// 15m or 5m GAPPED: no SCOUT at all, the card starts at CONFIRMATION.
#[test]
fn gapped_15m_or_5m_blocks_every_scout() -> TestResult {
    let ctx = card(CardVariant::RbR)?;
    let [m1, m5, m15] = rb_feed_bars()?;
    for feed in [
        feed(ready(&m1), ready(&m5), missing()),
        feed(ready(&m1), missing(), ready(&m15)),
    ] {
        let reason = expect_none(qualify(&ctx, EntryStage::Scout, &inputs(at(79), feed)))?;
        assert_eq!(reason, NoTrigger::ScoutFeedGapped);
    }
    Ok(())
}

/// 1m MISSING: SB SCOUT reads 5m events only (a 1m sweep-reclaim cannot qualify); RB departure
/// falls back to one 5m bar wholly past the band and is tagged degraded.
#[test]
fn missing_1m_degrades_scout_to_5m_events() -> TestResult {
    let sb = card(CardVariant::SbR)?;
    let m5 = flat(Tf::M5, 60, 1, "99.9")?;
    let m15 = flat(Tf::M15, 45, 1, "100.4")?;
    let reason = expect_none(scout(&sb, 67, missing(), ready(&m5), ready(&m15)))?;
    assert_eq!(reason, NoTrigger::NoQualifyingEvent);

    let rb = card(CardVariant::RbR)?;
    let m15 = rb_feed_bars()?[2].clone();
    let m5 = series(Tf::M5, 75, &[("101.5", "101.7", "101.4", "101.6")])?;
    let hit = expect_hit(scout(&rb, 80, missing(), ready(&m5), ready(&m15)))?;
    assert!(hit.degraded);
    assert_eq!(hit.event.available_at, at(80));
    Ok(())
}

/// sTF GAPPED: no new stage (T94).
#[test]
fn gapped_stf_blocks_new_stages() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let m5 = flat(Tf::M5, 60, 1, "101.4")?;
    let m15 = flat(Tf::M15, 45, 1, "101.5")?;
    let mut feed = feed(ready(&[]), ready(&m5), ready(&m15));
    feed.stf = missing();
    let reason = expect_none(qualify(&ctx, EntryStage::Scout, &inputs(at(65), feed)))?;
    assert_eq!(reason, NoTrigger::StfGapped);
    Ok(())
}

/// T95: a GAP_THROUGH episode has no breakout SCOUT.
#[test]
fn gap_through_episode_has_no_breakout_scout() -> TestResult {
    let mut ctx = card(CardVariant::RbR)?;
    ctx.gapped_episode = true;
    let [m1, m5, m15] = rb_feed_bars()?;
    let reason = expect_none(scout(&ctx, 79, ready(&m1), ready(&m5), ready(&m15)))?;
    assert_eq!(reason, NoTrigger::GappedEpisode);
    Ok(())
}

/// Without ATR_15m there is no ε_trig: no RB/SX SCOUT (a missing term is never 0).
#[test]
fn missing_trigger_atr_blocks_breakout_scout() -> TestResult {
    let ctx = card(CardVariant::RbR)?;
    let [m1, m5, m15] = rb_feed_bars()?;
    let mut feed = feed(ready(&m1), ready(&m5), ready(&m15));
    feed.atr_15m_f64 = None;
    let reason = expect_none(qualify(&ctx, EntryStage::Scout, &inputs(at(79), feed)))?;
    assert_eq!(reason, NoTrigger::TriggerAtrMissing);
    Ok(())
}

/// CONFIRMATION = the TRIGGERED LevelEvent: SB on HELD{SWEEP} → SWEEP_RECLAIM on the sTF bar, box
/// 1 sTF bar; RB on ACCEPT(RETEST_HOLD) → RETEST_HOLD; SB does not trigger on ACCEPT.
#[test]
fn confirmation_maps_the_triggered_level_event() -> TestResult {
    let mut ctx = card(CardVariant::SbR)?;
    ctx.lifecycle = ScenarioLifecycle::Triggered;
    let held = LevelEvent::try_from(LevelEventFields {
        held_shape: Some(HeldShape::Sweep),
        ..level_event(LevelEventKind::LevelHeld, 60)?.into_fields()
    })?;
    let hit = expect_hit(qualify(&ctx, EntryStage::Confirmation, &with_event(&held)))?;
    assert_eq!(hit.event.event, TriggerEventKind::SweepReclaim);
    assert_eq!(hit.event.trigger_tf, Tf::H1);
    assert_eq!(hit.valid_until, Some(at(180)));

    let accept = LevelEvent::try_from(LevelEventFields {
        retest_hold: true,
        lsm_row: crypto_domain::level::LsmRow::L11,
        ..level_event(LevelEventKind::Accept, 60)?.into_fields()
    })?;
    let reason = expect_none(qualify(
        &ctx,
        EntryStage::Confirmation,
        &with_event(&accept),
    ))?;
    assert_eq!(reason, NoTrigger::NotTriggered);

    let mut rb = card(CardVariant::RbR)?;
    rb.lifecycle = ScenarioLifecycle::Triggered;
    let hit = expect_hit(qualify(&rb, EntryStage::Confirmation, &with_event(&accept)))?;
    assert_eq!(hit.event.event, TriggerEventKind::RetestHold);
    Ok(())
}

/// CONVICTION: TRIGGERED ∧ new k_trail(2) HL confirmed > I (100.6 > previous pivot low 100.0 and
/// > I 99.5) ∧ confirming close 101.6 in the build zone [101, 102]; box 1 sTF bar.
#[test]
fn conviction_needs_a_new_higher_low_and_price_in_the_build_zone() -> TestResult {
    let mut ctx = card(CardVariant::SbR)?;
    ctx.lifecycle = ScenarioLifecycle::Triggered;
    ctx.triggered_at = Some(at(360));
    let stf = conviction_stf_bars()?;
    let mut feed = feed(ready(&[]), ready(&[]), ready(&[]));
    feed.stf = ready(&stf);
    let hit = expect_hit(qualify(
        &ctx,
        EntryStage::Conviction,
        &inputs(at(480), feed),
    ))?;
    assert_eq!(hit.stage, EntryStage::Conviction);
    assert_eq!(hit.event.event, TriggerEventKind::NewSwingConfirmed);
    assert_eq!(hit.event.bar_ref.open_time, at(420));
    assert_eq!(hit.valid_until, Some(at(540)));

    // The same bars with the confirming close above the build zone: no CONVICTION.
    let mut high = stf.clone();
    high[7] = bar(Tf::H1, 420, ("101.6", "102.6", "101.3", "102.5"))?;
    feed.stf = ready(&high);
    let reason = expect_none(qualify(
        &ctx,
        EntryStage::Conviction,
        &inputs(at(480), feed),
    ))?;
    assert_eq!(reason, NoTrigger::NoQualifyingEvent);

    // A swing confirmed before TRIGGERED is not new.
    ctx.triggered_at = Some(at(480));
    feed.stf = ready(&stf);
    let reason = expect_none(qualify(
        &ctx,
        EntryStage::Conviction,
        &inputs(at(480), feed),
    ))?;
    assert_eq!(reason, NoTrigger::NoQualifyingEvent);
    Ok(())
}

/// T06: evaluating the same bar again is the same event with the same key; consuming it twice is a
/// no-op.
#[test]
fn t06_repeated_polling_of_one_bar_is_a_no_op() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let first = sb_scout_hit(&ctx)?;
    let again = sb_scout_hit(&ctx)?;
    assert_eq!(first, again);
    let mut ledger = TriggerLedger::default();
    assert_eq!(
        ledger.record_consumption(&first, at(70)),
        Consumption::Recorded
    );
    assert_eq!(
        ledger.record_consumption(&again, at(71)),
        Consumption::AlreadyConsumed
    );
    Ok(())
}

/// T18: after a stop the same past trigger reappearing for a replacement card (new card_id, same
/// episode) is the same consume key and cannot be reused; a new bar is a new event.
#[test]
fn t18_a_consumed_trigger_cannot_be_reused_by_a_new_card() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let mut ledger = TriggerLedger::default();
    let used = sb_scout_hit(&ctx)?;
    assert_eq!(
        ledger.record_consumption(&used, at(70)),
        Consumption::Recorded
    );

    let mut replacement = card(CardVariant::SbR)?;
    replacement.card_id = CardId(99);
    let reappeared = sb_scout_hit(&replacement)?;
    assert_eq!(reappeared.event.card_id, CardId(99));
    assert_eq!(reappeared.event.consume_key, used.event.consume_key);
    assert_eq!(
        ledger.record_consumption(&reappeared, at(71)),
        Consumption::AlreadyConsumed
    );
    Ok(())
}

/// An expired time box is not a hit, and the ledger does not consume it.
#[test]
fn expired_trigger_is_not_consumable() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let hit = sb_scout_hit(&ctx)?;
    let mut ledger = TriggerLedger::default();
    assert_eq!(
        ledger.record_consumption(&hit, at(85)),
        Consumption::Expired
    );
    assert!(!ledger.is_consumed(&hit.event.consume_key));
    Ok(())
}

/// T11: the sTF CLOSE_BREAK (RISK) on the same close as a 5m R(bar) beats the trigger.
#[test]
fn t11_invalidation_beats_a_trigger_on_the_same_bar() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let m5 = series(
        Tf::M5,
        110,
        &[
            ("101.5", "101.6", "101.2", "101.4"),
            ("101.4", "102.0", "100.5", "101.8"), // 01:55, closes 02:00
        ],
    )?;
    let m1 = flat(Tf::M1, 115, 5, "101.8")?;
    let m15 = flat(Tf::M15, 90, 1, "101.5")?;
    let risk = [level_event(LevelEventKind::CloseBreak, 60)?]; // 1H bar closing 02:00
    let base = inputs(at(120), feed(ready(&m1), ready(&m5), ready(&m15)));
    let reason = expect_none(qualify(
        &ctx,
        EntryStage::Scout,
        &StageInputs {
            level_events: &risk,
            ..base
        },
    ))?;
    assert_eq!(reason, NoTrigger::Invalidated);
    // Without the invalidation the same bar qualifies.
    expect_hit(qualify(&ctx, EntryStage::Scout, &base))?;
    Ok(())
}

/// T10: fill and stop in one 1m bar → ORDER_AMBIGUOUS, the stop applies to the fill (never
/// filled-and-survived); stop and take-profit → stop, no take-profit; a fill is never credited a
/// same-bar take-profit; a coarser bar fills nothing.
#[test]
fn t10_same_bar_never_assumes_the_favourable_path() -> TestResult {
    let reach = |fill, stop, take_profit| SameBarReach {
        fill,
        stop,
        take_profit,
    };
    let fill_stop = evaluate_same_bar_order(Tf::M1, reach(true, true, false), false);
    assert!(fill_stop.filled && fill_stop.stopped);
    assert_eq!(fill_stop.ambiguity, Some(Ambiguity::OrderAmbiguous));

    let stop_tp = evaluate_same_bar_order(Tf::M1, reach(false, true, true), true);
    assert!(stop_tp.stopped && !stop_tp.take_profit);
    assert_eq!(stop_tp.ambiguity, Some(Ambiguity::OrderAmbiguous));

    let fill_tp = evaluate_same_bar_order(Tf::M1, reach(true, false, true), false);
    assert!(fill_tp.filled && !fill_tp.take_profit);
    assert_eq!(fill_tp.ambiguity, Some(Ambiguity::OrderAmbiguous));

    let single = evaluate_same_bar_order(Tf::M1, reach(true, false, false), false);
    assert!(single.filled && single.ambiguity.is_none());

    let coarse = evaluate_same_bar_order(Tf::M5, reach(true, true, false), false);
    assert!(!coarse.filled && !coarse.stopped);
    Ok(())
}

/// No bar is read before its available_at.
#[test]
fn bars_after_the_decision_barrier_are_refused() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let m5 = flat(Tf::M5, 60, 2, "101.4")?;
    let m15 = flat(Tf::M15, 45, 1, "101.5")?;
    let result = crypto_scenario::trigger::qualify_stage(
        &ctx,
        EntryStage::Scout,
        &inputs(at(69), feed(ready(&[]), ready(&m5), ready(&m15))),
        &policy(),
    );
    assert!(result.is_err());
    Ok(())
}
