//! Capital and risk behaviour of STRATEGY §5 SC-CORE 「사이징」 · 「여지 게이트와 p*」 · 「청산 실행
//! 가능성」 and §8 RISK-00 1 · 3 (PLAN I29 C60-03 · C60-04 · C60-05 · C60-08): T14 T36c T46 T84 T96
//! T98 T102 T126 T131 T132, the physical margin limit, the modelled-tier cap and `mmr_table.v1`.
use crypto_campaign::feasibility::{
    FeasibilityDenial, FeasibilityError, FeasibilityInput, FeasibilityVerdict, IsolatedPosition,
    MaintenanceTerms, MarginClaim, MmrTable, MmrTableError, PositionLeg, assess_margin_capacity,
    RepricedLeg, compute_liquidation_price, evaluate_feasibility, is_repriced_leg_feasible,
    leverage_rule, liq_feasible, parse_mmr_table,
};
use crypto_campaign::policy::CampaignRiskPolicy;
use crypto_campaign::reservation::ReservationPolicy;
use crypto_campaign::sizing::accounting::{
    FilledLeg, assess_exit_loss, build_stop_out_review, compute_r_filled,
    compute_review_denominators, record_fill_risk,
};
use crypto_campaign::sizing::{
    EquityInputs, SizingError, StageSizing, StageSizingInput, StageSkip, build_multipliers,
    compute_equity_snapshot, compute_r0_plan, compute_u_px, size_stage,
};
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::DenialReason;
use crypto_domain::envelope::Provenance;
use crypto_domain::error::ContractError;
use crypto_domain::instrument::{InstrumentSpec, InstrumentSpecFields};
use crypto_domain::num::{Money, Px, Qty, Rate, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::symbol::{Side, Symbol, Venue};
use crypto_domain::trend::{Alignment, Rank};
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::risk_geometry::{
    CostTerms, FeeSchedule, GateThresholds, room_gate, room_limit_price,
};

const MMR_TABLE_TEXT: &str = include_str!("../../../config/v3/mmr_table.v1.toml");
const POLICY: CampaignRiskPolicy = CampaignRiskPolicy::v3_initial();
const CARD: ScenarioPolicy = ScenarioPolicy::v3_initial();

/// Price in cents (e8 = cents × 1e6).
const fn cents(value: i64) -> Px {
    Px(value * 1_000_000)
}

/// Quantity in thousandths (e8 = milli × 1e5).
const fn milli(value: i64) -> Qty {
    Qty(value * 100_000)
}

const fn usdt(value: i64) -> Money {
    Money(value as i128 * 10_000_000_000_000_000)
}

/// Fees of §12 `fees` (maker 0.0002, taker 0.0005).
const FEES: FeeSchedule = FeeSchedule {
    maker: Rate(20_000),
    taker: Rate(50_000),
};

/// NEUTRAL room_min_r 1.0, cost_multiple 3.
const THRESHOLDS: GateThresholds = GateThresholds {
    room_min_r: Rate(100_000_000),
    cost_multiple: Rate(300_000_000),
};

fn spec(
    symbol: Symbol,
    tick: Px,
    step: Qty,
    min_notional: Money,
) -> Result<InstrumentSpec, ContractError> {
    let mmr = match symbol {
        Symbol::BTC => Rate(400_000),
        Symbol::ETH => Rate(500_000),
        Symbol::XRP => Rate(600_000),
        Symbol::SOL | Symbol::BNB => Rate(1_000_000),
    };
    InstrumentSpec::try_from(InstrumentSpecFields {
        venue: Venue::BinanceUm,
        symbol,
        effective_from: Ts(0),
        tick,
        step,
        min_qty: step,
        min_notional,
        mmr,
        mmr_cum: Money(0),
        mmr_table_version: "mmr_table.v1".to_string(),
        provenance: Provenance::CModelled,
    })
}

fn btc_spec() -> Result<InstrumentSpec, ContractError> {
    spec(Symbol::BTC, Px(10_000_000), milli(1), usdt(50))
}

fn terms(slip: Px) -> CostTerms {
    CostTerms {
        fees: FEES,
        slip,
        fund_rate: Rate(0),
    }
}

/// `prices` = [limit, E, T1_near].
fn stage_input<'a>(
    side: Side,
    prices: [Px; 3],
    slip: Px,
    r0_plan: Money,
    stage_fraction: Rate,
    spec: &'a InstrumentSpec,
) -> StageSizingInput<'a> {
    let [limit_px, emergency_px, t1_near] = prices;
    StageSizingInput {
        side,
        limit_px,
        emergency_px,
        t1_near,
        terms: terms(slip),
        thresholds: THRESHOLDS,
        r0_plan,
        stage_fraction,
        carry: Money(0),
        spec,
    }
}

