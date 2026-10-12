//! OBS-04 view width after step-6 absorption (2026-09-26 bound amendment): the real BTC 1H card
//! members at 2024-09-21 05:00 (the members of 58,800–60,700 left after steps 1–2, copied from the
//! map build of that close; A_s = 356.739…). The chain 59790…60117.4 (span 327 ≤ core_cap) is one
//! draft [59611.63, 60295.77]; step 6 cuts the weaker D1 draft {59541.0, 59600.0} down to
//! [59541.0, 59611.63] and the single-pivot draft {60369.4} to [60295.77, 60369.4], both narrower
//! than min_w = 89.18, so the holder absorbs one fragment on each side: [59541.0, 60369.4], width
//! 828.4 > core_cap + 2·member_w + min_w = 802.66 (the refused 2026-09-25 bound) and within the
//! exact bound for two absorptions. That is the v59 geometry (`map.view_width = SharedStf`, pinned
//! below); under D-48 (engine v60 default) the same members give views no wider than
//! `max_view_width · A_s` = 356.74, absorptions included, and lose no member.
use std::collections::BTreeSet;
use std::error::Error;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::ids::{LevelId, Revision};
use crypto_domain::level::StructuralRole;
use crypto_domain::level::{Grade, LevelProducer, LevelZone, LevelZoneFields, Strength};
use crypto_domain::num::{Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::atr::MapTfAtrs;
use crypto_map::blocking::{ExclusionReason, Mo1Status};
use crypto_map::member::AnchorKind::{self, Center, High, Low};
use crypto_map::member::MapMember;
use crypto_map::member::MemberSource::{self, NakedPoc, SwingPivot, VolumeHvn};
use crypto_map::policy::{MapPolicy, ViewWidthRule};
use crypto_map::views::{ViewInput, ViewSet, build_zone_views};

type TestResult = Result<(), Box<dyn Error>>;

/// 2024-09-21T05:00:00Z.
const T: Ts = Ts(1_726_894_800_000_000);
const HOUR: i64 = 3_600_000_000;
/// A_s of that close (core_cap floor = 356.73924966, member_w ceil = 178.36962484).
const A_S: f64 = 356.739_249_664;

/// `(anchor e8, TF, kind, source, parent, formed_at µs)` as the map build of that close saw them.
type Row = (i64, Tf, AnchorKind, MemberSource, u64, i64);

const ROWS: [Row; 12] = [
    (
        5_936_010_000_000,
        Tf::H1,
        Low,
        SwingPivot,
        7_374_325_313_882_762_311,
        1_726_336_800_000_000,
    ),
    (
        5_936_010_000_000,
        Tf::H4,
        Low,
        SwingPivot,
        16_207_619_709_149_069_581,
        1_726_329_600_000_000,
    ),
    (
        5_954_100_000_000,
        Tf::D1,
        Low,
        SwingPivot,
        16_207_619_709_149_069_581,
        1_713_484_800_000_000,
    ),
    (
        5_960_000_000_000,
        Tf::H1,
        Low,
        SwingPivot,
        7_374_325_313_882_762_311,
        1_726_599_600_000_000,
    ),
    (
        5_979_000_000_000,
        Tf::H4,
        High,
        SwingPivot,
        9_117_471_298_830_686_798,
        1_725_321_600_000_000,
    ),
    (
        5_991_490_000_000,
        Tf::H4,
        High,
        SwingPivot,
        14_940_929_617_750_583_555,
        1_725_019_200_000_000,
    ),
    (
        5_996_441_041_666,
        Tf::D1,
        Center,
        NakedPoc,
        2_867_377_684_109_743_433,
        1_726_617_600_000_000,
    ),
    (
        5_996_536_750_000,
        Tf::H1,
        Center,
        VolumeHvn,
        17_584_859_681_736_629_300,
        1_726_290_000_000_000,
    ),
    (
        6_011_740_000_000,
        Tf::D1,
        Low,
        SwingPivot,
        14_940_929_617_750_583_555,
        1_715_299_200_000_000,
    ),
    (
        6_036_940_000_000,
        Tf::H4,
        High,
        SwingPivot,
        11_073_128_632_184_428_651,
        1_726_401_600_000_000,
    ),
    (
        6_059_700_000_000,
        Tf::H4,
        High,
        SwingPivot,
        16_065_526_152_248_354_046,
        1_726_257_600_000_000,
    ),
    (
        6_059_700_000_000,
        Tf::W1,
        High,
        SwingPivot,
        18_105_759_837_968_836_167,
        1_725_840_000_000_000,
    ),
];

fn member(row: Row) -> MapMember {
    let (anchor, tf, kind, source, parent, formed) = row;
    MapMember {
        parent: LevelId(parent),
        symbol: Symbol::BTC,
        tf,
        source,
        kind,
        anchor: Px(anchor),
        formed_at: Ts(formed),
        available_at: Ts((formed + 5 * HOUR).min(T.0)),
    }
}

/// A first-layer zone for `parent`, available well before T (grade and blocking do not move the
/// geometry).
fn parent_zone(parent: LevelId, tf: Tf) -> Result<LevelZone, Box<dyn Error>> {
    let old = Ts(T.0 - 1_000 * HOUR);
    Ok(LevelZone::try_from(LevelZoneFields {
        level_id: parent,
        revision: Revision(1),
        symbol: Symbol::BTC,
        producer: LevelProducer::SwingPivot,
        tf,
        lo: Px(1),
        hi: Px(3),
        mid: Px(2),
        formed_at: old,
        confirmed_at: old,
        available_at: old,
        touches: Vec::new(),
        reactions: Vec::new(),
        structural_role: StructuralRole::Support,
        role_history: Vec::new(),
        strength: Strength {
            tf_grade: tf,
            reaction_x_hold_f64: 0.0,
            touch_fatigue: 0,
            recency: old,
        },
        blocking: true,
        grade: Grade::Minor,
    })?)
}

/// Confirmed 1H bars from 2024-09-14 00:00 to T, flat at the close 62,831 (above every band here:
/// no crossing, τ = 0 — the real build kept these H1 members too).
fn flat_stf_bars() -> Result<Vec<Bar>, Box<dyn Error>> {
    let close = Px(6_283_100_000_000);
    let first = T.0 - 173 * HOUR;
    (0..173)
        .map(|index| {
            Ok(Bar::try_from(BarFields {
                series_id: SeriesId {
                    venue: Venue::BinanceUm,
                    symbol: Symbol::BTC,
                    origin: SeriesOrigin::Native,
                },
                tf: Tf::H1,
                open_time: Ts(first + index * HOUR),
                open: close,
                high: close,
                low: close,
                close,
                volume: Vol(0),
                finalized: true,
                bar_source_revision: 0,
                late: false,
            })?)
        })
        .collect()
}

/// Map-TF ATRs of BTC at that close, rounded (4H · D1 · W1 wider than A_s, so every band is capped
/// at `tf_band_cap · A_s`); the 1H member reads A_s itself.
const TF_ATRS: MapTfAtrs = MapTfAtrs {
    mo1: None,
    w1: Some(4_500.0),
    d1: Some(1_800.0),
    h4: Some(800.0),
    h1: Some(A_S),
    m15: None,
};

fn build(policy: &MapPolicy) -> Result<(Vec<MapMember>, ViewSet), Box<dyn Error>> {
    let members: Vec<MapMember> = ROWS.into_iter().map(member).collect();
    let mut parents = Vec::new();
    let mut seen = BTreeSet::new();
    for m in &members {
        if seen.insert(m.parent) {
            parents.push(parent_zone(m.parent, m.tf)?);
        }
    }
    let role_uncertain = BTreeSet::new();
    let stf_bars = flat_stf_bars()?;
    let input = ViewInput {
        symbol: Symbol::BTC,
        stf: Tf::H1,
        decision_at: T,
        a_s: A_S,
        reference_px: Px(6_283_100_000_000),
        members: &members,
        parents: &parents,
        stf_bars: &stf_bars,
        mo1: Mo1Status::Ready,
        churn_eps: None,
        role_uncertain: &role_uncertain,
        tf_atrs: TF_ATRS,
    };
    let set = build_zone_views(&input, policy)?;
    Ok((members, set))
}

#[test]
fn two_sided_absorption_widens_a_view_beyond_one_min_w() -> TestResult {
    let v59 = MapPolicy {
        view_width: ViewWidthRule::SharedStf,
        ..MapPolicy::v3_initial()
    };
    let (_, set) = build(&v59)?;
    let bands: Vec<(i64, i64)> = set
        .views
        .iter()
        .map(|e| (e.view.lo.0, e.view.hi.0))
        .collect();
    let wide = set
        .views
        .iter()
        .find(|e| e.view.lo == Px(5_954_100_000_000))
        .ok_or_else(|| format!("holder with the absorbed D1 low: {bands:?}"))?;
    assert_eq!(wide.view.hi, Px(6_036_940_000_000), "{bands:?}");
    let width = wide.view.hi.0 - wide.view.lo.0;
    let one_absorption = set.scales.compute_width_bound(1)?;
    assert!(width > one_absorption.0, "{width} ≤ {one_absorption:?}");
    assert!(width <= set.scales.compute_width_bound(2)?.0);
    set.validate_invariants()?;
    Ok(())
}

/// D-48 on the same real members: no view is wider than `max_view_width · A_s` (the build and
/// `validate_invariants` check it without an absorption allowance), the views stay disjoint, and
/// every member is either in a view or listed with `ViewWidthCap` — none lost, none duplicated.
#[test]
fn d48_caps_every_view_at_one_a_s_on_the_same_members() -> TestResult {
    let (members, set) = build(&MapPolicy::v3_initial())?;
    let cap = set.scales.max_width;
    assert!(set.scales.width_capped);
    assert_eq!(
        cap,
        Px::from_stat(A_S, crypto_domain::num::Rounding::Floor)?
    );
    assert_eq!(
        set.scales.compute_width_bound(5)?,
        cap,
        "no absorption allowance"
    );
    for pair in set.views.windows(2) {
        assert!(pair[0].view.hi <= pair[1].view.lo, "no overlap");
    }
    for entry in &set.views {
        let width = entry.view.hi.0 - entry.view.lo.0;
        assert!(
            width <= cap.0,
            "{:?} wider than A_s",
            (entry.view.lo, entry.view.hi)
        );
        assert!(width >= set.scales.min_width.0);
    }
    let in_views = set
        .views
        .iter()
        .map(|entry| entry.members.len())
        .sum::<usize>();
    let fatigue_or_cap = set.excluded.iter().all(|excluded| {
        matches!(
            excluded.reason,
            ExclusionReason::ViewWidthCap | ExclusionReason::Fatigue { .. }
        )
    });
    assert!(fatigue_or_cap, "{:?}", set.excluded);
    assert_eq!(in_views + set.excluded.len(), members.len());
    // The v59 holder [59,541.0, 60,369.4] (828.4 wide) no longer exists.
    assert!(
        set.views
            .iter()
            .all(|entry| entry.view.hi.0 - entry.view.lo.0 < 82_840_000_000)
    );
    set.validate_invariants()?;
    let (_, again) = build(&MapPolicy::v3_initial())?;
    assert_eq!(format!("{set:?}"), format!("{again:?}"), "deterministic");
    Ok(())
}
