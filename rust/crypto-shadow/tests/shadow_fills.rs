//! Limit policy, 3-arm fills, partial fills, the cancel race, costs and counterfactuals (PLAN I31
//! C80-01 · C80-02 · C80-04; STRATEGY §9 EXEC-00 2 · 3 · EXEC-03 · EXEC-04 · ACCOUNT-01; §5 PB-CORE
//! `ORDER_AMBIGUOUS`; T10 T20 T21 T24 T97). Synthetic values, tick 0.01, BTC long unless noted.
#[allow(dead_code)] // shared fixtures; each test file uses a part
mod fixtures;
#[path = "shadow_fills/late_settlement.rs"]
mod late_settlement;
#[path = "shadow_fills/queue_recovery.rs"]
mod queue_recovery;

use std::collections::{BTreeMap, BTreeSet};

use crypto_campaign::approval::SpentIntents;
use crypto_campaign::protection_debt::ProtectionDebtBook;
use crypto_domain::authority::{AuthorityState, KillMode};
use crypto_domain::ids::ApprovalId;
use crypto_domain::num::{E8, Money, Px, Qty, Rate, Ts};
use crypto_domain::shadow::{
    CounterfactualPath, FillArm, OrderState, ShadowFill, ShadowFillFields, StopLine,
};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::trigger::{Ambiguity, LimitPolicy};
use crypto_shadow::arms::{AggTrade, BookSnapshot, FillPolicy, TradeBar};
use crypto_shadow::costs::{Liquidity, ShadowFeeSchedule, TradeDirection, compute_fill_cost};
use crypto_shadow::counterfactual::{CounterfactualInput, evaluate_counterfactuals};
use crypto_shadow::effect_gate::{
    AdmittedEffect, CampaignExposure, EffectContext, EffectOutcome, EffectRequest, effect_gate,
};
use crypto_shadow::fills::{BarFacts, FillError, evaluate_exit_fill, evaluate_order_bar};
use crypto_shadow::limit_policy::{
    CancelCause, LimitAction, LimitStep, LimitTick, QuoteBasis, SweepReplan, UpstreamCancel,
    WorkingOrder,
};
use crypto_shadow::protection::{
    MarkBar, MarkMinute, ProtectionBook, ProtectionInput, ProtectionPolicy, protection_eval,
};
use fixtures::*;

const FEES: ShadowFeeSchedule = ShadowFeeSchedule::INITIAL;

fn never_replan(_: Px) -> Option<SweepReplan> {
    None
}

fn tick<'a>(
    now: Ts,
    quote: QuoteBasis<'a>,
    authority: &'a AuthorityState,
    arms: &'a BTreeSet<FillArm>,
) -> LimitTick<'a> {
    LimitTick {
        now,
        tick: TICK,
        quote,
        authority,
        mark_extreme: None,
        sweep_extreme: None,
        cancel: None,
        fill_arms: arms,
    }
}

/// Long order of 8 (E 98.00 from a sweep at 99.00, cap = p* = 100.30, time box 10 minutes),
/// admitted under kill epoch 2 and created at `at(0)`.
fn long_order(policy: Option<LimitPolicy>) -> Fallible<WorkingOrder> {
    let policy = policy.unwrap_or(limit_policy(Side::Long, px(10_030), px(10_030), at(10)));
    let intent = increase_intent(CAMPAIGN, Side::Long, 8, Some(policy), ApprovalId(9), at(0))?;
    Ok(WorkingOrder::open(intent, 2, px(9_800), px(9_900))?)
}

/// `long_order` posted at `at(0)` on `book` (default bid 100.00 / ask 100.01).
fn posted(book_at: Option<&BookSnapshot>, arms: &BTreeSet<FillArm>) -> Fallible<WorkingOrder> {
    let default = book(&[(10_000, 5)], &[(10_001, 5)]);
    let clear = authority(2, KillMode::Clear)?;
    let quote = QuoteBasis::Book(book_at.unwrap_or(&default));
    let step = long_order(None)?.evaluate_tick(
        &tick(at(0), quote, &clear, arms),
        never_replan,
        &FillPolicy::INITIAL,
    )?;
    assert_eq!(step.action, LimitAction::Post { px: px(10_000) });
    Ok(step.order)
}

