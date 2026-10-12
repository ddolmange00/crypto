//! `collect_members` (STRATEGY §3 OBS-03 "sTF 카드별 생산자와 탐색 범위", §12 `map.lookback`; ARCHITECTURE
//! §1-3): the producer list of each card, the lookback window, and the views built from exactly
//! the collected members (`build_card_views`). Fixture: the producer fixtures of `producers.rs`
//! (4H double bottom, 1H VP window, D1·W1·MO1 period bars) at 2026-09-21 04:00.
mod producers_fixture;

use std::collections::BTreeSet;

use crypto_domain::num::Ts;
use crypto_domain::time::Tf;
use crypto_map::atr::compute_wilder_atr;
use crypto_map::blocking::Mo1Status;
use crypto_map::member::{MapMember, MemberSource};
use crypto_map::members::{
    CardViewInput, MemberError, build_card_views, collect_members, compute_lookback_start,
};
use crypto_map::policy::Lookback;
use crypto_map::producers::{MapBars, build_pit_facts};
use producers_fixture::{
    HOUR, PeriodBars, SwingFixture, TestResult, VP_ROWS, build_bars, day, input, member_rows,
    period_bars, vp_policy,
};

/// `(source, tf, anchor, formed_at)` of each member.
fn keys(members: &[MapMember]) -> BTreeSet<(MemberSource, Tf, i64, Ts)> {
    let key = |m: &MapMember| (m.source, m.tf, m.anchor.0, m.formed_at);
    members.iter().map(key).collect()
}

#[test]
fn card_members_follow_the_producer_table_and_lookback_and_feed_the_views() -> TestResult {
    let fixture = SwingFixture::load()?;
    let start = day(2026, 9, 21)?;
    let h1 = build_bars(Tf::H1, start, &VP_ROWS)?;
    let PeriodBars { d1, w1, mo1 } = period_bars()?;
    let bars = MapBars {
        mo1: &mo1,
        w1: &w1,
        d1: &d1,
        h4: &fixture.bars,
        h1: &h1,
        m15: &[],
    };
    let decision_at = Ts(start.0 + 4 * HOUR);
    let mut policy = vp_policy();
    let facts = build_pit_facts(&input(decision_at, bars), &policy)?;
    let live = facts.members();
    let sources: BTreeSet<MemberSource> = live.iter().map(|member| member.source).collect();
    let expected_sources = [
        MemberSource::SwingPivot,
        MemberSource::PeriodHigh,
        MemberSource::PeriodLow,
        MemberSource::PeriodClose,
        MemberSource::VolumeHvn,
        MemberSource::VolumePoc,
    ];
    assert_eq!(sources, expected_sources.into_iter().collect());

    // 1H card: every live member but the VP POC (a magnet, not in the card table); the 4H pivots
    // formed 3 days ago are inside the 4H lookback of 28 days.
    let h1_card = collect_members(decision_at, Tf::H1, &facts, &policy)?;
    let not_poc: Vec<MapMember> = live
        .iter()
        .filter(|member| member.source != MemberSource::VolumePoc)
        .copied()
        .collect();
    assert_eq!(keys(&h1_card), keys(&not_poc));
    let hvn = h1_card
        .iter()
        .filter(|m| m.source == MemberSource::VolumeHvn);
    assert_eq!(hvn.count(), 2);
    // 4H card: its VP is the 4H window and the W1 session, so the 1H window HVNs are out.
    let h4_card = collect_members(decision_at, Tf::H4, &facts, &policy)?;
    let not_h1: Vec<MapMember> = not_poc.iter().filter(|m| m.tf != Tf::H1).copied().collect();
    assert_eq!(keys(&h4_card), keys(&not_h1));

    // Lookback: with a 2-day 4H range the pivot formed 2026-09-18 08:00 falls out, the one of
    // 09-19 08:00 stays (T − 2 days = 09-19 04:00).
    policy.lookback.h1_card[1] = (Tf::H4, Lookback::Days(2));
    let short = collect_members(decision_at, Tf::H1, &facts, &policy)?;
    let pivots: Vec<Ts> = short
        .iter()
        .filter(|member| member.source == MemberSource::SwingPivot)
        .map(|member| member.formed_at)
        .collect();
    assert_eq!(pivots, vec![fixture.open(32)]);
    let window_start = compute_lookback_start(decision_at, Lookback::Days(2))?;
    assert_eq!(window_start, Ts(decision_at.0 - 48 * HOUR));
    let months = compute_lookback_start(decision_at, Lookback::Months(36))?;
    assert_eq!(months, day(2023, 9, 1)?);
    let refused = collect_members(decision_at, Tf::D1, &facts, &policy).err();
    assert_eq!(refused, Some(MemberError::NotScenarioTf { stf: Tf::D1 }));
    let early = collect_members(start, Tf::H1, &facts, &policy).err();
    let mismatch = MemberError::DecisionMismatch {
        facts: decision_at,
        decision_at: start,
    };
    assert_eq!(early, Some(mismatch));

    // Wiring: the views are built from exactly the collected members (none lost, none added).
    let a_s = compute_wilder_atr(&h1, policy.atr_period)?.ok_or("A_s")?;
    let no_roles = BTreeSet::new();
    let card = CardViewInput {
        stf: Tf::H1,
        a_s,
        reference_px: h1.last().ok_or("1H bar")?.close,
        stf_bars: &h1,
        mo1: Mo1Status::Ready,
        churn_eps: None,
        role_uncertain: &no_roles,
    };
    let map = build_card_views(&facts, &card, &vp_policy())?;
    assert_eq!(member_rows(&map.members), member_rows(&h1_card));
    let mut in_views: Vec<MapMember> = map
        .views
        .views
        .iter()
        .flat_map(|entry| entry.members.iter().copied())
        .collect();
    in_views.extend(map.views.excluded.iter().map(|excluded| excluded.member));
    assert_eq!(in_views.len(), h1_card.len());
    assert_eq!(keys(&in_views), keys(&h1_card));
    assert!(!map.views.views.is_empty());
    Ok(())
}
