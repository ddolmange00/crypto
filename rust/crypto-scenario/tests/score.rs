//! D-54 entry score: playbook classification, neutral base rate, gate and tiers, and the
//! deterministic feature readers (session_20261013_pro_pipeline_v60.md §8).
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{Px, Rate, Ts, Vol};
use crypto_domain::scenario::{AnchorStrength, CardKind, CardVariant};
use crypto_domain::symbol::{Side, Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Direction, MapBias, MapBiasSource};
use crypto_domain::trigger::TriggerEventKind;
use crypto_scenario::score::{compute_logistic, compute_logistic_gross};
use crypto_scenario::score::{
    DvolPolicy, ExternalReadings, Playbook, Regime, ScoreFeatures, ScoreInput, ScorePolicy,
    SizeTier, StrengthPolicy, ZoneStrength, classify_playbook, classify_strength,
    compute_scaled_weight, evaluate_regime, evaluate_score,
};
use crypto_scenario::trigger::TriggerBar;

type TestResult = Result<(), Box<dyn std::error::Error>>;

const MIN_US: i64 = 60_000_000;
const DAY_US: i64 = 86_400_000_000;
/// 2026-08-20 00:00 UTC.
const T0: i64 = 1_787_184_000_000_000;

fn px(units: f64) -> Px {
    Px((units * 1e8).round() as i64)
}

fn bar(
    tf: Tf,
    open_us: i64,
    o: f64,
    h: f64,
    l: f64,
    c: f64,
    volume: i128,
) -> Result<TriggerBar, Box<dyn std::error::Error>> {
    let bar = Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            origin: SeriesOrigin::Native,
        },
        tf,
        open_time: Ts(open_us),
        open: px(o),
        high: px(h),
        low: px(l),
        close: px(c),
        volume: Vol(volume),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })?;
    let available_at = bar.close_time()?;
    Ok(TriggerBar { bar, available_at })
}

/// Six days of flat 15m bars (volume 100 each), price 100.
fn flat_m15(
    days: i64,
    last_volume: i128,
    last_close: f64,
) -> Result<Vec<TriggerBar>, Box<dyn std::error::Error>> {
    let mut bars = Vec::new();
    let n = days * 96;
    for i in 0..n {
        let open = T0 + i * 15 * MIN_US;
        let last = i == n - 1;
        let close = if last { last_close } else { 100.0 };
        bars.push(bar(
            Tf::M15,
            open,
            100.0,
            100.5_f64.max(close),
            99.5_f64.min(close),
            close,
            if last { last_volume } else { 100 },
        )?);
    }
    Ok(bars)
}

fn input<'a>(m15: &'a [TriggerBar], m5: &'a [TriggerBar], room: f64) -> ScoreInput<'a> {
    ScoreInput {
        at: Ts(m15.last().map_or(T0, |b| b.available_at.0)),
        symbol: Symbol::BTC,
        side: Side::Long,
        kind: CardKind::SB,
        variant: CardVariant::SbR,
        alignment: Some(Alignment::Neutral),
        map_bias: Some(MapBias::Neutral),
        map_bias_source: None,
        flow: Some(Direction::Range),
        trigger: TriggerEventKind::Reject,
        zone_lo: px(99.4),
        zone_hi: px(99.9),
        net_room_r: Rate((room * 1e8) as i64),
        gross_room_r: None,
        atr_15m: Some(1.0),
        m15,
        m5,
        episode_start: Ts(T0),
        external: ExternalReadings::default(),
        dvol_change_24h: None,
        stf: Tf::H1,
        anchor_strength: None,
        indicators: Default::default(),
    }
}

/// D-59: FailedBreak and Breakout first; CounterTrend against a directional D1 bias, or with it
/// while the 4H flow runs the other way; NEUTRAL box and unknown inputs are TrendPullback.
#[test]
fn playbooks_follow_card_kind_variant_bias_and_4h_flow() {
    use Playbook::*;
    let (up, down, neutral) = (Some(MapBias::Up), Some(MapBias::Down), Some(MapBias::Neutral));
    let classify = classify_playbook;
    let (sb, sbr) = (CardKind::SB, CardVariant::SbR);
    assert_eq!(classify(sb, sbr, Side::Long, up, Some(Direction::Up)), TrendPullback);
    assert_eq!(classify(sb, sbr, Side::Long, up, Some(Direction::Range)), TrendPullback);
    assert_eq!(classify(sb, sbr, Side::Long, down, Some(Direction::Up)), CounterTrend);
    assert_eq!(classify(sb, sbr, Side::Long, up, Some(Direction::Down)), CounterTrend);
    assert_eq!(
        classify(CardKind::RF, CardVariant::RfR, Side::Short, down, Some(Direction::Up)),
        CounterTrend,
        "D1 down, 4H bounce: the short waits for confirmation"
    );
    assert_eq!(classify(sb, sbr, Side::Long, neutral, Some(Direction::Down)), TrendPullback);
    assert_eq!(classify(sb, sbr, Side::Long, None, None), TrendPullback);
    assert_eq!(classify(sb, CardVariant::SbS, Side::Long, down, None), FailedBreak);
    assert_eq!(classify(CardKind::RF, CardVariant::RfU, Side::Short, up, None), FailedBreak);
    assert_eq!(classify(CardKind::SX, CardVariant::SxA, Side::Short, up, None), Breakout);
    assert_eq!(classify(CardKind::RB, CardVariant::RbR, Side::Long, down, None), Breakout);
}