/// 10,000 × 1 % × WITH 1.0 × PRIMARY 1.0 = 100 USDT.
fn r0_default() -> Result<Money, SizingError> {
    let multipliers = build_multipliers(&CARD, Alignment::With, Rank::Primary);
    compute_r0_plan(POLICY.shadow_equity_init, POLICY.r_fraction, multipliers)
}

/// T126 cross golden (TEST-03 row, exact e8): SHORT P 82,150 · E 82,680 · slip 20 · f_m 0.0002 ·
/// f_t 0.0005 · R0_plan 70 · s 0.40 · step 0.001 · min_notional 50 → u_e8 60,777,000,000,
/// q_e8 4,600,000.
#[test]
fn t126_short_cross_golden_is_exact() {
    let spec = btc_spec().unwrap();
    let (entry, emergency, slip) = (cents(8_215_000), cents(8_268_000), cents(2_000));
    assert_eq!(
        compute_u_px(entry, emergency, &terms(slip)).unwrap(),
        Px(60_777_000_000)
    );
    let input = stage_input(
        Side::Short,
        [entry, emergency, cents(8_000_000)],
        slip,
        usdt(70),
        Rate(40_000_000),
        &spec,
    );
    let StageSizing::Sized(sized) = size_stage(&input).unwrap() else {
        panic!("T126 stage must size");
    };
    assert_eq!(sized.qty, Qty(4_600_000));
    assert_eq!(sized.u_px, Px(60_777_000_000));
}

/// T36c: R0_plan = 1R × m_align × m_rank (no clamp); three stages sized from it keep
/// R_filled = Σ q·u ≤ R0_plan, and a fill that would pass R0_plan is refused.
#[test]
fn t36c_r0_plan_and_r_filled_stay_within_plan() {
    let neutral_secondary = build_multipliers(&CARD, Alignment::Neutral, Rank::Secondary);
    // 10,000 × 1 % × 0.7 × 0.7 = 49 USDT: the product is applied as is (no 0.25 floor, no clamp).
    let r0 = compute_r0_plan(usdt(10_000), POLICY.r_fraction, neutral_secondary).unwrap();
    assert_eq!(r0, usdt(49));

    let spec = btc_spec().unwrap();
    let emergency = cents(5_800_000);
    let mut r_filled = Money(0);
    for (stage, limit) in [
        (EntryStage::Scout, cents(6_050_000)),
        (EntryStage::Confirmation, cents(6_030_000)),
        (EntryStage::Conviction, cents(6_000_000)),
    ] {
        let fraction = ReservationPolicy::INITIAL.stage_share(stage);
        let input = stage_input(
            Side::Long,
            [limit, emergency, cents(7_000_000)],
            cents(500),
            r0,
            fraction,
            &spec,
        );
        let StageSizing::Sized(sized) = size_stage(&input).unwrap() else {
            panic!("{stage:?} must size");
        };
        let fill = FilledLeg {
            px: limit,
            qty: sized.qty,
            u_px: sized.u_px,
            kind: LayerKind::Build(stage),
        };
        r_filled = record_fill_risk(r0, r_filled, &fill).unwrap();
    }
    assert!(r_filled <= r0, "R_filled {r_filled:?} > R0_plan {r0:?}");
    let extra = FilledLeg {
        px: cents(6_000_000),
        qty: milli(10),
        u_px: cents(200_000),
        kind: LayerKind::Build(EntryStage::Conviction),
    };
    assert!(matches!(
        record_fill_risk(r0, r_filled, &extra),
        Err(SizingError::RFilledAboveR0Plan { .. })
    ));
}