fn bar(minute: i64, ohlc: [i64; 4]) -> TradeBar {
    TradeBar {
        open_time: at(minute),
        open: px(ohlc[0]),
        high: px(ohlc[1]),
        low: px(ohlc[2]),
        close: px(ohlc[3]),
    }
}

fn facts<'a>(bar: TradeBar, arms: &'a BTreeSet<FillArm>) -> BarFacts<'a> {
    BarFacts {
        bar,
        trades: None,
        fill_arms: arms,
        mark: None,
        stop_line: px(9_800),
    }
}

#[test]
fn peg_is_bounded_by_cap_and_room_limit_and_a_crossing_quote_repegs_next_tick() -> TestResult {
    let clear = authority(2, KillMode::Clear)?;
    let arms = book_arms();
    // p* 100.305 floors to 100.30 (§5-2 buy limit floor); the cap 100.50 does not bind.
    let room = Px(px(10_030).0 + E8 / 200);
    let order = long_order(Some(limit_policy(Side::Long, px(10_050), room, at(10))))?;
    let high_bid = book(&[(10_040, 5)], &[(10_041, 5)]);
    let low_bid = book(&[(10_020, 5)], &[(10_021, 5)]);
    let run = |order: &WorkingOrder, now, quote| -> Fallible<LimitStep> {
        Ok(order.evaluate_tick(
            &tick(now, quote, &clear, &arms),
            never_replan,
            &FillPolicy::INITIAL,
        )?)
    };
    let posted = run(&order, at(0), QuoteBasis::Book(&high_bid))?;
    assert_eq!(posted.action, LimitAction::Post { px: px(10_030) });
    let requoted = run(&posted.order, at(1), QuoteBasis::Book(&low_bid))?;
    assert_eq!(
        requoted.action,
        LimitAction::Requote {
            from: px(10_030),
            to: px(10_020)
        }
    );
    // BOOK missing: the fixed edge 100.30 is at or above the last trade → post-only rejection …
    let rejected = run(&requoted.order, at(2), QuoteBasis::LastTrade(px(10_025)))?;
    assert_eq!(
        rejected.action,
        LimitAction::PostOnlyRejected { px: px(10_030) }
    );
    assert_eq!(rejected.order.resting_px(), None);
    // … and the next tick re-pegs once the market is above the edge.
    let reposted = run(&rejected.order, at(3), QuoteBasis::LastTrade(px(10_040)))?;
    assert_eq!(reposted.action, LimitAction::Post { px: px(10_030) });

    // Short mirror: max(best_ask, max(floor, p*_short)); p*_short 99.695 ceils to 99.70.
    let short_policy = limit_policy(Side::Short, px(9_950), Px(px(9_970).0 - E8 / 200), at(10));
    let short_intent = increase_intent(
        CAMPAIGN,
        Side::Short,
        8,
        Some(short_policy),
        ApprovalId(9),
        at(0),
    )?;
    let short = WorkingOrder::open(short_intent, 2, px(10_200), px(10_100))?;
    let short_book = book(&[(9_959, 5)], &[(9_960, 5)]);
    let short_posted = run(&short, at(0), QuoteBasis::Book(&short_book))?;
    assert_eq!(short_posted.action, LimitAction::Post { px: px(9_970) });
    Ok(())
}

