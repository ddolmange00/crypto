//! C30-02 (PLAN I23; STRATEGY §3 OBS-04 "활성 레벨·T1·T2", blocking table row "접근 기원
//! 극점"), target side: counterexamples T63 T64 T65 T66 T77 (geometry only; the room gate is
//! the scenario layer's). Built under the v58 blocking arm (`tf_floor`): the geometry reads
//! `view.blocking` whatever rule set it (D-45 table: `views_blocking_d45.rs`).
mod views_targets_fixture;

use crypto_domain::scenario::{CardKind, SecondTarget, ZoneBand};
use crypto_domain::symbol::Side;
use crypto_domain::time::Tf;
use crypto_map::member::AnchorKind::{Center, High, Low};
use crypto_map::member::MemberSource::{NakedPoc, PeriodHigh, SwingPivot, VolumeHvn};
use crypto_map::targets::{
    AnchorRule, ApproachOriginOutcome, FirstTarget, NearerT1, TargetError, TargetRule,
};
use crypto_map::targets::{compute_approach_origin, select_nearer_t1, select_targets};
use crypto_map::views::ViewSet;
use views_targets_fixture::{
    Fixture, SUPPORT_AND_RESISTANCE, TestResult, approach_bars, at, leg, px, tf_floor, vid, window,
};

#[test]
fn t63_nearest_minor_blocking_is_t1_and_is_never_skipped() -> TestResult {
    let rows = [
        (401, Tf::D1, SwingPivot, Low, "100", -50), // anchor [100, 105]
        (402, Tf::D1, SwingPivot, High, "112", -20), // near blocking [107, 112]
        (403, Tf::W1, SwingPivot, High, "150", -200), // far blocking [145, 150]
    ];
    let set = Fixture::small(&rows, &[403])?.build(&tf_floor())?;
    let targets = select_targets(
        &set,
        vid(&set, 401)?,
        CardKind::SB,
        None,
        None,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    )?;
    let near_minor = FirstTarget::View {
        view_id: vid(&set, 402)?,
        lo: px("107")?,
        hi: px("112")?,
    };
    assert_eq!(
        targets.t1, near_minor,
        "more room to the far level does not skip the nearer blocking view"
    );
    assert_eq!((targets.t1_near, targets.t1_gap), (px("107")?, px("2")?));
    assert_eq!(
        targets.t2,
        SecondTarget::View {
            view_id: vid(&set, 403)?,
            near: px("145")?
        }
    );
    // Only a blocking=false zone may be passed over: a naked POC in its place is skipped.
    let mut poc_rows = rows;
    poc_rows[1] = (404, Tf::D1, NakedPoc, Center, "110", -20);
    let poc_set = Fixture::small(&poc_rows, &[403])?.build(&tf_floor())?;
    assert!(
        !poc_set
            .read_view(vid(&poc_set, 404)?)
            .ok_or("poc view")?
            .view
            .blocking
    );
    let past_poc = select_targets(
        &poc_set,
        vid(&poc_set, 401)?,
        CardKind::SB,
        None,
        leg("90", "140")?,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    )?;
    assert_eq!(past_poc.t1_near, px("145")?);
    // D-43: a 1H swing (< D1) stays on the map but is not blocking, so T1 passes over it.
    let mut ltf_rows = rows;
    ltf_rows[1] = (405, Tf::H1, SwingPivot, High, "112", -20);
    let ltf_set = Fixture::small(&ltf_rows, &[403])?.build(&tf_floor())?;
    let ltf_view = ltf_set.read_view(vid(&ltf_set, 405)?).ok_or("1H view")?;
    assert!(!ltf_view.view.blocking, "1H swing is not blocking (D-43)");
    let past_ltf = select_targets(
        &ltf_set,
        vid(&ltf_set, 401)?,
        CardKind::SB,
        None,
        leg("90", "140")?,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    )?;
    assert_eq!(past_ltf.t1_near, px("145")?);
    // D-51 NextZone (short-term packages): a 1H view closer than the 2 R minimum reward is not a
    // scalp target, so T1 falls to the next real obstacle (403); a 1H view far enough away is the
    // scalp T1 while T2 stays the strong (blocking) structure beyond it.
    let near_scalp = select_targets(
        &ltf_set,
        vid(&ltf_set, 401)?,
        CardKind::SB,
        None,
        leg("90", "140")?,
        AnchorRule::NearestBlocking,
        TargetRule::NextZone,
    )?;
    assert_eq!(
        near_scalp.t1_near,
        px("145")?,
        "2 above a [100, 105] anchor is too close"
    );
    let mut far_rows = rows;
    far_rows[1] = (405, Tf::H1, SwingPivot, High, "130", -20);
    let far_set = Fixture::small(&far_rows, &[403])?.build(&tf_floor())?;
    let scalp = select_targets(
        &far_set,
        vid(&far_set, 401)?,
        CardKind::SB,
        None,
        leg("90", "140")?,
        AnchorRule::NearestBlocking,
        TargetRule::NextZone,
    )?;
    assert!(
        matches!(scalp.t1, FirstTarget::View { view_id, .. } if view_id == vid(&far_set, 405)?),
        "NextZone takes the nearest view of any grade at least 2 R away: {:?}",
        scalp.t1
    );
    assert_eq!(
        scalp.t2,
        SecondTarget::View {
            view_id: vid(&far_set, 403)?,
            near: px("145")?
        }
    );
    // BLUE_SKY: nothing beyond T1 → anchor far edge + last confirmed leg height.
    let blue = select_targets(
        &set,
        vid(&set, 402)?,
        CardKind::RB,
        None,
        leg("90", "140")?,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    )?;
    assert_eq!(
        blue.t2,
        SecondTarget::BlueSky {
            virtual_px: px("162")?
        }
    );
    let no_leg = select_targets(
        &set,
        vid(&set, 402)?,
        CardKind::RB,
        None,
        None,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    );
    assert_eq!(no_leg, Err(TargetError::MissingLeg));
    let below = select_targets(
        &set,
        vid(&set, 401)?,
        CardKind::SX,
        None,
        None,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    );
    assert_eq!(below, Err(TargetError::NoFirstTarget));
    Ok(())
}