/// T96: a leg whose multiplied budget floors below the venue minimum is dropped, never raised.
#[test]
fn t96_sub_minimum_leg_is_dropped_not_raised() {
    let against_secondary = build_multipliers(&CARD, Alignment::Against, Rank::Secondary);
    let r0 = compute_r0_plan(usdt(10_000), POLICY.r_fraction, against_secondary).unwrap(); // 35
    let spec = btc_spec().unwrap();

    // CONVICTION 8.75 USDT over u ≈ 10,070 → 0.00086 BTC → floor 0 < min_qty 0.001.
    let below_qty = stage_input(
        Side::Long,
        [cents(10_000_000), cents(9_000_000), cents(14_000_000)],
        cents(1_000),
        r0,
        ReservationPolicy::INITIAL.stage_share(EntryStage::Conviction),
        &spec,
    );
    let outcome = size_stage(&below_qty).unwrap();
    assert!(matches!(
        outcome,
        StageSizing::Skipped(StageSkip::BelowMinQty { qty: Qty(0), .. })
    ));

    // SCOUT 14 USDT over u ≈ 10,030 → 0.001 BTC at 40,000 = 40 USDT < MIN_NOTIONAL 50.
    let below_notional = stage_input(
        Side::Long,
        [cents(4_000_000), cents(3_000_000), cents(8_000_000)],
        cents(1_000),
        r0,
        ReservationPolicy::INITIAL.stage_share(EntryStage::Scout),
        &spec,
    );
    let StageSizing::Skipped(skip) = size_stage(&below_notional).unwrap() else {
        panic!("a 40 USDT BTC leg must be dropped");
    };
    assert!(matches!(skip, StageSkip::BelowMinNotional { .. }));
    assert_eq!(
        skip.denial_reason(),
        None,
        "T96 has no denial code, the leg is dropped"
    );
}

/// T98 at campaign level: p* from `risk_geometry::room_limit_price`; the stage sizes at p* and is
/// skipped (ROOM_FAIL) one tick beyond it, both sides.
#[test]
fn t98_stage_flips_exactly_at_p_star() {
    let spec = btc_spec().unwrap();
    let tick = spec.tick;
    let slip = cents(1_500);
    for (side, emergency, t1) in [
        (Side::Long, cents(5_900_000), cents(6_300_000)),
        (Side::Short, cents(6_300_000), cents(5_900_000)),
    ] {
        let p_star = room_limit_price(
            side,
            t1,
            emergency,
            &terms(slip),
            THRESHOLDS.room_min_r,
            tick,
        )
        .unwrap();
        let beyond = match side {
            Side::Long => p_star.checked_add(tick).unwrap(),
            Side::Short => p_star.checked_sub(tick).unwrap(),
        };
        let at = stage_input(
            side,
            [p_star, emergency, t1],
            slip,
            r0_default().unwrap(),
            Rate(40_000_000),
            &spec,
        );
        assert!(
            matches!(size_stage(&at).unwrap(), StageSizing::Sized(_)),
            "{side:?} at p*"
        );
        let past = StageSizingInput {
            limit_px: beyond,
            ..at
        };
        let StageSizing::Skipped(skip) = size_stage(&past).unwrap() else {
            panic!("{side:?} one tick beyond p* must be skipped");
        };
        assert!(matches!(skip, StageSkip::RoomFail(_)));
        assert_eq!(skip.denial_reason(), Some(DenialReason::RoomFail));
        // Same verdict as the scenario gate at that price (one formula, reused).
        let gate = room_gate(side, beyond, emergency, t1, &terms(slip), THRESHOLDS).unwrap();
        assert_eq!(StageSkip::RoomFail(gate), skip);
    }
}

/// T102: stop-out after SCOUT only records −R_filled with the R0_plan denominator.
#[test]
fn t102_scout_only_stop_records_minus_r_filled_over_r0_plan() {
    let spec = btc_spec().unwrap();
    let r0 = r0_default().unwrap();
    let (limit, emergency) = (cents(6_000_000), cents(5_880_000));
    let input = stage_input(
        Side::Long,
        [limit, emergency, cents(6_600_000)],
        cents(1_000),
        r0,
        ReservationPolicy::INITIAL.stage_share(EntryStage::Scout),
        &spec,
    );
    let StageSizing::Sized(sized) = size_stage(&input).unwrap() else {
        panic!("SCOUT must size");
    };
    let r_filled = compute_r_filled(&[FilledLeg {
        px: limit,
        qty: sized.qty,
        u_px: sized.u_px,
        kind: LayerKind::Build(EntryStage::Scout),
    }])
    .unwrap();
    let review = build_stop_out_review(r0, r_filled).unwrap();
    assert_eq!(review.recorded_pnl, Money(-r_filled.0));
    assert_eq!(review.r0_plan, r0);
    // A full SCOUT is at most 0.40 R0_plan; the floored quantity keeps it just under.
    assert!(review.r_of_plan >= Rate(-40_000_000) && review.r_of_plan < Rate(-38_000_000));
}

