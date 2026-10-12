//! C30-01 level producers (plan/scenario_first_v3.md; STRATEGY §3 OBS-03 #1 · OBS-04 "PIT 산출
//! 시점"): the swing pivot cluster on a hand-computed 4H double bottom, T02 (a pivot is invisible
//! before its k-th right bar closes), T49 (reactions and grades are revisions at the measuring
//! close, and an earlier replay is the exact prefix of a later one) and determinism over every
//! producer. The other producers are in `producers_levels.rs`.
mod producers_fixture;

use std::collections::BTreeSet;

use crypto_domain::bar::Bar;
use crypto_domain::level::{Grade, LevelProducer, StructuralRole};
use crypto_domain::num::{Px, Rounding, Ts};
use crypto_domain::time::Tf;
use crypto_map::member::{AnchorKind, MapMember, MemberSource};
use crypto_map::policy::MapPolicy;
use crypto_map::producers::{
    HeldDirection, HeldFacts, MapBars, ProducerError, ZoneLineage, ZoneRevision, build_pit_facts,
};
use producers_fixture::{
    HOUR, PeriodBars, SwingFixture, TestResult, VP_ROWS, build_bars, day, h4_bars, input,
    member_rows, period_bars, tenths, vp_policy, zone_of,
};

#[test]
fn swing_pivot_cluster_members_touches_reactions_and_held_lineage() -> TestResult {
    let fixture = SwingFixture::load()?;
    let facts = fixture.facts_through(42)?;
    let (open, close) = (|i| fixture.open(i), |i| fixture.close(i));
    let low = |anchor, formed, available| {
        let (source, kind) = (MemberSource::SwingPivot, AnchorKind::Low);
        (source, kind, Tf::H4, anchor, formed, available)
    };
    let members = facts.members();
    assert_eq!(
        member_rows(members),
        vec![
            low(tenths(950), open(26), close(30)),
            low(tenths(955), open(32), close(36)),
        ]
    );
    // 0.5 apart <= map.link 0.5 × ATR_4H(36) ≈ 2.94: one first-layer zone.
    assert_eq!(members[0].parent, members[1].parent);
    let lineage = zone_of(&facts, &members[0])?;
    assert_eq!(lineage.producer(), LevelProducer::SwingPivot);
    // Confirmation 30, join 36, new excursion highs 37..40, held_intact broken at 42 (41 is the
    // first close below 95 and no new high).
    let dates: Vec<Ts> = lineage
        .revisions()
        .iter()
        .map(|revision| revision.zone.available_at)
        .collect();
    let expected: Vec<Ts> = [30, 36, 37, 38, 39, 40, 42]
        .into_iter()
        .map(close)
        .collect();
    assert_eq!(dates, expected);
    let latest = lineage.revisions().last().ok_or("latest revision")?;
    let zone = &latest.zone;
    // Lows only, core [95, 95.5] narrower than 0.5 × ATR_4H(36): padded up from the lowest pivot.
    let hi = Px::from_stat(95.0 + 0.5 * fixture.atr36, Rounding::Ceil)?;
    assert_eq!((zone.lo, zone.hi, zone.tf), (tenths(950), hi, Tf::H4));
    assert_eq!((zone.formed_at, zone.confirmed_at), (open(26), close(30)));
    let judgement = (zone.grade, zone.blocking, zone.structural_role);
    assert_eq!(judgement, (Grade::Major, true, StructuralRole::Support));
    let touches: Vec<Ts> = zone.touches.iter().map(|touch| touch.at).collect();
    assert_eq!(touches, vec![open(26), open(32)]);
    // Largest excursion through bar 40 (high 108): 13 and 12.5 in ATR at confirmation. Bar 26
    // closed 100.5 above the band (held); bar 32 closed 96 inside it.
    let (magnitude_26, magnitude_32) = (13.0 / fixture.atr30, 12.5 / fixture.atr36);
    let reactions: Vec<(Ts, u64, bool)> = zone
        .reactions
        .iter()
        .map(|reaction| (reaction.at, reaction.magnitude_f64.to_bits(), reaction.held))
        .collect();
    let expected_reactions = vec![
        (close(40), magnitude_26.to_bits(), true),
        (close(40), magnitude_32.to_bits(), false),
    ];
    assert_eq!(reactions, expected_reactions);
    let held = |intact| HeldFacts {
        direction: HeldDirection::Up,
        held_at: close(26),
        intact,
    };
    assert_eq!(latest.held, Some(held(false)));
    let before_break = lineage.revision_at(close(41)).ok_or("revision at 41")?;
    assert_eq!(before_break.held, Some(held(true)));
    let strength = zone.strength;
    let reaction_x_hold = magnitude_26.max(magnitude_32) * 0.5;
    assert_eq!(
        strength.reaction_x_hold_f64.to_bits(),
        reaction_x_hold.to_bits()
    );
    let rank = (strength.tf_grade, strength.touch_fatigue, strength.recency);
    assert_eq!(rank, (Tf::H4, 2, open(32)));
    assert!(!latest.dissolved);
    Ok(())
}

