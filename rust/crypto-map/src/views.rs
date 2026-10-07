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
use std::cmp::Reverse;
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;
use crypto_domain::ids::{LevelId, ViewId, canonical_digest};
use crypto_domain::level::{EpisodeGeom, EpisodeGeomFields, LevelZone, RelativePosition};
use crypto_domain::level::{ZoneView, ZoneViewFields, is_scenario_tf};
use crypto_domain::num::{NumError, Px, Rate, Rounding, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;

use crate::blocking::{BlockingError, ExcludedMember, MemberScope, Mo1Status, VerdictInput};
use crate::blocking::{evaluate_view_verdict, select_view_members, validate_stf_bars};
use crate::member::{AnchorKind, MapMember, MemberSource};
use crate::policy::{LevelScope, MapPolicy, ZoneGeometry};

mod raw;

/// Why a view set was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ViewError {
    #[error("sTF {stf:?} is not a scenario timeframe (1H or 4H)")]
    NotScenarioTf { stf: Tf },
    #[error("A_s is not finite and > 0")]
    InvalidAtr,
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
    /// Width bound of a view without step-6 absorption: `core_cap + 2·member_w` (2·A_s at the
    /// initial values) under the sTF projection, the widest raw band of the build under MapRaw
    /// (⑯); each absorption adds < `min_width` ([`ViewScales::compute_width_bound`]).
    pub max_width: Px,
}

impl ViewScales {
    /// Width bound of a view with `absorptions` step-6 absorptions (module doc).
    pub fn compute_width_bound(&self, absorptions: usize) -> Result<Px, ViewError> {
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
    /// Visible members left out (steps 1–2), in member order.
    pub excluded: Vec<ExcludedMember>,
}

impl ViewSet {
    pub fn read_view(&self, view_id: ViewId) -> Option<&ViewEntry> {
        self.views
            .iter()
            .find(|entry| entry.view.view_id == view_id)
    }

    /// OBS-04 "불변": no overlap, `min_w ≤ width ≤ max_width + (members − 1)·min_w` (module doc),
    /// members visible at `T`, TF ≥ sTF and anchored inside their view.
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
    let (members, excluded) = select_view_members(&scope, policy)?;
    let mut scales = scales;
    let drafts = match policy.zone_geometry {
        ZoneGeometry::StfProjection => build_drafts(members, &scales)?,
        ZoneGeometry::MapRaw => {
            let (drafts, widest) = raw::build_raw_drafts(members, &parents, &scales)?;
            scales.max_width = widest;
            drafts
        }
    };
    let drafts = apply_overlap_cuts(drafts, scales.min_width)?;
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
        views: build_view_entries(drafts, input, &parents, policy)?,
        excluded,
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
    Ok(ViewScales {
        member_w,
        center_half_w: Px::from_stat(scaled(p.member_w) / 2.0, Rounding::Ceil)?,
        link: Px::from_stat(scaled(p.link), Rounding::Floor)?,
        core_cap,
        min_width: Px::from_stat(scaled(p.min_width), Rounding::Ceil)?,
        max_width: core_cap.checked_add(member_w)?.checked_add(member_w)?,
    })
}

/// Step 5 band of one member: HIGH `[p − w_m, p]`, LOW `[p, p + w_m]`, CENTER `[p ∓ w_m/2]`.
pub fn compute_member_band(member: &MapMember, scales: &ViewScales) -> Result<(Px, Px), NumError> {
    let (p, w, half) = (member.anchor, scales.member_w, scales.center_half_w);
    Ok(match member.kind {
        AnchorKind::High => (p.checked_sub(w)?, p),
        AnchorKind::Low => (p, p.checked_add(w)?),
        AnchorKind::Center => (p.checked_sub(half)?, p.checked_add(half)?),
    })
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

/// Steps 3–5: single-link chains on ascending anchors (gap ≤ link), core cap, band hull.
fn build_drafts(members: Vec<MapMember>, scales: &ViewScales) -> Result<Vec<Draft>, ViewError> {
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
    for part in chains
        .into_iter()
        .flat_map(|chain| apply_core_cap(chain, scales))
    {
        let (mut lo, mut hi) = (Px(i64::MAX), Px(i64::MIN));
        for member in &part {
            let (band_lo, band_hi) = compute_member_band(member, scales)?;
            (lo, hi) = (lo.min(band_lo), hi.max(band_hi));
        }
        let rank = compute_draft_rank(&part);
        drafts.push(Draft {
            lo,
            hi,
            members: part,
            rank,
            absorbed: 0,
        });
    }
    Ok(drafts)
}

/// Step 4: split at the largest internal gap while the anchor span exceeds `core_cap`.
fn apply_core_cap(chain: Vec<MapMember>, scales: &ViewScales) -> Vec<Vec<MapMember>> {
    let (mut done, mut pending) = (Vec::new(), vec![chain]);
    while let Some(mut part) = pending.pop() {
        let span = match (part.first(), part.last()) {
            (Some(first), Some(last)) => last.anchor.0 - first.anchor.0,
            _ => continue,
        };
        if span <= scales.core_cap.0 {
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
    done
}

/// Step 6: strongest first; each band keeps what no stronger band covers.
fn apply_overlap_cuts(mut drafts: Vec<Draft>, min_width: Px) -> Result<Vec<Draft>, ViewError> {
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
                apply_absorption(&mut accepted, piece, members)?;
            }
        }
    }
    accepted.sort_by_key(|draft| draft.lo);
    Ok(accepted)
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
/// only to the absorbed anchors.
fn apply_absorption(
    accepted: &mut [Draft],
    piece: Piece,
    members: Vec<MapMember>,
) -> Result<(), ViewError> {
    let (holder, holder_below) = match (piece.2, piece.3) {
        (Some(below), Some(above)) if above < below => (above, false),
        (Some(below), _) => (below, true),
        (None, Some(above)) => (above, false),
        (None, None) => (usize::MAX, false),
    };
    let rule = "a fragment below min_w has a stronger cutter";
    let view = accepted
        .get_mut(holder)
        .ok_or(ViewError::Invariant { rule })?;
    for member in &members {
        if holder_below {
            view.hi = view.hi.max(member.anchor);
        } else {
            view.lo = view.lo.min(member.anchor);
        }
    }
    view.members.extend(members);
    view.absorbed = view.absorbed.saturating_add(1);
    Ok(())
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
    Ok(u32::from_be_bytes(head))
}

fn build_view_entries(
    drafts: Vec<Draft>,
    input: &ViewInput<'_>,
    parents: &BTreeMap<LevelId, &LevelZone>,
    policy: &MapPolicy,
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
        let verdict_input = VerdictInput {
            stf: input.stf,
            decision_at: input.decision_at,
            lo: draft.lo,
            hi: draft.hi,
            members: &draft.members,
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