/// D-57 ②: a touch-pegged order rests at the best bid (short: best ask) above the cap and p*, and
/// re-pegs to it every tick; without a BOOK one tick inside the last trade; a zone-capped order
/// reads no touch.
#[test]
fn touch_peg_rests_at_the_touch_without_the_cap_and_room_bound() -> TestResult {
    let clear = authority(2, KillMode::Clear)?;
    let arms = book_arms();
    let touch = LimitPolicy {
        touch_peg: true,
        ..limit_policy(Side::Long, px(10_030), px(10_030), at(10))
    };
    let order = long_order(Some(touch))?;
    let run = |order: &WorkingOrder, now, quote| -> Fallible<LimitStep> {
        Ok(order.evaluate_tick(
            &tick(now, quote, &clear, &arms),
            never_replan,
            &FillPolicy::INITIAL,
        )?)
    };
    let high_bid = book(&[(10_040, 5)], &[(10_041, 5)]);
    assert_eq!(
        order.read_touch_px(QuoteBasis::Book(&high_bid), TICK)?,
        Some(px(10_040))
    );
    let posted = run(&order, at(0), QuoteBasis::Book(&high_bid))?;
    assert_eq!(posted.action, LimitAction::Post { px: px(10_040) });
    let higher = book(&[(10_060, 5)], &[(10_061, 5)]);
    let requoted = run(&posted.order, at(1), QuoteBasis::Book(&higher))?;
    assert_eq!(
        requoted.action,
        LimitAction::Requote {
            from: px(10_040),
            to: px(10_060)
        }
    );
    let no_book = run(&requoted.order, at(2), QuoteBasis::LastTrade(px(10_070)))?;
    assert_eq!(
        no_book.action,
        LimitAction::Requote {
            from: px(10_060),
            to: px(10_069)
        }
    );
    assert_eq!(
        long_order(None)?.read_touch_px(QuoteBasis::Book(&high_bid), TICK)?,
        None
    );

    let short_policy = LimitPolicy {
        touch_peg: true,
        ..limit_policy(Side::Short, px(9_990), px(9_990), at(10))
    };
    let short_intent = increase_intent(
        CAMPAIGN,
        Side::Short,
        8,
        Some(short_policy),
        ApprovalId(9),
        at(0),
    )?;
    let short = WorkingOrder::open(short_intent, 2, px(10_200), px(10_100))?;
    let short_book = book(&[(9_959, 5)], &[(9_960, 5)]);
    let short_posted = run(&short, at(0), QuoteBasis::Book(&short_book))?;
    assert_eq!(short_posted.action, LimitAction::Post { px: px(9_960) });
    Ok(())
}

#[test]
fn t97_deeper_sweep_replans_e_and_q_a_refused_gate_cancels_and_mark_through_e_cancels_first()
-> TestResult {
    let clear = authority(2, KillMode::Clear)?;
    let arms = book_arms();
    let order = posted(None, &arms)?;
    let quote_book = book(&[(10_000, 5)], &[(10_001, 5)]);
    let swept = |mark: Option<Px>, sweep: Px| LimitTick {
        mark_extreme: mark,
        sweep_extreme: Some(sweep),
        ..tick(at(1), QuoteBasis::Book(&quote_book), &clear, &arms)
    };
    let replan = SweepReplan {
        emergency_px: px(9_770),
        qty: qty(6),
        room_limit_px: px(10_010),
    };
    let mut seen = None;
    let replaced = order.evaluate_tick(
        &swept(None, px(9_880)),
        |sweep| {
            seen = Some(sweep);
            Some(replan)
        },
        &FillPolicy::INITIAL,
    )?;
    assert_eq!(seen, Some(px(9_880)));
    assert_eq!(
        replaced.action,
        LimitAction::ReplaceOnSweep {
            emergency_px: px(9_770),
            qty: qty(6),
            px: Some(px(10_000))
        }
    );
    assert_eq!(
        (replaced.order.emergency_px(), replaced.order.target()),
        (px(9_770), qty(6))
    );

    let refused =
        order.evaluate_tick(&swept(None, px(9_880)), never_replan, &FillPolicy::INITIAL)?;
    assert_eq!(
        refused.action,
        LimitAction::Cancel(CancelCause::SweepGateFailed)
    );
    assert_eq!(refused.order.state(), OrderState::CancelPending);

    let mut asked = false;
    let through = order.evaluate_tick(
        &swept(Some(px(9_800)), px(9_880)),
        |_| {
            asked = true;
            Some(replan)
        },
        &FillPolicy::INITIAL,
    )?;
    assert_eq!(
        through.action,
        LimitAction::Cancel(CancelCause::MarkThroughEmergency)
    );
    assert!(!asked, "a cancel on mark through E does not replan");

    // A sweep that only touches the basis is not deeper.
    let same = order.evaluate_tick(&swept(None, px(9_900)), never_replan, &FillPolicy::INITIAL)?;
    assert_eq!(same.action, LimitAction::Keep);
    Ok(())
}

