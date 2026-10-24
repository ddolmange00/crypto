//! Room gate, p* and cost inputs (STRATEGY §5 SC-CORE 「논지선 I와 비상선 E」 · 「사이징」 ·
//! 「여지 게이트와 room-limit 가격 p*」 · 「창·결손에서의 진입」 cost rows; §9 EXEC-00 1; PLAN I26
//! C50-02 · C50-05, T40c · T42c · T98; design 06 §I-1a "Ztop RB(03:00)" row).
use crypto_domain::num::{Dur, E8, Px, Rate};
use crypto_domain::symbol::Side;
use crypto_domain::trend::Alignment;
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::risk_geometry::{
    CostTerms, FeeSchedule, GateThresholds, RoomVerdict, SlipInputs, emergency_line,
    entry_price_limit, estimate_fund_rate, estimate_slip, room_gate,
};
use crypto_scenario::room_gate::{
    AnchorGeometry, CardGateInput, CardGateOutcome, evaluate_card_gate,
};

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn px(text: &str) -> Result<Px, Box<dyn std::error::Error>> {
    Ok(Px::from_decimal_str(text)?)
}

fn tick() -> Px {
    Px(E8 / 10)
}

fn fees() -> FeeSchedule {
    ScenarioPolicy::v3_initial().fees
}

fn terms(slip: &str, fund_rate: Rate) -> Result<CostTerms, Box<dyn std::error::Error>> {
    Ok(CostTerms {
        fees: fees(),
        slip: px(slip)?,
        fund_rate,
    })
}

fn thresholds(room_min_r: i64, cost_multiple: i64) -> GateThresholds {
    GateThresholds {
        room_min_r: Rate(room_min_r * E8 / 100),
        cost_multiple: Rate(cost_multiple * E8 / 100),
    }
}

/// The canon's p* written in floats (independent restatement for the ±1 tick check).
fn canon_p_star(side: Side, t: f64, e: f64, slip: f64, fund: f64, r: f64) -> f64 {
    let (f_m, f_t) = (0.0002, 0.0005);
    match side {
        Side::Long => {
            (t * (1.0 - f_t) - slip + r * (e * (1.0 - f_t) - slip))
                / (1.0 + f_m + fund + r * (1.0 + f_m))
        }
        Side::Short => {
            (t * (1.0 + f_t) + slip + r * (e * (1.0 + f_t) + slip))
                / (1.0 - f_m - fund + r * (1.0 - f_m))
        }
    }
}

/// T98: the tick-aligned limit passes the gate and one tick more aggressive fails, both sides,
/// and it is the canon's linear solution to within one tick.
#[test]
fn t98_gate_flips_exactly_one_tick_past_the_limit() -> TestResult {
    let terms = terms("3", Rate(15_000))?;
    let gate = thresholds(100, 300);
    let cases = [
        (Side::Long, px("1400")?, px("925")?, 1400.0, 925.0, 1),
        (Side::Short, px("750")?, px("1125")?, 750.0, 1125.0, -1),
    ];
    for (side, t1_near, emergency, t, e, direction) in cases {
        let limit = entry_price_limit(side, t1_near, emergency, &terms, gate, tick())?;
        let at = room_gate(side, limit, emergency, t1_near, &terms, gate)?;
        assert_eq!(at.verdict, RoomVerdict::Pass, "{side:?} at the limit");
        let beyond = Px(limit.0 + direction * tick().0);
        let past = room_gate(side, beyond, emergency, t1_near, &terms, gate)?;
        assert_ne!(past.verdict, RoomVerdict::Pass, "{side:?} one tick beyond");
        let canon = canon_p_star(side, t, e, 3.0, 0.00015, 1.0);
        let limit_units = limit.0 as f64 / E8 as f64;
        assert!(
            (canon - limit_units).abs() <= 0.1,
            "{side:?} {canon} vs {limit_units}"
        );
    }
    Ok(())
}

/// T40c: target below `cost_multiple × cost` fails on its own (COST_FAIL) while the room term
/// would pass; the same geometry passes at `cost_multiple` 2.
#[test]
fn t40c_target_below_three_costs_is_cost_fail() -> TestResult {
    // P 1000, E 900, slip 100: u = 200.65, target 300, cost = 100.85 (3·cost = 302.55),
    // net = 199.15 / 200.65 = 0.99 ≥ 0.8.
    let terms = terms("100", Rate(0))?;
    let (entry, e, t1) = (px("1000")?, px("900")?, px("1300")?);
    let strict = room_gate(Side::Long, entry, e, t1, &terms, thresholds(80, 300))?;
    assert_eq!(strict.verdict, RoomVerdict::CostFail);
    assert!(strict.net_room_r.is_some_and(|net| net.0 >= 80_000_000));
    let loose = room_gate(Side::Long, entry, e, t1, &terms, thresholds(80, 200))?;
    assert_eq!(loose.verdict, RoomVerdict::Pass);
    Ok(())
}

