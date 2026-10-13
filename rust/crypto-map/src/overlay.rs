//! Indicator overlay views (STRATEGY D-70, engine v62): the lines of the indicator layer as
//! Minor, non-blocking bands beside the structure views of one sTF close, so the LSM tracks
//! approach / touch / held on them and the scenario book creates cards there (D-71) — the touch
//! arms, the lower-TF trigger fires (정민님 2026-10-12 · 2026-10-14).
//!
//! Lines per lane: M15 = EMA20 · session VWAP; H1 = EMA20 · EMA50 · session VWAP · weekly VWAP ·
//! anchored VWAP (last confirmed swing high / low of TF ≥ 4H); H4 = EMA20 · EMA50 · weekly VWAP ·
//! anchored VWAP (TF ≥ D1). Sources: EMA = the sTF closes (`compute_warmed_ema`); session VWAP = the
//! 15m bars of the UTC day (no 15m bars in the book = no session VWAP — never an H1 substitute);
//! weekly and anchored VWAP = the 1H bars from Monday 00:00 UTC / from the pivot's `formed_at`.
//! An anchor exists only once its pivot is visible (`available_at ≤ T`).
//!
//! Band = line ± `half_width`·A_s (lo floor, hi ceil to the e8 grid). Overlapping bands merge;
//! the merged view's line is the highest of AVWAP > weekly VWAP > EMA50 > session VWAP > EMA20 and
//! its width is cut to `W_max` around that line. A merged band meeting a structure view is
//! dropped (the structure card owns that place). The `max_per_lane` bands nearest the close stay.
//!
//! Identity: `level_id` = digest(symbol, sTF, line, period start or pivot key), `sub_index` =
//! [`ViewId::OVERLAY_SUB_INDEX`], so the id stays while the line moves within its period and a
//! new session / week / anchor is a new level.
use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;
use crypto_domain::ids::{LevelId, ViewId, canonical_digest};
use crypto_domain::level::{AnchorLine, Grade, RelativePosition, ZoneView, ZoneViewFields};
use crypto_domain::num::{Px, Rate, Rounding, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use serde::Serialize;

use crate::member::{AnchorKind, MapMember, MemberSource};
use crate::studies::compute_vwap;
use crate::trend::indicators::compute_warmed_ema;
use crate::views::{ViewEntry, ViewError};

const OVERLAY_ID_TAG: &str = "crypto.v3.map.IndicatorLine.v1";
const US_PER_DAY: i64 = 86_400_000_000;
/// 1970-01-01 was a Thursday: Monday 00:00 UTC = day index ≡ 4 (mod 7).
const MONDAY_OFFSET_DAYS: i64 = 4;

/// Overlay policy (`map.overlay`, D-70). Every value is `# unverified initial`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct OverlayPolicy {
    /// `false` = no overlay views (the v59 · v60 · v61 arm).
    pub enabled: bool,
    /// Band half width × A_s: 0.25 → a 0.5·A_s band, inside the D-48 width cap.
    pub half_width: Rate,
    /// Overlay views kept per lane, nearest the close first.
    pub max_per_lane: u32,
    /// EMA periods (STATE-01 ① EMA20/50) and the warm-up factor of `compute_warmed_ema`.
    pub ema_fast: u32,
    pub ema_slow: u32,
    pub ema_warmup_factor: u32,
    /// Session VWAP needs this many 15m bars of the UTC day (4 = 1 hour; researcher 2026-10-14:
    /// noisy for the first 1~2 h after the reset).
    pub session_min_bars: u32,
    /// Weekly VWAP needs this many 1H bars of the week (24 = one day).
    pub weekly_min_bars: u32,
    /// Anchored VWAP needs this many 1H bars after its pivot.
    pub anchored_min_bars: u32,
    /// Pivots older than this many days anchor nothing.
    pub anchored_max_age_days: u32,
}