#[test]
fn t97_a_replan_whose_new_e_the_mark_already_reached_cancels_instead_of_replacing() -> TestResult {
    let clear = authority(2, KillMode::Clear)?;
    let arms = book_arms();
    let order = posted(None, &arms)?;
    let quote_book = book(&[(10_000, 5)], &[(10_001, 5)]);
    // Mark 98.20 is above the old E 98.00 but at or below the replanned E 98.30.
    let swept = LimitTick {
        mark_extreme: Some(px(9_820)),
        sweep_extreme: Some(px(9_880)),
        ..tick(at(1), QuoteBasis::Book(&quote_book), &clear, &arms)
    };
    let step = order.evaluate_tick(
        &swept,
        |_| {
            Some(SweepReplan {
                emergency_px: px(9_830),
                qty: qty(6),
                room_limit_px: px(10_010),
            })
        },
        &FillPolicy::INITIAL,
    )?;
    assert_eq!(
        step.action,
        LimitAction::Cancel(CancelCause::MarkThroughEmergency)
    );
    assert_eq!(step.order.state(), OrderState::CancelPending);
    Ok(())
}

#[test]
fn kill_epoch_or_mode_cancels_a_working_increase_and_the_time_box_end_expires_it() -> TestResult {
    let arms = book_arms();
    let order = posted(None, &arms)?;
    let quote_book = book(&[(10_000, 5)], &[(10_001, 5)]);
    let quote = QuoteBasis::Book(&quote_book);
    for authority in [
        authority(3, KillMode::Clear)?,
        authority(2, KillMode::Entries)?,
    ] {
        let step = order.evaluate_tick(
            &tick(at(1), quote, &authority, &arms),
            never_replan,
            &FillPolicy::INITIAL,
        )?;
        assert_eq!(step.action, LimitAction::Cancel(CancelCause::Kill));
    }
    let clear = authority(2, KillMode::Clear)?;
    let expired = order.evaluate_tick(
        &tick(at(10), quote, &clear, &arms),
        never_replan,
        &FillPolicy::INITIAL,
    )?;
    assert_eq!(expired.action, LimitAction::Expire);
    // Bars that opened before the expiry were already read; the next bar fills nothing and ends it.
    let mut order = expired.order;
    for minute in 0..10 {
        order = evaluate_order_bar(
            &order,
            &facts(bar(minute, [10_005, 10_010, 10_002, 10_004]), &arms),
            &FEES,
        )?
        .order;
    }
    let after = evaluate_order_bar(
        &order,
        &facts(bar(10, [9_990, 9_995, 9_900, 9_950]), &arms),
        &FEES,
    )?;
    assert_eq!(after.booked, None);
    assert_eq!(after.order.state(), OrderState::Expired);
    Ok(())
}

#[test]
fn a_touch_fills_only_the_tob_arm_and_a_trade_through_books_the_whole_order_at_its_own_price()
-> TestResult {
    let arms = book_arms();
    let order = posted(None, &arms)?;
    let touch = evaluate_order_bar(
        &order,
        &facts(bar(0, [10_005, 10_010, 10_000, 10_002]), &arms),
        &FEES,
    )?;
    assert_eq!(touch.booked, None, "touch = fill is never booked (EXEC-03)");
    assert_eq!(touch.arm_fills.len(), 1);
    assert_eq!(
        (touch.arm_fills[0].arm, touch.arm_fills[0].qty),
        (FillArm::Tob, qty(8))
    );
    // Gap below the limit: the maker still fills at 100.00, never at the better open.
    let through = evaluate_order_bar(
        &touch.order,
        &facts(bar(1, [9_995, 10_000, 9_990, 9_992]), &arms),
        &FEES,
    )?;
    let fill = through.booked.ok_or("trade-through must book")?;
    assert_eq!(
        (fill.qty, fill.px, fill.arm),
        (qty(8), px(10_000), FillArm::TradeThrough)
    );
    assert_eq!(fill.fee, usdt_micros(160_000), "maker 0.0002 × 800");
    assert_eq!(fill.filled_at, at(2));
    assert_eq!(through.order.state(), OrderState::Filled);
    Ok(())
}

fn trade(id: u64, cents: i64, units: i64, seller_taker: bool, second: i64) -> AggTrade {
    AggTrade {
        agg_id: id,
        px: px(cents),
        qty: qty(units),
        buyer_is_maker: seller_taker,
        event_time: Ts(at(0).0 + second * 1_000_000),
    }
}

