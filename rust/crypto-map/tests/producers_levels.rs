//! C30-01 level producers (plan/scenario_first_v3.md; STRATEGY §3 OBS-03 #2~#5 · OBS-04 "PIT 산출
//! 시점"): hand-computed fixtures for the volume-profile window, the period levels with their
//! cross-timeframe identity, the daily naked POC and the round-number grid. The swing cluster, T02,
//! T49 and determinism are in `producers.rs`.
mod producers_fixture;

use std::collections::BTreeSet;

use crypto_domain::level::{Grade, LevelProducer, StructuralRole};
use crypto_domain::num::{E8, Px, Ts};
use crypto_domain::time::Tf;
use crypto_map::float_sum::compute_neumaier_sum;
use crypto_map::member::{AnchorKind, MapMember, MemberSource};
use crypto_map::policy::MapPolicy;
use crypto_map::producers::round_levels::{RoundLevel, RoundTier, build_round_levels};
use crypto_map::producers::{MapBars, PitFacts, ProducerError, build_pit_facts};
use producers_fixture::{
    HOUR, MemberRow, PeriodBars, TestResult, VP_ROWS, build_bars, day, input, member_rows, no_bars,
    period_bars, tenths, vp_policy, zone_of,
};

/// Last revision of the member's zone as `(lo, hi, tf, grade, blocking, role)`.
fn summarize(
    facts: &PitFacts,
    member: &MapMember,
) -> Result<(Px, Px, Tf, Grade, bool, StructuralRole), String> {
    let lineage = zone_of(facts, member)?;
    let revision = lineage.revisions().last().ok_or("no revision")?;
    let zone = &revision.zone;
    Ok((
        zone.lo,
        zone.hi,
        zone.tf,
        zone.grade,
        zone.blocking,
        zone.structural_role,
    ))
}

/// Window histogram [1, 31, 1, 3, 1, 1, 21, 1] (fixture `VP_ROWS`): separation 1 bin, smoothed
/// candidates 0 · 2 · 7 snap to raw peaks 1 · 1 · 6 → HVN 101.5 and 106.5, POC 101.5.
#[test]
fn volume_profile_window_poc_and_hvn_members() -> TestResult {
    let start = day(2026, 9, 21)?;
    let h1 = build_bars(Tf::H1, start, &VP_ROWS)?;
    let decision_at = Ts(start.0 + 4 * HOUR);
    let bars = MapBars {
        h1: &h1,
        ..no_bars()
    };
    let facts = build_pit_facts(&input(decision_at, bars), &vp_policy())?;
    let center = |source, anchor| {
        let (kind, tf) = (AnchorKind::Center, Tf::H1);
        (source, kind, tf, anchor, start, decision_at)
    };
    let members = facts.members();
    let expected = vec![
        center(MemberSource::VolumeHvn, tenths(1015)),
        center(MemberSource::VolumePoc, tenths(1015)),
        center(MemberSource::VolumeHvn, tenths(1065)),
    ];
    assert_eq!(member_rows(members), expected);
    // ATR_1H = 3 (TR 1, 5, 3): 106.5 is 5 > map.link 1.5 from 101.5, a zone of its own.
    assert_eq!(members[0].parent, members[1].parent);
    assert_ne!(members[0].parent, members[2].parent);
    let producer = zone_of(&facts, &members[0])?.producer();
    assert_eq!(producer, LevelProducer::VolumeProfile);
    // Bin bands; the window closed at 103, above 101.5 and below 106.5.
    let (minor, h1) = (Grade::Minor, Tf::H1);
    let support = (
        tenths(1010),
        tenths(1020),
        h1,
        minor,
        true,
        StructuralRole::Support,
    );
    let resistance = (
        tenths(1060),
        tenths(1070),
        h1,
        minor,
        true,
        StructuralRole::Resistance,
    );
    assert_eq!(summarize(&facts, &members[0])?, support);
    assert_eq!(summarize(&facts, &members[2])?, resistance);
    // Profile sums follow CPython 3.12 `sum()` (Neumaier), not a naive fold (C30-05 parity).
    let python_sum = compute_neumaier_sum(vec![0.1; 10]);
    assert_eq!(python_sum.to_bits(), 1.0_f64.to_bits());
    let naive = (0..10).fold(0.0_f64, |total, _| total + 0.1);
    assert_ne!(naive.to_bits(), 1.0_f64.to_bits());
    Ok(())
}

