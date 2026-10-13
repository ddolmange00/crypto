//! C40-07 · C40-08 (map/alignment part) · C40-09: trend 5 states, maturity, map bias, alignment tag
//! and BTC context (STRATEGY §4 STATE-01 ~ STATE-04; T09 · T29b · T41 · T69 · T74 · T76 · T109).
mod trend_fixture;

use crypto_domain::ids::{LevelId, ViewId};
use crypto_domain::level::{ApproachSide, Grade, LsmPhase};
use crypto_domain::num::{Px, Ts};
use crypto_domain::scenario::CardKind;
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Direction, Hazard, Health, MapBias, MapBiasSource};
use crypto_domain::trend::{Maturity, Rank};
use crypto_map::alignment::{BtcZoneState, MapFrame, apply_btc_context, build_map_frame};
use crypto_map::alignment::{compute_map_bias, evaluate_alignment, is_btc_scout_exception};
use crypto_map::alignment::read_btc_support_held;
use crypto_map::policy::{MapPolicy, TrendPolicy};
use crypto_map::trend::health::RetracementClass;
use crypto_map::trend::location::{LocationInput, compute_location};
use crypto_map::trend::maturity::evaluate_maturity;
use crypto_map::trend::{DefenseZoneState, TfTrend, TrendSide, assess_trend};
use crypto_map::trend::{build_transition_events, build_trend_context, evaluate_hazard};
use trend_fixture::*;

fn assess_h1(bars: &[crypto_domain::bar::Bar], index: usize) -> Fallible<TfTrend> {
    let (map, policy) = (MapPolicy::v3_initial(), TrendPolicy::v3_initial());
    Ok(assess_trend(Tf::H1, bars, close_at(index), &map, &policy)?)
}

fn confirmed_legs(trend: &TfTrend) -> Option<(TrendSide, u32)> {
    trend
        .legs
        .as_ref()
        .map(|legs| (legs.side, legs.confirmed_legs))
}

#[test]
fn up_and_down_need_ema_order_slope_and_swings_to_agree() -> TestResult {
    let up_path = rising_path(7);
    let last = up_path.last().ok_or("path")?.0;
    let up = assess_h1(&path_bars(&up_path)?, last)?;
    assert_eq!(up.direction, Direction::Up);
    let down = assess_h1(&path_bars(&mirror(&up_path))?, last)?;
    assert_eq!(down.direction, Direction::Down);
    Ok(())
}

/// v3.1 §I-1a D1 case: EMA20 above EMA50 while the slope is negative → TRANSITION.
#[test]
fn ema_order_against_slope_sign_is_transition() -> TestResult {
    // A stair-step rise (HH/HL, EMA20 above EMA50), then 60 bars drifting down: the SHORT-horizon
    // slope (1H 72 bars) turns negative before the EMA cross and against the swing structure.
    let mut anchors = vec![(0, 3000)];
    let (mut index, mut price) = (0, 3000);
    for _ in 0..12 {
        index += 15;
        price += 100;
        anchors.push((index, price));
        index += 10;
        price -= 40;
        anchors.push((index, price));
    }
    anchors.push((index + 60, price - 10));
    let trend = assess_h1(&path_bars(&anchors)?, index + 60)?;
    let readings = trend.readings;
    let (fast, slow) = (
        readings.ema_fast.ok_or("ema")?,
        readings.ema_slow.ok_or("ema")?,
    );
    assert!(fast.total_cmp(&slow).is_gt(), "EMA20 {fast} > EMA50 {slow}");
    assert!(
        readings
            .slope_atr_per_bar
            .ok_or("slope")?
            .total_cmp(&0.0)
            .is_lt()
    );
    assert_eq!(trend.direction, Direction::Transition);
    Ok(())
}

/// A contracting pattern (LH ∧ HL) after an up trend: no reading says down, not all say up.
#[test]
fn mixed_swings_without_a_conflict_are_range() -> TestResult {
    let mut anchors = rising_path(6);
    anchors.pop();
    anchors.extend([
        (300, 1200),
        (315, 1170),
        (330, 1195),
        (345, 1180),
        (355, 1188),
    ]);
    let last = anchors.last().ok_or("path")?.0;
    let trend = assess_h1(&path_bars(&anchors)?, last)?;
    let readings = trend.readings;
    assert!(readings.ema_fast.ok_or("ema")? > readings.ema_slow.ok_or("ema")?);
    assert!(readings.slope_atr_per_bar.ok_or("slope")? > 0.0);
    assert_eq!(trend.direction, Direction::Range);
    Ok(())
}