/// T132: unrealized profit never raises Equity_snapshot (so never R0_plan); unrealized loss lowers
/// it.
#[test]
fn t132_unrealized_profit_excluded_loss_included() {
    let base = EquityInputs {
        init: usdt(10_000),
        realized_pnl: usdt(300),
        fees_paid: usdt(20),
        funding_paid: usdt(5),
        unrealized_at_mark: Money(0),
    };
    let flat = compute_equity_snapshot(&base).unwrap();
    assert_eq!(flat, usdt(10_275));
    let in_profit = compute_equity_snapshot(&EquityInputs {
        unrealized_at_mark: usdt(800),
        ..base
    })
    .unwrap();
    let in_loss = compute_equity_snapshot(&EquityInputs {
        unrealized_at_mark: usdt(-800),
        ..base
    })
    .unwrap();
    assert_eq!(in_profit, flat);
    assert_eq!(in_loss, usdt(9_475));
    let multipliers = build_multipliers(&CARD, Alignment::With, Rank::Primary);
    let r0 = |equity| compute_r0_plan(equity, POLICY.r_fraction, multipliers).unwrap();
    assert_eq!(r0(in_profit), r0(flat));
    assert!(r0(in_loss) < r0(flat));
}

fn sized_legs(
    side: Side,
    p0: Px,
    emergency: Px,
    t1: Px,
    slip: Px,
    r0: Money,
    spec: &InstrumentSpec,
) -> Result<Vec<FilledLeg>, String> {
    let distance = (p0.0 - emergency.0).abs();
    let toward_e = |fraction: i64| match side {
        Side::Long => Px(p0.0 - distance / fraction / 1_000_000 * 1_000_000),
        Side::Short => Px(p0.0 + distance / fraction / 1_000_000 * 1_000_000),
    };
    let mut legs = Vec::new();
    for (stage, limit) in [
        (EntryStage::Scout, p0),
        (EntryStage::Confirmation, toward_e(4)),
        (EntryStage::Conviction, toward_e(2)),
    ] {
        let fraction = ReservationPolicy::INITIAL.stage_share(stage);
        let input = stage_input(side, [limit, emergency, t1], slip, r0, fraction, spec);
        match size_stage(&input) {
            Ok(StageSizing::Sized(sized)) => legs.push(FilledLeg {
                px: limit,
                qty: sized.qty,
                u_px: sized.u_px,
                kind: LayerKind::Build(stage),
            }),
            other => {
                return Err(format!(
                    "grid stage {stage:?} {side:?} {p0:?} did not size: {other:?}"
                ));
            }
        }
    }
    Ok(legs)
}

/// T46 (C60-08): over a grid of sides, prices, stop distances and slips, every filled path that
/// exits at E by taker loses ≤ R0_plan (no flag); a gap exit far beyond E is flagged
/// `PROTECTION_SLIPPAGE_EXCESS`.
#[test]
fn t46_emergency_exit_loss_within_r0_plan_gap_is_flagged() {
    let spec = spec(Symbol::BTC, cents(1), milli(1), usdt(5)).unwrap();
    let r0 = r0_default().unwrap();
    for side in [Side::Long, Side::Short] {
        for p0 in [cents(10_000), cents(315_025), cents(8_215_000)] {
            for distance_bp in [50_i64, 200, 600] {
                for slip in [cents(1), Px(p0.0 * 5 / 10_000 / 1_000_000 * 1_000_000)] {
                    let distance = p0.0 * distance_bp / 10_000 / 1_000_000 * 1_000_000;
                    let (emergency, t1, gap) = match side {
                        Side::Long => (
                            Px(p0.0 - distance),
                            Px(p0.0 + 5 * distance),
                            Px(p0.0 - 4 * distance),
                        ),
                        Side::Short => (
                            Px(p0.0 + distance),
                            Px(p0.0 - 5 * distance),
                            Px(p0.0 + 4 * distance),
                        ),
                    };
                    let legs = sized_legs(side, p0, emergency, t1, slip, r0, &spec).unwrap();
                    let r_filled = compute_r_filled(&legs).unwrap();
                    assert!(r_filled <= r0);
                    let at_e =
                        assess_exit_loss(side, &legs, emergency, FEES, r0, POLICY.slip_allow)
                            .unwrap();
                    assert!(
                        at_e.loss <= r_filled && !at_e.protection_slippage_excess,
                        "{side:?} {p0:?} {distance_bp}bp {slip:?}: loss {:?} R_filled {r_filled:?}",
                        at_e.loss
                    );
                    let gapped =
                        assess_exit_loss(side, &legs, gap, FEES, r0, POLICY.slip_allow).unwrap();
                    assert!(gapped.loss > r0 && gapped.protection_slippage_excess);
                }
            }
        }
    }
}

