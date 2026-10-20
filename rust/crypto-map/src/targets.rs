//! Active levels, T1 · T2 · BLUE_SKY and the approach-origin extreme (STRATEGY §3 OBS-04
//! "활성 레벨·T1·T2"; PLAN I23 C30-02 · T63 T64 T65 T66 T77).
//!
//! Geometry only: the room gate (§9 EXEC-00 cost) and the card decision belong to the scenario
//! layer. Decisions recorded here (the canon leaves them open):
//! - active levels: one nearest anchor-eligible (= blocking) view per side, so ≤ 2 per sTF
//!   ("sTF별 ≤ 2 → 카드 ≤ 4"); a view containing the price is the nearest on both sides;
//! - T1 = nearest blocking view beyond the anchor by near edge (long `lo`, short `hi`); an SB/RF
//!   approach-origin band competes by the same edge and loses ties to the view; no T1 at all is an
//!   error (the canon defines BLUE_SKY for T2 only);
//! - approach-origin band = the member band of the extreme (SB HIGH `[p − w_m, p]`, RF LOW
//!   `[p, p + w_m]`); equal extremes keep the earliest bar; "확정되면 대체" = the extreme bar is a
//!   visible sTF swing member of the same kind; "넘어서면 소멸" = a bar closed after APPROACH traded
//!   beyond it;
//! - BLUE_SKY = anchor far edge ± |end − start| of the last confirmed sTF leg (caller-supplied).
use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;
use crypto_domain::ids::ViewId;
use crypto_domain::num::{NumError, Px, Ts};
use crypto_domain::scenario::{Branch, CardKind, SecondTarget, ZoneBand};
use crypto_domain::symbol::Side;

use crate::blocking::{BlockingError, validate_stf_bars};
use crate::member::{AnchorKind, MemberSource};
use crate::views::{ViewEntry, ViewSet};

/// Why target geometry was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum TargetError {
    #[error("anchor view {view_id:?} is missing or not blocking (anchor-eligible)")]
    Anchor { view_id: ViewId },
    #[error("a {provisional:?} approach-origin extreme cannot serve a {card:?} card (T65)")]
    ProvisionalMismatch {
        card: CardKind,
        provisional: CardKind,
    },
    #[error("no blocking view or approach-origin extreme beyond the anchor")]
    NoFirstTarget,
    #[error("BLUE_SKY needs the last confirmed sTF leg")]
    MissingLeg,
    #[error("{rule}")]
    Input { rule: &'static str },
    #[error(transparent)]
    Blocking(#[from] BlockingError),
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Contract(#[from] ContractError),
}

/// `card.anchor_rule`: which views a card may anchor on.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AnchorRule {
    /// D-47 (default, engine v60): the view the level event touched anchors the card. Every view
    /// is a real sTF zone by construction; the package `create_when` (e.g. grade MAJOR) and the
    /// room/cost gate still decide. Evidence (`session_20261012_map_hierarchy.md` §13, §21): no
    /// level class stopped price more often than random prices, so restricting anchors to blocking
    /// views has no basis — and under D-45 (sparse blocking) it refused 83% of live candidates
    /// (NOT_ACTIVE 1,430 of 1,710, 10-12 20:25~23:00). Blocking still owns T1/T2 and room.
    TouchedView,
    /// v59 and earlier (N1): only the nearest blocking view below / above the close anchors a card.
    NearestBlocking,
}

impl AnchorRule {
    /// The D-47 default is identified by the engine version and not serialized, so the baseline
    /// scenario policy bytes do not change; the v59 arm serializes.
    pub fn is_default(&self) -> bool {
        *self == Self::TouchedView
    }
}

/// `[scenario.limits] target` of a strategy package (D-51, engine v60): which view is T1.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum TargetRule {
    /// v60 default: T1 = the nearest blocking view beyond the anchor that is not contiguous with
    /// it (D-51); a separate blocking view is never skipped (T63 · T77).
    #[default]
    NextBlocking,
    /// v59 arm (T63 · T77 literally): the nearest blocking view, contiguous slivers included.
    NearestBlocking,
    /// T1 = the nearest view of any grade beyond the anchor — the next short-term level where a
    /// scalp takes its partial — while T2 stays the next blocking view beyond it (the strong
    /// structure the runner holds for), else BLUE_SKY. 정민님 2026-10-12: "사이사이에서도 매매,
    /// 단타로 먹고 괜찮으면 장기로 들고 간다".
    NextZone,
}