/// With every feature neutral, p = 1/(1 + R_T1) and the expected R is 0: allowed at the low tier.
#[test]
fn neutral_setup_has_zero_expected_r_and_low_tier() -> TestResult {
    let m15 = flat_m15(6, 100, 100.0)?;
    let mut neutral = input(&m15, &[], 1.5);
    neutral.symbol = Symbol::ETH; // no round number inside [99.4, 99.9]
    neutral.side = Side::Short;
    neutral.kind = CardKind::RF;
    neutral.variant = CardVariant::RfR;
    neutral.zone_lo = px(100.1);
    neutral.zone_hi = px(100.6);
    let reading = evaluate_score(&neutral, &ScorePolicy::V60);
    assert_eq!(reading.tilt, 0, "{reading:?}");
    assert_eq!(reading.p_e8, 40_000_000);
    assert!(reading.expected_r_e8.abs() <= 1);
    assert!(reading.enter);
    assert_eq!(reading.tier, SizeTier::Low);
    Ok(())
}

/// Against the daily trend with a chased move and no sweep: negative expected R → refused.
#[test]
fn adverse_features_refuse_the_entry() -> TestResult {
    let mut m15 = flat_m15(6, 100, 100.0)?;
    // The last 4 h rose 4.0 with ATR_15m 1.0 (≥ 1 ATR_1H ≈ 2.0): a long chases the move.
    let n = m15.len();
    for (k, b) in m15[n - 17..].iter_mut().enumerate() {
        let c = 100.0 + 0.25 * k as f64;
        *b = bar(
            Tf::M15,
            b.bar.open_time.0,
            c - 0.1,
            c + 0.1,
            c - 0.2,
            c,
            100,
        )?;
    }
    let mut chase = input(&m15, &[], 1.5);
    chase.symbol = Symbol::ETH;
    chase.map_bias = Some(MapBias::Down);
    chase.alignment = Some(Alignment::Against);
    let reading = evaluate_score(&chase, &ScorePolicy::V60);
    assert_eq!(reading.playbook, Playbook::CounterTrend);
    assert_eq!(
        (reading.features.trend, reading.features.overextended),
        (-1, -1)
    );
    assert!(reading.expected_r_e8 < 0, "{reading:?}");
    assert!(!reading.enter);
    // The v59 arm never refuses.
    assert!(evaluate_score(&chase, &ScorePolicy::OFF).enter);
    Ok(())
}

/// With-trend support bounce after a 4 h flush, a sweep-reclaim trigger at a round number, on 2×
/// volume: high tier.
#[test]
fn aligned_sweep_reclaim_at_support_is_high_tier() -> TestResult {
    let mut m15 = flat_m15(6, 200, 100.0)?;
    let n = m15.len();
    for (k, b) in m15[n - 17..n - 1].iter_mut().enumerate() {
        let c = 104.0 - 0.25 * k as f64;
        *b = bar(
            Tf::M15,
            b.bar.open_time.0,
            c + 0.1,
            c + 0.2,
            c - 0.1,
            c,
            100,
        )?;
    }
    let mut setup = input(&m15, &[], 1.5);
    setup.symbol = Symbol::SOL; // 100 is a SOL round number (step 10) inside [99.4, 100.2]
    setup.zone_hi = px(100.2);
    setup.map_bias = Some(MapBias::Up);
    setup.alignment = Some(Alignment::With);
    setup.trigger = TriggerEventKind::SweepReclaim;
    let reading = evaluate_score(&setup, &ScorePolicy::V60);
    let f = reading.features;
    assert_eq!(
        (
            f.trend,
            f.overextended,
            f.support_long,
            f.round_number,
            f.sweep,
            f.rvol
        ),
        (1, 1, 1, 1, 1, 1),
        "{reading:?}"
    );
    assert_eq!(reading.playbook, Playbook::TrendPullback);
    assert!(reading.enter);
    assert_eq!(reading.tier, SizeTier::High, "{reading:?}");
    Ok(())
}

/// D-63: tiers low < 0.10R ×0.5 · base ×1.0 · high ≥ 0.30R ×2.0 · top ≥ 0.60R ×3.0 under V61;
/// V60 keeps ×1.5 for high and top; the OFF arm reads every reading as Base ×1.0.
#[test]
fn d63_tiers_scale_r0_from_half_to_three() {
    let v61 = ScorePolicy::V61;
    let e8 = |r: f64| (r * 1e8).round() as i64;
    let rate = |r: f64| Rate((r * 1e8).round() as i64);
    for (er, tier, mult) in [
        (-0.05, SizeTier::Low, 0.5),
        (0.0999, SizeTier::Low, 0.5),
        (0.10, SizeTier::Base, 1.0),
        (0.2999, SizeTier::Base, 1.0),
        (0.30, SizeTier::High, 2.0),
        (0.5999, SizeTier::High, 2.0),
        (0.60, SizeTier::Top, 3.0),
        (1.50, SizeTier::Top, 3.0),
    ] {
        assert_eq!(v61.read_tier(e8(er)), tier, "{er}");
        assert_eq!(tier.read_multiplier(&v61), rate(mult), "{er}");
    }
    assert_eq!(SizeTier::High.read_multiplier(&ScorePolicy::V60), rate(1.5));
    assert_eq!(SizeTier::Top.read_multiplier(&ScorePolicy::V60), rate(1.5));
    assert_eq!(SizeTier::Base.read_multiplier(&ScorePolicy::OFF), rate(1.0));
}

