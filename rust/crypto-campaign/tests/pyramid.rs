//! PYRAMID prices, trigger validity, layer plan and BUILD/PYRAMID separation (PLAN I30 C70-04;
//! STRATEGY §6 MGMT-03 · MGMT-02; §8 RISK-00 4; §9 EXEC-00 2; T12 T13 T15 T36). Prices in cents,
//! amounts in USDT; the BUILD fills use a synthetic `u(P)` of 1 USDT/unit so `R_filled` = 75 USDT.
use std::collections::BTreeSet;

#[path = "pyramid/package.rs"]
mod package;

use crypto_campaign::checkpoint::fingerprint::FingerprintGrade;
use crypto_campaign::checkpoint::gate::{
    IncreaseGateInputs, evaluate_increase_blocks, is_action_allowed,
};
use crypto_campaign::feasibility::PositionLeg;
use crypto_campaign::manage::IncreaseBlock;
use crypto_campaign::pyramid::{
    ConfirmedSwing, PyramidMarket, PyramidOrder, PyramidPlan, PyramidPolicy, PyramidTrigger,
    PyramidWait, RetestLayerVerdict, compute_campaign_emergency_loss, evaluate_pyramid_event,
    evaluate_retest_layer,
};
use crypto_campaign::ratchet::{
    RatchetGeometry, RatchetOutcome, RatchetSource, ratchet_close_stop,
};
use crypto_campaign::reservation::{
    CampaignBudget, LegReservation, PyramidBlock, PyramidFacts, ReleaseReason, ReservationPolicy,
};
use crypto_domain::authority::KillMode;
use crypto_domain::campaign::ManageAction;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::{CampaignId, Digest32, LayerId, ReservationId};
use crypto_domain::instrument::{InstrumentSpec, InstrumentSpecFields};
use crypto_domain::num::{Dur, E8, Money, Px, Qty, Rate, Ts};
use crypto_domain::scenario::{EntryStage, ZoneBand};
use crypto_domain::shadow::{
    MarkSource, ProtectionState, ProtectionStateFields, ProtectionStatus, StopLine,
};
use crypto_domain::symbol::{Side, Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Maturity};
use crypto_scenario::recipe::package::PyramidEvent;
use crypto_scenario::risk_geometry::{
    CostTerms, FeeSchedule, GateThresholds, RoomVerdict, entry_price_limit,
};
use crypto_scenario::tags::{MacroWindow, is_in_event_window};

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;

const CAMPAIGN: CampaignId = CampaignId(3);
/// 2026-09-26 00:00 UTC.
const T0: Ts = Ts(1_790_380_800_000_000);

fn c(cents: i64) -> Px {
    Px(cents * 1_000_000)
}

fn usdt(amount: i128) -> Money {
    Money(amount * i128::from(E8) * i128::from(E8))
}

fn units(whole: i64) -> Qty {
    Qty(whole * E8)
}

fn hours(n: i64) -> Ts {
    Ts(T0.0 + n * Dur::HOUR.0)
}

fn spec() -> Fallible<InstrumentSpec> {
    Ok(InstrumentSpec::try_from(InstrumentSpecFields {
        venue: Venue::BinanceUm,
        symbol: Symbol::SOL,
        effective_from: Ts(0),
        tick: c(1),
        step: Qty(100_000),
        min_qty: Qty(100_000),
        min_notional: usdt(5),
        mmr: Rate(1_000_000),
        mmr_cum: Money(0),
        mmr_table_version: "mmr_table.v1".to_string(),
        provenance: Provenance::CModelled,
    })?)
}

fn request(layer: u64, share: Rate, limit: Px, emergency: Px) -> Fallible<CapitalRequest> {
    Ok(CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: CAMPAIGN,
        layer_id: LayerId(layer),
        symbol: Symbol::SOL,
        side: Side::Long,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction: share,
        limit_px: limit,
        emergency_px: emergency,
        intent_hash: Digest32([layer as u8; 32]),
        requested_at: T0,
    })?)
}

/// R0_plan 100 USDT; SCOUT 40 + CONFIRMATION 35 filled and completed (R_filled 75), CONVICTION open.
fn built_budget() -> Fallible<CampaignBudget> {
    built_budget_with(ReservationPolicy::INITIAL, &[40, 35])
}