fn table() -> Result<MmrTable, MmrTableError> {
    parse_mmr_table(MMR_TABLE_TEXT)
}

fn position(side: Side, legs: &[(Px, Qty)]) -> Result<IsolatedPosition, FeasibilityError> {
    let legs: Vec<PositionLeg> = legs
        .iter()
        .map(|&(px, qty)| PositionLeg { px, qty })
        .collect();
    IsolatedPosition::from_legs(side, &legs)
}

const BTC_TERMS: MaintenanceTerms = MaintenanceTerms {
    mmr: Rate(400_000),
    cum: Money(0),
};

/// T84: liquidation inside E_rt at the leverage asked for → `LIQ_BEFORE_EMERGENCY`; the leverage
/// rule then picks the highest leverage whose liquidation lies beyond E.
#[test]
fn t84_liquidation_inside_emergency_line_is_denied_at_that_leverage() {
    let long = position(Side::Long, &[(cents(6_000_000), milli(100))]).unwrap();
    let emergency = cents(5_400_000);
    // L = 10: liq = 60,000 × 0.9 / 0.996 = 54,216.87 > E 54,000 (inside the emergency line).
    let liq_10 = compute_liquidation_price(&long, 10, &BTC_TERMS).unwrap();
    assert!(liq_10 > emergency);
    assert!(!liq_feasible(&long, 10, &BTC_TERMS, emergency, Px(0)).unwrap());
    let l_star = leverage_rule(&long, &BTC_TERMS, emergency, Px(0), POLICY.max_leverage).unwrap();
    assert_eq!(l_star, 9);
    assert!(compute_liquidation_price(&long, l_star, &BTC_TERMS).unwrap() <= emergency);
}

/// T84 boundary: with buffer 0 the E-first condition flips exactly at the (golden-pinned)
/// liquidation price — E at the liquidation price passes, one e8 unit inside fails — for both
/// sides, the BTC and BNB rows and every leverage 2..=10.
#[test]
fn t84_feasibility_flips_exactly_at_the_liquidation_price() {
    let rows = [
        BTC_TERMS,
        MaintenanceTerms {
            mmr: Rate(1_000_000),
            cum: Money(0),
        },
    ];
    for side in [Side::Long, Side::Short] {
        let pos = position(
            side,
            &[(cents(6_425_050), milli(15)), (cents(6_300_000), milli(7))],
        )
        .unwrap();
        for terms in &rows {
            for leverage in 2..=POLICY.max_leverage {
                let liq = compute_liquidation_price(&pos, leverage, terms).unwrap();
                let inside = match side {
                    Side::Long => Px(liq.0 - 1),
                    Side::Short => Px(liq.0 + 1),
                };
                assert!(
                    liq_feasible(&pos, leverage, terms, liq, Px(0)).unwrap(),
                    "{side:?} L{leverage}"
                );
                assert!(
                    !liq_feasible(&pos, leverage, terms, inside, Px(0)).unwrap(),
                    "{side:?} L{leverage}"
                );
            }
        }
    }
}