impl OverlayPolicy {
    /// The initial values (D-70).
    pub const fn v3_initial() -> Self {
        Self {
            enabled: true,
            // 0.25 = 25_000_000 e8.
            half_width: Rate(25_000_000),
            max_per_lane: 4,
            ema_fast: 20,
            ema_slow: 50,
            ema_warmup_factor: 3,
            session_min_bars: 4,
            weekly_min_bars: 24,
            anchored_min_bars: 4,
            anchored_max_age_days: 90,
        }
    }

    /// No overlay views (arm).
    pub const OFF: Self = Self {
        enabled: false,
        ..Self::v3_initial()
    };

    /// `true` when off: left out of the map config hash, so the earlier arms keep their bytes.
    pub fn is_off(&self) -> bool {
        !self.enabled
    }
}

/// Inputs of one sTF close.
#[derive(Debug, Clone, Copy)]
pub struct OverlayInput<'a> {
    pub symbol: Symbol,
    pub stf: Tf,
    pub decision_at: Ts,
    /// `A_s` of the close.
    pub a_s: f64,
    /// The close price (`relative_position`, nearest-first order).
    pub reference_px: Px,
    /// Confirmed sTF bars (EMA).
    pub stf_bars: &'a [Bar],
    /// Confirmed 15m bars; `None` when the book does not keep 15m.
    pub m15_bars: Option<&'a [Bar]>,
    /// Confirmed 1H bars (weekly and anchored VWAP).
    pub h1_bars: &'a [Bar],
    /// The card members of the close (anchored VWAP pivots).
    pub members: &'a [MapMember],
    /// The structure views of the close (an overlay meeting one is dropped).
    pub structure: &'a [ViewEntry],
    /// `W_max` of the close (D-48 width cap).
    pub max_width: Px,
}

/// The lines of a lane (module docs).
pub fn read_lane_lines(stf: Tf) -> &'static [AnchorLine] {
    match stf {
        Tf::M15 => &[AnchorLine::Ema20, AnchorLine::SessionVwap],
        Tf::H1 => &[
            AnchorLine::Ema20,
            AnchorLine::Ema50,
            AnchorLine::SessionVwap,
            AnchorLine::WeeklyVwap,
            AnchorLine::AvwapHigh,
            AnchorLine::AvwapLow,
        ],
        Tf::H4 => &[
            AnchorLine::Ema20,
            AnchorLine::Ema50,
            AnchorLine::WeeklyVwap,
            AnchorLine::AvwapHigh,
            AnchorLine::AvwapLow,
        ],
        _ => &[],
    }
}

/// Merge priority (higher wins the merged view's identity).
fn rank_line(line: AnchorLine) -> u8 {
    match line {
        AnchorLine::AvwapHigh | AnchorLine::AvwapLow => 5,
        AnchorLine::WeeklyVwap => 4,
        AnchorLine::Ema50 => 3,
        AnchorLine::SessionVwap => 2,
        AnchorLine::Ema20 => 1,
        AnchorLine::Structure => 0,
    }
}

/// Smallest pivot TF that anchors a VWAP on this lane (module docs).
fn read_anchor_floor(stf: Tf) -> Option<Tf> {
    match stf {
        Tf::H1 => Some(Tf::H4),
        Tf::H4 => Some(Tf::D1),
        _ => None,
    }
}

/// One computed line.
#[derive(Debug, Clone, Copy, PartialEq)]
struct Line {
    line: AnchorLine,
    value: f64,
    /// Period start or pivot `formed_at` (identity and member `formed_at`).
    origin: Ts,
    /// Pivot TF of an anchored VWAP (identity).
    pivot_tf: Option<Tf>,
}

#[derive(Serialize)]
struct OverlayKey {
    symbol: Symbol,
    stf: Tf,
    line: AnchorLine,
    origin: Option<Ts>,
    pivot_tf: Option<Tf>,
}

