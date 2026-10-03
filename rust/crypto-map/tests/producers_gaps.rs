//! GAPPED bars are localized (C30-01 follow-up; STRATEGY §3 OBS-02 "1m 갭을 상위 TF 봉으로 몰래 메우지
//! 않는다"): a hole in a series (a GAPPED or missing interval, the caller passes FINALIZED bars only)
//! removes only the outputs whose window holds it — one test per rule class: pivot (+ ATR),
//! period level, volume profile (window, session, naked POC). Before, the producers refused the
//! whole series.
mod producers_fixture;

use crypto_domain::bar::Bar;
use crypto_domain::level::LevelProducer;
use crypto_domain::num::Ts;
use crypto_domain::time::Tf;
use crypto_map::atr::compute_wilder_atr_series;
use crypto_map::member::{AnchorKind, MemberSource};
use crypto_map::policy::MapPolicy;
use crypto_map::producers::{MapBars, PitFacts, build_pit_facts};
use producers_fixture::{
    HOUR, Row, SwingFixture, TestResult, VP_ROWS, build_bars, day, h4_bars, input, member_rows,
    no_bars, tenths, vp_policy, zone_of,
};

/// ATR values as bits (exact comparison without float `==`).
fn bits(values: &[Option<f64>]) -> Vec<Option<u64>> {
    values.iter().map(|value| value.map(f64::to_bits)).collect()
}

/// `bars` without the bars at `holes` (GAPPED intervals).
fn without(bars: &[Bar], holes: &[usize]) -> Vec<Bar> {
    let kept = bars.iter().enumerate().filter(|(i, _)| !holes.contains(i));
    kept.map(|(_, bar)| bar.clone()).collect()
}

#[test]
fn public_pivot_windows_keep_gap_local_and_recover_on_consecutive_bars() -> TestResult {
    use crypto_map::producers::pivots::{compute_confirmed_pivots, is_pivot_confirmation_observed};
    let rows: Vec<Row> = [1060, 1050, 1040, 1010, 1030, 1050, 1040, 1020, 1040, 1050]
        .into_iter()
        .map(|px| ([px, px + 1, px - 1, px], 1))
        .collect();
    let complete = build_bars(Tf::H1, day(2026, 9, 26)?, &rows)?;
    assert!(
        compute_confirmed_pivots(&complete[..6], 2)
            .iter()
            .any(|p| !p.high && p.index == 3)
    );
    let hole = without(&complete, &[2]);
    assert!(!is_pivot_confirmation_observed(&hole[..5], 2));
    assert!(compute_confirmed_pivots(&hole[..5], 2).is_empty());
    assert!(is_pivot_confirmation_observed(&hole[..7], 2));
    assert!(
        !compute_confirmed_pivots(&hole[..7], 2)
            .iter()
            .any(|p| !p.high)
    );
    assert!(
        compute_confirmed_pivots(&hole, 2)
            .iter()
            .any(|p| !p.high && p.price == tenths(1019))
    );
    assert!(!is_pivot_confirmation_observed(&hole, 0));
    assert!(compute_confirmed_pivots(&hole, usize::MAX).is_empty());
    Ok(())
}