/// Design §I-1a "Ztop RB(03:00)": P = hi + 0.15·A = 77,838.1, E = 76,875.0, T1_near 78,131.8,
/// slip 15.3, NEUTRAL → u ≈ 1,032.4, cost ≈ 81.6, net ≈ 0.205 → ROOM_FAIL.
#[test]
fn fx_0918_a_ztop_rb_row_is_room_fail() -> TestResult {
    // The design row was computed at the v57 emergency margin 0.5·A (D-44 lowered it to 0.1).
    let policy = ScenarioPolicy::before_v58();
    let input = CardGateInput {
        side: Side::Long,
        anchor: AnchorGeometry {
            lo: px("77149.8")?,
            hi: px("77783.2")?,
            eps: Px::from_stat(0.25 * 366.3, crypto_domain::num::Rounding::Ceil)?,
            a: 366.3,
        },
        t1_near: px("78131.8")?,
        sweep: None,
        terms: terms("15.3", Rate(15_000))?,
        thresholds: policy.gate_thresholds(crypto_domain::trend::Alignment::Neutral),
        peg_cap_k: policy.peg_cap_k,
        emergency_m: policy.emergency_m,
        tick: tick(),
    };
    let outcome = evaluate_card_gate(&input)?;
    let CardGateOutcome::Fail(gate) = outcome else {
        return Err(format!("expected ROOM_FAIL, got {outcome:?}").into());
    };
    assert_eq!(gate.reading.verdict, RoomVerdict::RoomFail);
    assert_eq!(gate.reference_px, px("77838.1")?);
    assert_eq!(gate.emergency_px, px("76875.0")?);
    let net = gate.reading.net_room_r.ok_or("net")?.0;
    assert!((20_500_000..20_600_000).contains(&net), "net {net}");
    let u = gate.reading.u.to_px_floor()?;
    assert!(u >= px("1032.4")? && u < px("1032.5")?, "u {u:?}");
    let cost = gate.reading.cost.to_px_floor()?;
    assert!(cost >= px("81.6")? && cost < px("81.7")?, "cost {cost:?}");
    Ok(())
}

/// ④ / N11: when E cannot lie more than a tick beyond I (m·A below a tick) the profile is
/// INCOMPLETE whatever the room.
#[test]
fn emergency_line_within_a_tick_of_the_thesis_is_incomplete_profile() -> TestResult {
    let policy = ScenarioPolicy::v3_initial();
    let mut input = CardGateInput {
        side: Side::Long,
        anchor: AnchorGeometry {
            lo: px("1000")?,
            hi: px("1050")?,
            eps: px("25")?,
            a: 100.0,
        },
        t1_near: px("1400")?,
        sweep: None,
        terms: terms("3", Rate(15_000))?,
        thresholds: policy.gate_thresholds(crypto_domain::trend::Alignment::Neutral),
        peg_cap_k: policy.peg_cap_k,
        emergency_m: policy.emergency_m,
        tick: tick(),
    };
    let normal = evaluate_card_gate(&input)?;
    assert!(matches!(normal, CardGateOutcome::Pass(_)));
    // I = 1000 − 25 = 975, E = I − m·A = 975 − 0.1·100 (D-44).
    assert_eq!(normal.gate().emergency_px, px("965")?);
    input.emergency_m = Rate(0);
    let degenerate = evaluate_card_gate(&input)?;
    assert!(matches!(degenerate, CardGateOutcome::IncompleteProfile(_)));
    Ok(())
}

/// E follows the sweep since TOUCH when it is beyond I, then steps out by max(m·A_pin, tick),
/// aligned outward (long floor, short ceil).
#[test]
fn emergency_line_steps_out_from_the_deeper_of_thesis_and_sweep() -> TestResult {
    let m = Rate(50_000_000);
    let long = emergency_line(
        Side::Long,
        px("975")?,
        Some(px("960.05")?),
        100.0,
        m,
        tick(),
    )?;
    assert_eq!(
        long,
        px("910")?,
        "min(975, 960.05) − 50 = 910.05 → floor 910.0"
    );
    let shallow = emergency_line(Side::Long, px("975")?, Some(px("990")?), 100.0, m, tick())?;
    assert_eq!(shallow, px("925")?);
    let short = emergency_line(
        Side::Short,
        px("1075")?,
        Some(px("1080.01")?),
        100.0,
        m,
        tick(),
    )?;
    assert_eq!(short, px("1130.1")?, "1080.01 + 50 = 1130.01 → ceil 1130.1");
    Ok(())
}

