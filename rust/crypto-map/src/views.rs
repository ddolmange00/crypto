//! sTF zone views (STRATEGY §3 OBS-04 2층 `ZoneView`, 7 steps; PLAN I23 C30-02 · C30-03).
//!
//! [`build_zone_views`] runs the seven steps at `T` for one symbol and sTF (steps 1–2 = the
//! blocking table's exclusion rows in `blocking`). The only statistic → e8 conversions are the
//! `A_s` widths of [`ViewScales`] (ARCHITECTURE.md §5-2: pads ceil so `lo` floors and `hi` ceils;
//! `link` / `core_cap` floor and `min_width` ceils, so the integer comparisons are exact).
//! Tie rules (the canon names the keys, this module fixes total orders):
//! - member order: anchor, TF, formed_at, available_at, source, kind, parent (ascending);
//! - steps 3/5: a chain's band is the hull of its member bands (a view is one interval);
//! - step 4: largest internal gap, equal gaps → the lowest-priced one;
//! - step 6: stronger = higher top member TF, more members, later latest formation, then lower
//!   lowest anchor; bands are cut strongest first by every stronger band. An anchor on a cut edge
//!   stays; a cut-out anchor joins the strongest band containing it; a fragment below `min_w` joins
//!   its stronger cutter, which grows only to the absorbed anchors; a band left without members
//!   disappears (no anchor, no identity);
//! - step 7: anchor member = highest TF, oldest formation, then member order; `sub_index` = the
//!   first 4 bytes (big-endian) of `SHA-256("crypto.v3.map.ViewSub.v1" ‖ 0x00 ‖ canonical anchor
//!   member {source, tf, kind, anchor, formed_at, available_at})` (§5-6), so a view keeps its id
//!   across closes while its anchor member anchors it (the LSM state key, OBS-05; lead decision
//!   2026-09-26 — numbering a parent's views 0, 1, … by ascending `lo` renumbered them whenever one
//!   appeared below). A member's anchor never moves, so the price in the key is no price identity
//!   of the zone. A rolling anchor (VP HVN, period level: replaced at every window / session /
//!   period close) is keyed by its slot {source, tf, kind} only, so its successor in the same
//!   first-layer zone keeps the id; a second view of the parent on the same slot falls back to the
//!   member digest. Two views of one parent with one sub_index are an error; `mid` floors.
//!
//! Invariants (no overlap, `min_w ≤ width ≤ core_cap + 2·member_w + k·min_w`, members visible at
//! `T`) are checked on every build; a violation is an error, never a clipped view. Width bound
//! (2026-09-26, STRATEGY OBS-04 "결과 폭" · "불변" amended; the 2026-09-25 `+ min_w` allowance
//! counted one absorption): a step-4 part spans ≤ `core_cap` and step 5 pads each side by at most
//! `member_w`, so a draft — and every piece cut from it — is ≤ `core_cap + 2·member_w`. Step 6
//! widens a view only by absorbing a fragment: the fragment is adjacent to its holder and narrower
//! than `min_w`, and the holder grows only to the absorbed anchors inside it, so each absorption
//! adds < `min_w`. A holder can absorb on both sides and, after growing, again on the same side
//! (BTC 1H 2024-09-21 05:00: one each side, 828.4 = 2.32·A_s; 2024-10-15 16:00: two below), so no
//! constant bound exists: the build checks `core_cap + 2·member_w + k·min_w` with `k` = the view's
//! absorptions, and [`ViewSet::validate_invariants`] (which sees only the set) uses
//! `k ≤ members − 1` (every absorbed fragment carries at least one member).
//!
//! `map.zone_geometry = MapRaw` (ablation ⑯, D-29 대안) replaces steps 3–5 with the first-layer zone
//! bands at their own TF scale (`raw` module rules); steps 1–2, 6 and 7 are unchanged and the width
//! bound becomes the widest raw band of the build (`ViewScales::max_width`) + `k·min_w`.
//!
//! `map.view_width = TfCapped` (STRATEGY D-48, engine v60 default; the paragraphs above are the
//! v59 rule, kept as the `SharedStf` arm) changes steps 4–6 of the sTF projection so a zone is
//! drawn per timeframe at a tradable width (a 1H swing next to a D1 level stays its own zone
//! instead of disappearing into a 2·A_s blob):
//! - step 5: a member band is `w_TF = member_w · min(ATR_TF, tf_band_cap · A_s)` (ceil), where
//!   `ATR_TF` is the ATR of the member's own TF at `T` ([`ViewInput::tf_atrs`]; an sTF member reads
//!   `A_s`), floored at `min_w` and capped at `W_max`; CENTER pads `⌈w_TF / 2⌉`. A member TF without
//!   a usable ATR is refused ([`ViewError::MemberAtr`]), never given a guessed width;
//! - step 4: a chain part is also split (same largest-gap rule, equal gaps → lowest) while the
//!   hull of its member bands is wider than `W_max = max_view_width · A_s` (floor); a one-member
//!   part never is (its band is capped);
//! - step 6: a fragment below `min_w` joins its stronger cutter only when the grown holder stays
//!   ≤ `W_max`, else the other cutter (if any) under the same test; when neither fits, its members
//!   are listed in `excluded` (`ExclusionReason::ViewWidthCap`) and no view widens.
//!
//! Its width invariant is `min_w ≤ width ≤ W_max` with no absorption allowance
//! (`ViewScales::width_capped`), checked on every build and every snapshot restore. Grade (step 7)
//! reads the members a view holds; blocking (D-85 `map.blocking_scope = CorePart`, engine v63)
//! reads the D-45 swing-cluster test on the core-cap part(s) those members were cut from, so the
//! cap narrows zones without removing the obstacles D-45 was calibrated on (v60~v62 `View`: the
//! view's own members, and split clusters stopped blocking).
use std::cmp::Reverse;
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;
use crypto_domain::ids::{LevelId, ViewId, canonical_digest};
use crypto_domain::level::RelativePosition;
use crypto_domain::level::{AnchorLine, EpisodeGeom, EpisodeGeomFields, LevelZone};
use crypto_domain::level::{ZoneView, ZoneViewFields, is_scenario_tf};
use crypto_domain::num::{E8, NumError, Px, Rate, Rounding, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;

use crate::atr::MapTfAtrs;
use crate::blocking::VerdictInput;
use crate::blocking::{BlockingError, ExcludedMember, ExclusionReason, MemberScope, Mo1Status};
use crate::blocking::{evaluate_view_verdict, select_view_members, validate_stf_bars};
use crate::member::{AnchorKind, MapMember, MemberSource};
use crate::policy::{LevelScope, MapPolicy, ViewWidthRule, ZoneGeometry};

mod raw;
mod strength;

pub use strength::ViewStrength;

/// Why a view set was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ViewError {
    #[error("sTF {stf:?} is not a scenario timeframe (15m, 1H or 4H)")]
    NotScenarioTf { stf: Tf },
    #[error("A_s is not finite and > 0")]
    InvalidAtr,
    #[error("no usable {tf:?} ATR at the decision time for a {tf:?} member band (D-48)")]
    MemberAtr { tf: Tf },
    #[error("map policy: {rule}")]
    Policy { rule: &'static str },
    #[error("view invariant: {rule}")]
    Invariant { rule: &'static str },
    #[error("view invariant: width of [{lo:?}, {hi:?}] outside [{min_width:?}, {max_width:?}]")]
    Width {
        lo: Px,
        hi: Px,
        min_width: Px,
        max_width: Px,
    },
    #[error(transparent)]
    Blocking(#[from] BlockingError),
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Contract(#[from] ContractError),
}

/// `A_s`-scaled OBS-04 widths on the e8 grid.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ViewScales {
    /// `w_m = map.member_w · A_s`, ceil.
    pub member_w: Px,
    /// `w_m / 2`, ceil (CENTER pad).
    pub center_half_w: Px,
    /// `map.link · A_s`, floor.
    pub link: Px,
    /// `map.core_cap · A_s`, floor.
    pub core_cap: Px,
    /// `map.min_width · A_s`, ceil.
    pub min_width: Px,
    /// Width bound of a view without step-6 absorption: `map.max_view_width · A_s` (floor) under
    /// the D-48 sTF projection, `core_cap + 2·member_w` (2·A_s at the initial values) under the v59
    /// arm, the widest raw band of the build under MapRaw (⑯); under the last two each absorption
    /// adds < `min_width` ([`ViewScales::compute_width_bound`]).
    pub max_width: Px,
    /// D-48: `max_width` is a hard cap — step-6 absorptions never widen a view past it, so the
    /// bound has no `k·min_width` allowance. `false` (not serialized: v59 snapshot bytes keep their
    /// shape) under the v59 arm and MapRaw.
    #[serde(default, skip_serializing_if = "is_false")]
    pub width_capped: bool,
}

fn is_false(value: &bool) -> bool {
    !*value
}

impl ViewScales {
    /// Width bound of a view with `absorptions` step-6 absorptions (module doc).
    pub fn compute_width_bound(&self, absorptions: usize) -> Result<Px, ViewError> {
        if self.width_capped {
            return Ok(self.max_width);
        }
        let count = i64::try_from(absorptions).map_err(|_| NumError::Overflow { op: "width" })?;
        let allowance = self.min_width.0.checked_mul(count);
        let allowance = allowance.ok_or(NumError::Overflow { op: "width" })?;
        Ok(self.max_width.checked_add(Px(allowance))?)
    }

    fn validate_width(&self, lo: Px, hi: Px, absorptions: usize) -> Result<(), ViewError> {
        let max_width = self.compute_width_bound(absorptions)?;
        let width = hi.0 - lo.0;
        if width < self.min_width.0 || width > max_width.0 {
            let min_width = self.min_width;
            return Err(ViewError::Width {
                lo,
                hi,
                min_width,
                max_width,
            });
        }
        Ok(())
    }
}

pub(crate) type MemberKey = (Px, Tf, Ts, Ts, MemberSource, AnchorKind, LevelId);

/// Total member order (module doc).
pub(crate) fn member_order_key(member: &MapMember) -> MemberKey {
    let m = member;
    (
        m.anchor,
        m.tf,
        m.formed_at,
        m.available_at,
        m.source,
        m.kind,
        m.parent,
    )
}

/// One view and its bookkeeping.
#[derive(Debug, Clone)]
pub struct ViewEntry {
    pub view: ZoneView,
    /// Members after step 6, in member order; every anchor lies in `[view.lo, view.hi]`.
    pub members: Vec<MapMember>,
    /// Identity source of step 7.
    pub anchor_member: MapMember,
    /// LSM L21 flag passed through; never changes `blocking` (blocking table row "ACCEPT 없이").
    pub role_uncertain: bool,
    /// D-70: the indicator line of an overlay view ([`ViewSet::overlays`]); `None` for a
    /// structure view.
    pub line: Option<AnchorLine>,
}

impl ViewEntry {
    /// `{lo, hi, mid, ε, A}` the LSM freezes at TOUCH (OBS-04, I3, T62); ε = max(tick,
    /// lsm.eps_k · A_s) ceil comes from the LSM, which owns the freeze (PLAN I24).
    pub fn build_episode_geom(&self, eps: Px) -> Result<EpisodeGeom, ContractError> {
        let (lo, hi, mid, a_f64) = (self.view.lo, self.view.hi, self.view.mid, self.view.a_s_f64);
        EpisodeGeom::try_from(EpisodeGeomFields {
            lo,
            hi,
            mid,
            eps,
            a_f64,
        })
    }
}

/// All views of one symbol and sTF at `decision_at`, ascending by `lo`.
#[derive(Debug, Clone)]
pub struct ViewSet {
    pub symbol: Symbol,
    pub stf: Tf,
    pub decision_at: Ts,
    pub a_s: f64,
    pub scales: ViewScales,
    /// `map.mo1` tag (T41).
    pub mo1: Mo1Status,
    pub views: Vec<ViewEntry>,
    /// Visible members left out (steps 1–2, and under D-48 the step-6 view cap), in member order.
    pub excluded: Vec<ExcludedMember>,
    /// D-70 indicator overlay views (`crate::overlay`), ascending by `lo`, never overlapping each
    /// other; they may overlap no structure view. Minor, non-blocking, never a target, location
    /// or defense view — the readers of those search `views` only. [`ViewSet::read_view`] and
    /// the LSM read both lists.
    pub overlays: Vec<ViewEntry>,
}

impl ViewSet {
    pub fn read_view(&self, view_id: ViewId) -> Option<&ViewEntry> {
        self.views
            .iter()
            .chain(self.overlays.iter())
            .find(|entry| entry.view.view_id == view_id)
    }

    /// OBS-04 "불변": no overlap, `min_w ≤ width ≤ max_width + (members − 1)·min_w` (module doc;
    /// D-48 `width_capped`: `≤ max_width`), members visible at `T`, TF ≥ sTF and anchored inside
    /// their view.
    pub fn validate_invariants(&self) -> Result<(), ViewError> {
        let fail = |rule| Err(ViewError::Invariant { rule });
        if self
            .views
            .windows(2)
            .any(|pair| pair[0].view.hi > pair[1].view.lo)
        {
            return fail("views ascend by lo and do not overlap");
        }
        for entry in &self.views {
            let (lo, hi) = (entry.view.lo, entry.view.hi);
            let absorptions = entry.members.len().saturating_sub(1);
            self.scales.validate_width(lo, hi, absorptions)?;
            let misplaced = entry.members.iter().any(|member| {
                !member.is_visible_at(self.decision_at)
                    || member.tf < self.stf
                    || member.anchor < lo
                    || member.anchor > hi
            });
            if misplaced {
                return fail("members are visible at T (I1), TF >= sTF and inside their view");
            }
        }
        if self
            .views
            .iter()
            .any(|entry| entry.view.view_id.is_overlay() || entry.line.is_some())
        {
            return fail("structure views carry no overlay marker or line");
        }
        if self
            .overlays
            .windows(2)
            .any(|pair| pair[0].view.hi > pair[1].view.lo)
        {
            return fail("overlay views ascend by lo and do not overlap");
        }
        for entry in &self.overlays {
            let (lo, hi) = (entry.view.lo, entry.view.hi);
            self.scales.validate_width(lo, hi, 0)?;
            let marked = entry.view.view_id.is_overlay()
                && entry.line.is_some_and(|line| line != AnchorLine::Structure)
                && !entry.view.blocking
                && entry.members.contains(&entry.anchor_member);
            let inside = entry.members.iter().all(|member| {
                member.source == MemberSource::IndicatorLine
                    && member.parent == entry.view.view_id.level_id
                    && member.is_visible_at(self.decision_at)
                    && lo <= member.anchor
                    && member.anchor <= hi
            });
            if !marked || !inside {
                return fail(
                    "overlay views are marked, non-blocking indicator lines inside their band",
                );
            }
        }
        Ok(())
    }
}

/// Inputs of one view build.
#[derive(Debug, Clone, Copy)]
pub struct ViewInput<'a> {
    pub symbol: Symbol,
    pub stf: Tf,
    pub decision_at: Ts,
    /// Wilder ATR14 of the confirmed sTF bars at `decision_at` (`atr::compute_wilder_atr`).
    pub a_s: f64,
    /// Price the relative position is measured against (the caller's last confirmed price).
    pub reference_px: Px,
    /// Card members (`members::collect_members`, wired by `members::build_card_views`); step 1
    /// keeps `available_at <= decision_at` and TF ≥ sTF.
    pub members: &'a [MapMember],
    /// First-layer zones (revision available at `decision_at`) of the members.
    pub parents: &'a [LevelZone],
    /// Confirmed sTF bars closed by `decision_at`, ascending: τ from the formation of every sTF-TF
    /// MINOR swing member, and the churn window.
    pub stf_bars: &'a [Bar],
    pub mo1: Mo1Status,
    /// ε for `map.churn` on ([`VerdictInput::churn_eps`]).
    pub churn_eps: Option<Px>,
    /// Views the LSM marked `role_uncertain` (L21).
    pub role_uncertain: &'a BTreeSet<ViewId>,
    /// `map.atr` of every map TF at `decision_at` (`producers::PitFacts::atrs`): the D-48 member
    /// bands (`map.view_width = TfCapped`). Unread by the v59 arm and MapRaw.
    pub tf_atrs: MapTfAtrs,
}

/// Step-6 working band with its strength `(top TF, members, latest formation, lowest anchor)`.
struct Draft {
    lo: Px,
    hi: Px,
    members: Vec<MapMember>,
    rank: (Tf, usize, Ts, Reverse<Px>),
    /// Step-6 fragments absorbed into this band (width bound, module doc).
    absorbed: usize,
}

/// `(lo, hi, cutter below, cutter above)`: part of a band left after removing the stronger bands,
/// with the indices of the accepted bands that cut it.
type Piece = (Px, Px, Option<usize>, Option<usize>);

/// OBS-04 2층 steps 1–7 at `input.decision_at`.
pub fn build_zone_views(input: &ViewInput<'_>, policy: &MapPolicy) -> Result<ViewSet, ViewError> {
    if !is_scenario_tf(input.stf) {
        return Err(ViewError::NotScenarioTf { stf: input.stf });
    }
    let scales = compute_view_scales(input.a_s, policy)?;
    validate_stf_bars(input.stf_bars, input.symbol, input.stf, input.decision_at)?;
    let mut parents = BTreeMap::new();
    for zone in input.parents {
        if parents.insert(zone.level_id, zone).is_some() {
            let (level_id, rule) = (zone.level_id, "listed once");
            return Err(BlockingError::Parent { level_id, rule }.into());
        }
    }
    let scoped: Vec<MapMember>;
    let members = match policy.level_scope {
        LevelScope::D1AndAbove => input.members,
        LevelScope::H4H1Only => {
            scoped = input
                .members
                .iter()
                .filter(|member| member.tf <= Tf::H4)
                .copied()
                .collect();
            &scoped
        }
    };
    let scope = MemberScope {
        symbol: input.symbol,
        stf: input.stf,
        decision_at: input.decision_at,
        members,
        parents: &parents,
        stf_bars: input.stf_bars,
        scales: &scales,
    };
    let (members, mut excluded) = select_view_members(&scope, policy)?;
    let mut scales = scales;
    let (drafts, core) = match policy.zone_geometry {
        ZoneGeometry::StfProjection => {
            let bands = compute_band_widths(&members, input, policy, &scales)?;
            let (drafts, core) = build_drafts(members, &scales, &bands)?;
            (drafts, Some(core))
        }
        ZoneGeometry::MapRaw => {
            let (drafts, widest) = raw::build_raw_drafts(members, &parents, &scales)?;
            scales.max_width = widest;
            (drafts, None)
        }
    };
    // D-85: under the D-48 cap the swing-cluster test reads the core-cap parts.
    let core = core.filter(|_| {
        scales.width_capped && policy.blocking_scope == crate::policy::BlockingScope::CorePart
    });
    let (drafts, capped_out) = apply_overlap_cuts(drafts, &scales)?;
    if !capped_out.is_empty() {
        let reason = ExclusionReason::ViewWidthCap;
        let capped_out = capped_out.into_iter();
        excluded.extend(capped_out.map(|member| ExcludedMember { member, reason }));
        excluded.sort_by_key(|entry| member_order_key(&entry.member));
    }
    for draft in &drafts {
        scales.validate_width(draft.lo, draft.hi, draft.absorbed)?;
    }
    let set = ViewSet {
        symbol: input.symbol,
        stf: input.stf,
        decision_at: input.decision_at,
        a_s: input.a_s,
        scales,
        mo1: input.mo1,
        views: build_view_entries(drafts, input, &parents, policy, core.as_ref())?,
        excluded,
        overlays: Vec::new(),
    };
    set.validate_invariants()?;
    Ok(set)
}

pub fn compute_view_scales(a_s: f64, policy: &MapPolicy) -> Result<ViewScales, ViewError> {
    if !(a_s.is_finite() && a_s > 0.0) {
        return Err(ViewError::InvalidAtr);
    }
    let p = policy;
    if p.min_width.0 <= 0 || p.min_width > p.member_w || p.link.0 < 0 || p.core_cap.0 < 0 {
        let rule = "0 < min_width <= member_w (one-member views), link and core_cap >= 0";
        return Err(ViewError::Policy { rule });
    }
    let scaled = |rate: Rate| rate.to_f64() * a_s;
    let member_w = Px::from_stat(scaled(p.member_w), Rounding::Ceil)?;
    let core_cap = Px::from_stat(scaled(p.core_cap), Rounding::Floor)?;
    let min_width = Px::from_stat(scaled(p.min_width), Rounding::Ceil)?;
    let (max_width, width_capped) = match (p.zone_geometry, p.view_width) {
        (ZoneGeometry::StfProjection, ViewWidthRule::TfCapped { max_view_width, .. }) => {
            validate_view_width(p)?;
            let cap = Px::from_stat(scaled(max_view_width), Rounding::Floor)?;
            if cap <= min_width {
                let rule = "view_width: max_view_width · A_s > min_width · A_s on the e8 grid";
                return Err(ViewError::Policy { rule });
            }
            (cap, true)
        }
        _ => (
            core_cap.checked_add(member_w)?.checked_add(member_w)?,
            false,
        ),
    };
    Ok(ViewScales {
        member_w,
        center_half_w: Px::from_stat(scaled(p.member_w) / 2.0, Rounding::Ceil)?,
        link: Px::from_stat(scaled(p.link), Rounding::Floor)?,
        core_cap,
        min_width,
        max_width,
        width_capped,
    })
}

/// D-48 dials: `tf_band_cap > 0`, `min_width < max_view_width` and `member_w · tf_band_cap <=
/// max_view_width` (one member band fits in one view, so the view cap never clips a band at the
/// policy values — only e8 rounding can reach it).
fn validate_view_width(policy: &MapPolicy) -> Result<(), ViewError> {
    let ViewWidthRule::TfCapped {
        tf_band_cap,
        max_view_width,
    } = policy.view_width
    else {
        return Ok(());
    };
    let widest_band = i128::from(policy.member_w.0) * i128::from(tf_band_cap.0);
    let cap = i128::from(max_view_width.0) * i128::from(E8);
    if tf_band_cap.0 <= 0 || policy.min_width >= max_view_width || widest_band > cap {
        let rule = "view_width: tf_band_cap > 0, min_width < max_view_width, \
                    member_w · tf_band_cap <= max_view_width";
        return Err(ViewError::Policy { rule });
    }
    Ok(())
}

/// Step 5 band of one member at the sTF width `w_m = member_w · A_s`: HIGH `[p − w_m, p]`, LOW
/// `[p, p + w_m]`, CENTER `[p ∓ w_m/2]`. The v59 view band, and the step-2 fatigue band under every
/// arm (fatigue reads sTF-TF members only, whose D-48 band is this `w_m` while `tf_band_cap ≥ 1`).
pub fn compute_member_band(member: &MapMember, scales: &ViewScales) -> Result<(Px, Px), NumError> {
    let (p, w, half) = (member.anchor, scales.member_w, scales.center_half_w);
    Ok(match member.kind {
        AnchorKind::High => (p.checked_sub(w)?, p),
        AnchorKind::Low => (p, p.checked_add(w)?),
        AnchorKind::Center => (p.checked_sub(half)?, p.checked_add(half)?),
    })
}

/// Step-5 band widths `(w, ⌈w / 2⌉)` (HIGH · LOW pad, CENTER half pad) of every member TF.
type BandWidths = BTreeMap<Tf, (Px, Px)>;

/// One D-85 core part: its members, and the pieces the D-48 view cap split it into.
type CoreSplit = (Vec<MapMember>, Vec<Vec<MapMember>>);

/// Band widths of the members' TFs: the sTF pair of [`ViewScales`] under the v59 arm; under D-48
/// `member_w · min(ATR_TF, tf_band_cap · A_s)` (module doc), clamped to `[min_w, W_max]`.
fn compute_band_widths(
    members: &[MapMember],
    input: &ViewInput<'_>,
    policy: &MapPolicy,
    scales: &ViewScales,
) -> Result<BandWidths, ViewError> {
    let mut widths = BandWidths::new();
    for member in members {
        let tf = member.tf;
        if widths.contains_key(&tf) {
            continue;
        }
        let pair = match policy.view_width {
            ViewWidthRule::SharedStf => (scales.member_w, scales.center_half_w),
            ViewWidthRule::TfCapped { tf_band_cap, .. } => {
                let atr = if tf == input.stf {
                    Some(input.a_s)
                } else {
                    input.tf_atrs.get(tf)
                };
                let atr = atr.filter(|atr| atr.is_finite() && *atr > 0.0);
                let atr = atr.ok_or(ViewError::MemberAtr { tf })?;
                let band = policy.member_w.to_f64() * atr.min(tf_band_cap.to_f64() * input.a_s);
                let (min, max) = (scales.min_width, scales.max_width);
                let w = Px::from_stat(band, Rounding::Ceil)?.max(min).min(max);
                let half = Px::from_stat(band / 2.0, Rounding::Ceil)?;
                (w, half.max(Px((min.0 + 1) / 2)).min(Px(max.0 / 2)))
            }
        };
        widths.insert(tf, pair);
    }
    Ok(widths)
}

/// Step 5 band of one member at its TF's width ([`compute_member_band`] with [`BandWidths`]).
fn compute_tf_member_band(member: &MapMember, bands: &BandWidths) -> Result<(Px, Px), ViewError> {
    let rule = "every view member's TF has a band width";
    let (w, half) = *bands.get(&member.tf).ok_or(ViewError::Invariant { rule })?;
    let p = member.anchor;
    Ok(match member.kind {
        AnchorKind::High => (p.checked_sub(w)?, p),
        AnchorKind::Low => (p, p.checked_add(w)?),
        AnchorKind::Center => (p.checked_sub(half)?, p.checked_add(half)?),
    })
}

/// Hull of the member bands of one part (steps 4–5).
fn compute_band_hull(part: &[MapMember], bands: &BandWidths) -> Result<(Px, Px), ViewError> {
    let (mut lo, mut hi) = (Px(i64::MAX), Px(i64::MIN));
    for member in part {
        let (band_lo, band_hi) = compute_tf_member_band(member, bands)?;
        (lo, hi) = (lo.min(band_lo), hi.max(band_hi));
    }
    Ok((lo, hi))
}

/// Step-6 strength of a band's members `(top TF, members, latest formation, lowest anchor)`.
fn compute_draft_rank(part: &[MapMember]) -> (Tf, usize, Ts, Reverse<Px>) {
    let mut rank = (Tf::M1, part.len(), Ts(i64::MIN), Reverse(Px(i64::MAX)));
    for member in part {
        rank.0 = rank.0.max(member.tf);
        rank.2 = rank.2.max(member.formed_at);
        rank.3 = rank.3.max(Reverse(member.anchor));
    }
    rank
}

/// Steps 3–5: single-link chains on ascending anchors (gap ≤ link), core cap (and the D-48 view
/// cap), band hull; with the core-cap parts the pieces were cut from (D-85).
fn build_drafts(
    members: Vec<MapMember>,
    scales: &ViewScales,
    bands: &BandWidths,
) -> Result<(Vec<Draft>, CoreParts), ViewError> {
    let mut chains: Vec<Vec<MapMember>> = Vec::new();
    for member in members {
        let last = chains.last().and_then(|chain| chain.last());
        let linked = last.is_some_and(|last| member.anchor.0 - last.anchor.0 <= scales.link.0);
        match chains.last_mut() {
            Some(chain) if linked => chain.push(member),
            _ => chains.push(vec![member]),
        }
    }
    let mut drafts = Vec::new();
    let mut core = CoreParts::default();
    for chain in chains {
        for (part, pieces) in apply_core_cap(chain, scales, bands)? {
            core.record(part);
            for piece in pieces {
                let (lo, hi) = compute_band_hull(&piece, bands)?;
                let rank = compute_draft_rank(&piece);
                drafts.push(Draft {
                    lo,
                    hi,
                    members: piece,
                    rank,
                    absorbed: 0,
                });
            }
        }
    }
    Ok((drafts, core))
}

/// The core-cap parts of a build and the part of every member (D-85 `map.blocking_scope`): the
/// v59 views D-45 swing-cluster blocking was calibrated on.
#[derive(Debug, Default)]
struct CoreParts {
    parts: Vec<Vec<MapMember>>,
    of: BTreeMap<MemberKey, usize>,
}

impl CoreParts {
    fn record(&mut self, part: Vec<MapMember>) {
        let id = self.parts.len();
        for member in &part {
            self.of.insert(member_order_key(member), id);
        }
        self.parts.push(part);
    }

    /// The members of the core-cap parts `members` were cut from, in member order (a member of
    /// no recorded part stands for itself).
    fn read_cluster(&self, members: &[MapMember]) -> Vec<MapMember> {
        let mut ids = BTreeSet::new();
        let mut cluster: BTreeMap<MemberKey, MapMember> = BTreeMap::new();
        for member in members {
            let key = member_order_key(member);
            match self.of.get(&key) {
                Some(id) => {
                    ids.insert(*id);
                }
                None => {
                    cluster.insert(key, *member);
                }
            }
        }
        for id in ids {
            for member in &self.parts[id] {
                cluster.insert(member_order_key(member), *member);
            }
        }
        cluster.into_values().collect()
    }
}

/// Step 4: split at the largest internal gap while the anchor span exceeds `core_cap` (the core
/// parts), then, under D-48 (`scales.width_capped`), each core part while its band hull exceeds
/// the view cap `max_width` (its pieces). A part's split depends only on its own members, so this
/// is the partition of splitting on either test at once; returns `(core part, pieces)`, pieces and
/// parts by first anchor.
fn apply_core_cap(
    chain: Vec<MapMember>,
    scales: &ViewScales,
    bands: &BandWidths,
) -> Result<Vec<CoreSplit>, ViewError> {
    let parts = split_at_largest_gaps(chain, |part| {
        let span = match (part.first(), part.last()) {
            (Some(first), Some(last)) => last.anchor.0 - first.anchor.0,
            _ => 0,
        };
        Ok(span > scales.core_cap.0)
    })?;
    let mut out = Vec::with_capacity(parts.len());
    for part in parts {
        let pieces = split_at_largest_gaps(part.clone(), |piece| {
            if !scales.width_capped || piece.len() <= 1 {
                return Ok(false);
            }
            let (lo, hi) = compute_band_hull(piece, bands)?;
            Ok(hi.0 - lo.0 > scales.max_width.0)
        })?;
        out.push((part, pieces));
    }
    Ok(out)
}

/// Splits `chain` at its largest internal gap (equal gaps → the lowest-priced one) while
/// `too_big`; a one-member part is never split; parts by first anchor.
fn split_at_largest_gaps(
    chain: Vec<MapMember>,
    mut too_big: impl FnMut(&[MapMember]) -> Result<bool, ViewError>,
) -> Result<Vec<Vec<MapMember>>, ViewError> {
    let (mut done, mut pending) = (Vec::new(), vec![chain]);
    while let Some(mut part) = pending.pop() {
        if part.is_empty() {
            continue;
        }
        if part.len() == 1 || !too_big(&part)? {
            done.push(part);
            continue;
        }
        let (mut split_at, mut widest) = (1, i64::MIN);
        for (index, pair) in part.windows(2).enumerate() {
            let gap = pair[1].anchor.0 - pair[0].anchor.0;
            if gap > widest {
                (split_at, widest) = (index + 1, gap);
            }
        }
        pending.push(part.split_off(split_at));
        pending.push(part);
    }
    done.sort_by_key(|part| part.first().map(|member| member.anchor));
    Ok(done)
}

/// Step 6: strongest first; each band keeps what no stronger band covers. Also returns the
/// members the D-48 view cap left without a view (module doc).
fn apply_overlap_cuts(
    mut drafts: Vec<Draft>,
    scales: &ViewScales,
) -> Result<(Vec<Draft>, Vec<MapMember>), ViewError> {
    let min_width = scales.min_width;
    let cap = scales.width_capped.then_some(scales.max_width);
    let mut capped_out = Vec::new();
    drafts.sort_by_key(|draft| Reverse(draft.rank));
    let mut accepted: Vec<Draft> = Vec::with_capacity(drafts.len());
    for draft in drafts {
        let pieces = compute_uncut_pieces(&draft, &accepted);
        let mut piece_members: Vec<Vec<MapMember>> = pieces.iter().map(|_| Vec::new()).collect();
        for member in draft.members {
            let inside = |lo: Px, hi: Px| lo <= member.anchor && member.anchor <= hi;
            if let Some(index) = pieces.iter().position(|piece| inside(piece.0, piece.1)) {
                piece_members[index].push(member);
                continue;
            }
            let rule = "a cut-out anchor lies in a stronger view";
            let holder = accepted.iter_mut().find(|view| inside(view.lo, view.hi));
            let holder = holder.ok_or(ViewError::Invariant { rule })?;
            holder.members.push(member);
        }
        for (piece, members) in pieces.into_iter().zip(piece_members) {
            if members.is_empty() {
                continue;
            }
            if piece.1.0 - piece.0.0 >= min_width.0 {
                let (lo, hi, rank) = (piece.0, piece.1, draft.rank);
                accepted.push(Draft {
                    lo,
                    hi,
                    members,
                    rank,
                    absorbed: 0,
                });
            } else {
                capped_out.extend(apply_absorption(&mut accepted, piece, members, cap)?);
            }
        }
    }
    accepted.sort_by_key(|draft| draft.lo);
    Ok((accepted, capped_out))
}

fn compute_uncut_pieces(draft: &Draft, accepted: &[Draft]) -> Vec<Piece> {
    let overlapping = accepted.iter().enumerate();
    let overlapping = overlapping.filter(|(_, view)| view.lo < draft.hi && draft.lo < view.hi);
    let mut cutters: Vec<(Px, Px, usize)> = overlapping
        .map(|(index, view)| (view.lo, view.hi, index))
        .collect();
    cutters.sort();
    let (mut pieces, mut cursor, mut cut_below) = (Vec::new(), draft.lo, None);
    for (lo, hi, index) in cutters {
        if lo > cursor {
            pieces.push((cursor, lo, cut_below, Some(index)));
        }
        (cursor, cut_below) = (cursor.max(hi), Some(index));
    }
    if cursor < draft.hi {
        pieces.push((cursor, draft.hi, cut_below, None));
    }
    pieces
}

/// A fragment below `min_w` joins its stronger cutter (the earlier accepted band), which grows
/// only to the absorbed anchors. Under the D-48 view cap (`cap`) a cutter that would grow past
/// it is passed over for the other cutter; the members no cutter can take are returned (no view
/// widens). Without a cap the stronger cutter always takes them (v59 arm, MapRaw).
fn apply_absorption(
    accepted: &mut [Draft],
    piece: Piece,
    members: Vec<MapMember>,
    cap: Option<Px>,
) -> Result<Vec<MapMember>, ViewError> {
    let holders = match (piece.2, piece.3) {
        (Some(below), Some(above)) if above < below => [Some((above, false)), Some((below, true))],
        (Some(below), Some(above)) => [Some((below, true)), Some((above, false))],
        (Some(below), None) => [Some((below, true)), None],
        (None, Some(above)) => [Some((above, false)), None],
        (None, None) => [None, None],
    };
    let rule = "a fragment below min_w has a stronger cutter";
    if holders[0].is_none() {
        return Err(ViewError::Invariant { rule });
    }
    let tried = if cap.is_some() { holders.len() } else { 1 };
    for (holder, holder_below) in holders.into_iter().take(tried).flatten() {
        let view = accepted
            .get_mut(holder)
            .ok_or(ViewError::Invariant { rule })?;
        let (mut lo, mut hi) = (view.lo, view.hi);
        for member in &members {
            if holder_below {
                hi = hi.max(member.anchor);
            } else {
                lo = lo.min(member.anchor);
            }
        }
        if cap.is_some_and(|cap| hi.0 - lo.0 > cap.0) {
            continue;
        }
        (view.lo, view.hi) = (lo, hi);
        view.members.extend(members);
        view.absorbed = view.absorbed.saturating_add(1);
        return Ok(Vec::new());
    }
    Ok(members)
}

/// Step 7: identity, grade · blocking, geometry.
const VIEW_SUB_TAG: &str = "crypto.v3.map.ViewSub.v1";

/// Anchors whose producer replaces the member at every window / session / period close (VP HVN,
/// period levels): the successor of such a member is a new member, so a digest of the member
/// would renumber the view at every replacement (C40-10: a 1H-window HVN view got a new id every
/// hour and its LSM state expired hourly).
fn is_rolling_anchor(anchor: &MapMember) -> bool {
    matches!(
        anchor.source,
        MemberSource::VolumeHvn
            | MemberSource::VolumePoc
            | MemberSource::PeriodHigh
            | MemberSource::PeriodLow
            | MemberSource::PeriodClose
    )
}

/// `sub_index` of a view (module rule, step 7): a persistent anchor (pivot, naked POC) → digest of
/// the member; a rolling anchor → digest of its slot `{source, tf, kind}` within the parent, so a
/// successor that joins the same first-layer zone keeps the view id (`slot = true`). `slot = false`
/// forces the member digest (the fallback when two views of one parent share a slot).
fn compute_sub_index(anchor: &MapMember, slot: bool) -> Result<u32, ContractError> {
    #[derive(serde::Serialize)]
    struct SubKey {
        source: MemberSource,
        tf: Tf,
        kind: AnchorKind,
        anchor: Option<Px>,
        formed_at: Option<Ts>,
        available_at: Option<Ts>,
    }
    let member = !(slot && is_rolling_anchor(anchor));
    let key = SubKey {
        source: anchor.source,
        tf: anchor.tf,
        kind: anchor.kind,
        anchor: member.then_some(anchor.anchor),
        formed_at: member.then_some(anchor.formed_at),
        available_at: member.then_some(anchor.available_at),
    };
    let digest = canonical_digest(VIEW_SUB_TAG, &key)?;
    let mut head = [0u8; 4];
    head.copy_from_slice(&digest.0[..4]);
    // D-70: `u32::MAX` marks an overlay view; a structure digest landing on it moves one down.
    let sub_index = u32::from_be_bytes(head);
    Ok(if sub_index == ViewId::OVERLAY_SUB_INDEX {
        sub_index - 1
    } else {
        sub_index
    })
}

fn build_view_entries(
    drafts: Vec<Draft>,
    input: &ViewInput<'_>,
    parents: &BTreeMap<LevelId, &LevelZone>,
    policy: &MapPolicy,
    core: Option<&CoreParts>,
) -> Result<Vec<ViewEntry>, ViewError> {
    let mut seen_ids: BTreeSet<ViewId> = BTreeSet::new();
    let mut entries = Vec::with_capacity(drafts.len());
    for mut draft in drafts {
        draft.members.sort_by_key(member_order_key);
        let identity = |m: &&MapMember| (Reverse(m.tf), m.formed_at, member_order_key(m));
        let rule = "a view has at least one member";
        let anchor = draft.members.iter().min_by_key(identity);
        let anchor_member = *anchor.ok_or(ViewError::Invariant { rule })?;
        let level_id = anchor_member.parent;
        let mut view_id = ViewId {
            level_id,
            sub_index: compute_sub_index(&anchor_member, true)?,
        };
        if seen_ids.contains(&view_id) {
            view_id.sub_index = compute_sub_index(&anchor_member, false)?;
        }
        if !seen_ids.insert(view_id) {
            let rule = "one sub_index per view of a parent (anchor digest)";
            return Err(ViewError::Invariant { rule });
        }
        let cluster = core.map(|core| core.read_cluster(&draft.members));
        let verdict_input = VerdictInput {
            stf: input.stf,
            decision_at: input.decision_at,
            lo: draft.lo,
            hi: draft.hi,
            members: &draft.members,
            cluster: cluster.as_deref().unwrap_or(&draft.members),
            view_parent: level_id,
            parents,
            mo1: input.mo1,
            stf_bars: input.stf_bars,
            churn_eps: input.churn_eps,
        };
        let verdict = evaluate_view_verdict(&verdict_input, policy)?;
        let relative_position = evaluate_relative_position(input.reference_px, draft.lo, draft.hi);
        let view = ZoneView::try_from(ZoneViewFields {
            view_id,
            stf: input.stf,
            lo: draft.lo,
            hi: draft.hi,
            mid: Px(draft.lo.0 + (draft.hi.0 - draft.lo.0) / 2),
            a_s_f64: input.a_s,
            grade: verdict.grade,
            blocking: verdict.blocking,
            relative_position,
        })?;
        let role_uncertain = input.role_uncertain.contains(&view_id);
        let members = draft.members;
        entries.push(ViewEntry {
            view,
            members,
            anchor_member,
            role_uncertain,
            line: None,
        });
    }
    Ok(entries)
}

/// Price above / inside / below `[lo, hi]` (ARCHITECTURE.md §2 Level 역할 불변식).
fn evaluate_relative_position(price: Px, lo: Px, hi: Px) -> RelativePosition {
    if price > hi {
        RelativePosition::Above
    } else if price < lo {
        RelativePosition::Below
    } else {
        RelativePosition::Inside
    }
}