#[test]
fn short_input_leaves_direction_and_health_unknown() -> TestResult {
    let trend = assess_h1(&path_bars(&[(0, 1000), (8, 1040)])?, 8)?;
    assert_eq!(trend.direction, Direction::Unknown);
    assert_eq!(trend.health, Health::Unknown);
    Ok(())
}

/// T76: EARLY after the reversal, LATE, then an EMA flicker to TRANSITION keeps the leg count; the opposite structure resets
/// it and fires `opposite_structure_confirmed` once, at the confirming close.
#[test]
fn t76_flicker_keeps_the_leg_count_and_opposite_structure_resets_it() -> TestResult {
    let bars = path_bars(T76_PATH)?;
    let policy = TrendPolicy::v3_initial();
    let early = assess_h1(&bars, 175)?;
    assert_eq!(confirmed_legs(&early), Some((TrendSide::Up, 1)));
    assert_eq!(
        evaluate_maturity(&early, false, false, &policy)?,
        Maturity::Early
    );
    let late = assess_h1(&bars, 292)?;
    assert_eq!(late.direction, Direction::Up);
    assert_eq!(confirmed_legs(&late), Some((TrendSide::Up, 4)));
    assert_eq!(
        evaluate_maturity(&late, false, false, &policy)?,
        Maturity::Late
    );

    let flicker = assess_h1(&bars, 322)?;
    assert_eq!(flicker.direction, Direction::Transition);
    assert_eq!(confirmed_legs(&flicker), Some((TrendSide::Up, 4)));
    assert_eq!(
        evaluate_maturity(&flicker, false, false, &policy)?,
        Maturity::Late
    );

    let reset = assess_h1(&bars, 385)?;
    assert_eq!(confirmed_legs(&reset), Some((TrendSide::Down, 2)));
    let flip = reset.structure.flip.ok_or("flip")?;
    assert!(flip.opposite);
    assert_eq!(flip.origin.price, units(2450));
    let fired_at = |index| -> Fallible<bool> {
        let trend = assess_h1(&bars, index)?;
        Ok(build_transition_events(&trend, None)
            .opposite_structure_confirmed
            .is_some())
    };
    assert_eq!(flip.available_at, close_at(379));
    assert!(fired_at(379)? && !fired_at(378)? && !fired_at(380)?);
    Ok(())
}

/// STATE-01 ③: a retracement deeper than 61.8% of the impulse is BROKEN even while the higher low
/// holds; the same trend earlier in the pullback is not.
#[test]
fn retracement_beyond_the_invalid_cut_is_broken() -> TestResult {
    let bars = path_bars(T76_PATH)?;
    let early = assess_h1(&bars, 292)?;
    assert_ne!(
        early.health_readings.retracement,
        Some(RetracementClass::ContinuationInvalid)
    );
    assert_ne!(early.health, Health::Broken);
    let deep = assess_h1(&bars, 322)?;
    assert_eq!(
        deep.health_readings.retracement,
        Some(RetracementClass::ContinuationInvalid)
    );
    assert_eq!(deep.health, Health::Broken);
    Ok(())
}

/// MAJOR resistance view `a_s_above · A_s` above the last close, `A_s` wide.
fn resistance_at(trend: &TfTrend, a_s_above: f64) -> Fallible<crypto_domain::level::ZoneView> {
    let a_s = trend.atr.ok_or("A_s")?;
    let lo = Px(trend_close(trend)?.0 + (a_s_above * a_s * 1e8) as i64);
    view(7, lo, Px(lo.0 + (a_s * 1e8) as i64), Grade::Major, a_s)
}

fn trend_close(trend: &TfTrend) -> Fallible<Px> {
    Ok(trend.last_close.ok_or("close")?)
}