#[test]
fn gapped_bar_drops_only_the_pivots_whose_window_holds_it() -> TestResult {
    let fixture = SwingFixture::load()?;
    // Bar 34 lies in the window [28, 36] of the pivot low at 32, not in [22, 30] of the one at 26.
    let bars = without(&fixture.bars, &[34]);
    let decision_at = fixture.close(42);
    let policy = MapPolicy::v3_initial();
    let facts = build_pit_facts(&input(decision_at, h4_bars(&bars)), &policy)?;
    let (source, low, h4) = (MemberSource::SwingPivot, AnchorKind::Low, Tf::H4);
    let expected = (
        source,
        low,
        h4,
        tenths(950),
        fixture.open(26),
        fixture.close(30),
    );
    assert_eq!(member_rows(facts.members()), vec![expected]);
    // The lineage runs on across the hole: excursion highs 37..40 and the held_intact break at 42
    // (no join at 36 any more — that pivot is not formed).
    let lineage = zone_of(&facts, &facts.members()[0])?;
    let dates: Vec<Ts> = lineage
        .revisions()
        .iter()
        .map(|revision| revision.zone.available_at)
        .collect();
    let expected: Vec<Ts> = [30, 37, 38, 39, 40, 42]
        .into_iter()
        .map(|i| fixture.close(i))
        .collect();
    assert_eq!(dates, expected);
    // ATR: only the bar after the hole (35, now index 34) has none; the recurrence skips the
    // hole — bar 36 = (13 · ATR(33) + TR 2) / 14 (bar 35 closed 99, bar 36 ranged 98..100).
    let gapless = compute_wilder_atr_series(&fixture.bars, policy.atr_period)?;
    let gapped = compute_wilder_atr_series(&bars, policy.atr_period)?;
    assert_eq!(bits(&gapped[..34]), bits(&gapless[..34]));
    assert!(gapped[34].is_none());
    let atr_33 = gapless[33].ok_or("ATR of bar 33")?;
    let bar_36 = (13.0 * atr_33 + 2.0) / 14.0;
    assert_eq!(gapped[35].map(f64::to_bits), Some(bar_36.to_bits()));
    Ok(())
}

/// D1 bars from Monday 2026-09-14; 09-17 (index 3) is GAPPED.
const DAYS: [Row; 6] = [
    ([1000, 1100, 1000, 1050], 1),
    ([1050, 1120, 1020, 1100], 1),
    ([1100, 1200, 1100, 1180], 1),
    ([1180, 1250, 1150, 1200], 1),
    ([1200, 1260, 1190, 1210], 1),
    ([1210, 1300, 1200, 1290], 1),
];

#[test]
fn gapped_period_has_no_level_and_its_predecessor_still_retires() -> TestResult {
    let all = build_bars(Tf::D1, day(2026, 9, 14)?, &DAYS)?;
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 2;
    let run = |through: usize, close: Ts| {
        let d1: Vec<Bar> = without(&all[..=through], &[3]);
        let bars = MapBars {
            d1: &d1,
            ..no_bars()
        };
        build_pit_facts(&input(close, bars), &policy)
    };
    let levels = |facts: &PitFacts| member_rows(facts.members());
    // T = close of the GAPPED 09-17: the 09-16 levels retire at that close (absent, not stale).
    let at_gap = run(2, day(2026, 9, 18)?)?;
    assert!(levels(&at_gap).is_empty());
    // T = close of 09-18: its true range needs the missing close, so no ATR: its levels are
    // unscaled (counted with the warm-up bars 09-14 and 09-15).
    let after_gap = run(4, day(2026, 9, 19)?)?;
    assert!(levels(&after_gap).is_empty());
    assert_eq!(after_gap.unscaled(), 6);
    // T = close of 09-19: the recurrence resumes, PDH 130 · PDL 120 of 09-19 are live.
    let resumed = run(5, day(2026, 9, 20)?)?;
    let (formed, available) = (day(2026, 9, 19)?, day(2026, 9, 20)?);
    let expected = vec![
        (
            MemberSource::PeriodLow,
            AnchorKind::Low,
            Tf::D1,
            tenths(1200),
            formed,
            available,
        ),
        (
            MemberSource::PeriodHigh,
            AnchorKind::High,
            Tf::D1,
            tenths(1300),
            formed,
            available,
        ),
    ];
    assert_eq!(levels(&resumed), expected);
    assert_eq!(resumed.unscaled(), 6);
    Ok(())
}

/// 1H day of 2026-09-22 (bar 0 spreads 4 over [100, 104], 23 bars put 10 each in [100, 101])
/// followed by `future` hours of 09-23.
fn session_rows(future: &[Row]) -> Vec<Row> {
    let mut rows = vec![([1020, 1040, 1000, 1010], 4)];
    rows.extend(vec![([1005, 1010, 1000, 1005], 10); 23]);
    rows.extend_from_slice(future);
    rows
}

