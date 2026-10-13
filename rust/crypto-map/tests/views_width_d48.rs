//! STRATEGY D-48 (engine v60, `map.view_width = TfCapped`; `session_20261013_pro_pipeline_v60.md`
//! §1 B): zones per timeframe at a tradable width. On `Fixture::small` (1H card, A_s = 10: w_m 5,
//! link 5, core cap 10, min_w 2.5, view cap W_max = 1.0 · A_s = 10):
//! - a 1H swing low 4 above a D1 swing high is one 14-wide view under the v59 geometry (one chain,
//!   bands [95, 100] ∪ [104, 109]) and two views under D-48 (the hull 14 > W_max splits the chain);
//! - a member band follows its own TF's ATR, capped at `tf_band_cap · A_s` and floored at min_w; a
//!   member TF without an ATR is refused, never given a guessed width;
//! - on a dense synthetic map no view exceeds W_max, absorptions included, and no member is lost;
//! - `ViewEntry::compute_strength` summarises the members and the parents supplied.
mod views_targets_fixture;

use crypto_domain::ids::LevelId;
use crypto_domain::level::LevelZone;
use crypto_domain::num::Px;
use crypto_domain::time::Tf;
use crypto_map::atr::MapTfAtrs;
use crypto_map::blocking::ExclusionReason;
use crypto_map::member::AnchorKind::{self, Center, High, Low};
use crypto_map::member::MemberSource::{self, PeriodHigh, SwingPivot, VolumeHvn};
use crypto_map::policy::{MapPolicy, ViewWidthRule};
use crypto_map::views::{ViewError, ViewSet, ViewStrength, compute_view_scales};
use views_targets_fixture::{Fallible, Fixture, Row, TestResult, px, v59_geometry, vid};

/// The D-48 default without fatigue (the fixture has no sTF bars to count crossings on).
fn d48() -> MapPolicy {
    MapPolicy {
        fatigue_tau_max: None,
        ..MapPolicy::v3_initial()
    }
}

fn v59() -> MapPolicy {
    MapPolicy {
        fatigue_tau_max: None,
        ..v59_geometry()
    }
}

/// D1 ATR 30 (capped to A_s), H4 6 (below A_s), W1 60 (capped).
const ATRS: MapTfAtrs = MapTfAtrs {
    mo1: None,
    w1: Some(60.0),
    d1: Some(30.0),
    h4: Some(6.0),
    h1: Some(10.0),
    m15: None,
};

fn bands(set: &ViewSet) -> Vec<(Px, Px)> {
    set.views
        .iter()
        .map(|entry| (entry.view.lo, entry.view.hi))
        .collect()
}

fn band(lo: &str, hi: &str) -> Fallible<(Px, Px)> {
    Ok((px(lo)?, px(hi)?))
}