fn compute_overlay_level_id(
    input: &OverlayInput<'_>,
    line: &Line,
) -> Result<LevelId, ContractError> {
    let key = OverlayKey {
        symbol: input.symbol,
        stf: input.stf,
        line: line.line,
        // EMA lines keep one identity for the lane; VWAP lines are new levels per period / anchor.
        origin: if matches!(line.line, AnchorLine::Ema20 | AnchorLine::Ema50) {
            None
        } else {
            Some(line.origin)
        },
        pivot_tf: line.pivot_tf,
    };
    let digest = canonical_digest(OVERLAY_ID_TAG, &key)?;
    let [b0, b1, b2, b3, b4, b5, b6, b7, ..] = digest.0;
    Ok(LevelId(u64::from_be_bytes([
        b0, b1, b2, b3, b4, b5, b6, b7,
    ])))
}

/// UTC day start of `at`.
fn read_day_start(at: Ts) -> Ts {
    Ts(at.0.div_euclid(US_PER_DAY) * US_PER_DAY)
}

/// Monday 00:00 UTC of the week of `at`.
fn read_week_start(at: Ts) -> Ts {
    let day = at.0.div_euclid(US_PER_DAY);
    let monday = day - (day - MONDAY_OFFSET_DAYS).rem_euclid(7);
    Ts(monday * US_PER_DAY)
}

/// VWAP of the bars opening in `[from, decision_at)` when at least `min_bars` exist.
fn compute_period_vwap(bars: &[Bar], from: Ts, min_bars: u32) -> Option<f64> {
    let reading = compute_vwap(bars, from)?;
    (reading.bars >= min_bars).then_some(reading.vwap)
}

/// The latest visible swing pivot of `kind` with TF ≥ `floor`, within the age bound.
fn select_anchor_pivot(
    input: &OverlayInput<'_>,
    kind: AnchorKind,
    floor: Tf,
    policy: &OverlayPolicy,
) -> Option<MapMember> {
    let oldest = input.decision_at.0 - i64::from(policy.anchored_max_age_days) * US_PER_DAY;
    input
        .members
        .iter()
        .filter(|m| {
            m.source == MemberSource::SwingPivot
                && m.kind == kind
                && m.tf >= floor
                && m.is_visible_at(input.decision_at)
                && m.formed_at.0 >= oldest
        })
        .max_by_key(|m| (m.formed_at, m.tf, m.anchor))
        .copied()
}

fn compute_lines(input: &OverlayInput<'_>, policy: &OverlayPolicy) -> Vec<Line> {
    let closes: Vec<f64> = input
        .stf_bars
        .iter()
        .map(|bar| bar.close.to_f64())
        .collect();
    let day = read_day_start(input.decision_at);
    let week = read_week_start(input.decision_at);
    let mut lines = Vec::new();
    for &line in read_lane_lines(input.stf) {
        let computed = match line {
            AnchorLine::Ema20 => {
                compute_warmed_ema(&closes, policy.ema_fast, policy.ema_warmup_factor)
                    .map(|value| (value, day, None))
            }
            AnchorLine::Ema50 => {
                compute_warmed_ema(&closes, policy.ema_slow, policy.ema_warmup_factor)
                    .map(|value| (value, day, None))
            }
            AnchorLine::SessionVwap => input
                .m15_bars
                .and_then(|bars| compute_period_vwap(bars, day, policy.session_min_bars))
                .map(|value| (value, day, None)),
            AnchorLine::WeeklyVwap => {
                compute_period_vwap(input.h1_bars, week, policy.weekly_min_bars)
                    .map(|value| (value, week, None))
            }
            AnchorLine::AvwapHigh | AnchorLine::AvwapLow => {
                let kind = if line == AnchorLine::AvwapHigh {
                    AnchorKind::High
                } else {
                    AnchorKind::Low
                };
                read_anchor_floor(input.stf)
                    .and_then(|floor| select_anchor_pivot(input, kind, floor, policy))
                    .and_then(|pivot| {
                        compute_period_vwap(
                            input.h1_bars,
                            pivot.formed_at,
                            policy.anchored_min_bars,
                        )
                        .map(|value| (value, pivot.formed_at, Some(pivot.tf)))
                    })
            }
            AnchorLine::Structure => None,
        };
        if let Some((value, origin, pivot_tf)) = computed
            && value.is_finite()
            && value > 0.0
        {
            lines.push(Line {
                line,
                value,
                origin,
                pivot_tf,
            });
        }
    }
    lines
}