#[test]
fn t21_queue_arm_books_a_partial_fill_that_owes_protection_and_the_rearm_passes_kill() -> TestResult
{
    let arms = all_arms();
    let depth = book(&[(10_000, 5), (9_999, 3)], &[(10_001, 4)]);
    let order = posted(Some(&depth), &arms)?;
    // Queue ahead 5: 4 consumed, a buyer-taker print consumes nothing, then 1 more and 3 fill us.
    let trades = [
        trade(1, 10_000, 4, true, 1),
        trade(2, 10_000, 2, false, 2),
        trade(3, 9_999, 4, true, 3),
    ];
    let bar_facts = BarFacts {
        trades: Some(&trades),
        ..facts(bar(0, [10_002, 10_003, 9_999, 10_000]), &arms)
    };
    let outcome = evaluate_order_bar(&order, &bar_facts, &FEES)?;
    let fill = outcome.booked.ok_or("the queue arm allows 3")?;
    assert_eq!((fill.qty, fill.arm), (qty(3), FillArm::Queue));
    assert_eq!(fill.fee, usdt_micros(60_000));
    assert_eq!(outcome.order.state(), OrderState::Partial);
    assert_eq!(
        outcome.order.resting_px(),
        Some(px(10_000)),
        "the rest keeps working"
    );

    let mut debt = ProtectionDebtBook::new();
    debt.record_entry_fill(CAMPAIGN, fill.qty, fill.filled_at)?;
    assert!(
        debt.evaluate_risk_increase()?.is_err(),
        "new risk waits for protection"
    );
    let flatten = authority(5, KillMode::Flatten)?;
    let exposures = BTreeMap::from([(
        CAMPAIGN,
        CampaignExposure {
            symbol: Symbol::BTC,
            side: Side::Long,
            inventory: fill.qty,
            realtime_stop: StopLine {
                px: px(9_800),
                version: 1,
            },
        },
    )]);
    let ctx = EffectContext {
        authority: &flatten,
        budgets: &BTreeMap::new(),
        exposures: &exposures,
        now: at(1),
    };
    let stop = StopLine {
        px: px(9_800),
        version: 1,
    };
    let verdicts = effect_gate(
        vec![EffectRequest::ProtectionRearm {
            campaign_id: CAMPAIGN,
            stop,
            qty: qty(8),
        }],
        &ctx,
        &mut SpentIntents::new(),
    );
    let EffectOutcome::Admitted(AdmittedEffect::ProtectionRearm { qty: covered, .. }) =
        verdicts[0].outcome
    else {
        return Err(format!("re-arm must pass kill: {verdicts:?}").into());
    };
    assert_eq!(covered, qty(3), "coverage is the filled inventory");
    debt.record_protection_ack(CAMPAIGN, covered, at(1))?;
    assert!(debt.evaluate_risk_increase()?.is_ok());
    Ok(())
}

#[test]
fn after_a_requote_the_queue_arm_books_only_once_the_new_price_trades_through() -> TestResult {
    let arms = all_arms();
    let depth = book(&[(10_000, 5), (9_999, 3)], &[(10_001, 4)]);
    let order = posted(Some(&depth), &arms)?;
    let through = [trade(1, 10_000, 5, true, 1), trade(2, 9_999, 3, true, 2)];
    let first = BarFacts {
        trades: Some(&through),
        ..facts(bar(0, [10_002, 10_003, 9_999, 10_000]), &arms)
    };
    let partial = evaluate_order_bar(&order, &first, &FEES)?.order;
    assert_eq!(partial.booked(), qty(3));
    // The bid fell: the peg follows it to 99.98 behind 2 resting there.
    let clear = authority(2, KillMode::Clear)?;
    let lower = book(&[(9_998, 2)], &[(9_999, 3)]);
    let requoted = partial.evaluate_tick(
        &tick(at(1), QuoteBasis::Book(&lower), &clear, &arms),
        never_replan,
        &FillPolicy::INITIAL,
    )?;
    assert_eq!(
        requoted.action,
        LimitAction::Requote {
            from: px(10_000),
            to: px(9_998)
        }
    );
    let at_second = |minute: i64, second: i64| Ts(at(minute).0 + second * 1_000_000);
    // Prints at 99.98 exceed the queue, but nothing traded below it: nothing more is booked.
    let touch = [AggTrade {
        event_time: at_second(1, 5),
        ..trade(10, 9_998, 5, true, 0)
    }];
    let touched = evaluate_order_bar(
        &requoted.order,
        &BarFacts {
            trades: Some(&touch),
            ..facts(bar(1, [9_999, 10_000, 9_998, 9_998]), &arms)
        },
        &FEES,
    )?;
    assert_eq!(touched.booked, None);
    assert_eq!(
        touched.order.arms().queue.map(|queue| queue.filled),
        Some(qty(6))
    );
    // The next bar trades through 99.98: the queue arm's cumulative fill is booked.
    let below = [AggTrade {
        event_time: at_second(2, 5),
        ..trade(11, 9_997, 1, true, 0)
    }];
    let booked = evaluate_order_bar(
        &touched.order,
        &BarFacts {
            trades: Some(&below),
            ..facts(bar(2, [9_998, 9_999, 9_997, 9_998]), &arms)
        },
        &FEES,
    )?;
    assert_eq!(
        booked.booked.map(|fill| (fill.qty, fill.px)),
        Some((qty(4), px(9_998)))
    );
    assert_eq!(booked.order.booked(), qty(7));
    Ok(())
}