/// R0_plan 100 USDT under `policy`; SCOUT then CONFIRMATION filled with the given risks
/// (`fills[i]` USDT, an empty tail = not requested) and completed, CONVICTION open.
fn built_budget_with(policy: ReservationPolicy, fills: &[i64]) -> Fallible<CampaignBudget> {
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        usdt(100),
        &[
            EntryStage::Scout,
            EntryStage::Confirmation,
            EntryStage::Conviction,
        ],
        policy,
    )?;
    let stages = [
        (EntryStage::Scout, 1, Rate(40_000_000)),
        (EntryStage::Confirmation, 2, Rate(35_000_000)),
    ];
    for ((stage, layer, share), &risk) in stages.into_iter().zip(fills) {
        let leg = LegReservation {
            reservation_id: ReservationId(layer),
            layer_id: LayerId(layer),
            qty: units(risk),
            u_px: Px(E8),
            leg_cost: Money(0),
        };
        budget.reserve_stage(stage, &request(layer, share, c(10000), c(9500))?, leg)?;
        budget.record_fill(ReservationId(layer), units(risk), Px(E8))?;
        budget.release(ReservationId(layer), ReleaseReason::Completed)?;
    }
    Ok(budget)
}

fn winner_facts(continuation: u8) -> PyramidFacts {
    PyramidFacts {
        alignment: Alignment::With,
        promoted: false,
        r_e_pnl: usdt(30),
        maturity: Maturity::Mid,
        target_provisional: false,
        room_passes: false,
        in_event_window: false,
        protection: ProtectionStatus::Protected,
        authority: KillMode::Clear,
        htf_reversal_latch: false,
        continuation: Digest32([continuation; 32]),
    }
}

/// Long, `A_pin` 2.00, E_rt 99.75, new T near edge 112.00, maker 2 bp / taker 5 bp, slip 0.05,
/// funding 1 bp over the hold, room 0.8 / cost ×3 (p* ≈ 106.42).
fn market<'a>(legs: &'a [PositionLeg], spec: &'a InstrumentSpec, t_near: Px) -> PyramidMarket<'a> {
    PyramidMarket {
        side: Side::Long,
        a_pin: 2.0,
        tick: c(1),
        best_quote: Some(c(10600)),
        e_rt: c(9975),
        t_near,
        terms: CostTerms {
            fees: FeeSchedule {
                maker: Rate(20_000),
                taker: Rate(50_000),
            },
            slip: c(5),
            fund_rate: Rate(10_000),
        },
        thresholds: GateThresholds {
            room_min_r: Rate(80_000_000),
            cost_multiple: Rate(300_000_000),
        },
        stf: Tf::H1,
        decided_at: hours(10),
        legs,
        spec,
    }
}

const FLIPPED: ZoneBand = ZoneBand {
    lo: Px(10_400_000_000),
    hi: Px(10_500_000_000),
};

fn planned(plan: PyramidPlan) -> Result<PyramidOrder, String> {
    match plan {
        PyramidPlan::Planned(order) => Ok(*order),
        other => Err(format!("expected Planned, got {other:?}")),
    }
}

fn swing(cents: i64, available_at: Ts) -> Option<ConfirmedSwing> {
    Some(ConfirmedSwing {
        px: c(cents),
        available_at,
    })
}

/// Long protection: E_rt 95.00 (version 0), no `S_close`.
fn fresh_protection() -> Fallible<ProtectionState> {
    Ok(ProtectionState::try_from(ProtectionStateFields {
        campaign_id: CAMPAIGN,
        side: Side::Long,
        close_stop: None,
        realtime_stop: StopLine {
            px: c(9500),
            version: 0,
        },
        reduce_only: true,
        status: ProtectionStatus::Protected,
        mark_source: MarkSource::MarkOfficial,
    })?)
}

/// ε 0.25, A_pin 2.00, emergency_m 0.5, tick 0.01.
fn ratchet_geometry() -> RatchetGeometry {
    RatchetGeometry {
        side: Side::Long,
        eps: c(25),
        a_pin: 2.0,
        emergency_m: Rate(50_000_000),
        trail_emergency_m: Rate(50_000_000),
        average_entry: None,
        tick: c(1),
    }
}