#[test]
fn gapped_sub_bar_makes_its_window_and_session_abstain_and_ends_a_naked_poc() -> TestResult {
    // Window (map.vp_window 1H = 4): bar 5 missing. Window 1..4 is live until 06:00, the close of
    // the missing bar; window 3,4,_,6 holds the hole and abstains.
    let start = day(2026, 9, 21)?;
    let mut rows = VP_ROWS.to_vec();
    rows.extend([
        ([1030, 1050, 1020, 1040], 3),
        ([1040, 1060, 1030, 1050], 3),
        ([1050, 1070, 1040, 1060], 3),
    ]);
    let h1 = without(&build_bars(Tf::H1, start, &rows)?, &[5]);
    let policy = vp_policy();
    let window = |bars: &[Bar], hours: i64| {
        let h1_only = MapBars {
            h1: bars,
            ..no_bars()
        };
        build_pit_facts(&input(Ts(start.0 + hours * HOUR), h1_only), &policy)
    };
    let live = window(&h1[..5], 5)?;
    let formed: Vec<Ts> = live
        .members()
        .iter()
        .map(|member| member.formed_at)
        .collect();
    assert!(!formed.is_empty());
    assert!(formed.iter().all(|at| *at == Ts(start.0 + HOUR)));
    assert!(window(&h1, 7)?.members().is_empty());

    // Session: 09-22 with 12:00 missing abstains — no D1 session member, no naked POC.
    let session_open = day(2026, 9, 22)?;
    let d1_rows = [
        ([1000, 1050, 950, 1000], 1),
        ([1000, 1040, 980, 1020], 1),
        ([1020, 1040, 1000, 1005], 1),
    ];
    let d1 = build_bars(Tf::D1, day(2026, 9, 20)?, &d1_rows)?;
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 2;
    policy.vp_bins = 4;
    let future = [([1020, 1030, 1020, 1025], 1); 3];
    let full = build_bars(Tf::H1, session_open, &session_rows(&future))?;
    let session = |h1: &[Bar], hours: i64| {
        let bars = MapBars {
            d1: &d1,
            h1,
            ..no_bars()
        };
        let decision_at = Ts(session_open.0 + (24 + hours) * HOUR);
        build_pit_facts(&input(decision_at, bars), &policy)
    };
    let holed = session(&without(&full, &[12]), 3)?;
    let profiled = |facts: &PitFacts| {
        let sources = [
            MemberSource::VolumeHvn,
            MemberSource::VolumePoc,
            MemberSource::NakedPoc,
        ];
        let members = facts.members().iter();
        members.filter(|m| sources.contains(&m.source)).count()
    };
    assert_eq!(profiled(&holed), 0);
    // The same day without the hole has its session POC · HVN and naked POC.
    assert!(profiled(&session(&full, 3)?) > 0);

    // Naked POC: 09-22 complete, 09-23 01:00 missing. Published at 09-23 00:00, it is retired at
    // 02:00 (the close of the missing hour: a visit then is unknown, Arm A UNKNOWN), not kept.
    let naked = |facts: &PitFacts| {
        let members = facts.members().iter();
        members
            .filter(|m| m.source == MemberSource::NakedPoc)
            .count()
    };
    assert_eq!(naked(&session(&full[..25], 1)?), 1);
    let after_hole = session(&without(&full, &[25]), 3)?;
    assert_eq!(naked(&after_hole), 0);
    let lineage = after_hole
        .zones()
        .iter()
        .find(|lineage| lineage.producer() == LevelProducer::NakedPoc)
        .ok_or("naked POC zone")?;
    let states: Vec<(Ts, bool)> = lineage
        .revisions()
        .iter()
        .map(|revision| (revision.zone.available_at, revision.dissolved))
        .collect();
    let retired = Ts(session_open.0 + 26 * HOUR);
    assert_eq!(
        states,
        vec![(Ts(session_open.0 + 24 * HOUR), false), (retired, true)]
    );
    Ok(())
}