/// T29b · C40-09: EXHAUSTED ⇔ LATE ∧ failed extension (prior swing by < 0.25·A_s, or the leg-target
/// BREAK_FAIL flag) ∧ near a MAJOR resistance (≤ 1.0·A_s); the TrendContext carries it.
#[test]
fn t29b_exhausted_needs_late_failed_extension_and_near_major_resistance() -> TestResult {
    let (map, policy) = (MapPolicy::v3_initial(), TrendPolicy::v3_initial());
    let mut anchors = T76_PATH[..12].to_vec();
    anchors.extend([(285, 2201), (300, 2100)]);
    let stalled = assess_h1(&path_bars(&anchors)?, 292)?;
    let extended = assess_h1(&path_bars(T76_PATH)?, 292)?;
    let location = |trend: &TfTrend, a_s_above: f64| -> Fallible<_> {
        let a_s = trend.atr.ok_or("A_s")?;
        let views = [resistance_at(trend, a_s_above)?];
        let input = LocationInput {
            views: &views,
            price: trend_close(trend)?,
            a_s,
            atr_tf: a_s,
            round_trip_cost: units(1),
            side: trend.structure.side(),
        };
        Ok(compute_location(&input, &map)?)
    };
    let near = location(&stalled, 0.5)?;
    assert!(near.near_major && !location(&stalled, 1.5)?.near_major);
    let maturity =
        |trend, near_major, break_fail| evaluate_maturity(trend, near_major, break_fail, &policy);
    assert_eq!(maturity(&stalled, true, false)?, Maturity::Exhausted);
    assert_eq!(maturity(&stalled, false, false)?, Maturity::Late);
    assert_eq!(maturity(&extended, true, false)?, Maturity::Late);
    assert_eq!(maturity(&extended, true, true)?, Maturity::Exhausted);

    let frame = build_map_frame(Direction::Up, Some(Direction::Up), Direction::Up);
    let hazard = evaluate_hazard(None);
    let context = build_trend_context(&stalled, near, Maturity::Exhausted, hazard, &frame);
    assert!(context.location.near_major);
    assert_eq!(
        (context.tf, context.maturity),
        (Tf::H1, Maturity::Exhausted)
    );
    Ok(())
}

#[test]
fn hazard_follows_the_defending_zone_level_grammar() {
    let zone = |phase, opposite_accept| {
        Some(DefenseZoneState {
            phase,
            opposite_accept,
        })
    };
    let rows = [
        (None, Hazard::Low),
        (zone(LsmPhase::Idle, false), Hazard::Low),
        (zone(LsmPhase::Held, false), Hazard::Low),
        (zone(LsmPhase::Testing, false), Hazard::Rising),
        (zone(LsmPhase::BrokenProv, false), Hazard::High),
        (zone(LsmPhase::BrokenProv, true), Hazard::Confirmed),
        (zone(LsmPhase::Idle, true), Hazard::Confirmed),
    ];
    for (defense, expected) in rows {
        assert_eq!(evaluate_hazard(defense), expected, "{defense:?}");
    }
}

/// STATE-03: D1, else W1, else NEUTRAL; source TRANSITION whenever D1 or W1 is TRANSITION (T109
/// input); W1 MISSING (`None`) = D1 and below only (T41).
#[test]
fn map_bias_and_source_follow_d1_then_w1() {
    use Direction::{Down, Range, Transition, Unknown, Up};
    use MapBiasSource as S;
    let rows = [
        (Up, Some(Down), MapBias::Up, S::D1),
        (Down, None, MapBias::Down, S::D1),
        (Range, Some(Up), MapBias::Up, S::W1),
        (Unknown, Some(Down), MapBias::Down, S::W1),
        (Range, Some(Range), MapBias::Neutral, S::Range),
        (Range, None, MapBias::Neutral, S::Range),
        (Range, Some(Unknown), MapBias::Neutral, S::Range),
        (Transition, Some(Up), MapBias::Up, S::Transition),
        (Up, Some(Transition), MapBias::Up, S::Transition),
        (Transition, Some(Range), MapBias::Neutral, S::Transition),
        (Range, Some(Transition), MapBias::Neutral, S::Transition),
        (Transition, None, MapBias::Neutral, S::Transition),
        (Unknown, None, MapBias::Neutral, S::Transition),
        (Unknown, Some(Unknown), MapBias::Neutral, S::Transition),
    ];
    for (d1, w1, bias, source) in rows {
        assert_eq!(
            compute_map_bias(d1, w1),
            (bias, source),
            "D1 {d1:?} W1 {w1:?}"
        );
    }
}

