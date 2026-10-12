//! Shared fixtures of the C30-02 · C30-03 view and target tests (`views_targets.rs`,
//! `views_targets_t1.rs`): hand-made members, first-layer zones and sTF bars (no producer code).
//! Each test crate uses a subset of them, hence the module-wide `dead_code` allowance.
#![allow(dead_code)]

use std::collections::BTreeSet;
use std::error::Error;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::ids::{LevelId, Revision, ViewId};
use crypto_domain::level::{Grade, LevelProducer, LevelZone, LevelZoneFields, ReactionRecord};
use crypto_domain::level::{Strength, StructuralRole};
use crypto_domain::num::{Px, Ts, Vol};
use crypto_domain::scenario::CardKind;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::atr::MapTfAtrs;
use crypto_map::blocking::Mo1Status;
use crypto_map::member::AnchorKind::{self, Center, High, Low};
use crypto_map::member::MapMember;
use crypto_map::member::MemberSource::{self, NakedPoc, PeriodClose, PeriodHigh, SwingPivot};
use crypto_map::policy::{BlockingRule, MapPolicy, ViewWidthRule};
use crypto_map::targets::{ApproachWindow, ConfirmedLeg};
use crypto_map::views::{ViewInput, ViewSet, build_zone_views};

pub type TestResult = Result<(), Box<dyn Error>>;
pub type Fallible<T> = Result<T, Box<dyn Error>>;
/// `(parent, TF, source, kind, anchor, formed hours from T)`.
pub type Row<'a> = (u64, Tf, MemberSource, AnchorKind, &'a str, i64);

pub const HOUR: i64 = 3_600_000_000;
/// 2026-09-18T03:00:00Z, the FX-0918-A 03:00 map.
pub const T: Ts = Ts(1_789_700_400_000_000);

pub fn at(hours: i64) -> Ts {
    Ts(T.0 + hours * HOUR)
}

pub fn px(text: &str) -> Fallible<Px> {
    Ok(Px::from_decimal_str(text)?)
}

/// The id of the one view of parent `level_id` in `set` (the sub_index is the anchor digest,
/// `views` step 7).
pub fn vid(set: &ViewSet, level_id: u64) -> Result<ViewId, String> {
    let mut ids = set
        .views
        .iter()
        .map(|entry| entry.view.view_id)
        .filter(|id| id.level_id == LevelId(level_id));
    match (ids.next(), ids.next()) {
        (Some(id), None) => Ok(id),
        _ => Err(format!("exactly one view of parent {level_id}")),
    }
}

/// Available 5 h after formation.
pub fn member(row: Row<'_>) -> Fallible<MapMember> {
    let (parent, tf, source, kind, anchor, formed_h) = row;
    Ok(MapMember {
        parent: LevelId(parent),
        symbol: Symbol::BTC,
        tf,
        source,
        kind,
        anchor: px(anchor)?,
        formed_at: at(formed_h),
        available_at: at(formed_h + 5),
    })
}

pub fn zone(
    id: u64,
    tf: Tf,
    grade: Grade,
    blocking: bool,
    reaction: Option<f64>,
) -> Fallible<LevelZone> {
    let old = at(-1000);
    let reactions = reaction.map(|magnitude_f64| ReactionRecord {
        at: at(-10),
        magnitude_f64,
        held: true,
    });
    Ok(LevelZone::try_from(LevelZoneFields {
        level_id: LevelId(id),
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
        reactions: reactions.into_iter().collect(),
        structural_role: StructuralRole::Support,
        role_history: Vec::new(),
        strength: Strength {
            tf_grade: tf,
            reaction_x_hold_f64: 0.0,
            touch_fatigue: 0,
            recency: old,
        },
        blocking,
        grade,
    })?)
}