/// T131: with the BNB row (mmr 0.010) L* is the highest leverage satisfying the E-first condition
/// (checked against every L ≤ max_leverage over a grid); L* < 1 → DENY `LIQ_BEFORE_EMERGENCY`.
#[test]
fn t131_l_star_is_highest_feasible_leverage_bnb_row() {
    let table = table().unwrap();
    let bnb = MaintenanceTerms {
        mmr: table.row(Symbol::BNB).unwrap().mmr,
        cum: table.row(Symbol::BNB).unwrap().cum,
    };
    assert_eq!(bnb.mmr, Rate(1_000_000));
    for side in [Side::Long, Side::Short] {
        let pos = position(side, &[(cents(60_000), milli(1_000))]).unwrap();
        for distance_bp in [100_i64, 300, 500, 800, 1_000, 1_500, 3_000, 9_000] {
            for buffer in [Px(0), cents(150)] {
                let distance = cents(60_000).0 * distance_bp / 10_000;
                let emergency = match side {
                    Side::Long => Px(cents(60_000).0 - distance),
                    Side::Short => Px(cents(60_000).0 + distance),
                };
                let scan = (1..=POLICY.max_leverage)
                    .rev()
                    .find(|&l| liq_feasible(&pos, l, &bnb, emergency, buffer).unwrap())
                    .unwrap_or(0);
                let rule =
                    leverage_rule(&pos, &bnb, emergency, buffer, POLICY.max_leverage).unwrap();
                assert_eq!(rule, scan, "{side:?} {distance_bp}bp buffer {buffer:?}");
            }
        }
    }
    // Short with E at twice the entry: even L = 1 liquidates first (1.98 × P̄ < 2 × P̄).
    let spec = spec(Symbol::BNB, cents(1), milli(10), usdt(5)).unwrap();
    let short = position(Side::Short, &[(cents(60_000), milli(1_000))]).unwrap();
    let verdict = evaluate_feasibility(&FeasibilityInput {
        position: short,
        emergency: cents(120_000),
        stress_slip: Px(0),
        a_s: 1.0,
        fees: FEES,
        spec: &spec,
        table: &table,
        policy: &POLICY,
    })
    .unwrap();
    let FeasibilityVerdict::Denied(denial) = verdict else {
        panic!("L* < 1 must be denied");
    };
    assert_eq!(denial, FeasibilityDenial::LiqBeforeEmergency);
    assert_eq!(
        denial.denial_reason(),
        Some(DenialReason::LiqBeforeEmergency)
    );
}

/// T14 (1): after an add the average sits above a ratcheted protection line; exiting at E_rt still
/// loses on the combined position, so no "risk-free" claim holds.
#[test]
fn t14_add_above_protection_is_not_risk_free() {
    let emergency = cents(6_050_000); // ratcheted above the first entry 60,000
    let legs = [
        FilledLeg {
            px: cents(6_000_000),
            qty: milli(100),
            u_px: cents(100_000),
            kind: LayerKind::Build(EntryStage::Scout),
        },
        FilledLeg {
            px: cents(6_600_000),
            qty: milli(100),
            u_px: cents(560_000),
            kind: LayerKind::Pyramid(1),
        },
    ];
    let exit = assess_exit_loss(Side::Long, &legs, emergency, FEES, usdt(1_000), Rate(0)).unwrap();
    assert!(
        exit.loss > Money(0),
        "combined exit at E_rt must be a loss, got {:?}",
        exit.loss
    );
}

/// T14 (2): the add is re-approved on the combined position — an add that passes alone at L = 10
/// is not feasible once blended with the existing layer, and L* is recomputed on the blend (T131).
#[test]
fn t14_combined_position_is_reapproved_not_the_add_alone() {
    let emergency = cents(5_650_000);
    let add_alone = position(Side::Long, &[(cents(6_000_000), milli(1_000))]).unwrap();
    let combined = position(
        Side::Long,
        &[
            (cents(6_600_000), milli(1_000)),
            (cents(6_000_000), milli(1_000)),
        ],
    )
    .unwrap();
    assert!(liq_feasible(&add_alone, 10, &BTC_TERMS, emergency, Px(0)).unwrap());
    assert!(!liq_feasible(&combined, 10, &BTC_TERMS, emergency, Px(0)).unwrap());
    assert_eq!(
        leverage_rule(&combined, &BTC_TERMS, emergency, Px(0), POLICY.max_leverage).unwrap(),
        9
    );
}