/// STATE-04 single rule; AGAINST < NEUTRAL < WITH.
#[test]
fn alignment_single_rule_table() {
    use Alignment::{Against, Neutral, With};
    use Direction::{Down, Range, Transition, Unknown, Up};
    let frame = |map_bias, flow| MapFrame {
        map_bias,
        map_bias_source: MapBiasSource::D1,
        flow,
    };
    let rows = [
        (Side::Long, MapBias::Up, Up, With),
        (Side::Long, MapBias::Up, Range, With),
        (Side::Long, MapBias::Up, Down, Neutral),
        (Side::Long, MapBias::Up, Transition, Neutral),
        (Side::Long, MapBias::Up, Unknown, Neutral),
        (Side::Long, MapBias::Down, Up, Against),
        (Side::Long, MapBias::Down, Range, Against),
        (Side::Long, MapBias::Down, Transition, Against),
        (Side::Long, MapBias::Neutral, Up, Neutral),
        (Side::Long, MapBias::Neutral, Range, Neutral),
        (Side::Short, MapBias::Down, Down, With),
        (Side::Short, MapBias::Down, Range, With),
        (Side::Short, MapBias::Down, Up, Neutral),
        (Side::Short, MapBias::Up, Down, Against),
        (Side::Short, MapBias::Up, Up, Against),
        (Side::Short, MapBias::Neutral, Down, Neutral),
    ];
    for (side, map_bias, flow, expected) in rows {
        let got = evaluate_alignment(side, &frame(map_bias, flow));
        assert_eq!(got, expected, "{side:?} map {map_bias:?} flow {flow:?}");
    }
    assert!(Against < Neutral && Neutral < With);
}

/// T09 (v3 wording): a measured 4H down flow tags a long card, it never vetoes it.
#[test]
fn t09_a_4h_down_flow_tags_a_long_card_and_never_blocks_it() -> TestResult {
    let path = mirror(&rising_path(7));
    let last = path.last().ok_or("path")?.0;
    let bars = path_bars_tf(Tf::H4, &path)?;
    let decision_at = bars.last().ok_or("bars")?.close_time()?;
    let (map, policy) = (MapPolicy::v3_initial(), TrendPolicy::v3_initial());
    let h4 = assess_trend(Tf::H4, &bars, decision_at, &map, &policy)?;
    assert_eq!((bars.len(), h4.direction), (last + 1, Direction::Down));
    let tag = |d1| evaluate_alignment(Side::Long, &build_map_frame(d1, None, h4.direction));
    assert_eq!(tag(Direction::Down), Alignment::Against);
    assert_eq!(tag(Direction::Up), Alignment::Neutral);
    assert_eq!(tag(Direction::Range), Alignment::Neutral);
    Ok(())
}

fn btc(level: u64, approach: ApproachSide, phase: LsmPhase, at: Ts) -> BtcZoneState {
    BtcZoneState {
        view_id: ViewId {
            level_id: LevelId(level),
            sub_index: 0,
        },
        stf: Tf::H1,
        grade: Grade::Major,
        approach,
        phase,
        available_at: at,
    }
}