impl TargetRule {
    pub fn is_default(&self) -> bool {
        *self == Self::NextBlocking
    }
}

/// Blocking views are the anchor-eligible ones under N1 (real zones, TF ≥ sTF by construction);
/// under D-47 every view of the set is.
pub fn is_anchor_eligible(entry: &ViewEntry, rule: AnchorRule) -> bool {
    match rule {
        AnchorRule::TouchedView => true,
        AnchorRule::NearestBlocking => entry.view.blocking,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ActiveLevels {
    pub below: Option<ViewId>,
    pub above: Option<ViewId>,
}

/// `active_below` = highest `lo` below `price`, `active_above` = lowest `hi` above it.
pub fn select_active_levels(set: &ViewSet, price: Px) -> ActiveLevels {
    let eligible = || {
        set.views
            .iter()
            .filter(|entry| is_anchor_eligible(entry, AnchorRule::NearestBlocking))
    };
    let below = eligible().filter(|entry| entry.view.lo < price);
    let above = eligible().filter(|entry| entry.view.hi > price);
    ActiveLevels {
        below: below
            .max_by_key(|entry| entry.view.lo)
            .map(|entry| entry.view.view_id),
        above: above
            .min_by_key(|entry| entry.view.hi)
            .map(|entry| entry.view.view_id),
    }
}

/// Window of the approach-origin extreme (blocking table row "접근 기원 극점").
#[derive(Debug, Clone, Copy)]
pub struct ApproachWindow<'a> {
    pub kind: CardKind,
    /// Bar open of the last opposite confirmed sTF pivot (a pivot low for SB, high for RF).
    pub opposite_pivot_bar_open: Ts,
    pub opposite_pivot_available_at: Ts,
    /// `available_at` of the LEVEL_APPROACH that opens the card.
    pub approach_at: Ts,
    /// Confirmed sTF bars closed by the view set's decision time, ascending.
    pub stf_bars: &'a [Bar],
}

/// Provisional blocking candidate of an SB or RF card: never an anchor or thesis input.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ApproachOrigin {
    pub kind: CardKind,
    pub extreme_px: Px,
    pub bar_open: Ts,
    /// Close of the extreme bar.
    pub available_at: Ts,
    pub lo: Px,
    pub hi: Px,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ApproachOriginOutcome {
    /// RB · SX: not a candidate (T65).
    NotApplicable,
    /// No confirmed sTF bar between the opposite pivot and APPROACH.
    EmptyWindow,
    /// The extreme bar is a confirmed sTF pivot now: its formal zone replaces it.
    Confirmed,
    /// A bar closed after APPROACH traded beyond the extreme: it vanished.
    Exceeded,
    Candidate(ApproachOrigin),
}

/// Extreme of the bars after the last opposite pivot that closed by APPROACH (the bar in progress
/// at APPROACH is excluded): SB highest high, RF lowest low.
pub fn compute_approach_origin(
    set: &ViewSet,
    window: &ApproachWindow<'_>,
) -> Result<ApproachOriginOutcome, TargetError> {
    if window.kind.branch() != Branch::Rejection {
        return Ok(ApproachOriginOutcome::NotApplicable);
    }
    validate_stf_bars(window.stf_bars, set.symbol, set.stf, set.decision_at)?;
    let pivot_at = window.opposite_pivot_available_at;
    if window.approach_at > set.decision_at
        || pivot_at > window.approach_at
        || window.opposite_pivot_bar_open > pivot_at
    {
        let rule = "opposite pivot confirmed by APPROACH, APPROACH by the decision time (I1)";
        return Err(TargetError::Input { rule });
    }
    let high = window.kind == CardKind::SB;
    let beyond = |px: Px, extreme: Px| if high { px > extreme } else { px < extreme };
    let mut extreme: Option<(Ts, Ts, Px)> = None;
    for bar in window.stf_bars {
        let close = bar.close_time()?;
        let px = if high { bar.high } else { bar.low };
        let in_window =
            bar.open_time > window.opposite_pivot_bar_open && close <= window.approach_at;
        if in_window && extreme.is_none_or(|(_, _, best)| beyond(px, best)) {
            extreme = Some((bar.open_time, close, px));
        }
    }
    let Some((bar_open, available_at, extreme_px)) = extreme else {
        return Ok(ApproachOriginOutcome::EmptyWindow);
    };
    if is_confirmed_pivot(set, bar_open, high) {
        return Ok(ApproachOriginOutcome::Confirmed);
    }
    for bar in window.stf_bars {
        let px = if high { bar.high } else { bar.low };
        if bar.close_time()? > window.approach_at && beyond(px, extreme_px) {
            return Ok(ApproachOriginOutcome::Exceeded);
        }
    }
    let w = set.scales.member_w;
    let (lo, hi) = match high {
        true => (extreme_px.checked_sub(w)?, extreme_px),
        false => (extreme_px, extreme_px.checked_add(w)?),
    };
    let kind = window.kind;
    let origin = ApproachOrigin {
        kind,
        extreme_px,
        bar_open,
        available_at,
        lo,
        hi,
    };
    Ok(ApproachOriginOutcome::Candidate(origin))
}

/// The extreme bar is now a confirmed sTF swing pivot of the extreme's kind inside a blocking view,
/// so the formal zone can replace the provisional target. Since D-43 an sTF (< D1) pivot view is
/// not blocking: the approach origin then stays the rejection card's T1 candidate instead of
/// vanishing.
fn is_confirmed_pivot(set: &ViewSet, bar_open: Ts, high: bool) -> bool {
    let kind = if high {
        AnchorKind::High
    } else {
        AnchorKind::Low
    };
    let mut visible = set
        .views
        .iter()
        .filter(|entry| entry.view.blocking)
        .flat_map(|entry| entry.members.iter());
    visible.any(|member| {
        member.source == MemberSource::SwingPivot
            && member.tf == set.stf
            && member.kind == kind
            && member.formed_at == bar_open
    })
}

/// T1 of a card.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FirstTarget {
    View { view_id: ViewId, lo: Px, hi: Px },
    Provisional(ApproachOrigin),
}