#[test]
fn t64_rejection_card_takes_the_unconfirmed_approach_origin_high_as_t1() -> TestResult {
    let set = Fixture::small(&SUPPORT_AND_RESISTANCE, &[502])?.build(&tf_floor())?;
    let bars = approach_bars(129, 107)?;
    let outcome = compute_approach_origin(&set, &window(CardKind::SB, &bars))?;
    let ApproachOriginOutcome::Candidate(origin) = outcome else {
        return Err(format!("expected a candidate, got {outcome:?}").into());
    };
    // The pre-pivot high 149 and the bar in progress at APPROACH are outside the window.
    let found = (origin.extreme_px, origin.bar_open, origin.available_at);
    assert_eq!(found, (px("129")?, at(-6), at(-5)));
    assert_eq!((origin.lo, origin.hi), (px("124")?, px("129")?));
    let entry = px("105")?;
    assert_eq!(
        origin.extreme_px.0 - entry.0,
        px("24")?.0,
        "origin high 24 USD above entry"
    );
    let targets = select_targets(
        &set,
        vid(&set, 501)?,
        CardKind::SB,
        Some(&origin),
        None,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    )?;
    assert_eq!(targets.t1, FirstTarget::Provisional(origin));
    assert_eq!((targets.t1_near, targets.t1_gap), (px("124")?, px("19")?));
    assert_eq!(
        targets.t2,
        SecondTarget::View {
            view_id: vid(&set, 502)?,
            near: px("145")?
        }
    );
    // Traded beyond after APPROACH: vanished.
    let beyond = approach_bars(129, 131)?;
    let exceeded = compute_approach_origin(&set, &window(CardKind::SB, &beyond))?;
    assert_eq!(exceeded, ApproachOriginOutcome::Exceeded);
    // Confirmed as a 1H pivot: since D-43 that zone is not blocking, so it cannot replace the
    // provisional target — the origin stays the rejection card's T1 instead of vanishing.
    let mut rows = SUPPORT_AND_RESISTANCE.to_vec();
    rows.push((503, Tf::H1, SwingPivot, High, "129", -6));
    let confirmed_set = Fixture::small(&rows, &[502])?.build(&tf_floor())?;
    let kept = compute_approach_origin(&confirmed_set, &window(CardKind::SB, &bars))?;
    let ApproachOriginOutcome::Candidate(kept_origin) = kept else {
        return Err(format!("expected the origin to stay a candidate, got {kept:?}").into());
    };
    let still = select_targets(
        &confirmed_set,
        vid(&confirmed_set, 501)?,
        CardKind::SB,
        Some(&kept_origin),
        None,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    )?;
    assert_eq!(still.t1, FirstTarget::Provisional(kept_origin));
    Ok(())
}

#[test]
fn t65_breakout_cards_do_not_use_the_approach_origin() -> TestResult {
    let set = Fixture::small(&SUPPORT_AND_RESISTANCE, &[502])?.build(&tf_floor())?;
    let bars = approach_bars(129, 107)?;
    for kind in [CardKind::RB, CardKind::SX] {
        let outcome = compute_approach_origin(&set, &window(kind, &bars))?;
        assert_eq!(outcome, ApproachOriginOutcome::NotApplicable, "{kind:?}");
    }
    let leg = leg("100", "160")?;
    let breakout = select_targets(
        &set,
        vid(&set, 501)?,
        CardKind::RB,
        None,
        leg,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    )?;
    assert_eq!(
        breakout.t1_near,
        px("145")?,
        "T1 is the real view, not the 129 extreme"
    );
    let sb = compute_approach_origin(&set, &window(CardKind::SB, &bars))?;
    let ApproachOriginOutcome::Candidate(origin) = sb else {
        return Err("SB candidate".into());
    };
    let refused = select_targets(
        &set,
        vid(&set, 501)?,
        CardKind::RB,
        Some(&origin),
        leg,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    );
    let (card, provisional) = (CardKind::RB, CardKind::SB);
    assert_eq!(
        refused,
        Err(TargetError::ProvisionalMismatch { card, provisional })
    );
    Ok(())
}