/// Period fixture (`D1_ROWS`, `W1_ROWS`, `MO1_ROWS`): widths 2.5 · 5.25 · 3.625 (0.25 × ATR 10 ·
/// 21 · 14.5); PDH = PWH = 120 and PWC 118 share one zone.
#[test]
fn period_levels_previous_period_members_and_cross_tf_identity() -> TestResult {
    let decision_at = day(2026, 9, 21)?;
    let PeriodBars { d1, w1, mo1 } = period_bars()?;
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 2;
    let bars = MapBars {
        mo1: &mo1,
        w1: &w1,
        d1: &d1,
        ..no_bars()
    };
    let facts = build_pit_facts(&input(decision_at, bars), &policy)?;
    let (month, week, date) = (day(2026, 8, 1)?, day(2026, 9, 14)?, day(2026, 9, 20)?);
    let month_close = day(2026, 9, 1)?;
    let (high, low, close) = (AnchorKind::High, AnchorKind::Low, AnchorKind::Center);
    let row = |kind, tf, price| -> MemberRow {
        let source = match kind {
            AnchorKind::High => MemberSource::PeriodHigh,
            AnchorKind::Low => MemberSource::PeriodLow,
            AnchorKind::Center => MemberSource::PeriodClose,
        };
        let (formed, available) = match tf {
            Tf::MO1 => (month, month_close),
            Tf::W1 => (week, decision_at),
            _ => (date, decision_at),
        };
        (source, kind, tf, tenths(price), formed, available)
    };
    let expected = vec![
        row(low, Tf::MO1, 660),
        row(close, Tf::MO1, 780),
        row(high, Tf::MO1, 800),
        row(low, Tf::W1, 980),
        row(low, Tf::D1, 1100),
        row(close, Tf::W1, 1180),
        row(high, Tf::W1, 1200),
        row(high, Tf::D1, 1200),
    ];
    let members = facts.members();
    assert_eq!(member_rows(members), expected);
    // PMC 78 is 2 from PMH within 0.5 × ATR_MO1; PWC 118 joins PWH (ruler ATR_W1) and PDH 120
    // joins them (ruler ATR_D1, the finer TF); PDL 110 is 8 > 5 from that core.
    let parents: Vec<_> = members.iter().map(|member| member.parent).collect();
    let shared = (parents[1], parents[5], parents[5]);
    assert_eq!(shared, (parents[2], parents[6], parents[7]));
    assert_eq!(parents.iter().collect::<BTreeSet<_>>().len(), 5);
    // Hulls: PMC [76.1875, 79.8125] ∪ PMH [76.375, 80]; PWH [114.75, 120] ∪ PWC [115.375,
    // 120.625] ∪ PDH [117.5, 120]; PWL [98, 103.25]; PDL [110, 112.5].
    let major = |lo, hi, tf, role| (Px(lo), Px(hi), tf, Grade::Major, true, role);
    let (support, resistance) = (StructuralRole::Support, StructuralRole::Resistance);
    let month_high = major(7_618_750_000, 8_000_000_000, Tf::MO1, resistance);
    assert_eq!(summarize(&facts, &members[2])?, month_high);
    let week_high = major(11_475_000_000, 12_062_500_000, Tf::W1, resistance);
    assert_eq!(summarize(&facts, &members[6])?, week_high);
    let week_low = major(9_800_000_000, 10_325_000_000, Tf::W1, support);
    assert_eq!(summarize(&facts, &members[3])?, week_low);
    let day_low = major(11_000_000_000, 11_250_000_000, Tf::D1, support);
    assert_eq!(summarize(&facts, &members[4])?, day_low);
    // PWH founded the zone and PWC · PDH joined at the same close: one revision.
    let joined = zone_of(&facts, &members[6])?;
    let founding = joined.revisions().first().ok_or("revision")?;
    assert_eq!(joined.revisions().len(), 1);
    let times = (founding.zone.formed_at, founding.zone.confirmed_at);
    assert_eq!(times, (week, decision_at));
    // Two unscaled bars per series (ATR warm-up): 2 × 2 + 2 × 3 + 2 × 3 anchors.
    assert_eq!(facts.unscaled(), 16);
    Ok(())
}

