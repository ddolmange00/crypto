//! C30-02 · C30-03 (PLAN I23; STRATEGY §3 OBS-04), view side: the 7-step invariants on the
//! FX-0918-A stacked 1H map (03:00, A_1H = 366.3, members and views from the v3.1 design §I-1a)
//! with its card geometry and determinism, and counterexamples T78 T62 T41. Target-side
//! counterexamples (T63 T64 T65 T66 T77) are in `views_targets_t1.rs`.
mod views_targets_fixture;

use crypto_domain::ids::{LevelId, canonical_digest};
use crypto_domain::level::{Grade, RelativePosition};
use crypto_domain::num::{Px, Rounding};
use crypto_domain::scenario::{CardKind, SecondTarget};
use crypto_domain::time::Tf;
use crypto_map::blocking::{BlockingError, ExclusionReason, Mo1Status, evaluate_mo1_status};
use crypto_map::member::AnchorKind::{Center, High, Low};
use crypto_map::member::MapMember;
use crypto_map::member::MemberSource::{PeriodClose, SwingPivot};
use crypto_map::policy::{BlockingRule, MapPolicy};
use crypto_map::targets::{
    ActiveLevels, AnchorRule, TargetError, TargetRule, select_active_levels, select_targets,
};
use crypto_map::views::ViewSet;
use views_targets_fixture::{
    Fixture, STACKED, T, TestResult, at, flat_bars, leg, no_fatigue, px, stacked, v59_geometry, vid,
};

#[test]
fn stacked_fx0918a_map_keeps_the_seven_step_invariants_and_is_deterministic() -> TestResult {
    use Grade::{Major, Minor};
    use RelativePosition::{Above, Below, Inside};
    // v58 arm (D-43 table): only views holding a D1+ member (W1/MO1 period close, D1 PDH,
    // W1/MO1 period high, D1 pivot) block; 1H/4H-only views stay on the map as non-blocking.
    let policy = MapPolicy {
        blocking_rule: BlockingRule::TfFloor,
        ..v59_geometry()
    };
    let set = stacked()?.build(&policy)?;
    let expected = [
        (104, "76565.95", "77149.8", Major, Above, true), // Zlow: 77,149.8 fragment absorbed
        (114, "77149.8", "77783.25", Major, Inside, false), // Ztop: 4H ≥ 2 ∧ 1.2·ATR_4H, no D1+
        (120, "78131.75", "78314.9", Minor, Below, false), // T78315 (4H)
        (121, "78458.025", "78801.25", Major, Below, true), // MO1 close
        (123, "79983.85", "80167", Minor, Below, false),
        (124, "80227.65", "80536.1", Major, Below, true), // Z3: W1 high
        (126, "81087.35", "81270.5", Minor, Below, false),
        (129, "81316.85", "81500", Major, Below, true),
    ];
    assert_eq!(set.views.len(), expected.len());
    for (entry, (id, lo, hi, grade, position, blocking)) in set.views.iter().zip(expected) {
        let view = &entry.view;
        assert_eq!(view.view_id, vid(&set, id)?);
        assert_eq!((view.lo, view.hi), (px(lo)?, px(hi)?), "{id}");
        assert_eq!((view.grade, view.relative_position), (grade, position));
        assert_eq!(view.blocking, blocking, "{id}");
    }
    let reasons: Vec<_> = set
        .excluded
        .iter()
        .map(|e| (e.member.anchor, e.reason))
        .collect();
    let fatigue = |tau| ExclusionReason::Fatigue { tau };
    let expected_excluded = vec![
        (px("76837.8")?, fatigue(5)),
        (px("77025.1")?, fatigue(5)),
        (px("77129")?, fatigue(5)),
        (px("77291.2")?, fatigue(4)),
        (px("77380")?, ExclusionReason::BelowStf),
    ];
    assert_eq!(reasons, expected_excluded);
    // Invariants, also checked here directly: no overlap, min_w = 0.25·A ≤ width ≤ 2·A + k·min_w
    // (k = absorptions ≤ members − 1), members visible at T.
    set.validate_invariants()?;
    let (min_w, max_w) = (px("91.575")?, px("732.6")?);
    assert_eq!((set.scales.min_width, set.scales.max_width), (min_w, max_w));
    for (index, entry) in set.views.iter().enumerate() {
        let (lo, hi, next) = (entry.view.lo, entry.view.hi, set.views.get(index + 1));
        let bound = set.scales.compute_width_bound(entry.members.len() - 1)?;
        assert!(min_w.0 <= hi.0 - lo.0 && hi.0 - lo.0 <= bound.0);
        assert!(next.is_none_or(|next| hi <= next.view.lo), "no overlap");
    }
    let late = px("77700")?;
    let kept: Vec<&MapMember> = set.views.iter().flat_map(|e| &e.members).collect();
    assert_eq!(kept.len() + set.excluded.len(), STACKED.len() - 1);
    assert!(kept.iter().all(|m| m.available_at <= T && m.anchor != late));
    // Determinism: reversed inputs, same set.
    let mut reversed = stacked()?;
    reversed.members.reverse();
    reversed.parents.reverse();
    let again = reversed.build(&policy)?;
    assert_eq!(format!("{set:?}"), format!("{again:?}"));
    // D-45 (default blocking, v59 geometry): the fixture leaves the W1 pivots out and holds one D1
    // pivot (81,500), so no view is a swing cluster — same views, grades and positions, none
    // blocking.
    let d45 = stacked()?.build(&v59_geometry())?;
    assert_eq!(d45.views.len(), set.views.len());
    for (new, old) in d45.views.iter().zip(&set.views) {
        assert_eq!(
            (new.view.view_id, new.view.lo, new.view.hi, new.view.grade),
            (old.view.view_id, old.view.lo, old.view.hi, old.view.grade)
        );
        assert!(!new.view.blocking, "{:?}", new.view.view_id);
    }
    assert_eq!(
        select_active_levels(&d45, px("77349")?),
        ActiveLevels {
            below: None,
            above: None
        }
    );
    Ok(())
}