/// (a) The 1H swing low next to the D1 swing high keeps its own view under D-48.
#[test]
fn h1_swing_next_to_a_d1_level_stays_its_own_view() -> TestResult {
    let rows: [Row<'_>; 2] = [
        (114, Tf::D1, SwingPivot, High, "100", -200),
        (2, Tf::H1, SwingPivot, Low, "104", -10),
    ];
    let fixture = Fixture::small(&rows, &[114])?;
    let v59_set = fixture.build_with_atrs(&v59(), ATRS)?;
    assert_eq!(bands(&v59_set), vec![band("95", "109")?], "v59: one blob");
    assert_eq!(v59_set.views[0].members.len(), 2);

    let set = fixture.build_with_atrs(&d48(), ATRS)?;
    assert_eq!(set.scales.max_width, px("10")?);
    assert!(set.scales.width_capped);
    let expected = vec![band("95", "100")?, band("104", "109")?];
    assert_eq!(
        bands(&set),
        expected,
        "D-48: the D1 high and the 1H low apart"
    );
    assert_eq!(
        set.views[1].view.view_id,
        vid(&set, 2)?,
        "the 1H low anchors its own view"
    );
    assert!(set.excluded.is_empty());
    set.validate_invariants()?;

    // Strength: the D1 view, its parent 114 carrying one held reaction (fixture zone 114).
    let parents: Vec<LevelZone> = fixture.parents.clone();
    let read = |id: LevelId| parents.iter().find(|zone| zone.level_id == id);
    let d1 = set.views[0].compute_strength(read);
    let expected = ViewStrength {
        top_tf: Some(Tf::D1),
        d1: 1,
        swing_pivots: 1,
        parents: 1,
        parents_read: 1,
        reactions: 1,
        held_reactions: 1,
        ..ViewStrength::default()
    };
    assert_eq!(d1, expected);
    let unread = set.views[1].compute_strength(|_| None);
    assert_eq!((unread.top_tf, unread.h1), (Some(Tf::H1), 1));
    assert_eq!((unread.parents, unread.parents_read), (1, 0));
    let merged = v59_set.views[0].compute_strength(read);
    assert_eq!((merged.top_tf, merged.d1, merged.h1), (Some(Tf::D1), 1, 1));
    assert_eq!((merged.parents, merged.parents_read), (2, 2));
    // D-66: the facts a card pins at creation (top member TF, members, swing members).
    let pinned = set.views[0].read_anchor_strength().ok_or("D1 view facts")?;
    let pinned = (pinned.top_tf, pinned.members, pinned.swing_members);
    assert_eq!(pinned, (Tf::D1, 1, 1));
    let blob = v59_set.views[0]
        .read_anchor_strength()
        .ok_or("v59 view facts")?;
    assert_eq!(
        (blob.top_tf, blob.members, blob.swing_members),
        (Tf::D1, 2, 2)
    );
    Ok(())
}

/// A member band is `member_w · min(ATR_TF, tf_band_cap · A_s)`, floored at min_w; a TF without
/// an ATR is refused.
#[test]
fn member_band_follows_its_own_tf_atr_capped_at_the_card_atr() -> TestResult {
    let rows: [Row<'_>; 4] = [
        (11, Tf::H4, SwingPivot, Low, "200", -40), // ATR_4H 6 → band 3
        (12, Tf::W1, SwingPivot, High, "300", -300), // ATR_W1 60 → capped at A_s → band 5
        (13, Tf::D1, PeriodHigh, High, "400", -20), // ATR_D1 30 → capped → band 5
        (14, Tf::H1, SwingPivot, Low, "500", -10), // sTF member reads A_s → band 5
    ];
    let fixture = Fixture::small(&rows, &[])?;
    let set = fixture.build_with_atrs(&d48(), ATRS)?;
    let expected = vec![
        band("200", "203")?,
        band("295", "300")?,
        band("395", "400")?,
        band("500", "505")?,
    ];
    assert_eq!(bands(&set), expected);

    // A 4H ATR below min_w / member_w: the band is floored at min_w = 2.5.
    let calm = MapTfAtrs {
        h4: Some(2.0),
        ..ATRS
    };
    let floored = fixture.build_with_atrs(&d48(), calm)?;
    assert_eq!(bands(&floored)[0], band("200", "202.5")?);

    // No 4H ATR at T: refused under D-48, unread by the v59 arm.
    let missing = MapTfAtrs { h4: None, ..ATRS };
    let refused = fixture.build_with_atrs(&d48(), missing);
    let refused = refused.err().map(|error| error.to_string());
    assert_eq!(
        refused,
        Some(ViewError::MemberAtr { tf: Tf::H4 }.to_string())
    );
    let v59_set = fixture.build_with_atrs(&v59(), missing)?;
    assert_eq!(bands(&v59_set)[0], band("200", "205")?);
    Ok(())
}