impl FirstTarget {
    /// Near edge in the entry direction (`T1_near`: long `lo`, short `hi`).
    pub fn near_edge(&self, side: Side) -> Px {
        let (lo, hi) = match self {
            FirstTarget::View { lo, hi, .. } => (*lo, *hi),
            FirstTarget::Provisional(origin) => (origin.lo, origin.hi),
        };
        if side == Side::Long { lo } else { hi }
    }
}

/// Last confirmed sTF leg (two opposite confirmed pivots) for BLUE_SKY.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ConfirmedLeg {
    pub start_px: Px,
    pub end_px: Px,
    pub confirmed_at: Ts,
}

/// `targets[T1, T1_near, T2|BLUE_SKY]` of one card.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TargetGeometry {
    pub kind: CardKind,
    pub anchor: ViewId,
    pub t1: FirstTarget,
    pub t1_near: Px,
    /// `T1_near` − anchor far edge in the entry direction (long `T1_near − hi`, short
    /// `lo − T1_near`).
    pub t1_gap: Px,
    pub t2: SecondTarget,
}

impl TargetGeometry {
    /// Gap ≤ 0 (adjacent or overlapping T1): target ≤ 0, no card (OBS-04 "인접(간격 0) 뷰").
    pub fn is_t1_adjacent(&self) -> bool {
        self.t1_gap.0 <= 0
    }
}