/// T74: BTC same-sTF MAJOR resistance TESTING/BROKEN_PROV caps an alt long at NEUTRAL (AGAINST
/// stays AGAINST); shorts mirror with MAJOR support; PIT on `available_at`.
#[test]
fn t74_btc_major_resistance_caps_alt_longs_at_neutral() {
    use Alignment::{Against, Neutral, With};
    let t = close_at(100);
    let testing = [btc(1, ApproachSide::Below, LsmPhase::Testing, t)];
    let apply = |alignment, side, symbol, stf, states: &[BtcZoneState]| {
        apply_btc_context(alignment, side, symbol, stf, t, states)
    };
    assert_eq!(
        apply(Against, Side::Long, Symbol::ETH, Tf::H1, &testing),
        Against
    );
    assert_eq!(
        apply(With, Side::Long, Symbol::ETH, Tf::H1, &testing),
        Neutral
    );
    assert_eq!(
        apply(With, Side::Short, Symbol::ETH, Tf::H1, &testing),
        With
    );
    assert_eq!(apply(With, Side::Long, Symbol::ETH, Tf::H4, &testing), With);
    assert_eq!(apply(With, Side::Long, Symbol::BTC, Tf::H1, &testing), With);
    let support = [btc(2, ApproachSide::Above, LsmPhase::BrokenProv, t)];
    assert_eq!(
        apply(With, Side::Short, Symbol::SOL, Tf::H1, &support),
        Neutral
    );
    let mut minor = testing;
    minor[0].grade = Grade::Minor;
    assert_eq!(apply(With, Side::Long, Symbol::ETH, Tf::H1, &minor), With);
    let future = [btc(
        1,
        ApproachSide::Below,
        LsmPhase::Testing,
        close_at(101),
    )];
    assert_eq!(apply(With, Side::Long, Symbol::ETH, Tf::H1, &future), With);
    let held_later = [testing[0], btc(1, ApproachSide::Below, LsmPhase::Held, t)];
    assert_eq!(
        apply(With, Side::Long, Symbol::ETH, Tf::H1, &held_later),
        With
    );
}

/// T69: only a SECONDARY alt SB card may SCOUT, and only while BTC's same-sTF MAJOR support is HELD.
#[test]
fn t69_btc_support_held_is_the_only_secondary_scout_exception() {
    let t = close_at(100);
    let held = [btc(3, ApproachSide::Above, LsmPhase::Held, t)];
    let exception = |kind, rank, symbol, states: &[BtcZoneState]| {
        is_btc_scout_exception(kind, rank, symbol, Tf::H1, t, states)
    };
    assert!(exception(CardKind::SB, Rank::Secondary, Symbol::XRP, &held));
    assert!(!exception(
        CardKind::RB,
        Rank::Secondary,
        Symbol::XRP,
        &held
    ));
    assert!(!exception(CardKind::SB, Rank::Primary, Symbol::XRP, &held));
    assert!(!exception(
        CardKind::SB,
        Rank::Secondary,
        Symbol::BTC,
        &held
    ));
    let testing = [btc(3, ApproachSide::Above, LsmPhase::Testing, t)];
    assert!(!exception(
        CardKind::SB,
        Rank::Secondary,
        Symbol::XRP,
        &testing
    ));
    let resistance = [btc(3, ApproachSide::Below, LsmPhase::Held, t)];
    assert!(!exception(
        CardKind::SB,
        Rank::Secondary,
        Symbol::XRP,
        &resistance
    ));
    let future = [btc(3, ApproachSide::Above, LsmPhase::Held, close_at(101))];
    assert!(!exception(
        CardKind::SB,
        Rank::Secondary,
        Symbol::XRP,
        &future
    ));
}

/// PIT: bars after `T` (including the later opposite structure) never change the reading at `T`.
#[test]
fn bars_after_the_decision_time_do_not_change_the_reading() -> TestResult {
    let bars = path_bars(T76_PATH)?;
    for index in [175, 292, 322] {
        assert_eq!(assess_h1(&bars[..=index], index)?, assess_h1(&bars, index)?);
    }
    Ok(())
}

/// Engine v59 (trend_logic_review §1-5): a hole of one missing bar no longer cuts the close run
/// the EMA/slope read (no bar is synthesised); two missing bars still do.
#[test]
fn one_missing_bar_keeps_the_direction_measurable_two_do_not() -> TestResult {
    let path = rising_path(7);
    let last = path.last().ok_or("path")?.0;
    let full = path_bars(&path)?;
    let hole_at = last - 40; // the run after the hole (40 closes) is shorter than 3 × EMA50
    let one: Vec<_> = full
        .iter()
        .filter(|bar| bar.open_time != close_at(hole_at - 1))
        .cloned()
        .collect();
    assert_eq!(one.len(), full.len() - 1);
    assert_eq!(assess_h1(&one, last)?.direction, Direction::Up);
    let unbridged = TrendPolicy {
        max_bridged_gap_bars: 0,
        ..TrendPolicy::v3_initial()
    };
    let strict = assess_trend(
        Tf::H1,
        &one,
        close_at(last),
        &MapPolicy::v3_initial(),
        &unbridged,
    )?;
    assert_eq!(
        strict.direction,
        Direction::Unknown,
        "v58 behaviour without bridging"
    );
    let two: Vec<_> = one
        .iter()
        .filter(|bar| bar.open_time != close_at(hole_at))
        .cloned()
        .collect();
    assert_eq!(two.len(), full.len() - 2);
    assert_eq!(
        assess_h1(&two, last)?.direction,
        Direction::Unknown,
        "a 2-bar hole is not bridged"
    );
    Ok(())
}