/// UTC day 2026-09-22 of 1H bars, 4 bins over [100, 104]: bar 0 spreads 4 over the bins, 23 bars
/// put 10 each in bin 0 → POC 100.5, band [100, 101]. The next day's bars stay above 101 until
/// 03:00, whose low 100.8 visits the band.
#[test]
fn naked_poc_is_published_at_session_close_and_retires_on_first_visit() -> TestResult {
    let session_open = day(2026, 9, 22)?;
    let session_close = day(2026, 9, 23)?;
    let mut rows = vec![([1020, 1040, 1000, 1010], 4)];
    rows.extend(vec![([1005, 1010, 1000, 1005], 10); 23]);
    rows.extend([
        ([1020, 1030, 1020, 1025], 1),
        ([1025, 1030, 1020, 1025], 1),
        ([1025, 1030, 1020, 1025], 1),
        ([1020, 1020, 1008, 1010], 1),
    ]);
    let h1 = build_bars(Tf::H1, session_open, &rows)?;
    let d1_rows = [
        ([1000, 1050, 950, 1000], 1),
        ([1000, 1040, 980, 1020], 1),
        ([1020, 1040, 1000, 1005], 1),
    ];
    let d1 = build_bars(Tf::D1, day(2026, 9, 20)?, &d1_rows)?;
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 2;
    policy.vp_bins = 4;
    let run = |hours: usize| {
        let bars = MapBars {
            d1: &d1,
            h1: &h1[..24 + hours],
            ..no_bars()
        };
        let decision_at = Ts(session_close.0 + hours as i64 * HOUR);
        build_pit_facts(&input(decision_at, bars), &policy)
    };
    let naked = |facts: &PitFacts| -> Vec<MapMember> {
        let members = facts.members().iter();
        let naked = members.filter(|member| member.source == MemberSource::NakedPoc);
        naked.copied().collect()
    };
    let before = run(3)?;
    let published = naked(&before);
    let (kind, anchor) = (AnchorKind::Center, tenths(1005));
    let expected = (
        MemberSource::NakedPoc,
        kind,
        Tf::D1,
        anchor,
        session_open,
        session_close,
    );
    assert_eq!(member_rows(&published), vec![expected]);
    // The same session is the live D1 session profile (POC and HVN) until the next day closes.
    let session_sources: BTreeSet<MemberSource> = before
        .members()
        .iter()
        .filter(|member| member.tf == Tf::D1 && member.anchor == anchor)
        .map(|member| member.source)
        .collect();
    let sources = [
        MemberSource::VolumeHvn,
        MemberSource::VolumePoc,
        MemberSource::NakedPoc,
    ];
    assert_eq!(session_sources, sources.into_iter().collect());
    let lineage = zone_of(&before, &published[0])?;
    assert_eq!(lineage.producer(), LevelProducer::NakedPoc);
    let target = (tenths(1000), tenths(1010), Tf::D1, Grade::Minor, false);
    let summary = summarize(&before, &published[0])?;
    assert_eq!(
        (summary.0, summary.1, summary.2, summary.3, summary.4),
        target
    );
    let after = run(4)?;
    assert!(naked(&after).is_empty());
    let retired = after.zone(published[0].parent).ok_or("retired zone")?;
    let states: Vec<(Ts, bool)> = retired
        .revisions()
        .iter()
        .map(|revision| (revision.zone.available_at, revision.dissolved))
        .collect();
    let visit_close = Ts(session_close.0 + 4 * HOUR);
    assert_eq!(states, vec![(session_close, false), (visit_close, true)]);
    Ok(())
}

#[test]
fn round_levels_are_a_decimal_grid_without_members() -> TestResult {
    let usd = |units: i64| Px(units * E8);
    let (unit, ten) = (RoundTier::Unit, RoundTier::TenUnits);
    let grid = |mark, lo, hi| -> Result<Vec<(Px, Px, RoundTier)>, ProducerError> {
        let levels = build_round_levels(mark, lo, hi)?;
        let row = |level: RoundLevel| (level.price, level.unit, level.tier);
        Ok(levels.into_iter().map(row).collect())
    };
    let thousand = usd(1_000);
    let expected = [(62_000, unit), (63_000, unit), (64_000, unit)];
    let expected = expected.map(|(price, tier)| (usd(price), thousand, tier));
    assert_eq!(grid(usd(63_000), usd(61_500), usd(64_200))?, expected);
    let expected = [(59_000, unit), (60_000, ten), (61_000, unit)];
    let expected = expected.map(|(price, tier)| (usd(price), thousand, tier));
    assert_eq!(grid(usd(59_000), usd(58_500), usd(61_000))?, expected);
    // The decade edge 100·unit is inside the scale window, 101·unit is not.
    let expected = [(99_000, unit), (100_000, ten)];
    let expected = expected.map(|(price, tier)| (usd(price), thousand, tier));
    assert_eq!(grid(usd(99_500), usd(99_000), usd(100_500))?, expected);
    // XRP 0.50: unit 0.01.
    let cents = |value: i64| Px(value * 1_000_000);
    let expected = [(48, unit), (49, unit), (50, ten), (51, unit), (52, unit)];
    let expected = expected.map(|(price, tier)| (cents(price), cents(1), tier));
    assert_eq!(grid(cents(50), cents(48), cents(52))?, expected);
    let refused = build_round_levels(Px(0), usd(1), usd(2));
    assert!(matches!(refused, Err(ProducerError::RoundScale { .. })));
    Ok(())
}