fn late_fill(order: &WorkingOrder, units: i64) -> Fallible<ShadowFill> {
    Ok(ShadowFill::try_from(ShadowFillFields {
        intent_hash: order.intent_hash(),
        qty: qty(units),
        px: px(10_000),
        fee: usdt_micros(20_000 * i128::from(units)),
        arm: FillArm::TradeThrough,
        filled_at: at(2),
        late: false,
    })?)
}

#[test]
fn t20_a_fill_racing_a_cancel_is_booked_a_late_fill_is_adopted_and_regressions_are_refused()
-> TestResult {
    let arms = book_arms();
    let clear = authority(2, KillMode::Clear)?;
    let quote_book = book(&[(10_000, 5)], &[(10_001, 5)]);
    let cancel = LimitTick {
        cancel: Some(UpstreamCancel::Ttl),
        ..tick(at(1), QuoteBasis::Book(&quote_book), &clear, &arms)
    };
    let pending = posted(None, &arms)?
        .evaluate_tick(&cancel, never_replan, &FillPolicy::INITIAL)?
        .order;
    assert_eq!(pending.state(), OrderState::CancelPending);

    // The bar that opened before the request trades through: the fill stands.
    let raced = evaluate_order_bar(
        &pending,
        &facts(bar(0, [10_002, 10_003, 9_990, 9_995]), &arms),
        &FEES,
    )?;
    assert_eq!(raced.booked.map(|fill| fill.qty), Some(qty(8)));
    assert_eq!(raced.order.state(), OrderState::Filled);
    let extra = late_fill(&raced.order, 1)?;
    assert_eq!(
        raced.order.record_late_fill(extra),
        Err(FillError::AlreadyFilled)
    );

    // No fill in the race bar → CANCELED; a fill reported afterwards is still real inventory.
    let canceled = evaluate_order_bar(
        &pending,
        &facts(bar(0, [10_005, 10_010, 10_002, 10_004]), &arms),
        &FEES,
    )?
    .order;
    assert_eq!(canceled.state(), OrderState::Canceled);
    let adopted = canceled.record_late_fill(late_fill(&canceled, 3)?)?;
    assert_eq!(
        (adopted.booked(), adopted.state()),
        (qty(3), OrderState::Canceled)
    );
    let excess = ShadowFill::try_from(ShadowFillFields {
        filled_at: at(4),
        ..late_fill(&adopted, 6)?.into_fields()
    })?;
    assert_eq!(
        adopted.record_late_fill(excess),
        Err(FillError::ExceedsTarget {
            qty: qty(6),
            open: qty(5)
        })
    );
    Ok(())
}