#[test]
fn stacked_fx0918a_active_levels_and_adjacent_t1_geometry() -> TestResult {
    let tf_floor = MapPolicy {
        blocking_rule: BlockingRule::TfFloor,
        ..v59_geometry()
    };
    let set = stacked()?.build(&tf_floor)?;
    // FX-0918-A under D-43 (v58 arm): the 1H/4H-only Ztop (114) is no anchor, so the active pair is the
    // D1+ Zlow (104) below and the MO1 close (121) above — at 77,349 and at 78,000 alike.
    for price in ["77349", "78000"] {
        let active = select_active_levels(&set, px(price)?);
        assert_eq!(
            (active.below, active.above),
            (Some(vid(&set, 104)?), Some(vid(&set, 121)?)),
            "{price}"
        );
    }
    // The former adjacent T1 (gap 0, no card) now has room: Zlow RB → 121 at 78,458.025.
    let zlow_rb = select_targets(
        &set,
        vid(&set, 104)?,
        CardKind::RB,
        None,
        None,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    )?;
    assert_eq!(
        (zlow_rb.t1_near, zlow_rb.t1_gap),
        (px("78458.025")?, px("1308.225")?)
    );
    assert!(!zlow_rb.is_t1_adjacent());
    assert_eq!(
        zlow_rb.t2,
        SecondTarget::View {
            view_id: vid(&set, 124)?,
            near: px("80227.65")?
        }
    );
    let mo1_rf = select_targets(
        &set,
        vid(&set, 121)?,
        CardKind::RF,
        None,
        leg("78800", "76283")?,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    )?;
    assert_eq!(
        (mo1_rf.t1_near, mo1_rf.t1_gap),
        (px("77149.8")?, px("1308.225")?)
    );
    // A non-blocking view cannot anchor a card.
    assert!(matches!(
        select_targets(
            &set,
            vid(&set, 114)?,
            CardKind::RB,
            None,
            None,
            AnchorRule::NearestBlocking,
            TargetRule::NearestBlocking
        ),
        Err(TargetError::Anchor { .. })
    ));
    Ok(())
}

#[test]
fn t78_fatigue_removes_only_stf_minor_swing_members() -> TestResult {
    let rows = [
        (201, Tf::H1, SwingPivot, High, "100", -6), // 1H MINOR, τ 4: removed
        (202, Tf::H1, SwingPivot, High, "100", -6), // 1H of a MAJOR zone, τ 4: kept
        (203, Tf::H4, SwingPivot, High, "100", -31), // 4H PH (78,314.9 type), τ 4: kept on 1H
        (204, Tf::W1, PeriodClose, Center, "100", -100), // period level: never removed
        (205, Tf::H1, SwingPivot, High, "100", -5), // 1H MINOR, τ 3 = τ_max: kept
    ];
    let mut fixture = Fixture::small(&rows, &[202, 204])?;
    fixture.bars = flat_bars(Tf::H1, at(-6), &["97", "101", "94", "101", "94", "101"])?;
    let one_hour = fixture.build(&v59_geometry())?;
    let removed: Vec<_> = one_hour
        .excluded
        .iter()
        .map(|e| (e.member.parent, e.reason))
        .collect();
    assert_eq!(
        removed,
        vec![(LevelId(201), ExclusionReason::Fatigue { tau: 4 })]
    );
    assert_eq!(one_hour.views.len(), 1);
    assert_eq!(one_hour.views[0].members.len(), 4);
    let unlimited = fixture.build(&no_fatigue())?;
    assert!(
        unlimited.excluded.is_empty(),
        "τ_max = ∞ arm keeps every member"
    );
    // On a 4H card the same 4H PH is an sTF-TF MINOR member and is removed.
    fixture.stf = Tf::H4;
    let swings = ["97", "97", "101", "94", "101", "94", "101"];
    fixture.bars = flat_bars(Tf::H4, at(-31), &swings)?;
    let four_hour = fixture.build(&v59_geometry())?;
    let fatigued: Vec<_> = four_hour
        .excluded
        .iter()
        .filter(|e| e.reason != ExclusionReason::BelowStf)
        .map(|e| (e.member.parent, e.reason))
        .collect();
    assert_eq!(
        fatigued,
        vec![(LevelId(203), ExclusionReason::Fatigue { tau: 4 })]
    );
    assert_eq!(four_hour.views.len(), 1);
    assert_eq!(four_hour.views[0].view.view_id, vid(&four_hour, 204)?);
    Ok(())
}