/// T1 = nearest blocking view beyond the anchor (never skipping a nearer one, T63 · T77) or the
/// SB/RF approach-origin candidate when nearer; T2 = next blocking view, else BLUE_SKY.
pub fn select_targets(
    set: &ViewSet,
    anchor: ViewId,
    kind: CardKind,
    provisional: Option<&ApproachOrigin>,
    leg: Option<ConfirmedLeg>,
    rule: AnchorRule,
    target: TargetRule,
) -> Result<TargetGeometry, TargetError> {
    let entry = set
        .read_view(anchor)
        .filter(|entry| is_anchor_eligible(entry, rule));
    let entry = entry.ok_or(TargetError::Anchor { view_id: anchor })?;
    if let Some(origin) = provisional
        && origin.kind != kind
    {
        let provisional = origin.kind;
        return Err(TargetError::ProvisionalMismatch {
            card: kind,
            provisional,
        });
    }
    let side = kind.side();
    let band = ZoneBand {
        lo: entry.view.lo,
        hi: entry.view.hi,
    };
    // D-51: a blocking view contiguous with the anchor (gap ≤ `CONTIGUOUS_GAP_A`·A_s, a D-48
    // split of the same structure) is part of the entry zone, never its target. Any other blocking
    // view is a real obstacle and stays T1 when nearest (T63), even when it leaves no room.
    // NextZone (scalp) takes the nearest view of any grade at least the minimum reward away, but
    // never beyond that obstacle.
    let a_s = entry.view.a_s_f64;
    let obstacle = select_next_obstacle(set, entry, side);
    let view_t1 = match target {
        TargetRule::NearestBlocking => select_nearest_blocking(set, band, side, None),
        TargetRule::NextBlocking => obstacle,
        TargetRule::NextZone => {
            let scalp = select_rewarding_view(set, anchor, band, side, a_s, false, f64::NAN);
            select_nearer_view(scalp, obstacle, side)
        }
    };
    let view_t1 = view_t1.map(|entry| {
        let (view_id, lo, hi) = (entry.view.view_id, entry.view.lo, entry.view.hi);
        FirstTarget::View { view_id, lo, hi }
    });
    let origin_t1 = provisional.map(|origin| FirstTarget::Provisional(*origin));
    let t1 = select_first_target(view_t1, origin_t1, side).ok_or(TargetError::NoFirstTarget)?;
    let t1_near = t1.near_edge(side);
    let t1_gap = match side {
        Side::Long => t1_near.checked_sub(band.hi)?,
        Side::Short => band.lo.checked_sub(t1_near)?,
    };
    let t2 = select_second_target(set, band, side, t1_near, leg)?;
    Ok(TargetGeometry {
        kind,
        anchor,
        t1,
        t1_near,
        t1_gap,
        t2,
    })
}

/// The nearer of the nearest blocking view and the approach-origin band by near edge; a tie goes
/// to the view (a formal zone replaces the provisional one).
fn select_first_target(
    view: Option<FirstTarget>,
    origin: Option<FirstTarget>,
    side: Side,
) -> Option<FirstTarget> {
    let (Some(view), Some(origin)) = (view, origin) else {
        return view.or(origin);
    };
    let (view_near, origin_near) = (view.near_edge(side), origin.near_edge(side));
    let nearer = match side {
        Side::Long => origin_near < view_near,
        Side::Short => origin_near > view_near,
    };
    Some(if nearer { origin } else { view })
}

/// T2 = the next blocking view beyond `T1_near`, else BLUE_SKY.
fn select_second_target(
    set: &ViewSet,
    anchor: ZoneBand,
    side: Side,
    t1_near: Px,
    leg: Option<ConfirmedLeg>,
) -> Result<SecondTarget, TargetError> {
    let Some(next) = select_nearest_blocking(set, anchor, side, Some(t1_near)) else {
        let virtual_px = compute_blue_sky(anchor, side, leg, set.decision_at)?;
        return Ok(SecondTarget::BlueSky { virtual_px });
    };
    let near = match side {
        Side::Long => next.view.lo,
        Side::Short => next.view.hi,
    };
    let view_id = next.view.view_id;
    Ok(SecondTarget::View { view_id, near })
}