#[test]
fn t10_a_fill_and_a_stop_in_one_minute_are_order_ambiguous_and_the_stop_takes_the_fill()
-> TestResult {
    let arms = book_arms();
    let order = posted(None, &arms)?;
    let mark = MarkBar {
        open: px(10_000),
        high: px(10_002),
        low: px(9_760),
        close: px(9_790),
    };
    let bar_facts = BarFacts {
        mark: Some(mark),
        ..facts(bar(0, [10_000, 10_002, 9_750, 9_780]), &arms)
    };
    let outcome = evaluate_order_bar(&order, &bar_facts, &FEES)?;
    let entry = outcome.booked.ok_or("the bar trades through")?;
    assert_eq!(outcome.ambiguity, Some(Ambiguity::OrderAmbiguous));

    let state = protection_state(Side::Long, px(9_800))?;
    let marks = BTreeMap::from([(
        at(0),
        MarkMinute {
            open_time: at(0),
            ws: Some(mark),
            sampled: None,
            official: None,
            last: None,
        },
    )]);
    let input = ProtectionInput {
        state: &state,
        line_history: &[],
        inventory: entry.qty,
        inventory_history: &BTreeMap::from([(at(0), entry.qty)]),
        qty_step: Qty(1),
        marks: &marks,
        decision_at: at(1),
        slip: px(5),
        tick: TICK,
        fees: &FEES,
    };
    let eval = protection_eval(
        &ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?,
        &input,
        &ProtectionPolicy::INITIAL,
    )?;
    let stop = eval
        .fill
        .ok_or("the stop applies to the same-minute fill")?;
    assert_eq!((stop.fill.qty, stop.fill.px), (qty(8), px(9_795)));
    Ok(())
}

#[test]
fn t24_slippage_lives_in_the_fill_price_and_is_never_a_second_cash_cost() -> TestResult {
    let exit = reduce_intent(CAMPAIGN, Side::Long, 8, at(3))?;
    let next_bar = bar(4, [10_000, 10_010, 9_990, 10_005]);
    let fill = evaluate_exit_fill(&exit, Side::Long, qty(8), &next_bar, px(5), TICK, &FEES)?;
    assert_eq!(fill.px, px(9_995), "sell exit: open − slip");
    assert_eq!(
        fill.fee,
        usdt_micros(399_800),
        "taker 0.0005 × 799.60, once"
    );
    let cost = compute_fill_cost(
        fill.px,
        px(10_000),
        fill.qty,
        TradeDirection::Sell,
        Liquidity::Taker,
        &FEES,
    )?;
    assert_eq!(cost.fee, fill.fee);
    assert_eq!(
        cost.slippage,
        usdt_micros(400_000),
        "0.05 × 8: diagnostic only"
    );
    Ok(())
}

#[test]
fn counterfactual_paths_split_execution_and_strategy_alpha_and_show_each_arm() -> TestResult {
    let arms = all_arms();
    let depth = book(&[(10_000, 5), (9_999, 3)], &[(10_001, 4)]);
    let order = posted(Some(&depth), &arms)?;
    let trades = [trade(1, 10_000, 4, true, 1), trade(2, 9_999, 4, true, 2)];
    let bar_facts = BarFacts {
        trades: Some(&trades),
        ..facts(bar(0, [10_002, 10_003, 9_999, 10_000]), &arms)
    };
    let filled = evaluate_order_bar(&order, &bar_facts, &FEES)?.order;
    assert_eq!(filled.booked(), qty(3));
    let set = evaluate_counterfactuals(&CounterfactualInput {
        side: Side::Long,
        qty: qty(8),
        taker_px: px(10_001),
        slip: px(2),
        tick: TICK,
        maker_fills: filled.fills(),
        arm_fills: filled.arm_fills(),
        horizon_mark: px(10_100),
        fund_rate: Rate(10_000),
        fees: &FEES,
    })?;
    let pnl = |path| {
        set.paths
            .iter()
            .find(|counterfactual| counterfactual.path == path)
            .map(|counterfactual| counterfactual.pnl)
    };
    // MAKER 3 @ 100.00: 3.00 − 0.06 fee − 0.1515 exit − 0.03 funding.
    assert_eq!(pnl(CounterfactualPath::Maker), Some(usdt_micros(2_758_500)));
    // TAKER 8 @ 100.03: 7.76 − 0.40012 − 0.404 − 0.080024.
    assert_eq!(pnl(CounterfactualPath::Taker), Some(usdt_micros(6_875_856)));
    assert_eq!(pnl(CounterfactualPath::NoTrade), Some(Money(0)));
    assert_eq!(set.execution_alpha()?, usdt_micros(-4_117_356));
    assert_eq!(set.strategy_alpha()?, usdt_micros(6_875_856));
    let tob = set
        .arms
        .iter()
        .find(|arm| arm.arm == FillArm::Tob)
        .ok_or("TOB arm")?;
    // TOB (touch = fill, 8 @ 100.00): 8.00 − 0.16 − 0.404 − 0.08.
    assert_eq!((tob.filled, tob.pnl), (qty(8), usdt_micros(7_356_000)));
    Ok(())
}