/// CHoCH (5m): after the episode low, a close above the high of the three bars before the low.
#[test]
fn choch_reads_the_first_opposite_structure_break() -> TestResult {
    let m15 = flat_m15(6, 100, 100.0)?;
    let start = T0 + 5 * DAY_US;
    let path = [
        (101.0, 100.5),
        (100.8, 100.2),
        (100.4, 99.9),
        (99.9, 99.0),
        (99.6, 99.4),
        (101.5, 101.2),
    ];
    let mut m5 = Vec::new();
    for (i, (h, c)) in path.iter().enumerate() {
        let low = if i == 3 { 98.5 } else { c - 0.3 };
        m5.push(bar(
            Tf::M5,
            start + i as i64 * 5 * MIN_US,
            *c,
            *h,
            low,
            *c,
            10,
        )?);
    }
    let mut setup = input(&m15, &m5, 1.5);
    setup.episode_start = Ts(start);
    assert_eq!(evaluate_score(&setup, &ScorePolicy::V60).features.choch, 1);
    setup.m5 = &m5[..5];
    assert_eq!(evaluate_score(&setup, &ScorePolicy::V60).features.choch, 0);
    Ok(())
}

/// A fraction in percent as e8 (`pct(2.0)` = +2 %).
fn pct(percent: f64) -> Option<Rate> {
    Some(Rate((percent * 1e6).round() as i64))
}

/// A plain ratio as e8 (`ratio(2.0)` = 2.0).
fn ratio(value: f64) -> Option<Rate> {
    Some(Rate((value * 1e8).round() as i64))
}

/// Sets the card shape of a playbook on a neutral input (D-59 classification).
fn shape(input: &mut ScoreInput<'_>, playbook: Playbook, side: Side) {
    let (kind, variant, bias) = match (playbook, side) {
        (Playbook::TrendPullback, Side::Long) => (CardKind::SB, CardVariant::SbR, MapBias::Up),
        (Playbook::TrendPullback, Side::Short) => (CardKind::RF, CardVariant::RfR, MapBias::Down),
        (Playbook::CounterTrend, Side::Long) => (CardKind::SB, CardVariant::SbR, MapBias::Down),
        (Playbook::CounterTrend, Side::Short) => (CardKind::RF, CardVariant::RfR, MapBias::Up),
        (Playbook::FailedBreak, Side::Long) => (CardKind::SB, CardVariant::SbS, MapBias::Neutral),
        (Playbook::FailedBreak, Side::Short) => (CardKind::RF, CardVariant::RfU, MapBias::Neutral),
        (Playbook::Breakout, Side::Long) => (CardKind::RB, CardVariant::RbR, MapBias::Neutral),
        (Playbook::Breakout, Side::Short) => (CardKind::SX, CardVariant::SxA, MapBias::Neutral),
    };
    input.side = side;
    input.kind = kind;
    input.variant = variant;
    input.map_bias = Some(bias);
    input.flow = Some(Direction::Range);
}

fn read_v61(input: &ScoreInput<'_>, playbook: Playbook) -> ScoreFeatures {
    let reading = evaluate_score(input, &ScorePolicy::V61);
    assert_eq!(reading.playbook, playbook, "{reading:?}");
    reading.features
}

/// D-65 ①: with the entry and OI building → TrendPullback / Breakout +1, unwinding −1; against
/// the entry and OI unwinding (exhaustion) → CounterTrend / FailedBreak +1, building −1; the
/// off-diagonals and a change inside ±2 % read 0.
#[test]
fn d65_oi_reads_the_price_oi_quadrant_per_playbook() -> TestResult {
    use Playbook::*;
    let m15 = flat_m15(6, 100, 100.0)?;
    // (playbook, side, price 4h %, OI 4h %, expected)
    let table = [
        (TrendPullback, Side::Long, 1.0, 3.0, 1),
        (TrendPullback, Side::Long, 1.0, -3.0, -1),
        (TrendPullback, Side::Long, 1.0, 1.9, 0),
        (TrendPullback, Side::Long, -1.0, 3.0, 0),
        (TrendPullback, Side::Short, -1.0, 3.0, 1),
        (TrendPullback, Side::Short, 1.0, 3.0, 0),
        (Breakout, Side::Long, 1.0, 2.0, 1),
        (Breakout, Side::Short, -1.0, -2.0, -1),
        (Breakout, Side::Long, -1.0, -3.0, 0),
        (CounterTrend, Side::Long, -1.0, -3.0, 1),
        (CounterTrend, Side::Long, -1.0, 3.0, -1),
        (CounterTrend, Side::Long, 1.0, -3.0, 0),
        (CounterTrend, Side::Short, 1.0, -3.0, 1),
        (FailedBreak, Side::Long, -1.0, -3.0, 1),
        (FailedBreak, Side::Short, 1.0, 3.0, -1),
        (FailedBreak, Side::Short, -1.0, -3.0, 0),
    ];
    for (playbook, side, price, oi, expected) in table {
        let mut setup = input(&m15, &[], 1.5);
        shape(&mut setup, playbook, side);
        setup.external.price_change_4h = pct(price);
        setup.external.oi_change_4h = pct(oi);
        let f = read_v61(&setup, playbook);
        assert_eq!(f.oi, expected, "{playbook:?} {side:?} price {price} oi {oi}");
    }
    let mut missing = input(&m15, &[], 1.5);
    missing.external.oi_change_4h = pct(5.0);
    assert_eq!(read_v61(&missing, TrendPullback).oi, 0, "no price change: 0");
    Ok(())
}