/// The next obstacle beyond `anchor` (a view of `set`) toward `side` — the D-51 `NextBlocking`
/// target: the nearest blocking view more than `CONTIGUOUS_GAP_A`·A_s beyond the anchor band (a
/// blocking view closer than that is a D-48/D-85 split of the anchor's own structure), else the
/// nearest blocking view at all. An overlay anchor (D-70, an indicator line) has no D-48 split: a
/// blocking view next to it is another structure and stays the obstacle (T63; 2026-10-14
/// pre-shadow review G-5). Cards (`select_targets`) and management (the kernel's
/// `find_target_beyond`, the book's REPLAN check) read this one rule (2026-10-19 pre-build review:
/// the kernel had kept the nearest blocking view, so a contiguous split piece made every REPLAN
/// and PROMOTE refuse).
pub fn select_next_obstacle<'a>(
    set: &'a ViewSet,
    anchor: &ViewEntry,
    side: Side,
) -> Option<&'a ViewEntry> {
    let band = ZoneBand {
        lo: anchor.view.lo,
        hi: anchor.view.hi,
    };
    let anchor_id = anchor.view.view_id;
    let contiguous_gap = if anchor_id.is_overlay() {
        0.0
    } else {
        CONTIGUOUS_GAP_A
    };
    select_rewarding_view(
        set,
        anchor_id,
        band,
        side,
        anchor.view.a_s_f64,
        true,
        contiguous_gap,
    )
    .or_else(|| select_nearest_blocking(set, band, side, None))
}

/// Nearest blocking view beyond `anchor` toward `side`, optionally strictly beyond `edge`.
fn select_nearest_blocking(
    set: &ViewSet,
    anchor: ZoneBand,
    side: Side,
    edge: Option<Px>,
) -> Option<&ViewEntry> {
    let blocking = set.views.iter().filter(|entry| entry.view.blocking);
    match side {
        Side::Long => blocking
            .filter(|entry| entry.view.lo >= anchor.hi)
            .filter(|entry| edge.is_none_or(|edge| entry.view.lo > edge))
            .min_by_key(|entry| entry.view.lo),
        Side::Short => blocking
            .filter(|entry| entry.view.hi <= anchor.lo)
            .filter(|entry| edge.is_none_or(|edge| entry.view.hi < edge))
            .max_by_key(|entry| entry.view.hi),
    }
}

/// D-51: a T1 must pay for its stop. The risk of an entry near the anchor's near edge is about
/// the band width + 0.25·A_s (stop `mgmt.emergency_m` 0.1·A_s past the far edge + entry peg cap
/// `exec.peg_cap` 0.15·A_s); a target closer than `NEXT_ZONE_MIN_REWARD` times that cannot clear
/// the 1.2 R room floor and the 3× round-trip cost gate together, so it is skipped (a trader takes
/// the first level worth the risk). 2.0 R = the usual scalp first-target floor; replay 2026-08-20
/// ~31 showed 1.5 still left ROOM_FAIL 1,418 / COST_FAIL 492. `# unverified initial`.
const NEXT_ZONE_MIN_REWARD: f64 = 2.0;
const NEXT_ZONE_STOP_BUFFER_A: f64 = 0.25;
/// A blocking view whose near edge is within this many A_s of the anchor belongs to the anchor's
/// structure (`map.min_width` 0.25, the D-48 sliver scale). `# unverified initial`.
const CONTIGUOUS_GAP_A: f64 = 0.25;

/// The nearer of two candidate T1 views by near edge (`None` loses).
fn select_nearer_view<'v>(
    a: Option<&'v ViewEntry>,
    b: Option<&'v ViewEntry>,
    side: Side,
) -> Option<&'v ViewEntry> {
    match (a, b) {
        (Some(a), Some(b)) => Some(match side {
            Side::Long => {
                if a.view.lo <= b.view.lo {
                    a
                } else {
                    b
                }
            }
            Side::Short => {
                if a.view.hi >= b.view.hi {
                    a
                } else {
                    b
                }
            }
        }),
        (a, b) => a.or(b),
    }
}