/// T12: +1R without a pullback — no structural source, so nothing ratchets (no automatic BE), and
/// a continuation close with no pullback swing is no PYRAMID (legacy
/// `test_pyramid_fires_on_continuation_break_without_a_pullback` is the D-2 comparison arm).
#[test]
fn t12_one_r_progress_alone_gives_no_breakeven_and_no_add() {
    let (state, geometry) = (fresh_protection().unwrap(), ratchet_geometry());
    let outcome = ratchet_close_stop(&state, &[], &geometry, 0, hours(10)).unwrap();
    assert_eq!(outcome, RatchetOutcome::NoCandidate);

    let (budget, spec) = (built_budget().unwrap(), spec().unwrap());
    let legs = [PositionLeg {
        px: c(10000),
        qty: units(10),
    }];
    let breakout = PyramidTrigger::PullbackResume {
        pullback_swing: None,
        internal_swing: None,
        close: c(10560),
    };
    let plan = evaluate_pyramid_event(
        &budget,
        &winner_facts(1),
        &breakout,
        &market(&legs, &spec, c(11200)),
        &PyramidPolicy::INITIAL,
    )
    .unwrap();
    assert_eq!(
        plan,
        PyramidPlan::Wait(PyramidWait::PullbackSwingUnconfirmed)
    );
}

/// T13: a V-shaped pullback closes back above the internal LH before its low is confirmed → wait;
/// the unconfirmed low is no ratchet source either. Once the HL is confirmed the ② plan is priced
/// at `LH + 0.10·A_pin` with the re-peg cap `LH + 0.15·A_pin` and a 1-bar time box.
#[test]
fn t13_unconfirmed_pullback_low_waits_then_prices_pullback_resume() {
    let (budget, spec) = (built_budget().unwrap(), spec().unwrap());
    let legs = [PositionLeg {
        px: c(10000),
        qty: units(10),
    }];
    let mut market = market(&legs, &spec, c(11800));
    market.best_quote = None;
    let lh = swing(10700, hours(8));
    let early = PyramidTrigger::PullbackResume {
        pullback_swing: swing(10580, hours(12)),
        internal_swing: lh,
        close: c(10720),
    };
    let plan = evaluate_pyramid_event(
        &budget,
        &winner_facts(2),
        &early,
        &market,
        &PyramidPolicy::INITIAL,
    );
    assert_eq!(
        plan.unwrap(),
        PyramidPlan::Wait(PyramidWait::PullbackSwingUnconfirmed)
    );

    market.decided_at = hours(12);
    let order = planned(
        evaluate_pyramid_event(
            &budget,
            &winner_facts(2),
            &early,
            &market,
            &PyramidPolicy::INITIAL,
        )
        .unwrap(),
    )
    .unwrap();
    assert_eq!(order.event, PyramidEvent::PullbackResume);
    assert_eq!(
        (order.price.post_px, order.price.cap_px),
        (c(10720), c(10730))
    );
    assert_eq!(order.expires_at, hours(13));
    assert_eq!(order.layer, 1);
}

/// PYRAMID ① price `min(best_bid, T.hi + 0.10·A_pin, p*)` with a 3-bar time box: the band term,
/// the bid and p* each bind in turn; the room gate at the limit passes and fills `room_passes`.
#[test]
fn retest_after_accept_prices_at_min_of_bid_band_and_p_star() {
    let (budget, spec) = (built_budget().unwrap(), spec().unwrap());
    let legs = [PositionLeg {
        px: c(10000),
        qty: units(10),
    }];
    let trigger = PyramidTrigger::RetestAfterAccept {
        flipped_zone: FLIPPED,
    };
    let plan = |market: &PyramidMarket<'_>| {
        planned(
            evaluate_pyramid_event(
                &budget,
                &winner_facts(3),
                &trigger,
                market,
                &PyramidPolicy::INITIAL,
            )
            .unwrap(),
        )
        .unwrap()
    };
    let base = market(&legs, &spec, c(11200));
    let order = plan(&base);
    let p_star = entry_price_limit(
        Side::Long,
        c(11200),
        c(9975),
        &base.terms,
        base.thresholds,
        c(1),
    )
    .unwrap();
    assert_eq!(order.price.p_star, p_star);
    assert_eq!(order.price.post_px, c(10520));
    assert_eq!(order.expires_at, hours(13));
    assert_eq!(order.gate.verdict, RoomVerdict::Pass);
    assert!(order.facts.room_passes);
    // D-91 (engine v64): the first layer cap is 0.5 × R0_plan 100 (≤ v63: 0.5 × R_filled 75).
    assert!(order.size.layer_risk <= order.layer_cap && order.layer_cap == usdt(50));

    let low_bid = PyramidMarket {
        best_quote: Some(c(10480)),
        ..base
    };
    assert_eq!(plan(&low_bid).price.post_px, c(10480));
    let near_t = market(&legs, &spec, c(10900));
    let bound = plan(&near_t);
    assert!(bound.price.post_px < c(10520) && bound.price.post_px == bound.price.p_star);
}

