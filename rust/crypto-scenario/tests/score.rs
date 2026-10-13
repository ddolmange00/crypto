//! D-54 entry score: playbook classification, neutral base rate, gate and tiers, and the
//! deterministic feature readers (session_20261013_pro_pipeline_v60.md §8).
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{Px, Rate, Ts, Vol};
use crypto_domain::scenario::{CardKind, CardVariant};
use crypto_domain::symbol::{Side, Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Direction, MapBias};
use crypto_domain::trigger::TriggerEventKind;
use crypto_scenario::score::{
    Playbook, ScoreInput, ScorePolicy, SizeTier, classify_playbook, evaluate_score,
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
        flow: Some(Direction::Range),
        trigger: TriggerEventKind::Reject,
        zone_lo: px(99.4),
        zone_hi: px(99.9),
        net_room_r: Rate((room * 1e8) as i64),
        atr_15m: Some(1.0),
        m15,
        m5,
        episode_start: Ts(T0),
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