/// v61 review #4: after a partial fill a touch-pegged order stops re-pegging — the bid moves up,
/// but the remainder keeps its price (one `u` per layer) and the read touch is that resting price.
#[test]
fn partly_filled_touch_order_keeps_its_price() -> TestResult {
    let arms = all_arms();
    let clear = authority(2, KillMode::Clear)?;
    let depth = book(&[(10_000, 5), (9_999, 3)], &[(10_001, 4)]);
    let touch = LimitPolicy {
        touch_peg: true,
        ..limit_policy(Side::Long, px(10_030), px(10_030), at(10))
    };
    let step = long_order(Some(touch))?.evaluate_tick(
        &tick(at(0), QuoteBasis::Book(&depth), &clear, &arms),
        never_replan,
        &FillPolicy::INITIAL,
    )?;
    assert_eq!(step.action, LimitAction::Post { px: px(10_000) });
    let trades = [
        trade(1, 10_000, 4, true, 1),
        trade(2, 10_000, 2, false, 2),
        trade(3, 9_999, 4, true, 3),
    ];
    let bar_facts = BarFacts {
        trades: Some(&trades),
        ..facts(bar(0, [10_002, 10_003, 9_999, 10_000]), &arms)
    };
    let outcome = evaluate_order_bar(&step.order, &bar_facts, &FEES)?;
    assert_eq!(outcome.booked.map(|fill| fill.qty), Some(qty(3)));
    let partial = outcome.order;
    let higher = book(&[(10_060, 5)], &[(10_061, 5)]);
    assert_eq!(
        partial.read_touch_px(QuoteBasis::Book(&higher), TICK)?,
        Some(px(10_000))
    );
    let kept = partial.evaluate_tick(
        &tick(at(1), QuoteBasis::Book(&higher), &clear, &arms),
        never_replan,
        &FillPolicy::INITIAL,
    )?;
    assert_eq!(kept.action, LimitAction::Keep);
    assert_eq!(kept.order.resting_px(), Some(px(10_000)));
    Ok(())
}

/// v61 review #5: without a BOOK the first post of a touch order rests at the intent's limit
/// (`cap_px`, the price its sizing `u` and room gate used), not at the m1-last-based touch; the
/// next re-peg sits one tick inside the last trade.
#[test]
fn touch_order_first_post_without_book_rests_at_the_intent_limit() -> TestResult {
    let clear = authority(2, KillMode::Clear)?;
    let arms = book_arms();
    let touch = LimitPolicy {
        touch_peg: true,
        ..limit_policy(Side::Long, px(10_050), px(10_100), at(10))
    };
    let order = long_order(Some(touch))?;
    let run = |order: &WorkingOrder, now, quote| -> Fallible<LimitStep> {
        Ok(order.evaluate_tick(
            &tick(now, quote, &clear, &arms),
            never_replan,
            &FillPolicy::INITIAL,
        )?)
    };
    let posted = run(&order, at(0), QuoteBasis::LastTrade(px(10_070)))?;
    assert_eq!(posted.action, LimitAction::Post { px: px(10_050) });
    let repegged = run(&posted.order, at(1), QuoteBasis::LastTrade(px(10_070)))?;
    assert_eq!(
        repegged.action,
        LimitAction::Requote {
            from: px(10_050),
            to: px(10_069)
        }
    );
    Ok(())
}

/// D-57 ② quantity replace (2026-10-14 pre-shadow review E-6): within the approved quantity, down
/// and back up again; above it, or zero, is refused.
#[test]
fn touch_resize_stays_within_the_approved_quantity_both_ways() -> TestResult {
    use crypto_domain::num::Qty;
    let order = long_order(None)?;
    let approved = order.target();
    let half = Qty(approved.0 / 2);
    let down = order.resize_target(half)?;
    assert_eq!(down.target(), half);
    let back = down.resize_target(approved)?;
    assert_eq!(back.target(), approved);
    assert!(down.resize_target(Qty(approved.0 + 1)).is_err());
    assert!(down.resize_target(Qty(0)).is_err());
    Ok(())
}