#[test]
fn t62_touch_freezes_the_view_geometry_across_an_atr_jump_and_a_merge() -> TestResult {
    let rows = [
        (301, Tf::H4, SwingPivot, Low, "100", -50),
        (302, Tf::H1, SwingPivot, High, "104", -30),
    ];
    let mut fixture = Fixture::small(&rows, &[])?;
    let touch = fixture.build(&no_fatigue())?;
    let touched_id = vid(&touch, 301)?;
    let touched = touch.read_view(touched_id).ok_or("view at TOUCH")?;
    let eps = Px::from_stat(0.25 * fixture.a_s, Rounding::Ceil)?;
    let frozen = touched.build_episode_geom(eps)?;
    let tag = "crypto.v3.EpisodeGeom.v1";
    let frozen_hash = canonical_digest(tag, &frozen)?;
    assert_eq!(
        (frozen.lo, frozen.hi, frozen.mid),
        (px("99")?, px("105")?, px("102")?)
    );
    // One hour later A_s doubles and a new 1H PL merges into the same view.
    fixture.a_s = 20.0;
    let later =
        fixture.build_with_new_member((303, Tf::H1, SwingPivot, Low, "108", -1), &no_fatigue())?;
    let moved = later
        .read_view(touched_id)
        .ok_or("identity survives the merge (same anchor member, same view id)")?;
    assert_eq!((moved.view.lo, moved.view.hi), (px("94")?, px("118")?));
    assert_eq!(moved.members.len(), 3);
    // The episode keeps its frozen {lo, hi, mid, ε, A}: same hash, not the live view's.
    assert_eq!(
        canonical_digest(tag, &touched.build_episode_geom(eps)?)?,
        frozen_hash
    );
    assert_ne!(
        canonical_digest(tag, &moved.build_episode_geom(eps)?)?,
        frozen_hash
    );
    assert_eq!(frozen.a_f64.to_bits(), 10.0_f64.to_bits());
    Ok(())
}

#[test]
fn t41_mo1_missing_lowers_the_grade_without_w1_substitution() -> TestResult {
    let policy = no_fatigue();
    assert_eq!(evaluate_mo1_status(20, 400, &policy)?, Mo1Status::Missing);
    assert_eq!(evaluate_mo1_status(24, 400, &policy)?, Mo1Status::Ready);
    let short_d1 = evaluate_mo1_status(20, 364, &policy);
    assert_eq!(
        short_d1,
        Err(BlockingError::D1HistoryShort {
            bars: 364,
            min: 365
        })
    );
    let rows = [
        (801, Tf::W1, SwingPivot, High, "200", -500), // W1 pivot: MAJOR on a complete map
        (802, Tf::H4, SwingPivot, High, "300", -50),
    ];
    let mut fixture = Fixture::small(&rows, &[])?;
    let verdict = |set: &ViewSet, id| {
        set.read_view(vid(set, id).ok()?)
            .map(|e| (e.view.grade, e.view.blocking))
    };
    assert_eq!(
        verdict(&fixture.build(&policy)?, 801),
        Some((Grade::Major, true))
    );
    fixture.mo1 = Mo1Status::Missing;
    let degraded = fixture.build(&policy)?;
    assert_eq!(degraded.mo1, Mo1Status::Missing, "map.mo1 = MISSING tag");
    assert_eq!(
        verdict(&degraded, 801),
        Some((Grade::Minor, true)),
        "W1 does not stand in"
    );
    // A 4H swing is not blocking on any map since D-43 (TF < D1).
    assert_eq!(verdict(&degraded, 802), Some((Grade::Minor, false)));
    Ok(())
}