/// T42c (cost side): BOOK missing → no spread term (0.5·ATR_1m); 1m missing → 0.2·ATR_5m still
/// max-ed with a present spread; neither ATR → no slip.
#[test]
fn t42c_slip_follows_the_missing_capabilities() -> TestResult {
    let policy = ScenarioPolicy::v3_initial().slip;
    let h1_tier = SlipInputs {
        spread_p95: None,
        atr_1m: Some(4.0),
        atr_5m: Some(25.0),
    };
    let estimate = estimate_slip(h1_tier, policy)?.ok_or("slip")?;
    assert_eq!(
        (estimate.slip, estimate.book_missing, estimate.m1_missing),
        (px("2")?, true, false)
    );
    let no_1m = SlipInputs {
        spread_p95: Some(px("3")?),
        atr_1m: None,
        atr_5m: Some(25.0),
    };
    let estimate = estimate_slip(no_1m, policy)?.ok_or("slip")?;
    assert_eq!(
        (estimate.slip, estimate.book_missing, estimate.m1_missing),
        (px("5")?, false, true)
    );
    let wide_spread = SlipInputs {
        spread_p95: Some(px("7")?),
        ..no_1m
    };
    assert_eq!(
        estimate_slip(wide_spread, policy)?.ok_or("slip")?.slip,
        px("7")?
    );
    let none = SlipInputs {
        spread_p95: Some(px("3")?),
        atr_1m: None,
        atr_5m: None,
    };
    assert_eq!(estimate_slip(none, policy)?, None);
    Ok(())
}

/// FUNDING missing → 0.01 %/8h paid in either direction over H_exp (ESTIMATED); a measured
/// estimate is side-signed and never negative.
#[test]
fn funding_fallback_is_paid_both_ways_and_measured_funding_is_side_signed() -> TestResult {
    let policy = ScenarioPolicy::v3_initial();
    let hold = Dur(12 * Dur::HOUR.0);
    let (fallback, interval) = (policy.funding_fallback, policy.funding_interval);
    for side in [Side::Long, Side::Short] {
        let missing = estimate_fund_rate(side, None, hold, fallback, interval)?;
        assert_eq!(
            (missing.fund_rate, missing.estimated),
            (Rate(15_000), true),
            "{side:?}"
        );
    }
    let longs_pay = Some(Rate(10_000));
    let long = estimate_fund_rate(Side::Long, longs_pay, hold, fallback, interval)?;
    let short = estimate_fund_rate(Side::Short, longs_pay, hold, fallback, interval)?;
    assert_eq!((long.fund_rate, long.estimated), (Rate(15_000), false));
    assert_eq!(short.fund_rate, Rate(0));
    Ok(())
}

/// D-88 package floor 1.2 (MAJOR_* · SHORT_*).
fn major_floor() -> Option<Rate> {
    Some(Rate(120 * E8 / 100))
}

fn zero_cost() -> CostTerms {
    CostTerms {
        fees: FeeSchedule {
            maker: Rate(0),
            taker: Rate(0),
        },
        slip: Px(0),
        fund_rate: Rate(0),
    }
}

/// D-88: v64 threshold = package floor × alignment ratio (WITH 0.96 · NEUTRAL 1.2 · AGAINST
/// 1.44); the v63 arm keeps `max(row, floor)` = 1.2 everywhere; the common row stays a floor; no
/// package = the row alone.
#[test]
fn d88_room_threshold_is_the_package_floor_times_the_alignment_ratio() -> TestResult {
    let v64 = ScenarioPolicy::v3_initial();
    let v63 = ScenarioPolicy::before_v64();
    for (alignment, scaled, row) in [
        (Alignment::With, 96, 80),
        (Alignment::Neutral, 120, 100),
        (Alignment::Against, 144, 120),
    ] {
        let at64 = v64.package_gate_thresholds(alignment, major_floor());
        assert_eq!(at64.room_min_r, Rate(scaled * E8 / 100), "{alignment:?}");
        assert_eq!(at64.cost_multiple, v64.cost_multiple);
        let at63 = v63.package_gate_thresholds(alignment, major_floor());
        assert_eq!(at63.room_min_r, Rate(120 * E8 / 100), "{alignment:?}");
        let bare = v64.package_gate_thresholds(alignment, None);
        assert_eq!(bare, v64.gate_thresholds(alignment));
        assert_eq!(bare.room_min_r, Rate(row * E8 / 100));
    }
    // IND_PULLBACK floor 1.5, WITH only → 1.2.
    let ind = v64.package_gate_thresholds(Alignment::With, Some(Rate(150 * E8 / 100)));
    assert_eq!(ind.room_min_r, Rate(120 * E8 / 100));
    // A floor whose scaled value falls under the common row never relaxes it (0.9 × 0.8 = 0.72).
    let low = v64.package_gate_thresholds(Alignment::With, Some(Rate(90 * E8 / 100)));
    assert_eq!(low.room_min_r, Rate(80 * E8 / 100));
    // Rounding up: 1.00000001 × 0.8 = 0.800000008 → 0.80000001.
    let odd = v64.package_gate_thresholds(Alignment::With, Some(Rate(E8 + 1)));
    assert_eq!(odd.room_min_r, Rate(80_000_001));
    Ok(())
}