/// The nearest view (any grade, or blocking only) wholly beyond the anchor band and at least the
/// minimum reward distance away (D-51); `None` lets the caller fall back.
fn select_rewarding_view(
    set: &ViewSet,
    anchor_id: ViewId,
    anchor: ZoneBand,
    side: Side,
    a_s: f64,
    blocking_only: bool,
    gap_a: f64,
) -> Option<&ViewEntry> {
    let width = (anchor.hi.0 - anchor.lo.0) as f64;
    // `gap_a` NaN = the minimum reward distance; otherwise strictly more than `gap_a`·A_s.
    let min_gap = if gap_a.is_nan() {
        NEXT_ZONE_MIN_REWARD * (width + NEXT_ZONE_STOP_BUFFER_A * a_s * 1e8)
    } else {
        gap_a * a_s * 1e8 + f64::EPSILON
    };
    if !min_gap.is_finite() {
        return None;
    }
    let others = set
        .views
        .iter()
        .filter(move |entry| entry.view.view_id != anchor_id)
        .filter(move |entry| !blocking_only || entry.view.blocking);
    match side {
        Side::Long => others
            .filter(|entry| (entry.view.lo.0 - anchor.hi.0) as f64 >= min_gap)
            .min_by_key(|entry| entry.view.lo),
        Side::Short => others
            .filter(|entry| (anchor.lo.0 - entry.view.hi.0) as f64 >= min_gap)
            .max_by_key(|entry| entry.view.hi),
    }
}

/// BLUE_SKY virtual target: `anchor` far edge +/- |end - start| of the last confirmed sTF leg
/// (module doc). Cards price T2 with it; management prices the target beyond an accepted T with
/// it (MGMT-04).
pub fn compute_blue_sky(
    anchor: ZoneBand,
    side: Side,
    leg: Option<ConfirmedLeg>,
    decision_at: Ts,
) -> Result<Px, TargetError> {
    let leg = leg.ok_or(TargetError::MissingLeg)?;
    let height = leg
        .end_px
        .checked_sub(leg.start_px)?
        .0
        .checked_abs()
        .unwrap_or(0);
    let virtual_px = match side {
        Side::Long => anchor.hi.checked_add(Px(height))?,
        Side::Short => anchor.lo.checked_sub(Px(height))?,
    };
    if leg.confirmed_at > decision_at || height <= 0 || virtual_px.0 <= 0 {
        let rule = "leg confirmed by the decision time (I1), height > 0, virtual target > 0";
        return Err(TargetError::Input { rule });
    }
    Ok(virtual_px)
}

/// A blocking view that becomes T1 under T66.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NearerT1 {
    pub view_id: ViewId,
    pub near: Px,
}

/// T66: nearest blocking view (not the anchor) between the entry band and the pinned `T1_near`.
/// `Some` = T1 changes (card REVISED / campaign REPLAN belong to later layers).
pub fn select_nearer_t1(
    set: &ViewSet,
    side: Side,
    entry_band: ZoneBand,
    anchor: ViewId,
    pinned_t1_near: Px,
) -> Option<NearerT1> {
    let others = set.views.iter().filter(|entry| entry.view.blocking);
    let others = others
        .filter(|entry| entry.view.view_id != anchor)
        .map(|entry| &entry.view);
    let nearest = match side {
        Side::Long => others
            .filter(|view| view.hi > entry_band.hi && view.lo < pinned_t1_near)
            .min_by_key(|view| view.lo),
        Side::Short => others
            .filter(|view| view.lo < entry_band.lo && view.hi > pinned_t1_near)
            .max_by_key(|view| view.hi),
    };
    nearest.map(|view| NearerT1 {
        view_id: view.view_id,
        near: if side == Side::Long { view.lo } else { view.hi },
    })
}

/// The last confirmed leg of a card-sTF reading: the last confirmed swing and the latest earlier
/// swing of the other kind (BLUE_SKY height). `None` = no such pair yet.
pub fn read_confirmed_leg(card: &crate::trend::TfTrend) -> Option<ConfirmedLeg> {
    let swings = &card.structure.swings;
    let last = swings.last()?;
    let start = swings
        .iter()
        .rev()
        .skip(1)
        .find(|swing| swing.high != last.high)?;
    Some(ConfirmedLeg {
        start_px: start.price,
        end_px: last.price,
        confirmed_at: last.available_at,
    })
}
