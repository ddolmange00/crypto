//! Ablation ⑯ `map.zone_geometry = MapRaw` (STRATEGY D-29 대안, EVID-00 ⑯): card views are the
//! first-layer zone bands at their own TF scale. Zone A (D1, band [9 900, 10 300], one CENTER member
//! at 10 100) and the weaker zone B (H4, band [10 250, 10 350], a HIGH member at 10 350), 1H card
//! with A_s = 100 (member_w 50, core_cap 100, min_w 25). The sTF projection (pinned to the v59
//! `map.view_width = SharedStf` arm the expectations were derived under; MapRaw ignores the rule)
//! gives A the member band [10 075, 10 125]; MapRaw gives A its zone band (width 400 > core_cap +
//! 2·member_w = 200) and cuts B to [10 300, 10 350] (step 6), disjoint.
use std::collections::BTreeSet;
use std::error::Error;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::ids::{LevelId, Revision};
use crypto_domain::level::StructuralRole;
use crypto_domain::level::{Grade, LevelProducer, LevelZone, LevelZoneFields, Strength};
use crypto_domain::num::{E8, Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::atr::MapTfAtrs;
use crypto_map::blocking::Mo1Status;
use crypto_map::member::{AnchorKind, MapMember, MemberSource};
use crypto_map::policy::{MapPolicy, ViewWidthRule, ZoneGeometry};
use crypto_map::views::{ViewInput, ViewSet, build_zone_views};

type Fallible<T> = Result<T, Box<dyn Error>>;

const HOUR: i64 = 3_600_000_000;
/// 2026-09-18T03:00:00Z.
const T: Ts = Ts(1_789_700_400_000_000);

fn px(units: i64) -> Px {
    Px(units * E8)
}

fn zone(id: u64, tf: Tf, lo: i64, hi: i64) -> Fallible<LevelZone> {
    let old = Ts(T.0 - 500 * HOUR);
    Ok(LevelZone::try_from(LevelZoneFields {
        level_id: LevelId(id),
        revision: Revision(1),
        symbol: Symbol::BTC,
        producer: LevelProducer::SwingPivot,
        tf,
        lo: px(lo),
        hi: px(hi),
        mid: px((lo + hi) / 2),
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
        grade: Grade::Major,
    })?)
}

fn member(parent: u64, tf: Tf, kind: AnchorKind, anchor: i64) -> MapMember {
    MapMember {
        parent: LevelId(parent),
        symbol: Symbol::BTC,
        tf,
        source: MemberSource::SwingPivot,
        kind,
        anchor: px(anchor),
        formed_at: Ts(T.0 - 200 * HOUR),
        available_at: Ts(T.0 - 150 * HOUR),
    }
}

fn stf_bars() -> Fallible<Vec<Bar>> {
    (0..24)
        .map(|index| {
            let close = px(11_000);
            Ok(Bar::try_from(BarFields {
                series_id: SeriesId {
                    venue: Venue::BinanceUm,
                    symbol: Symbol::BTC,
                    origin: SeriesOrigin::Native,
                },
                tf: Tf::H1,
                open_time: Ts(T.0 - (24 - index) * HOUR),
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

fn build(geometry: ZoneGeometry) -> Fallible<ViewSet> {
    let members = [
        member(1, Tf::D1, AnchorKind::Center, 10_100),
        member(2, Tf::H4, AnchorKind::High, 10_350),
    ];
    let parents = [
        zone(1, Tf::D1, 9_900, 10_300)?,
        zone(2, Tf::H4, 10_250, 10_350)?,
    ];
    let (bars, role_uncertain) = (stf_bars()?, BTreeSet::new());
    let input = ViewInput {
        symbol: Symbol::BTC,
        stf: Tf::H1,
        decision_at: T,
        a_s: 100.0,
        reference_px: px(11_000),
        members: &members,
        parents: &parents,
        stf_bars: &bars,
        mo1: Mo1Status::Ready,
        churn_eps: None,
        role_uncertain: &role_uncertain,
        tf_atrs: MapTfAtrs::default(),
    };
    let policy = MapPolicy {
        zone_geometry: geometry,
        view_width: ViewWidthRule::SharedStf,
        ..MapPolicy::v3_initial()
    };
    Ok(build_zone_views(&input, &policy)?)
}

fn bands(set: &ViewSet) -> Vec<(Px, Px)> {
    set.views.iter().map(|e| (e.view.lo, e.view.hi)).collect()
}

#[test]
fn map_raw_views_are_the_zone_bands_at_their_own_scale() -> Fallible<()> {
    let projected = build(ZoneGeometry::StfProjection)?;
    assert_eq!(
        bands(&projected)[0],
        (px(10_075), px(10_125)),
        "sTF projection"
    );
    let raw = build(ZoneGeometry::MapRaw)?;
    let expected = [(px(9_900), px(10_300)), (px(10_300), px(10_350))];
    assert_eq!(
        bands(&raw),
        expected,
        "zone band, weaker zone cut by step 6"
    );
    assert!(
        px(400).0 > projected.scales.max_width.0,
        "wider than the sTF bound"
    );
    assert_eq!(
        raw.scales.max_width,
        px(400),
        "arm width bound = widest raw band"
    );
    raw.validate_invariants()?;
    Ok(())
}