/// Engine v59 (trend_logic_review §1-6): W1 EMAs warm up over 1 × period, so ~110 weekly bars
/// read a direction (the v58 3 × 50 = 150-week warm-up left it UNKNOWN).
#[test]
fn w1_direction_needs_one_ema_period_not_three() -> TestResult {
    use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
    use crypto_domain::num::Vol;
    use crypto_domain::symbol::Venue;
    let path = rising_path(2);
    // Re-time the fixture's flat bars onto W1 boundaries (the fixture T0 is a day, not a week).
    let week = Tf::W1.fixed_interval().ok_or("W1 interval")?.0;
    let base = Tf::W1.bar_open(T0)?.0 + week;
    let bars = path_bars(&path)?
        .into_iter()
        .enumerate()
        .map(|(index, bar)| {
            Bar::try_from(BarFields {
                series_id: SeriesId {
                    venue: Venue::BinanceUm,
                    symbol: Symbol::BTC,
                    origin: SeriesOrigin::Derived,
                },
                tf: Tf::W1,
                open_time: Ts(base + index as i64 * week),
                open: bar.close,
                high: bar.close,
                low: bar.close,
                close: bar.close,
                volume: Vol(0),
                finalized: true,
                bar_source_revision: 0,
                late: false,
            })
        })
        .collect::<Result<Vec<_>, _>>()?;
    assert!(bars.len() < 150);
    let at = bars.last().ok_or("bars")?.close_time()?;
    let map = MapPolicy::v3_initial();
    let up = assess_trend(Tf::W1, &bars, at, &map, &TrendPolicy::v3_initial())?;
    assert_eq!(up.direction, Direction::Up);
    let v58 = TrendPolicy {
        w1_ema_warmup_factor: 3,
        ..TrendPolicy::v3_initial()
    };
    assert_eq!(
        assess_trend(Tf::W1, &bars, at, &map, &v58)?.direction,
        Direction::Unknown
    );
    Ok(())
}

/// ⚠-3: the intent's T69 input is the latest PIT state of a same-sTF MAJOR BTC support view in
/// HELD — the most recent one when several hold; a view that left HELD, a resistance view, a
/// MINOR view, another sTF or a future state gives none.
#[test]
fn btc_support_held_input_is_the_latest_pit_major_support_hold() {
    let t = close_at(100);
    let held = btc(3, ApproachSide::Above, LsmPhase::Held, close_at(98));
    let later = btc(4, ApproachSide::Above, LsmPhase::Held, close_at(99));
    assert_eq!(
        read_btc_support_held(Tf::H1, t, &[held, later]),
        Some(later)
    );
    assert_eq!(read_btc_support_held(Tf::H4, t, &[held]), None);
    let broken = btc(3, ApproachSide::Above, LsmPhase::BrokenProv, close_at(99));
    assert_eq!(read_btc_support_held(Tf::H1, t, &[held, broken]), None);
    let resistance = btc(5, ApproachSide::Below, LsmPhase::Held, close_at(99));
    assert_eq!(read_btc_support_held(Tf::H1, t, &[resistance]), None);
    let mut minor = held;
    minor.grade = Grade::Minor;
    assert_eq!(read_btc_support_held(Tf::H1, t, &[minor]), None);
    let future = btc(3, ApproachSide::Above, LsmPhase::Held, close_at(101));
    assert_eq!(read_btc_support_held(Tf::H1, t, &[future]), None);
}