/// T15: an add that is reserved but unfilled changes no inventory and no campaign line; a second
/// add is refused while it is open, and the protection ratchet runs on its own inputs.
#[test]
fn t15_unfilled_add_is_not_booked_and_protection_moves_independently() {
    let (mut budget, spec) = (built_budget().unwrap(), spec().unwrap());
    let legs = [PositionLeg {
        px: c(10000),
        qty: units(10),
    }];
    let market = market(&legs, &spec, c(11200));
    let trigger = PyramidTrigger::RetestAfterAccept {
        flipped_zone: FLIPPED,
    };
    let order = planned(
        evaluate_pyramid_event(
            &budget,
            &winner_facts(4),
            &trigger,
            &market,
            &PyramidPolicy::INITIAL,
        )
        .unwrap(),
    )
    .unwrap();
    let add = request(10, Rate(50_000_000), order.price.post_px, c(9975)).unwrap();
    budget
        .reserve_pyramid(
            &add,
            &order.facts,
            order.into_leg(ReservationId(10), LayerId(10)),
        )
        .unwrap();
    assert_eq!(
        (budget.adds_filled(), budget.pyramid_risk_total().unwrap()),
        (0, Money(0))
    );
    assert_eq!(budget.r_filled(), usdt(75));
    let loss = |legs: &[PositionLeg]| {
        compute_campaign_emergency_loss(Side::Long, legs, c(9975), c(5), Rate(50_000)).unwrap()
    };
    assert!(
        order.size.campaign_loss_after > loss(&legs),
        "only the filled legs are the base"
    );
    let ratchet = ratchet_close_stop(
        &fresh_protection().unwrap(),
        &[RatchetSource::TAccept { zone: FLIPPED }],
        &ratchet_geometry(),
        0,
        hours(10),
    )
    .unwrap();
    assert!(
        matches!(ratchet, RatchetOutcome::Tightened { close_stop, .. } if close_stop.px == c(10375)),
        "S := T.lo − ε regardless of the pending add"
    );

    let again = evaluate_pyramid_event(
        &budget,
        &winner_facts(5),
        &trigger,
        &market,
        &PyramidPolicy::INITIAL,
    );
    assert_eq!(
        again.unwrap(),
        PyramidPlan::Blocked(BTreeSet::from([PyramidBlock::PyramidOutstanding]))
    );
}