/// D-65 ② ③ ④: funding (the crowd paying on the other side +1), the kline taker ratio and the
/// global L/S ratio, long and short, with the ±threshold edges.
#[test]
fn d65_funding_cvd_and_crowd_sign_tables() -> TestResult {
    let m15 = flat_m15(6, 100, 100.0)?;
    let read = |side: Side, external: ExternalReadings| -> ScoreFeatures {
        let mut setup = input(&m15, &[], 1.5);
        shape(&mut setup, Playbook::CounterTrend, side);
        setup.external = external;
        read_v61(&setup, Playbook::CounterTrend)
    };
    let funding = |side, rate| {
        read(side, ExternalReadings { funding_rate: rate, ..ExternalReadings::default() }).funding
    };
    assert_eq!(funding(Side::Long, ratio(-0.0006)), 1, "long, shorts pay");
    assert_eq!(funding(Side::Long, ratio(0.0006)), -1, "long, longs pay");
    assert_eq!(funding(Side::Short, ratio(0.0005)), 1, "short, longs pay (edge)");
    assert_eq!(funding(Side::Short, ratio(-0.0006)), -1);
    assert_eq!(funding(Side::Long, ratio(0.0004)), 0, "inside the RF4 threshold");
    assert_eq!(funding(Side::Long, None), 0);
    let cvd = |side, value| {
        read(side, ExternalReadings { cvd_ratio_1h: value, ..ExternalReadings::default() }).cvd
    };
    assert_eq!(cvd(Side::Long, ratio(0.10)), 1);
    assert_eq!(cvd(Side::Long, ratio(-0.12)), -1);
    assert_eq!(cvd(Side::Short, ratio(0.12)), -1);
    assert_eq!(cvd(Side::Short, ratio(-0.10)), 1);
    assert_eq!(cvd(Side::Long, ratio(0.09)), 0);
    let crowd = |side, value| {
        read(side, ExternalReadings { crowd_ls: value, ..ExternalReadings::default() }).crowd
    };
    assert_eq!(crowd(Side::Long, ratio(2.0)), -1, "crowd long: long −1");
    assert_eq!(crowd(Side::Short, ratio(2.1)), 1, "crowd long: short +1");
    assert_eq!(crowd(Side::Long, ratio(0.7)), 1, "crowd short: long +1");
    assert_eq!(crowd(Side::Short, ratio(0.6)), -1, "crowd short: short −1");
    assert_eq!(crowd(Side::Long, ratio(1.2)), 0);
    Ok(())
}

/// D-65 ⑤: alts only; ≥ +2 % relative strength = long +1 · short −1, ≤ −2 % the mirror; BTC 0.
#[test]
fn d65_rs_reads_relative_strength_for_alts_only() -> TestResult {
    let m15 = flat_m15(6, 100, 100.0)?;
    let rs = |symbol: Symbol, side: Side, value: Option<Rate>| -> i8 {
        let mut setup = input(&m15, &[], 1.5);
        shape(&mut setup, Playbook::TrendPullback, side);
        setup.symbol = symbol;
        setup.external.rs_24h = value;
        read_v61(&setup, Playbook::TrendPullback).rs
    };
    assert_eq!(rs(Symbol::SOL, Side::Long, pct(2.0)), 1);
    assert_eq!(rs(Symbol::SOL, Side::Short, pct(3.0)), -1);
    assert_eq!(rs(Symbol::ETH, Side::Short, pct(-2.5)), 1);
    assert_eq!(rs(Symbol::XRP, Side::Long, pct(-2.0)), -1);
    assert_eq!(rs(Symbol::BNB, Side::Long, pct(1.9)), 0);
    assert_eq!(rs(Symbol::BTC, Side::Long, pct(5.0)), 0, "BTC reads 0");
    assert_eq!(rs(Symbol::SOL, Side::Long, None), 0);
    Ok(())
}

/// D-65 weights move the tilt under V61 (TrendPullback long: oi 15 + funding 10 + cvd 15 + crowd
/// 10 + rs 15 = 65); V60 and the OFF arm read the same readings as 0.
#[test]
fn d65_external_features_tilt_v61_only() -> TestResult {
    let m15 = flat_m15(6, 100, 100.0)?;
    let mut setup = input(&m15, &[], 1.5);
    shape(&mut setup, Playbook::TrendPullback, Side::Long);
    setup.symbol = Symbol::ETH; // no round number inside [99.4, 99.9]
    setup.external = ExternalReadings {
        oi_change_4h: pct(3.0),
        price_change_4h: pct(1.0),
        funding_rate: ratio(-0.001),
        cvd_ratio_1h: ratio(0.2),
        crowd_ls: ratio(0.5),
        rs_24h: pct(4.0),
    };
    let v60 = evaluate_score(&setup, &ScorePolicy::V60);
    // The D-64 multipliers off, so the delta is the external weights alone.
    let mut flat = ScorePolicy::V61;
    flat.regime = false;
    let v61 = evaluate_score(&setup, &flat);
    let external = |f: ScoreFeatures| (f.oi, f.funding, f.cvd, f.crowd, f.rs);
    assert_eq!(external(v60.features), (0, 0, 0, 0, 0), "V60 keeps them off");
    assert_eq!(external(v61.features), (1, 1, 1, 1, 1));
    assert_eq!(v61.tilt - v60.tilt, 65, "{v60:?} {v61:?}");
    let off = evaluate_score(&setup, &ScorePolicy::OFF);
    assert_eq!(external(off.features), (0, 0, 0, 0, 0));
    assert!(v61.build_feature_note().contains("oi+,funding+,cvd+,crowd+,rs+"));
    Ok(())
}