/// A band wider than one view is a policy error: `member_w · tf_band_cap ≤ max_view_width`.
#[test]
fn view_width_dials_are_validated() -> TestResult {
    let wide_band = MapPolicy {
        view_width: ViewWidthRule::TfCapped {
            tf_band_cap: crypto_domain::num::Rate(300_000_000),
            max_view_width: crypto_domain::num::Rate(100_000_000),
        },
        ..MapPolicy::v3_initial()
    };
    let refused = compute_view_scales(10.0, &wide_band).err();
    assert!(
        matches!(refused, Some(ViewError::Policy { .. })),
        "{refused:?}"
    );
    let narrow = MapPolicy {
        view_width: ViewWidthRule::TfCapped {
            tf_band_cap: crypto_domain::num::Rate(100_000_000),
            max_view_width: crypto_domain::num::Rate(20_000_000),
        },
        ..MapPolicy::v3_initial()
    };
    let refused = compute_view_scales(10.0, &narrow).err();
    assert!(
        matches!(refused, Some(ViewError::Policy { .. })),
        "{refused:?}"
    );
    assert_eq!(MapPolicy::v3_initial().view_width, ViewWidthRule::D48);
    let scales = compute_view_scales(10.0, &v59())?;
    assert!(
        !scales.width_capped,
        "v59 arm keeps the absorption allowance"
    );
    assert_eq!(scales.max_width, px("20")?);
    Ok(())
}

/// (b) Dense synthetic map: 60 members over 120 price units (gaps 1–3, mixed TFs and kinds).
#[test]
fn no_view_exceeds_the_cap_on_a_dense_map() -> TestResult {
    let tfs = [Tf::H1, Tf::H4, Tf::D1, Tf::W1, Tf::H1, Tf::MO1];
    let kinds: [(MemberSource, AnchorKind); 3] =
        [(SwingPivot, Low), (SwingPivot, High), (VolumeHvn, Center)];
    let gaps = [1, 3, 2, 2, 1, 3, 1, 2];
    let mut anchor = 1_000_i64;
    let mut texts = Vec::new();
    for index in 0..60_usize {
        anchor += gaps[index % gaps.len()];
        texts.push(anchor.to_string());
    }
    let rows: Vec<Row<'_>> = texts
        .iter()
        .enumerate()
        .map(|(index, text)| {
            let (source, kind) = kinds[index % kinds.len()];
            let tf = tfs[index % tfs.len()];
            let formed = -10 - index as i64;
            (100 + index as u64, tf, source, kind, text.as_str(), formed)
        })
        .collect();
    let fixture = Fixture::small(&rows, &[])?;
    let atrs = MapTfAtrs {
        mo1: Some(80.0),
        ..ATRS
    };
    let set = fixture.build_with_atrs(&d48(), atrs)?;
    let cap = set.scales.max_width;
    assert_eq!(cap, px("10")?);
    assert!(!set.views.is_empty());
    for entry in &set.views {
        let width = entry.view.hi.0 - entry.view.lo.0;
        let at = (entry.view.lo, entry.view.hi);
        assert!(width <= cap.0, "{at:?} wider than W_max");
        assert!(width >= set.scales.min_width.0, "{at:?} below min_w");
    }
    for pair in set.views.windows(2) {
        assert!(pair[0].view.hi <= pair[1].view.lo, "no overlap");
    }
    let capped = |reason: &ExclusionReason| *reason == ExclusionReason::ViewWidthCap;
    assert!(set.excluded.iter().all(|excluded| capped(&excluded.reason)));
    let in_views: usize = set.views.iter().map(|entry| entry.members.len()).sum();
    assert_eq!(in_views + set.excluded.len(), rows.len(), "no member lost");
    set.validate_invariants()?;
    let mut reversed = Fixture::small(&rows, &[])?;
    reversed.members.reverse();
    reversed.parents.reverse();
    let again = reversed.build_with_atrs(&d48(), atrs)?;
    assert_eq!(format!("{set:?}"), format!("{again:?}"), "deterministic");
    Ok(())
}