/// T36: ① then ② fill; each layer stays under its cap (0.5·R_filled, 0.25·R_filled), the campaign
/// E_rt loss stays ≤ R0_plan, R_filled (BUILD) is unchanged; a third add, a losing campaign and an
/// open BUILD reservation are all refused.
#[test]
fn t36_two_layers_keep_campaign_emergency_loss_within_r0_and_losing_adds_nothing() {
    // The ≤ v63 arm: layer caps on the BUILD `R_filled` 75 (D-91 off).
    let budget = built_budget_with(ReservationPolicy::BEFORE_V64, &[40, 35]);
    let (mut budget, spec) = (budget.unwrap(), spec().unwrap());
    let mut legs = vec![PositionLeg {
        px: c(10000),
        qty: units(10),
    }];
    let policy = PyramidPolicy::INITIAL;
    let first = planned(
        evaluate_pyramid_event(
            &budget,
            &winner_facts(6),
            &PyramidTrigger::RetestAfterAccept {
                flipped_zone: FLIPPED,
            },
            &market(&legs, &spec, c(11200)),
            &policy,
        )
        .unwrap(),
    )
    .unwrap();
    let fill =
        |budget: &mut CampaignBudget, legs: &mut Vec<PositionLeg>, order: &PyramidOrder, id| {
            let add = request(id, Rate(50_000_000), order.price.post_px, c(9975)).unwrap();
            budget
                .reserve_pyramid(
                    &add,
                    &order.facts,
                    order.into_leg(ReservationId(id), LayerId(id)),
                )
                .unwrap();
            budget
                .record_fill(ReservationId(id), order.size.qty, order.size.u_px)
                .unwrap();
            budget
                .release(ReservationId(id), ReleaseReason::Completed)
                .unwrap();
            legs.push(PositionLeg {
                px: order.price.post_px,
                qty: order.size.qty,
            });
        };
    fill(&mut budget, &mut legs, &first, 11);

    let mut resume_market = market(&legs, &spec, c(11800));
    resume_market.best_quote = None;
    resume_market.decided_at = hours(14);
    let resume = PyramidTrigger::PullbackResume {
        pullback_swing: swing(10580, hours(13)),
        internal_swing: swing(10700, hours(12)),
        close: c(10720),
    };
    let second = planned(
        evaluate_pyramid_event(&budget, &winner_facts(7), &resume, &resume_market, &policy)
            .unwrap(),
    )
    .unwrap();
    assert_eq!((second.layer, second.layer_cap), (2, Money(usdt(75).0 / 4)));
    assert!(second.size.layer_risk <= second.layer_cap);
    fill(&mut budget, &mut legs, &second, 12);

    let loss =
        compute_campaign_emergency_loss(Side::Long, &legs, c(9975), c(5), Rate(50_000)).unwrap();
    assert!(loss <= budget.r0_plan() && loss == second.size.campaign_loss_after);
    assert_eq!(budget.r_filled(), usdt(75));
    assert!(
        budget.pyramid_risk(1) <= Money(usdt(75).0 / 2)
            && budget.pyramid_risk(2) <= Money(usdt(75).0 / 4)
    );

    let third = PyramidTrigger::PullbackResume {
        pullback_swing: swing(10650, hours(15)),
        internal_swing: swing(10800, hours(14)),
        close: c(10820),
    };
    let mut third_market = market(&legs, &spec, c(11800));
    third_market.best_quote = None;
    third_market.decided_at = hours(16);
    let blocked = |facts: &PyramidFacts, budget: &CampaignBudget| match evaluate_pyramid_event(
        budget,
        facts,
        &third,
        &third_market,
        &policy,
    )
    .unwrap()
    {
        PyramidPlan::Blocked(blocks) => blocks,
        other => panic!("expected Blocked, got {other:?}"),
    };
    assert!(blocked(&winner_facts(8), &budget).contains(&PyramidBlock::MaxAdds));
    let losing = PyramidFacts {
        r_e_pnl: usdt(-1),
        ..winner_facts(9)
    };
    let mut fresh = built_budget().unwrap();
    assert!(blocked(&losing, &fresh).contains(&PyramidBlock::NotInProfit));
    let conviction = LegReservation {
        reservation_id: ReservationId(3),
        layer_id: LayerId(3),
        qty: units(25),
        u_px: Px(E8),
        leg_cost: Money(0),
    };
    fresh
        .reserve_stage(
            EntryStage::Conviction,
            &request(3, Rate(25_000_000), c(10000), c(9500)).unwrap(),
            conviction,
        )
        .unwrap();
    assert!(blocked(&winner_facts(10), &fresh).contains(&PyramidBlock::BuildOutstanding));
}

/// MGMT-02 retest row: a close at or through the flipped zone mid fails that layer only; a
/// RETEST_HOLD close above confirms it; short mirrored.
#[test]
fn retest_close_at_or_through_mid_fails_only_the_layer() {
    let long = |close, hold| evaluate_retest_layer(Side::Long, FLIPPED, c(close), hold);
    assert_eq!(long(10450, true), RetestLayerVerdict::Fail);
    assert_eq!(long(10451, true), RetestLayerVerdict::Confirmed);
    assert_eq!(long(10451, false), RetestLayerVerdict::Pending);
    let short = |close| evaluate_retest_layer(Side::Short, FLIPPED, c(close), true);
    assert_eq!(short(10450), RetestLayerVerdict::Fail);
    assert_eq!(short(10449), RetestLayerVerdict::Confirmed);
}