/// D-88 cases of the design (zero cost, so the net room is exactly `(T − P) / (P − E)`): WITH
/// net 1.0 passes (0.96), NEUTRAL net 1.0 fails (1.2), AGAINST net 1.4 fails (1.44); the v63
/// arm fails WITH net 1.0 (1.2).
#[test]
fn d88_with_net_one_passes_neutral_one_and_against_one_point_four_fail() -> TestResult {
    let v64 = ScenarioPolicy::v3_initial();
    let v63 = ScenarioPolicy::before_v64();
    let terms = zero_cost();
    let gate = |policy: &ScenarioPolicy, alignment: Alignment, t1: &str| {
        let thresholds = policy.package_gate_thresholds(alignment, major_floor());
        let reading = room_gate(Side::Long, px("100")?, px("99")?, px(t1)?, &terms, thresholds)?;
        Ok::<_, Box<dyn std::error::Error>>(reading)
    };
    let with = gate(&v64, Alignment::With, "101")?;
    assert_eq!(with.net_room_r, Some(Rate(E8)));
    assert_eq!(with.verdict, RoomVerdict::Pass);
    assert_eq!(
        gate(&v64, Alignment::Neutral, "101")?.verdict,
        RoomVerdict::RoomFail
    );
    let against = gate(&v64, Alignment::Against, "101.4")?;
    assert_eq!(against.net_room_r, Some(Rate(140 * E8 / 100)));
    assert_eq!(against.verdict, RoomVerdict::RoomFail);
    assert_eq!(
        gate(&v64, Alignment::Against, "101.44")?.verdict,
        RoomVerdict::Pass
    );
    assert_eq!(
        gate(&v63, Alignment::With, "101")?.verdict,
        RoomVerdict::RoomFail
    );
    Ok(())
}

/// D-60 ② under D-88: the entry intent's limit p* (`entry_price_limit`) and the stage re-gate
/// (`room_gate`) read the one threshold `package_gate_thresholds` — p* passes the re-gate and one
/// tick more aggressive fails it, both sides, every alignment; the WITH limit moves toward T1 vs
/// the v63 arm (the dial acts at the intent too).
#[test]
fn d88_intent_limit_and_stage_regate_read_one_threshold() -> TestResult {
    let v64 = ScenarioPolicy::v3_initial();
    let v63 = ScenarioPolicy::before_v64();
    let terms = terms("0.05", Rate(0))?;
    for (side, t1, e, direction) in [
        (Side::Long, "110", "95", 1),
        (Side::Short, "90", "105", -1),
    ] {
        let (t1, e) = (px(t1)?, px(e)?);
        for alignment in [Alignment::With, Alignment::Neutral, Alignment::Against] {
            let thresholds = v64.package_gate_thresholds(alignment, major_floor());
            let limit = entry_price_limit(side, t1, e, &terms, thresholds, tick())?;
            let regate = room_gate(side, limit, e, t1, &terms, thresholds)?;
            assert_eq!(regate.verdict, RoomVerdict::Pass, "{side:?} {alignment:?}");
            let beyond = Px(limit.0 + direction * tick().0);
            let regate = room_gate(side, beyond, e, t1, &terms, thresholds)?;
            assert_ne!(regate.verdict, RoomVerdict::Pass, "{side:?} {alignment:?}");
        }
        let with64 = v64.package_gate_thresholds(Alignment::With, major_floor());
        let with63 = v63.package_gate_thresholds(Alignment::With, major_floor());
        let limit64 = entry_price_limit(side, t1, e, &terms, with64, tick())?;
        let limit63 = entry_price_limit(side, t1, e, &terms, with63, tick())?;
        assert!((limit64.0 - limit63.0) * direction > 0, "{side:?}");
    }
    Ok(())
}