/// A merged band before identity.
#[derive(Debug, Clone)]
struct Cluster {
    lo: Px,
    hi: Px,
    lines: Vec<(Line, Px)>,
}

fn build_band(value: f64, half: f64) -> Result<(Px, Px), ViewError> {
    let lo = Px::from_stat(value - half, Rounding::Floor)?;
    let hi = Px::from_stat(value + half, Rounding::Ceil)?;
    Ok((lo, hi))
}

fn merge_clusters(mut bands: Vec<(Line, Px, Px, Px)>) -> Vec<Cluster> {
    bands.sort_by_key(|(_, _, lo, hi)| (*lo, *hi));
    let mut clusters: Vec<Cluster> = Vec::new();
    for (line, anchor, lo, hi) in bands {
        match clusters.last_mut() {
            Some(last) if lo <= last.hi => {
                last.hi = last.hi.max(hi);
                last.lines.push((line, anchor));
            }
            _ => clusters.push(Cluster {
                lo,
                hi,
                lines: vec![(line, anchor)],
            }),
        }
    }
    clusters
}

fn read_cluster_lead(cluster: &Cluster) -> Option<(Line, Px)> {
    cluster
        .lines
        .iter()
        .max_by(|(a, pa), (b, pb)| {
            rank_line(a.line)
                .cmp(&rank_line(b.line))
                .then_with(|| pb.cmp(pa))
        })
        .copied()
}

fn meets_structure(lo: Px, hi: Px, structure: &[ViewEntry]) -> bool {
    structure
        .iter()
        .any(|entry| entry.view.lo <= hi && lo <= entry.view.hi)
}

fn compute_distance(lo: Px, hi: Px, price: Px) -> i64 {
    if price < lo {
        lo.0 - price.0
    } else if price > hi {
        price.0 - hi.0
    } else {
        0
    }
}

/// The overlay views of one close (module docs), ascending by `lo`, non-overlapping; empty when
/// the policy is off.
pub fn build_overlay_views(
    input: &OverlayInput<'_>,
    policy: &OverlayPolicy,
) -> Result<Vec<ViewEntry>, ViewError> {
    if !policy.enabled || read_lane_lines(input.stf).is_empty() {
        return Ok(Vec::new());
    }
    let half = policy.half_width.to_f64() * input.a_s;
    let mut bands = Vec::new();
    for line in compute_lines(input, policy) {
        let (lo, hi) = build_band(line.value, half)?;
        let anchor = Px::from_stat(line.value, Rounding::Floor)?;
        bands.push((line, anchor, lo, hi));
    }
    let mut kept: Vec<(i64, Cluster, Line, Px)> = Vec::new();
    for mut cluster in merge_clusters(bands) {
        let Some((lead, lead_px)) = read_cluster_lead(&cluster) else {
            continue;
        };
        if cluster.hi.0 - cluster.lo.0 > input.max_width.0 {
            let half_cap = input.max_width.0 / 2;
            cluster.lo = Px(lead_px.0 - half_cap).max(cluster.lo);
            cluster.hi = Px(lead_px.0 + half_cap).min(cluster.hi);
            let (lo, hi) = (cluster.lo, cluster.hi);
            cluster.lines.retain(|(_, px)| lo <= *px && *px <= hi);
        }
        if meets_structure(cluster.lo, cluster.hi, input.structure) {
            continue;
        }
        let distance = compute_distance(cluster.lo, cluster.hi, input.reference_px);
        kept.push((distance, cluster, lead, lead_px));
    }
    kept.sort_by_key(|(distance, cluster, _, _)| (*distance, cluster.lo));
    kept.truncate(usize::try_from(policy.max_per_lane).unwrap_or(usize::MAX));
    let mut views = Vec::with_capacity(kept.len());
    for (_, cluster, lead, lead_px) in kept {
        views.push(build_entry(input, &cluster, &lead, lead_px)?);
    }
    views.sort_by_key(|entry| entry.view.lo);
    Ok(views)
}