/// Members of `rows` and one parent zone per member: MAJOR iff listed, naked POC parents not
/// blocking, 4H parents 114 / 115 with reactions 1.2 / 0.4 ATR_4H.
pub fn fixture_parts(
    rows: &[Row<'_>],
    major: &[u64],
) -> Fallible<(Vec<MapMember>, Vec<LevelZone>)> {
    let mut members = Vec::new();
    let mut parents = Vec::new();
    for &row in rows {
        let (id, tf, source, ..) = row;
        let grade = if major.contains(&id) {
            Grade::Major
        } else {
            Grade::Minor
        };
        let reaction = [(114, 1.2), (115, 0.4)]
            .into_iter()
            .find(|(key, _)| *key == id);
        parents.push(zone(
            id,
            tf,
            grade,
            source != NakedPoc,
            reaction.map(|(_, r)| r),
        )?);
        members.push(member(row)?);
    }
    Ok((members, parents))
}

pub fn bar(tf: Tf, open_time: Ts, high: Px, low: Px) -> Fallible<Bar> {
    let series_id = SeriesId {
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        origin: SeriesOrigin::Derived,
    };
    Ok(Bar::try_from(BarFields {
        series_id,
        tf,
        open_time,
        open: low,
        high,
        low,
        close: low,
        volume: Vol(0),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })?)
}

/// Flat bars (O = H = L = C) from `first_open`, one per close.
pub fn flat_bars(tf: Tf, first_open: Ts, closes: &[&str]) -> Fallible<Vec<Bar>> {
    let step = tf.fixed_interval().ok_or("fixed interval")?.0;
    let open = |index: usize| Ts(first_open.0 + step * index as i64);
    let bars = closes
        .iter()
        .enumerate()
        .map(|(i, c)| bar(tf, open(i), px(c)?, px(c)?));
    bars.collect()
}

/// 1H bars of an SB approach, opening −9h … −1h: a pre-pivot high `p + 20`, the pivot-low bar at
/// −8h, the approach-origin high `p` at −6h (closed −5h), the descent, and the bar in progress at
/// APPROACH (02:30) with high `last_high`.
pub fn approach_bars(p: i64, last_high: i64) -> Fallible<Vec<Bar>> {
    let highs = [
        p + 20,
        p - 20,
        p - 10,
        p,
        p - 4,
        p - 12,
        110,
        108,
        last_high,
    ];
    let price = |value: i64| px(&value.to_string());
    let rows = highs.iter().enumerate();
    let bars = rows.map(|(i, &h)| bar(Tf::H1, at(i as i64 - 9), price(h)?, price(h - 2)?));
    bars.collect()
}

pub fn window(kind: CardKind, bars: &[Bar]) -> ApproachWindow<'_> {
    ApproachWindow {
        kind,
        opposite_pivot_bar_open: at(-8),
        opposite_pivot_available_at: at(-3),
        approach_at: Ts(T.0 - HOUR / 2),
        stf_bars: bars,
    }
}

pub fn leg(start: &str, end: &str) -> Fallible<Option<ConfirmedLeg>> {
    let (start_px, end_px, confirmed_at) = (px(start)?, px(end)?, at(-3));
    Ok(Some(ConfirmedLeg {
        start_px,
        end_px,
        confirmed_at,
    }))
}

pub struct Fixture {
    pub stf: Tf,
    pub decision_at: Ts,
    pub a_s: f64,
    pub reference: Px,
    pub members: Vec<MapMember>,
    pub parents: Vec<LevelZone>,
    pub bars: Vec<Bar>,
    pub mo1: Mo1Status,
}