/// Six days of flat 15m bars whose last day has twice the range (realized-volatility ratio 2.0).
fn high_vol_m15() -> Result<Vec<TriggerBar>, Box<dyn std::error::Error>> {
    let mut m15 = flat_m15(6, 100, 100.0)?;
    let n = m15.len();
    for b in m15[n - 96..].iter_mut() {
        *b = bar(Tf::M15, b.bar.open_time.0, 100.0, 101.0, 99.0, 100.0, 100)?;
    }
    Ok(m15)
}

/// D-64 order HighVol → Trend → Range: a high-volatility day with a trend bias is HighVol; the
/// DVOL arm needs +10 %; Trend needs the D1 bias and the 4H flow in the same direction.
#[test]
fn d64_regime_decision_order() -> TestResult {
    let dvol = DvolPolicy::INITIAL;
    let (up, down) = (Some(MapBias::Up), Some(MapBias::Down));
    let (flow_up, flow_down) = (Some(Direction::Up), Some(Direction::Down));
    assert_eq!(evaluate_regime(true, None, up, flow_up, &dvol), Regime::HighVol);
    assert_eq!(
        evaluate_regime(false, Some(Rate(10_000_000)), down, flow_down, &dvol),
        Regime::HighVol,
        "DVOL +10 % (edge)"
    );
    assert_eq!(
        evaluate_regime(false, Some(Rate(9_999_999)), down, flow_down, &dvol),
        Regime::Trend
    );
    assert_eq!(evaluate_regime(false, None, up, flow_up, &dvol), Regime::Trend);
    assert_eq!(evaluate_regime(false, None, up, flow_down, &dvol), Regime::Range);
    assert_eq!(
        evaluate_regime(false, None, Some(MapBias::Neutral), flow_up, &dvol),
        Regime::Range
    );
    assert_eq!(evaluate_regime(false, None, None, None, &dvol), Regime::Range);
    // Through the score: the high-volatility day with an Up bias and Up flow reads HighVol.
    let m15 = high_vol_m15()?;
    let mut setup = input(&m15, &[], 1.5);
    setup.map_bias = up;
    setup.flow = flow_up;
    let reading = evaluate_score(&setup, &ScorePolicy::V61);
    assert_eq!(reading.features.high_vol, 1, "{reading:?}");
    assert_eq!(reading.regime, Regime::HighVol);
    Ok(())
}

/// One feature per regime, V61 with and without the multipliers: Trend trend 20 → 30, Range
/// sweep 20 → 25, HighVol round 10 → 5 (TrendPullback long).
#[test]
fn d64_multipliers_scale_one_feature_per_regime() -> TestResult {
    let mut flat = ScorePolicy::V61;
    flat.regime = false;
    let delta = |setup: &ScoreInput<'_>, regime: Regime| -> i32 {
        let on = evaluate_score(setup, &ScorePolicy::V61);
        let off = evaluate_score(setup, &flat);
        assert_eq!(on.regime, regime, "{on:?}");
        assert_eq!(off.regime, regime, "the regime is recorded with the multipliers off");
        assert_eq!(on.features, off.features);
        on.tilt - off.tilt
    };
    let m15 = flat_m15(6, 100, 100.0)?;
    // Trend: trend +1 (weight 20 × 1.5).
    let mut trend = input(&m15, &[], 1.5);
    trend.symbol = Symbol::ETH;
    trend.map_bias = Some(MapBias::Up);
    trend.flow = Some(Direction::Up);
    assert_eq!(delta(&trend, Regime::Trend), 10);
    // Range: sweep +1 (weight 20 × 1.25), nothing else fires.
    let mut range = input(&m15, &[], 1.5);
    range.symbol = Symbol::ETH;
    range.trigger = TriggerEventKind::SweepReclaim;
    assert_eq!(delta(&range, Regime::Range), 5);
    // HighVol: round number +1 (weight 10 × 0.5); the high_vol feature itself is ×1.0.
    let hv = high_vol_m15()?;
    let mut high = input(&hv, &[], 1.5);
    high.symbol = Symbol::SOL; // 100 is a SOL round number
    high.zone_hi = px(100.2);
    assert_eq!(delta(&high, Regime::HighVol), -5);
    Ok(())
}

/// Weight × multiplier rounds to an integer hundredth half away from zero, integer math only.
#[test]
fn d64_scaled_weights_round_half_away_from_zero() {
    for (weight, multiplier, expected) in [
        (15, 75, 11),
        (10, 125, 13),
        (30, 125, 38),
        (20, 150, 30),
        (-10, 125, -13),
        (-20, 50, -10),
        (-20, 150, -30),
        (0, 125, 0),
        (40, 100, 40),
        (-10, 100, -10),
    ] {
        assert_eq!(
            compute_scaled_weight(weight, multiplier),
            expected,
            "{weight} × {multiplier}"
        );
    }
}

fn anchor(top_tf: Tf, members: u32, swing_members: u32) -> Option<AnchorStrength> {
    Some(AnchorStrength {
        top_tf,
        members,
        swing_members,
    })
}

/// D-66 classes: strong = top TF ≥ D1 or ≥ 3 swing members; weak = top TF ≤ sTF and ≤ 1 member;
/// else medium.
#[test]
fn d66_strength_classification_table() -> TestResult {
    let rule = StrengthPolicy::INITIAL;
    for (top_tf, members, swings, stf, expected) in [
        (Tf::D1, 1, 0, Tf::H1, ZoneStrength::Strong),
        (Tf::W1, 2, 0, Tf::H4, ZoneStrength::Strong),
        (Tf::H1, 3, 3, Tf::H1, ZoneStrength::Strong),
        (Tf::H1, 1, 1, Tf::H1, ZoneStrength::Weak),
        (Tf::H1, 1, 0, Tf::H4, ZoneStrength::Weak),
        (Tf::M15, 1, 1, Tf::M15, ZoneStrength::Weak),
        (Tf::H1, 2, 2, Tf::H1, ZoneStrength::Medium),
        (Tf::H4, 1, 1, Tf::H1, ZoneStrength::Medium),
        (Tf::H4, 2, 2, Tf::H4, ZoneStrength::Medium),
    ] {
        let facts = anchor(top_tf, members, swings).ok_or("facts")?;
        assert_eq!(
            classify_strength(&facts, stf, &rule),
            expected,
            "{top_tf:?} m{members} s{swings} on {stf:?}"
        );
    }
    Ok(())
}