/// Physical margin limit: Σ isolated margin + Σ expected fees ≤ Equity_snapshot; the claim that
/// does not fit is ranked out with the remaining margin, never shrunk (RISK-00 3 · 2).
#[test]
fn margin_limit_ranks_out_the_claim_that_does_not_fit() {
    let claim = MarginClaim {
        margin: usdt(3_000),
        expected_fees: usdt(10),
    };
    let equity = usdt(10_000);
    let third = assess_margin_capacity(equity, &[claim, claim], &claim).unwrap();
    assert!(third.fits);
    let fourth = assess_margin_capacity(equity, &[claim, claim, claim], &claim).unwrap();
    assert!(!fourth.fits);
    assert_eq!(fourth.remaining_margin, usdt(10_000 - 3 * 3_010));
}

/// A combined notional above `venue.max_notional_usdt` has an unknown tier and is denied without a
/// domain code (RISK-00 3 MMR row).
#[test]
fn notional_above_modelled_tier_is_denied() {
    let table = table().unwrap();
    let spec = btc_spec().unwrap();
    let big = position(Side::Long, &[(cents(6_000_000), milli(20_000))]).unwrap(); // 1.2M USDT
    let verdict = evaluate_feasibility(&FeasibilityInput {
        position: big,
        emergency: cents(5_700_000),
        stress_slip: Px(0),
        a_s: 100.0,
        fees: FEES,
        spec: &spec,
        table: &table,
        policy: &POLICY,
    })
    .unwrap();
    let FeasibilityVerdict::Denied(denial) = verdict else {
        panic!("above the modelled tier must be denied");
    };
    assert!(matches!(
        denial,
        FeasibilityDenial::NotionalAboveModelledTier { .. }
    ));
    assert_eq!(denial.denial_reason(), None);
}

/// `config/v3/mmr_table.v1.toml` carries the canon values (BNB 0.010, cum 0, C_MODELLED).
#[test]
fn mmr_table_v1_file_matches_canon() {
    let table = table().unwrap();
    assert_eq!(table.version, "mmr_table.v1");
    assert_eq!(table.provenance, Provenance::CModelled);
    assert_eq!(table.max_notional, usdt(1_000_000));
    for (symbol, mmr) in [
        (Symbol::BTC, 400_000),
        (Symbol::ETH, 500_000),
        (Symbol::SOL, 1_000_000),
        (Symbol::XRP, 600_000),
        (Symbol::BNB, 1_000_000),
    ] {
        let row = table.row(symbol).unwrap();
        assert_eq!((row.mmr, row.cum), (Rate(mmr), Money(0)), "{symbol:?}");
    }
}

/// A malformed table never falls back to a default, and a spec from another MMR source is refused.
#[test]
fn mmr_table_rejects_malformed_text_and_mismatched_spec() {
    let bad = [
        MMR_TABLE_TEXT.replace("[symbols.ETH]", "leverage = 5\n[symbols.ETH]"),
        MMR_TABLE_TEXT.replace("[symbols.BNB]", "[symbols.DOGE]"),
        MMR_TABLE_TEXT.replace("mmr = 0.006", "mmr = 1.0"),
        MMR_TABLE_TEXT.replace("[symbols.XRP]", "[symbols.SOL]"),
        MMR_TABLE_TEXT.replace("version = \"mmr_table.v1\"", ""),
        MMR_TABLE_TEXT.replace("mmr = 0.004", "mmr = 0.0040000001"),
    ];
    for text in &bad {
        assert!(parse_mmr_table(text).is_err(), "accepted:\n{text}");
    }
    let table = table().unwrap();
    let mut fields = btc_spec().unwrap().into_fields();
    fields.mmr = Rate(500_000);
    let wrong = InstrumentSpec::try_from(fields).unwrap();
    assert!(matches!(
        table.validate_spec(&wrong),
        Err(MmrTableError::SpecMismatch { field: "mmr", .. })
    ));
}