impl Fixture {
    /// 1H at T, A_s = 10 (w_m 5, link 5, core cap 10, min_w 2.5), no bars.
    pub fn small(rows: &[Row<'_>], major: &[u64]) -> Fallible<Fixture> {
        let (members, parents) = fixture_parts(rows, major)?;
        let (stf, decision_at, a_s, reference) = (Tf::H1, T, 10.0, px("106")?);
        let (bars, mo1) = (Vec::new(), Mo1Status::Ready);
        Ok(Fixture {
            stf,
            decision_at,
            a_s,
            reference,
            members,
            parents,
            bars,
            mo1,
        })
    }

    pub fn build(&self, policy: &MapPolicy) -> Fallible<ViewSet> {
        self.build_with_atrs(policy, MapTfAtrs::default())
    }

    /// [`Fixture::build`] with the map-TF ATRs the D-48 member bands read (`ViewInput::tf_atrs`).
    pub fn build_with_atrs(&self, policy: &MapPolicy, tf_atrs: MapTfAtrs) -> Fallible<ViewSet> {
        let none = BTreeSet::new();
        let input = ViewInput {
            symbol: Symbol::BTC,
            stf: self.stf,
            decision_at: self.decision_at,
            a_s: self.a_s,
            reference_px: self.reference,
            members: &self.members,
            parents: &self.parents,
            stf_bars: &self.bars,
            mo1: self.mo1,
            churn_eps: None,
            role_uncertain: &none,
            tf_atrs,
        };
        Ok(build_zone_views(&input, policy)?)
    }

    /// Same fixture one hour later with one more member published then.
    pub fn build_with_new_member(&self, row: Row<'_>, policy: &MapPolicy) -> Fallible<ViewSet> {
        let mut members = self.members.clone();
        let mut parents = self.parents.clone();
        members.push(MapMember {
            available_at: at(1),
            ..member(row)?
        });
        parents.push(zone(row.0, row.1, Grade::Minor, row.2 != NakedPoc, None)?);
        let (stf, decision_at, a_s, reference) = (self.stf, at(1), self.a_s, self.reference);
        let (bars, mo1) = (self.bars.clone(), self.mo1);
        Fixture {
            stf,
            decision_at,
            a_s,
            reference,
            members,
            parents,
            bars,
            mo1,
        }
        .build(policy)
    }
}

/// The initial values under the v59 view geometry (`map.view_width = SharedStf`: every member band
/// at `member_w · A_s`, width bound `core_cap + 2·member_w + k·min_w`). The view and target
/// expectations of `views_targets*.rs` and `views_blocking_d45.rs` were derived under it; the D-48
/// geometry (engine v60 default) has its own tests in `views_width_d48.rs`.
pub fn v59_geometry() -> MapPolicy {
    MapPolicy {
        view_width: ViewWidthRule::SharedStf,
        ..MapPolicy::v3_initial()
    }
}

/// [`v59_geometry`] with `map.fatigue_tau_max = ∞`.
pub fn no_fatigue() -> MapPolicy {
    MapPolicy {
        fatigue_tau_max: None,
        ..v59_geometry()
    }
}

/// [`no_fatigue`] under the v58 blocking table (`map.blocking_rule = TfFloor`): every D1+ swing,
/// HVN and period member blocks. The target-geometry counterexamples (T63~T66 · T77) are built on
/// single D1/W1 members; they test the T1/T2 contract, which reads `view.blocking` whatever rule set
/// it (the D-45 table has its own tests in `views_blocking_d45.rs`).
pub fn tf_floor() -> MapPolicy {
    MapPolicy {
        blocking_rule: BlockingRule::TfFloor,
        ..no_fatigue()
    }
}

/// FX-0918-A 03:00 1H members (VP, W1 pivots and the 79k cluster left out), one member published
/// after T and one 15m member.
pub const STACKED: [Row<'static>; 31] = [
    (101, Tf::H4, SwingPivot, Low, "76649", -300),
    (102, Tf::H1, SwingPivot, Low, "76667.3", -12),
    (103, Tf::H1, SwingPivot, High, "76749.1", -12),
    (104, Tf::W1, PeriodClose, Center, "76805", -200),
    (105, Tf::H4, SwingPivot, Low, "76853.1", -250),
    (106, Tf::H4, SwingPivot, Low, "76947.2", -240),
    (107, Tf::D1, PeriodHigh, High, "77149.8", -27),
    (108, Tf::H1, SwingPivot, High, "77149.8", -20),
    (109, Tf::H1, SwingPivot, High, "77321", -12),
    (110, Tf::H1, SwingPivot, High, "77323.6", -12),
    (111, Tf::H1, SwingPivot, High, "77427.4", -12),
    (112, Tf::H1, SwingPivot, Low, "77441.6", -12),
    (113, Tf::H1, SwingPivot, High, "77477.4", -12),
    (114, Tf::H4, SwingPivot, Low, "77600", -200),
    (115, Tf::H4, SwingPivot, Low, "77600.1", -150),
    (116, Tf::H1, SwingPivot, High, "77291.2", -11),
    (117, Tf::H1, SwingPivot, Low, "77129", -12),
    (118, Tf::H1, SwingPivot, Low, "77025.1", -12),
    (119, Tf::H1, SwingPivot, Low, "76837.8", -12),
    (120, Tf::H4, SwingPivot, High, "78314.9", -480),
    (121, Tf::MO1, PeriodClose, Center, "78549.6", -700),
    (122, Tf::H4, SwingPivot, Low, "78618.1", -320),
    (123, Tf::H4, SwingPivot, High, "80167", -500),
    (124, Tf::W1, PeriodHigh, High, "80410.8", -200),
    (125, Tf::H4, SwingPivot, High, "80536.1", -520),
    (126, Tf::H4, SwingPivot, High, "81270.5", -540),
    (127, Tf::H4, SwingPivot, High, "81500", -600),
    (128, Tf::D1, SwingPivot, High, "81500", -610),
    (129, Tf::MO1, PeriodHigh, High, "81500", -620),
    (130, Tf::H1, SwingPivot, High, "77700", -4),
    (131, Tf::M15, SwingPivot, High, "77380", -6),
];

pub fn stacked() -> Fallible<Fixture> {
    let major = [104, 107, 108, 121, 124, 128, 129];
    let (mut members, parents) = fixture_parts(&STACKED, &major)?;
    if let Some(late) = members.iter_mut().find(|m| m.parent == LevelId(130)) {
        late.available_at = at(1);
    }
    // 1H closes after 15:00: crossing the τ-excluded bands 4–5 times, never the kept ones > 3.
    let (h, l, n) = ("77315", "76800", "77349");
    let closes = [h, l, h, l, h, l, h, n, n, n, n, n];
    let (stf, decision_at, a_s, reference) = (Tf::H1, T, 366.3, px("77349")?);
    let (bars, mo1) = (flat_bars(Tf::H1, at(-12), &closes)?, Mo1Status::Ready);
    Ok(Fixture {
        stf,
        decision_at,
        a_s,
        reference,
        members,
        parents,
        bars,
        mo1,
    })
}

pub const SUPPORT_AND_RESISTANCE: [Row<'static>; 2] = [
    (501, Tf::D1, SwingPivot, Low, "100", -50), // D-43: anchors are D1+ blocking views
    (502, Tf::W1, SwingPivot, High, "150", -200),
];