/// D-66 feature: rejection playbooks strong +1 · weak −1; Breakout inverts (breaking a strong zone
/// −1, a weak one +1); medium, missing facts and the V60 arm read 0; V61 weights 10/10/10/15.
#[test]
fn d66_strength_feature_inverts_for_breakouts() -> TestResult {
    let m15 = flat_m15(6, 100, 100.0)?;
    let strong = anchor(Tf::D1, 4, 3);
    let weak = anchor(Tf::H1, 1, 1);
    let medium = anchor(Tf::H4, 2, 1);
    for (playbook, side) in [
        (Playbook::TrendPullback, Side::Long),
        (Playbook::CounterTrend, Side::Short),
        (Playbook::FailedBreak, Side::Long),
        (Playbook::Breakout, Side::Long),
        (Playbook::Breakout, Side::Short),
    ] {
        let sign = if playbook == Playbook::Breakout { -1 } else { 1 };
        for (facts, expected) in [(strong, sign), (weak, -sign), (medium, 0), (None, 0)] {
            let mut setup = input(&m15, &[], 1.5);
            shape(&mut setup, playbook, side);
            setup.anchor_strength = facts;
            assert_eq!(
                read_v61(&setup, playbook).strength,
                expected,
                "{playbook:?} {side:?} {facts:?}"
            );
            assert_eq!(evaluate_score(&setup, &ScorePolicy::V60).features.strength, 0);
        }
    }
    let weights = ScorePolicy::V61;
    assert_eq!(
        (
            weights.trend_pullback.strength,
            weights.counter_trend.strength,
            weights.failed_break.strength,
            weights.breakout.strength
        ),
        (10, 10, 10, 15)
    );
    Ok(())
}

/// v61 test #1 (ARCHITECTURE §1-4 kernel purity): the integer fixed-point logistic reproduces
/// the f64 `p = 1/(1 + e^-(ln(1/R) + t))` it replaced; the references below are that f64 form,
/// rounded to e8 (computed offline — the kernel crates' clippy forbids `ln` / `exp`, tests too).
#[test]
fn fixed_point_logistic_matches_the_float_form() {
    let references: [(i64, i32, i64, i64); 8] = [
        (1_000_000, -600, 19_863_782, -79_937_580),
        (50_000_000, -150, 30_856_155, -53_715_768),
        (100_000_000, 0, 50_000_000, 0),
        (150_000_000, 40, 49_863_373, 24_658_432),
        (150_000_000, -90, 21_324_669, -46_688_329),
        (300_000_000, 120, 52_532_524, 110_130_095),
        (5_000_000_000, 600, 88_972_910, 4_437_618_423),
        (100_000_000, 333, 96_544_377, 93_088_754),
    ];
    for (room_e8, tilt, p_e8, er_e8) in references {
        let (p, er) = compute_logistic(Rate(room_e8), tilt);
        assert!((p - p_e8).abs() <= 1, "{room_e8} {tilt}: p {p} vs {p_e8}");
        assert!((er - er_e8).abs() <= 1, "{room_e8} {tilt}: R {er} vs {er_e8}");
    }
    assert_eq!(compute_logistic(Rate(0), 40), (100_000_000, 0), "no room: p 1, R 0");
}

/// D-72: the indicator features read from the card side; missing readings read 0.
#[test]
fn d72_indicator_features_orient_by_side_and_read_zero_when_missing() {
    use crypto_scenario::score::{IndicatorReadings, IndicatorThresholds, read_indicator_features};
    let readings = IndicatorReadings {
        donchian_4h: Some(1),
        qh_imbalance: Some(Rate(30_000_000)),
        vwap_side: Some(1),
        ema_stack: Some(1),
        compression_rank: Some(Rate(10_000_000)),
        rsi: Some(Rate(55 * 100_000_000)),
        supertrend: Some(1),
    };
    let t = IndicatorThresholds::INITIAL;
    let long = read_indicator_features(&readings, Side::Long, &t);
    assert_eq!(
        long.read_named().map(|(_, x)| x),
        [1, 1, 1, 1, 1, 1, 1],
        "{long:?}"
    );
    let short = read_indicator_features(&readings, Side::Short, &t);
    // Compression is direction-free; RSI 55 sits inside the short range [20, 60].
    assert_eq!(
        short.read_named().map(|(_, x)| x),
        [-1, -1, -1, -1, 1, 1, -1]
    );
    let missing = read_indicator_features(&IndicatorReadings::default(), Side::Long, &t);
    assert_eq!(missing.read_named().map(|(_, x)| x), [0; 7]);
    // RSI below 30 is against a long; a weak imbalance reads 0.
    let weak = IndicatorReadings {
        qh_imbalance: Some(Rate(10_000_000)),
        rsi: Some(Rate(25 * 100_000_000)),
        ..IndicatorReadings::default()
    };
    let weak = read_indicator_features(&weak, Side::Long, &t);
    assert_eq!((weak.qh_imbalance, weak.rsi), (0, -1));
}

