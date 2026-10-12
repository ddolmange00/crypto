//! STRATEGY D-45 blocking table (OBS-04, `map.blocking_rule`): a view is an obstacle only as a
//! swing cluster of its own members — ≥ 2 swing pivots of TF ≥ max(sTF, D1) or one W1 pivot.
//! Period levels, VP HVN and a blocking first-layer parent do not make a view blocking; the v58
//! `TfFloor` arm keeps the D-43 table.
mod views_targets_fixture;

use crypto_domain::ids::LevelId;
use crypto_domain::level::Grade;
use crypto_domain::time::Tf;
use crypto_map::blocking::is_strong_swing_cluster;
use crypto_map::member::AnchorKind::{Center, High, Low};
use crypto_map::member::MemberSource::{PeriodHigh, SwingPivot, VolumeHvn};
use crypto_map::policy::{BlockingRule, MapPolicy};
use crypto_map::views::ViewSet;
use views_targets_fixture::{Fixture, Row, TestResult, no_fatigue, tf_floor, vid, zone};

/// 1H map at A_s = 10 (`Fixture::small`): one view per parent group, groups ≥ 100 apart.
const ROWS: [Row<'static>; 9] = [
    (901, Tf::D1, SwingPivot, Low, "100", -50), // single D1 pivot
    (902, Tf::D1, SwingPivot, Low, "200", -60), // two D1 pivots, one view
    (903, Tf::D1, SwingPivot, Low, "203", -90),
    (904, Tf::W1, SwingPivot, High, "300", -200), // one W1 pivot
    (905, Tf::D1, PeriodHigh, High, "400", -20),  // previous-day high
    (906, Tf::MO1, PeriodHigh, High, "500", -300), // previous-month high
    (907, Tf::W1, VolumeHvn, Center, "600", -30), // W1 session HVN
    (908, Tf::H1, SwingPivot, High, "700", -10),  // 1H pivot of a D1 MAJOR blocking parent
    (909, Tf::H4, SwingPivot, Low, "800", -40),   // 4H pivot
];

fn build(policy: &MapPolicy) -> Result<ViewSet, Box<dyn std::error::Error>> {
    let mut fixture = Fixture::small(&ROWS, &[])?;
    // The 1H pivot 908 belongs to a D1 first-layer zone that is MAJOR and blocking (its D1
    // members lie outside this card's lookback).
    for parent in &mut fixture.parents {
        if parent.level_id == LevelId(908) {
            *parent = zone(908, Tf::D1, Grade::Major, true, None)?;
        }
    }
    fixture.build(policy)
}

fn blocking(set: &ViewSet, parent: u64) -> Result<bool, Box<dyn std::error::Error>> {
    let id = vid(set, parent)?;
    Ok(set.read_view(id).ok_or("view")?.view.blocking)
}

#[test]
fn d45_only_swing_clusters_block() -> TestResult {
    let set = build(&no_fatigue())?;
    assert_eq!(MapPolicy::v3_initial().blocking_rule, BlockingRule::D45);
    let expected = [
        (901, false), // one D1 pivot is not a cluster
        (903, true),  // 2 D1 pivots in one view (anchored by the older 903)
        (904, true),  // a W1 pivot alone
        (905, false), // period levels stay on the map as references
        (906, false),
        (907, false), // VP HVN
        (908, false), // a blocking parent does not re-block a view of 1H members
        (909, false), // below D1
    ];
    for (parent, want) in expected {
        assert_eq!(blocking(&set, parent)?, want, "{parent}");
    }
    // The parent clause still decides the grade.
    assert_eq!(
        set.read_view(vid(&set, 908)?).ok_or("view")?.view.grade,
        Grade::Major
    );
    Ok(())
}

#[test]
fn tf_floor_arm_keeps_the_v58_table() -> TestResult {
    let set = build(&tf_floor())?;
    let expected = [
        (901, true),
        (903, true),
        (904, true),
        (905, true),
        (906, true),
        (907, true),
        (908, true), // parent D1 blocking (D-43 floor)
        (909, false),
    ];
    for (parent, want) in expected {
        assert_eq!(blocking(&set, parent)?, want, "{parent}");
    }
    Ok(())
}

#[test]
fn d45_cluster_counts_swing_pivots_at_or_above_max_stf_d1() -> TestResult {
    let fixture = Fixture::small(&ROWS, &[])?;
    let members = |ids: &[u64]| {
        let picked = fixture.members.iter().filter(|m| ids.contains(&m.parent.0));
        picked.copied().collect::<Vec<_>>()
    };
    for stf in [Tf::H1, Tf::H4] {
        assert!(!is_strong_swing_cluster(&members(&[901]), stf, 2));
        assert!(is_strong_swing_cluster(&members(&[902, 903]), stf, 2));
        assert!(is_strong_swing_cluster(&members(&[904]), stf, 2));
        assert!(
            !is_strong_swing_cluster(&members(&[901, 909]), stf, 2),
            "4H pivot not counted"
        );
        assert!(
            !is_strong_swing_cluster(&members(&[901, 905, 906]), stf, 2),
            "period ≠ swing"
        );
        assert!(is_strong_swing_cluster(&members(&[901]), stf, 1));
    }
    Ok(())
}