/// `R_filled` is BUILD-only (RISK-00 1; domain `Campaign` · `CampaignBudget::r_filled`): a PYRAMID
/// leg neither adds to it nor is refused against `R0_plan`; the review `R_E` still covers it.
#[test]
fn r_filled_counts_build_legs_only() {
    let build = FilledLeg {
        px: cents(6_000_000),
        qty: milli(100),
        u_px: cents(100_000),
        kind: LayerKind::Build(EntryStage::Scout),
    };
    let pyramid = FilledLeg {
        px: cents(6_600_000),
        qty: milli(100),
        u_px: cents(560_000),
        kind: LayerKind::Pyramid(1),
    };
    let build_risk = compute_r_filled(&[build]).unwrap();
    assert_eq!(compute_r_filled(&[build, pyramid]).unwrap(), build_risk);
    assert_eq!(
        record_fill_risk(build_risk, build_risk, &pyramid).unwrap(),
        build_risk
    );
    let review = compute_review_denominators(&[build, pyramid], cents(5_900_000)).unwrap();
    assert!(review.r_e > build_risk);
}

/// v61 review #1: a long of 1 BTC granted at 100.00 with L 5 (mmr 0.4 %) liquidates near 80.32,
/// beyond E 85.00; re-pegged up to 110.00 the same leg liquidates near 88.35, above E — the touch
/// re-peg must refuse it even though the grant-time check passed.
#[test]
fn touch_repeg_up_until_liquidation_passes_e_is_refused() -> Result<(), FeasibilityError> {
    let terms = MaintenanceTerms {
        mmr: Rate(400_000),
        cum: Money(0),
    };
    let qty = milli(1_000);
    let joint = IsolatedPosition {
        side: Side::Long,
        qty,
        cost: Money::notional(cents(10_000), qty),
    };
    let lines = (cents(8_500), Px(0));
    let at = |touch: i64| RepricedLeg {
        qty,
        granted_px: cents(10_000),
        touch_px: cents(touch),
    };
    assert!(liq_feasible(&joint, 5, &terms, lines.0, lines.1)?);
    assert!(is_repriced_leg_feasible(&joint, at(10_000), 5, &terms, lines)?);
    assert!(is_repriced_leg_feasible(&joint, at(10_200), 5, &terms, lines)?);
    assert!(!is_repriced_leg_feasible(&joint, at(11_000), 5, &terms, lines)?);
    Ok(())
}

/// D-94 (engine v64): `m_align` NEUTRAL = 1.0 at score tier mid or higher (Base · High · Top =
/// expected R ≥ `low_tier_r` 0.10), 0.7 at Low; WITH 1.0 and AGAINST 0.5 at every tier; the v63
/// arm reads 0.7 at every tier. The opening entry's `R0_plan` follows (RISK-00 1).
#[test]
fn d94_neutral_size_reads_the_score_tier() -> Result<(), Box<dyn std::error::Error>> {
    use crypto_campaign::sizing::build_scored_multipliers;
    use crypto_scenario::score::{ScorePolicy, SizeTier};
    let score = ScorePolicy::V64;
    for (expected_r_e6, tier) in [
        (9, SizeTier::Low),
        (10, SizeTier::Base),
        (30, SizeTier::High),
        (60, SizeTier::Top),
    ] {
        assert_eq!(score.read_tier(expected_r_e6 * 1_000_000), tier);
    }
    let v63 = ScenarioPolicy::before_v64();
    let rate = |percent: i64| Rate(percent * 1_000_000);
    for score_low in [true, false] {
        let read = |card: &ScenarioPolicy, alignment| {
            build_scored_multipliers(card, alignment, Rank::Primary, score_low).alignment
        };
        assert_eq!(read(&CARD, Alignment::With), rate(100));
        assert_eq!(read(&CARD, Alignment::Against), rate(50));
        let neutral = if score_low { rate(70) } else { rate(100) };
        assert_eq!(read(&CARD, Alignment::Neutral), neutral, "low {score_low}");
        assert_eq!(read(&v63, Alignment::Neutral), rate(70), "low {score_low}");
    }
    let r0 = |multipliers| {
        compute_r0_plan(POLICY.shadow_equity_init, POLICY.r_fraction, multipliers)
    };
    let mid = build_scored_multipliers(&CARD, Alignment::Neutral, Rank::Primary, false);
    let low = build_scored_multipliers(&CARD, Alignment::Neutral, Rank::Primary, true);
    assert_eq!(
        r0(mid)?,
        r0(build_multipliers(&CARD, Alignment::With, Rank::Primary))?
    );
    assert_eq!(
        r0(low)?,
        r0(build_multipliers(&CARD, Alignment::Neutral, Rank::Primary))?
    );
    assert!(r0(mid)? > r0(low)?);
    Ok(())
}