/// D-72: weights only on the Breakout `donchian` (12) and every playbook's `qh_imbalance` (8); the
/// recorded features add nothing; the V61 arm reads every indicator feature as 0.
#[test]
fn d72_weights_tilt_only_donchian_breakouts_and_quarter_hour_imbalance() -> TestResult {
    use crypto_scenario::score::{IndicatorPlaybookWeights, IndicatorReadings, Playbook};
    let all_up = IndicatorReadings {
        donchian_4h: Some(1),
        qh_imbalance: Some(Rate(30_000_000)),
        vwap_side: Some(1),
        ema_stack: Some(1),
        compression_rank: Some(Rate(0)),
        rsi: Some(Rate(60 * 100_000_000)),
        supertrend: Some(1),
    };
    let features = crypto_scenario::score::read_indicator_features(
        &all_up,
        Side::Long,
        &crypto_scenario::score::IndicatorThresholds::INITIAL,
    );
    let w = IndicatorPlaybookWeights::V62;
    assert_eq!(w.read(Playbook::Breakout).compute_tilt(&features), 20);
    assert_eq!(w.read(Playbook::TrendPullback).compute_tilt(&features), 8);
    assert_eq!(w.read(Playbook::CounterTrend).compute_tilt(&features), 8);
    assert_eq!(
        IndicatorPlaybookWeights::ZERO
            .read(Playbook::Breakout)
            .compute_tilt(&features),
        0
    );
    // End to end: the same input scores 8 hundredths higher under V62 than V61 (TrendPullback).
    let (m15, m5) = (Vec::new(), Vec::new());
    let mut scored = input(&m15, &m5, 2.0);
    scored.indicators = all_up;
    let v61 = evaluate_score(&scored, &ScorePolicy::V61);
    let v62 = evaluate_score(&scored, &ScorePolicy::V62);
    assert_eq!(v61.features.indicators.read_named().map(|(_, x)| x), [0; 7]);
    assert_eq!(
        v62.tilt - v61.tilt,
        w.read(v62.playbook).compute_tilt(&v62.features.indicators)
    );
    Ok(())
}

/// A 15m series whose last 4 h rose 4.0 (ATR_15m 1.0, so ≥ 1 ATR_1H ≈ 2.0).
fn rising_m15() -> Result<Vec<TriggerBar>, Box<dyn std::error::Error>> {
    let mut m15 = flat_m15(6, 100, 100.0)?;
    let n = m15.len();
    for (k, b) in m15[n - 17..].iter_mut().enumerate() {
        let c = 100.0 + 0.25 * k as f64;
        *b = bar(
            Tf::M15,
            b.bar.open_time.0,
            c - 0.1,
            c + 0.1,
            c - 0.2,
            c,
            100,
        )?;
    }
    Ok(m15)
}

/// D-3 ⓐ (engine v63, 2026-10-14 pre-shadow review S-1): odds on the gross distance ratio, payoff
/// on the net room. A neutral setup reads its costs (R_gross 2.0, R_net 1.8: p = 1/3, expected R
/// = 2.8/3 − 1 ≈ −0.0667); with R_gross = R_net it is the net-room logistic exactly.
#[test]
fn d3_gross_odds_charge_a_neutral_setup_its_costs() -> TestResult {
    let (p, er) = compute_logistic_gross(Rate(200_000_000), Rate(180_000_000), 0);
    assert!((p - 33_333_333).abs() <= 1, "p {p}");
    assert!((er + 6_666_667).abs() <= 1, "R {er}");
    for (room, tilt) in [(150_000_000, 40), (300_000_000, -90), (100_000_000, 0)] {
        assert_eq!(
            compute_logistic_gross(Rate(room), Rate(room), tilt),
            compute_logistic(Rate(room), tilt)
        );
    }
    let m15 = flat_m15(6, 100, 100.0)?;
    let mut setup = input(&m15, &[], 1.8);
    setup.gross_room_r = Some(Rate(200_000_000));
    let v62 = evaluate_score(&setup, &ScorePolicy::V62);
    let v63 = evaluate_score(&setup, &ScorePolicy::V63);
    assert_eq!(v62.tilt, v63.tilt);
    assert!(v63.expected_r_e8 < v62.expected_r_e8, "{v62:?} {v63:?}");
    Ok(())
}

/// D-4 ⓑ (engine v63, S-5): the D-59 second condition — the card follows the bias while the 4H flow
/// runs against it — earns no trend credit; against the bias the reading stays −1. ⓐ CounterTrend
/// reads no regime multiplier: under a Down/Down Trend regime a long's −1 trend weighs 20, not 30.
#[test]
fn d4_counter_trend_reads_plain_weights() -> TestResult {
    let m15 = flat_m15(6, 100, 100.0)?;
    let mut setup = input(&m15, &[], 1.5);
    setup.map_bias = Some(MapBias::Up);
    setup.flow = Some(Direction::Down);
    let v62 = evaluate_score(&setup, &ScorePolicy::V62);
    let v63 = evaluate_score(&setup, &ScorePolicy::V63);
    assert_eq!(v62.playbook, Playbook::CounterTrend);
    assert_eq!((v62.features.trend, v63.features.trend), (1, 0));
    setup.map_bias = Some(MapBias::Down);
    let v62 = evaluate_score(&setup, &ScorePolicy::V62);
    let v63 = evaluate_score(&setup, &ScorePolicy::V63);
    assert_eq!((v62.regime, v62.playbook), (Regime::Trend, Playbook::CounterTrend));
    assert_eq!((v62.features.trend, v63.features.trend), (-1, -1));
    assert_eq!(v63.tilt - v62.tilt, 10, "{v62:?} {v63:?}");
    Ok(())
}