#[test]
fn t02_pivot_is_invisible_until_its_kth_right_bar_closes() -> TestResult {
    let fixture = SwingFixture::load()?;
    // Bar 26 is a pivot low with k = 4 only once bar 30 has closed.
    assert!(fixture.facts_through(29)?.members().is_empty());
    let confirmed = fixture.facts_through(30)?;
    let visible: Vec<(Px, Ts)> = confirmed
        .members()
        .iter()
        .map(|member| (member.anchor, member.available_at))
        .collect();
    assert_eq!(visible, vec![(tenths(950), fixture.close(30))]);
    let is_bar_30_refused = |result: Result<_, ProducerError>| {
        matches!(
            result,
            Err(ProducerError::Series {
                tf: Tf::H4,
                index: 30,
                ..
            })
        )
    };
    // Handing bar 30 to a decision at the close of bar 29 is lookahead: refused, not filtered.
    let early = input(fixture.close(29), h4_bars(&fixture.bars[..=30]));
    assert!(is_bar_30_refused(build_pit_facts(
        &early,
        &MapPolicy::v3_initial()
    )));
    // So is a provisional bar.
    let mut bars = fixture.bars[..=30].to_vec();
    let mut last = bars.pop().ok_or("bar 30")?.into_fields();
    last.finalized = false;
    bars.push(Bar::try_from(last)?);
    let provisional = input(fixture.close(30), h4_bars(&bars));
    assert!(is_bar_30_refused(build_pit_facts(
        &provisional,
        &MapPolicy::v3_initial()
    )));
    Ok(())
}

#[test]
fn t49_reaction_and_grade_revise_only_at_the_measuring_close() -> TestResult {
    let fixture = SwingFixture::load()?;
    let later = fixture.facts_through(40)?;
    let earlier = fixture.facts_through(37)?;
    let parent = later.members().first().ok_or("member")?.parent;
    let later_zone = later.zone(parent).ok_or("later zone")?;
    let earlier_zone = earlier.zone(parent).ok_or("earlier zone")?;
    let close = |index| fixture.close(index);
    // Two H4 members from close 36, but no reaction reaches 1 ATR_4H before bar 38 (bar 37:
    // 6 / ATR(30) ≈ 0.75 and 5.5 / ATR(36) ≈ 0.93; bar 38: 11 / ATR(30) ≈ 1.38).
    let grades: Vec<(Ts, Grade)> = later_zone
        .revisions()
        .iter()
        .map(|revision| (revision.zone.available_at, revision.zone.grade))
        .collect();
    let (minor, major) = (Grade::Minor, Grade::Major);
    let expected = [
        (30, minor),
        (36, minor),
        (37, minor),
        (38, major),
        (39, major),
        (40, major),
    ];
    assert_eq!(grades, expected.map(|(index, grade)| (close(index), grade)));
    let first_major = later_zone
        .revisions()
        .iter()
        .find(|revision| revision.zone.grade == Grade::Major)
        .ok_or("major revision")?;
    let reaction = first_major.zone.reactions.first().ok_or("reaction")?;
    let measured_38 = (reaction.at, reaction.magnitude_f64.to_bits());
    assert_eq!(measured_38, (close(38), (11.0 / fixture.atr30).to_bits()));
    // At close 37 the values measured by bar 37 are published at close 37, never earlier.
    let at_37 = &earlier_zone.revisions().last().ok_or("revision 37")?.zone;
    let measured: Vec<(Ts, u64)> = at_37
        .reactions
        .iter()
        .map(|reaction| (reaction.at, reaction.magnitude_f64.to_bits()))
        .collect();
    let expected_37 = vec![
        (close(37), (6.0 / fixture.atr30).to_bits()),
        (close(37), (5.5 / fixture.atr36).to_bits()),
    ];
    assert_eq!(measured, expected_37);
    // Replay = batch: the earlier facts are exactly the revision prefix of the later ones.
    let render = |revisions: &[ZoneRevision]| -> Vec<String> {
        revisions
            .iter()
            .map(|revision| format!("{revision:?}"))
            .collect()
    };
    let prefix: Vec<ZoneRevision> = later_zone
        .revisions()
        .iter()
        .filter(|revision| revision.zone.available_at <= close(37))
        .cloned()
        .collect();
    assert_eq!(render(&prefix), render(earlier_zone.revisions()));
    assert_eq!(
        format!("{:?}", later_zone.revision_at(close(37))),
        format!("{:?}", earlier_zone.revisions().last())
    );
    Ok(())
}

#[test]
fn same_input_twice_gives_identical_facts() -> TestResult {
    let fixture = SwingFixture::load()?;
    let window_start = day(2026, 9, 21)?;
    let h1 = build_bars(Tf::H1, window_start, &VP_ROWS)?;
    let PeriodBars { d1, w1, mo1 } = period_bars()?;
    let policy = vp_policy();
    let bars = MapBars {
        mo1: &mo1,
        w1: &w1,
        d1: &d1,
        h4: &fixture.bars,
        h1: &h1,
        m15: &[],
    };
    let decision_at = Ts(window_start.0 + 4 * HOUR);
    let first = build_pit_facts(&input(decision_at, bars), &policy)?;
    let second = build_pit_facts(&input(decision_at, bars), &policy)?;
    assert_eq!(format!("{first:?}"), format!("{second:?}"));
    let producers: BTreeSet<LevelProducer> =
        first.zones().iter().map(ZoneLineage::producer).collect();
    let expected = [
        LevelProducer::SwingPivot,
        LevelProducer::PeriodLevel,
        LevelProducer::VolumeProfile,
    ];
    assert_eq!(producers, expected.into_iter().collect());
    let pit = |member: &MapMember| member.is_well_formed() && member.is_visible_at(decision_at);
    assert!(first.members().iter().all(pit));
    Ok(())
}