fn build_entry(
    input: &OverlayInput<'_>,
    cluster: &Cluster,
    lead: &Line,
    lead_px: Px,
) -> Result<ViewEntry, ViewError> {
    let level_id = compute_overlay_level_id(input, lead)?;
    let view_id = ViewId {
        level_id,
        sub_index: ViewId::OVERLAY_SUB_INDEX,
    };
    let (lo, hi) = (cluster.lo, cluster.hi);
    let mid = Px(lo.0 + (hi.0 - lo.0) / 2);
    let price = input.reference_px;
    let view = ZoneView::try_from(ZoneViewFields {
        view_id,
        stf: input.stf,
        lo,
        hi,
        mid,
        a_s_f64: input.a_s,
        grade: Grade::Minor,
        blocking: false,
        relative_position: if price > hi {
            RelativePosition::Above
        } else if price < lo {
            RelativePosition::Below
        } else {
            RelativePosition::Inside
        },
    })?;
    let to_member = |line: &Line, px: Px| MapMember {
        parent: level_id,
        symbol: input.symbol,
        tf: line.pivot_tf.unwrap_or(input.stf),
        source: MemberSource::IndicatorLine,
        kind: AnchorKind::Center,
        anchor: px,
        formed_at: line.origin.min(input.decision_at),
        available_at: input.decision_at,
    };
    let mut members: Vec<MapMember> = cluster
        .lines
        .iter()
        .map(|(line, px)| to_member(line, *px))
        .collect();
    members.sort_by_key(crate::views::member_order_key);
    Ok(ViewEntry {
        view,
        anchor_member: to_member(lead, lead_px),
        members,
        role_uncertain: false,
        line: Some(lead.line),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::bar::{BarFields, SeriesId, SeriesOrigin};
    use crypto_domain::num::Vol;
    use crypto_domain::symbol::Venue;

    const HOUR: i64 = 3_600_000_000;
    const QUARTER: i64 = 900_000_000;
    /// 2026-08-24 00:00 UTC, a Monday (day 20_689).
    const MONDAY: i64 = 20_689 * US_PER_DAY;

    fn bar(tf: Tf, open: i64, close: i64, volume: i64) -> Bar {
        let px = |v: i64| Px(v * 1_000_000);
        Bar::try_from(BarFields {
            series_id: SeriesId {
                venue: Venue::BinanceUm,
                symbol: Symbol::BTC,
                origin: SeriesOrigin::Native,
            },
            tf,
            open_time: Ts(open),
            open: px(close),
            high: px(close + 50),
            low: px(close - 50),
            close: px(close),
            volume: Vol(i128::from(volume) * 100_000_000),
            finalized: true,
            bar_source_revision: 0,
            late: false,
        })
        .expect("bar")
    }

    /// `count` 1H bars closing by `end`, closes rising 10 per bar from `start`.
    fn h1_series(end: i64, count: i64, start: i64) -> Vec<Bar> {
        (0..count)
            .map(|i| bar(Tf::H1, end - (count - i) * HOUR, start + 10 * i, 5))
            .collect()
    }

    fn pivot(tf: Tf, kind: AnchorKind, formed_at: i64, available_at: i64, px: i64) -> MapMember {
        MapMember {
            parent: LevelId(7),
            symbol: Symbol::BTC,
            tf,
            source: MemberSource::SwingPivot,
            kind,
            anchor: Px(px * 1_000_000),
            formed_at: Ts(formed_at),
            available_at: Ts(available_at),
        }
    }

    fn input<'a>(
        stf: Tf,
        at: i64,
        bars: &'a [Bar],
        m15: Option<&'a [Bar]>,
        members: &'a [MapMember],
        structure: &'a [ViewEntry],
    ) -> OverlayInput<'a> {
        OverlayInput {
            symbol: Symbol::BTC,
            stf,
            decision_at: Ts(at),
            a_s: 0.5,
            reference_px: bars.last().expect("bars").close,
            stf_bars: bars,
            m15_bars: m15,
            h1_bars: bars,
            members,
            structure,
            max_width: Px(100_000_000),
        }
    }

    fn structure_view(lo: i64, hi: i64) -> ViewEntry {
        let view_id = ViewId {
            level_id: LevelId(99),
            sub_index: 1,
        };
        let member = MapMember {
            parent: view_id.level_id,
            ..pivot(Tf::D1, AnchorKind::Low, 0, 0, (lo + hi) / 2)
        };
        let view = ZoneView::try_from(ZoneViewFields {
            view_id,
            stf: Tf::H1,
            lo: Px(lo * 1_000_000),
            hi: Px(hi * 1_000_000),
            mid: Px((lo + hi) / 2 * 1_000_000),
            a_s_f64: 0.5,
            grade: Grade::Major,
            blocking: true,
            relative_position: RelativePosition::Below,
        })
        .expect("view");
        ViewEntry {
            view,
            members: vec![member],
            anchor_member: member,
            role_uncertain: false,
            line: None,
        }
    }

    #[test]
    fn h1_lane_builds_marked_minor_non_blocking_lines_within_the_cap() {
        let at = MONDAY + 3 * US_PER_DAY + 12 * HOUR;
        let bars = h1_series(at, 200, 1_000);
        let m15: Vec<Bar> = (0..48)
            .map(|i| bar(Tf::M15, at - (48 - i) * QUARTER, 2_900 + i, 3))
            .collect();
        let members = [pivot(
            Tf::H4,
            AnchorKind::Low,
            at - 40 * HOUR,
            at - 30 * HOUR,
            2_600,
        )];
        let policy = OverlayPolicy::v3_initial();
        let views = build_overlay_views(
            &input(Tf::H1, at, &bars, Some(&m15), &members, &[]),
            &policy,
        )
        .expect("overlays");
        assert!(!views.is_empty() && views.len() <= 4, "{}", views.len());
        assert!(views.windows(2).all(|w| w[0].view.hi <= w[1].view.lo));
        for entry in &views {
            assert!(entry.view.view_id.is_overlay());
            assert_eq!(entry.view.grade, Grade::Minor);
            assert!(!entry.view.blocking);
            assert!(entry.line.is_some_and(|line| line != AnchorLine::Structure));
            assert!(entry.members.contains(&entry.anchor_member));
            assert!(entry.members.iter().all(|m| {
                m.source == MemberSource::IndicatorLine
                    && m.parent == entry.view.view_id.level_id
                    && entry.view.lo <= m.anchor
                    && m.anchor <= entry.view.hi
            }));
        }
        let off = build_overlay_views(
            &input(Tf::H1, at, &bars, Some(&m15), &members, &[]),
            &OverlayPolicy::OFF,
        )
        .expect("off");
        assert!(off.is_empty());
    }

    #[test]
    fn an_overlay_meeting_a_structure_view_is_dropped() {
        // 15m lane without 15m bars in the book: EMA20 only (no H1 substitute for the session VWAP).
        let at = MONDAY + 12 * HOUR;
        let bars: Vec<Bar> = (0..120)
            .map(|i| bar(Tf::M15, at - (120 - i) * QUARTER, 1_000 + i, 2))
            .collect();
        let policy = OverlayPolicy::v3_initial();
        let alone = build_overlay_views(&input(Tf::M15, at, &bars, None, &[], &[]), &policy)
            .expect("overlays");
        assert_eq!(alone.len(), 1);
        assert_eq!(alone[0].line, Some(AnchorLine::Ema20));
        let ema = alone[0].anchor_member.anchor.0 / 1_000_000;
        let structure = [structure_view(ema - 1, ema + 1)];
        let dropped =
            build_overlay_views(&input(Tf::M15, at, &bars, None, &[], &structure), &policy)
                .expect("overlays");
        assert!(dropped.is_empty());
    }

    #[test]
    fn anchored_vwap_needs_a_visible_pivot_of_the_anchor_tfs() {
        let at = MONDAY + 3 * US_PER_DAY + 12 * HOUR;
        let bars = h1_series(at, 200, 1_000);
        let policy = OverlayPolicy::v3_initial();
        let lines = |members: &[MapMember]| -> Vec<AnchorLine> {
            compute_lines(&input(Tf::H1, at, &bars, None, members, &[]), &policy)
                .iter()
                .map(|line| line.line)
                .collect()
        };
        let visible = pivot(
            Tf::H4,
            AnchorKind::High,
            at - 40 * HOUR,
            at - 30 * HOUR,
            2_800,
        );
        assert!(lines(&[visible]).contains(&AnchorLine::AvwapHigh));
        // Confirmed after T (lookahead): no anchor.
        let future = MapMember {
            available_at: Ts(at + HOUR),
            ..visible
        };
        assert!(!lines(&[future]).contains(&AnchorLine::AvwapHigh));
        // A 1H pivot does not anchor the 1H lane (TF ≥ 4H only).
        let low_tf = MapMember {
            tf: Tf::H1,
            ..visible
        };
        assert!(!lines(&[low_tf]).contains(&AnchorLine::AvwapHigh));
    }

    #[test]
    fn ema_identity_stays_and_weekly_vwap_keeps_its_week() {
        // Tuesday and Wednesday noon: the week holds ≥ 24 1H bars (`weekly_min_bars`).
        let day_one = MONDAY + US_PER_DAY + 12 * HOUR;
        let day_two = day_one + US_PER_DAY;
        let policy = OverlayPolicy::v3_initial();
        let ids = |at: i64| -> Vec<(AnchorLine, LevelId)> {
            let bars = h1_series(at, 200, 1_000);
            let lane = input(Tf::H1, at, &bars, None, &[], &[]);
            compute_lines(&lane, &policy)
                .iter()
                .map(|line| {
                    (
                        line.line,
                        compute_overlay_level_id(&lane, line).expect("id"),
                    )
                })
                .collect()
        };
        let (one, two) = (ids(day_one), ids(day_two));
        let find = |set: &[(AnchorLine, LevelId)], line: AnchorLine| {
            set.iter().find(|(l, _)| *l == line).map(|(_, id)| *id)
        };
        assert!(find(&one, AnchorLine::Ema20).is_some());
        assert_eq!(find(&one, AnchorLine::Ema20), find(&two, AnchorLine::Ema20));
        assert!(find(&one, AnchorLine::WeeklyVwap).is_some());
        assert_eq!(
            find(&one, AnchorLine::WeeklyVwap),
            find(&two, AnchorLine::WeeklyVwap)
        );
        // A new week is a new weekly VWAP level.
        let next_week = ids(day_one + 7 * US_PER_DAY);
        assert_ne!(
            find(&one, AnchorLine::WeeklyVwap),
            find(&next_week, AnchorLine::WeeklyVwap)
        );
    }

    #[test]
    fn week_starts_on_monday_utc() {
        assert_eq!(read_week_start(Ts(MONDAY + 3 * US_PER_DAY + 5)), Ts(MONDAY));
        assert_eq!(read_week_start(Ts(MONDAY)), Ts(MONDAY));
        assert_eq!(read_week_start(Ts(MONDAY - 1)), Ts(MONDAY - 7 * US_PER_DAY));
    }
}