/// T85: inside a scheduled macro window a T1 REJECT still REDUCEs (exits, cancels and the ratchet
/// run too), but a PULLBACK_RESUME is not consumed: blocked now, planned at the first sTF close
/// after the window with its 1-bar time box counted from that close.
#[test]
fn t85_window_keeps_reductions_and_defers_pullback_resume_until_after_it() {
    let release = hours(10);
    let windows = [MacroWindow {
        start: Ts(release.0 - 5 * Dur::MINUTE.0),
        end: Ts(release.0 + 15 * Dur::MINUTE.0),
    }];
    let gate = IncreaseGateInputs {
        macro_windows: &windows,
        at: release,
        authority: KillMode::Clear,
        fingerprint: &FingerprintGrade::Identical,
    };
    assert_eq!(
        evaluate_increase_blocks(&gate),
        BTreeSet::from([IncreaseBlock::EventWindow])
    );
    for action in [
        ManageAction::Reduce,
        ManageAction::Exit,
        ManageAction::AdjustProtection,
        ManageAction::Cancel,
    ] {
        assert!(is_action_allowed(action, &gate), "{action:?}");
    }
    assert!(!is_action_allowed(ManageAction::Pyramid, &gate));
    assert!(!is_action_allowed(ManageAction::Build, &gate));

    let (budget, spec) = (built_budget().unwrap(), spec().unwrap());
    let legs = [PositionLeg {
        px: c(10000),
        qty: units(10),
    }];
    let mut market = market(&legs, &spec, c(11800));
    market.best_quote = None;
    let resume = PyramidTrigger::PullbackResume {
        pullback_swing: swing(10580, hours(9)),
        internal_swing: swing(10700, hours(8)),
        close: c(10720),
    };
    let inside = PyramidFacts {
        in_event_window: is_in_event_window(&windows, release),
        ..winner_facts(20)
    };
    let plan = evaluate_pyramid_event(&budget, &inside, &resume, &market, &PyramidPolicy::INITIAL);
    assert_eq!(
        plan.unwrap(),
        PyramidPlan::Blocked(BTreeSet::from([PyramidBlock::EventWindow]))
    );

    market.decided_at = hours(11);
    let after = PyramidFacts {
        in_event_window: is_in_event_window(&windows, hours(11)),
        ..winner_facts(20)
    };
    let order = planned(
        evaluate_pyramid_event(&budget, &after, &resume, &market, &PyramidPolicy::INITIAL).unwrap(),
    )
    .unwrap();
    assert_eq!(order.expires_at, hours(12));
}

/// D-91 reachability through the PYRAMID planner (`evaluate_pyramid_event` → `size_layer`): a
/// campaign whose BUILD filled SCOUT leg 1 only (R_filled 28 = the measured 0.28 · R0 median):
/// the ≤ v63 layer cap 14 vs the v64 cap 50 (0.5 × R0_plan); the v64 layer actually sizes above
/// 14 with the campaign line at E_rt ≤ R0_plan; with heavy legs and a stop not ratcheted into
/// profit the campaign line binds below the layer cap (only ratcheted profit carries an add).
#[test]
fn d91_planned_layer_sizes_above_the_r_filled_cap_and_keeps_the_campaign_line() -> Fallible<()> {
    let spec = spec()?;
    let trigger = PyramidTrigger::RetestAfterAccept {
        flipped_zone: FLIPPED,
    };
    let policy = PyramidPolicy::INITIAL;
    let plan = |reservation, legs: &[PositionLeg], e_rt| -> Fallible<PyramidOrder> {
        let budget = built_budget_with(reservation, &[28])?;
        let mut market = market(legs, &spec, c(11200));
        market.e_rt = e_rt;
        let plan = evaluate_pyramid_event(&budget, &winner_facts(6), &trigger, &market, &policy)?;
        Ok(planned(plan)?)
    };
    let light = [PositionLeg {
        px: c(10000),
        qty: units(10),
    }];
    let v63 = plan(ReservationPolicy::BEFORE_V64, &light, c(9975))?;
    assert_eq!(v63.layer_cap, usdt(14));
    assert!(v63.size.layer_risk <= usdt(14));
    let v64 = plan(ReservationPolicy::INITIAL, &light, c(9975))?;
    assert_eq!(v64.layer_cap, usdt(50));
    assert!(v64.size.layer_risk > usdt(14) && v64.size.layer_risk <= usdt(50));
    assert!(v64.size.campaign_loss_after <= usdt(100));

    let heavy = [PositionLeg {
        px: c(10000),
        qty: units(45),
    }];
    let bound = plan(ReservationPolicy::INITIAL, &heavy, c(9800))?;
    assert_eq!(bound.layer_cap, usdt(50));
    assert!(bound.size.layer_risk < usdt(14), "{bound:?}");
    assert!(bound.size.campaign_loss_after <= usdt(100));
    let after = [
        heavy[0],
        PositionLeg {
            px: bound.price.post_px,
            qty: bound.size.qty,
        },
    ];
    let loss = compute_campaign_emergency_loss(Side::Long, &after, c(9800), c(5), Rate(50_000))?;
    assert_eq!(loss, bound.size.campaign_loss_after);
    Ok(())
}