#[test]
fn t66_new_blocking_view_between_entry_band_and_t1_is_detected() -> TestResult {
    let base = Fixture::small(&SUPPORT_AND_RESISTANCE, &[502])?;
    let policy = tf_floor();
    let blue_sky_leg = leg("100", "160")?;
    let base_set = base.build(&policy)?;
    // The anchor view keeps its id in every rebuild below (same anchor member).
    let anchor_id = vid(&base_set, 501)?;
    let pinned = select_targets(
        &base_set,
        anchor_id,
        CardKind::SB,
        None,
        blue_sky_leg,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    )?;
    assert_eq!(pinned.t1_near, px("145")?);
    let band = ZoneBand {
        lo: px("103")?,
        hi: px("105")?,
    };
    let detect = |set: &ViewSet| select_nearer_t1(set, Side::Long, band, anchor_id, pinned.t1_near);
    assert_eq!(detect(&base.build(&policy)?), None);
    let new_blocking =
        base.build_with_new_member((503, Tf::D1, SwingPivot, High, "125", -1), &policy)?;
    let expected = NearerT1 {
        view_id: vid(&new_blocking, 503)?,
        near: px("120")?,
    };
    assert_eq!(
        detect(&new_blocking),
        Some(expected),
        "card REVISED(T1 := new view)"
    );
    let revised = select_targets(
        &new_blocking,
        vid(&new_blocking, 501)?,
        CardKind::SB,
        None,
        None,
        AnchorRule::NearestBlocking,
        TargetRule::NearestBlocking,
    )?;
    assert_eq!(revised.t1_near, expected.near);
    let poc = base.build_with_new_member((504, Tf::D1, NakedPoc, Center, "125", -1), &policy)?;
    assert_eq!(detect(&poc), None, "a non-blocking view does not change T1");
    let far = base.build_with_new_member((505, Tf::D1, SwingPivot, High, "170", -1), &policy)?;
    assert_eq!(detect(&far), None, "a view beyond T1 does not change T1");
    let ltf = base.build_with_new_member((506, Tf::H1, SwingPivot, High, "125", -1), &policy)?;
    assert_eq!(
        detect(&ltf),
        None,
        "a 1H swing is not blocking (D-43) and does not change T1"
    );
    Ok(())
}

#[test]
fn t77_nearest_of_four_mixed_blocking_kinds_is_t1() -> TestResult {
    let positions = [120, 135, 150, 165];
    // Kinds: 0 swing (D1 PH) · 1 period (PDH) · 2 VP HVN (D1 session) · 3 approach-origin
    // extreme (D-43: swing/HVN blocking needs TF ≥ D1).
    for rotation in 0..4 {
        let place = |kind: usize| positions[(kind + rotation) % 4];
        let text: Vec<String> = (0..3).map(|kind| place(kind).to_string()).collect();
        let rows = [
            (701, Tf::D1, SwingPivot, Low, "100", -50), // anchor [100, 105]
            (702, Tf::D1, NakedPoc, Center, "109", -30), // nearest, not blocking
            (703, Tf::D1, SwingPivot, High, text[0].as_str(), -80),
            (704, Tf::D1, PeriodHigh, High, text[1].as_str(), -27),
            (705, Tf::D1, VolumeHvn, Center, text[2].as_str(), -10),
        ];
        let set = Fixture::small(&rows, &[704])?.build(&tf_floor())?;
        let bars = approach_bars(place(3), 107)?;
        let outcome = compute_approach_origin(&set, &window(CardKind::SB, &bars))?;
        let ApproachOriginOutcome::Candidate(origin) = outcome else {
            return Err(format!("rotation {rotation}: {outcome:?}").into());
        };
        let targets = select_targets(
            &set,
            vid(&set, 701)?,
            CardKind::SB,
            Some(&origin),
            None,
            AnchorRule::NearestBlocking,
            TargetRule::NearestBlocking,
        )?;
        let nearest = (0..4)
            .find(|&kind| place(kind) == 120)
            .ok_or("a kind at 120")?;
        let expected_near = if nearest == 2 {
            px("117.5")?
        } else {
            px("115")?
        };
        assert_eq!(targets.t1_near, expected_near, "rotation {rotation}");
        match (nearest, targets.t1) {
            (3, FirstTarget::Provisional(found)) => assert_eq!(found, origin),
            (kind, FirstTarget::View { view_id, .. }) => {
                assert_eq!(
                    view_id,
                    vid(&set, 703 + kind as u64)?,
                    "rotation {rotation}"
                )
            }
            (kind, other) => return Err(format!("kind {kind}: {other:?}").into()),
        }
        // T2 = the next blocking view after T1 (the extreme is a T1 candidate only).
        let beyond = set
            .views
            .iter()
            .filter(|e| e.view.blocking && e.view.lo > targets.t1_near);
        let next = beyond.min_by_key(|e| e.view.lo).ok_or("a view beyond T1")?;
        let next_target = SecondTarget::View {
            view_id: next.view.view_id,
            near: next.view.lo,
        };
        assert_eq!(targets.t2, next_target, "rotation {rotation}");
    }
    Ok(())
}