/// D-1 companion (engine v63): under a TURN bias (a W1 fallback held NEUTRAL) a short against a
/// rising 4H flow is no "reversal after a stretch"; a RANGE-sourced box keeps the reading.
#[test]
fn d1_turn_bias_gives_no_reversal_credit_against_the_4h_flow() -> TestResult {
    let m15 = rising_m15()?;
    let mut short = input(&m15, &[], 1.5);
    short.side = Side::Short;
    short.kind = CardKind::RF;
    short.variant = CardVariant::RfR;
    short.map_bias = Some(MapBias::Neutral);
    short.map_bias_source = Some(MapBiasSource::Turn);
    short.flow = Some(Direction::Up);
    let v62 = evaluate_score(&short, &ScorePolicy::V62);
    let v63 = evaluate_score(&short, &ScorePolicy::V63);
    assert_eq!(v62.features.overextended, 1);
    assert_eq!(v63.features.overextended, 0);
    short.map_bias_source = Some(MapBiasSource::Range);
    assert_eq!(
        evaluate_score(&short, &ScorePolicy::V63).features.overextended,
        1
    );
    Ok(())
}

/// D-87 (engine v64) reachability, constructed input (no recorded v60/v63 short RF refusal is kept
/// in the repository): an XRP short RF in a NEUTRAL box whose zone holds a round number (10 × the
/// Range row ×1.5 = 15 hundredths) against costs R_gross 1.4 / R_net 1.2, whose gate needs
/// t ≥ 100·ln(1.4/1.2) ≈ 15.4 (design C2). V63 refuses it; V64 adds `resistance_short` 5 and
/// enters.
#[test]
fn d87_resistance_short_lifts_a_short_rf_over_the_gate() -> TestResult {
    let m15 = flat_m15(6, 100, 100.0)?;
    let mut short = input(&m15, &[], 1.2);
    short.symbol = Symbol::XRP;
    short.side = Side::Short;
    short.kind = CardKind::RF;
    short.variant = CardVariant::RfR;
    short.gross_room_r = Some(Rate(140_000_000));
    let v63 = evaluate_score(&short, &ScorePolicy::V63);
    let v64 = evaluate_score(&short, &ScorePolicy::V64);
    assert_eq!((v63.playbook, v63.regime), (Playbook::TrendPullback, Regime::Range));
    assert_eq!((v63.features.round_number, v63.tilt), (1, 15), "{v63:?}");
    assert_eq!((v63.features.resistance_short, v64.features.resistance_short), (0, 1));
    assert_eq!(v64.tilt - v63.tilt, 5);
    assert!(!v63.enter && v63.expected_r_e8 < 0, "{v63:?}");
    assert!(v64.enter && v64.expected_r_e8 >= 0, "{v64:?}");
    assert!(v64.build_feature_note().contains("resistance_short+"));
    // CounterTrend (against an Up bias) reads the same weight.
    short.map_bias = Some(MapBias::Up);
    let v63 = evaluate_score(&short, &ScorePolicy::V63);
    let v64 = evaluate_score(&short, &ScorePolicy::V64);
    assert_eq!(v64.playbook, Playbook::CounterTrend);
    assert_eq!(v64.tilt - v63.tilt, 5);
    Ok(())
}

/// D-87: a long SB reads exactly as under V63; a short RF-U (FailedBreak) records the feature with
/// weight 0; the V63 policy and its readings keep their serialized bytes.
#[test]
fn d87_long_sb_unchanged_failed_break_weight_zero_v63_bytes_kept() -> TestResult {
    let m15 = flat_m15(6, 100, 100.0)?;
    let mut long = input(&m15, &[], 1.2);
    long.symbol = Symbol::XRP;
    long.gross_room_r = Some(Rate(140_000_000));
    let v63 = evaluate_score(&long, &ScorePolicy::V63);
    let v64 = evaluate_score(&long, &ScorePolicy::V64);
    assert_eq!(v63, v64);
    assert_eq!(v64.features.support_long, 1);
    assert_eq!(serde_json::to_string(&v63)?, serde_json::to_string(&v64)?);
    assert!(!serde_json::to_string(&v63)?.contains("resistance_short"));

    let mut failed = input(&m15, &[], 1.2);
    failed.symbol = Symbol::XRP;
    failed.gross_room_r = Some(Rate(140_000_000));
    failed.side = Side::Short;
    failed.kind = CardKind::RF;
    failed.variant = CardVariant::RfU;
    let v63 = evaluate_score(&failed, &ScorePolicy::V63);
    let v64 = evaluate_score(&failed, &ScorePolicy::V64);
    assert_eq!(v64.playbook, Playbook::FailedBreak);
    assert_eq!(v64.features.resistance_short, 1);
    assert_eq!(
        (v63.tilt, v63.p_e8, v63.expected_r_e8, v63.enter),
        (v64.tilt, v64.p_e8, v64.expected_r_e8, v64.enter)
    );
    assert!(serde_json::to_string(&v64)?.contains("\"resistance_short\":1"));

    let v63_policy = serde_json::to_string(&ScorePolicy::V63)?;
    assert!(!v63_policy.contains("resistance_short"));
    assert!(serde_json::to_string(&ScorePolicy::V64)?.contains("resistance_short"));
    assert_eq!(
        ScorePolicy {
            resistance_short: ScorePolicy::V63.resistance_short,
            ..ScorePolicy::V64
        },
        ScorePolicy::V63
    );
    Ok(())
}
