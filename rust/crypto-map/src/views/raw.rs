//! Ablation ⑯ "지도 원폭 + ε uncertainty" (STRATEGY D-29 대안, OBS-04 "대안(지도 원폭 + ε 불확실성
//! 항)은 절제 ⑯", EVID-00 ⑯; `map.zone_geometry = MapRaw`): card views built from the first-layer
//! zone bands at their own TF scale instead of the OBS-04 steps 3–5 sTF projection.
//!
//! Rules (arm-specific; the canon describes the arm only as "지도 원폭"):
//! - One draft per first-layer zone (parent) of the members kept by steps 1–2 (visibility, TF ≥
//!   sTF, fatigue, `level_scope`): band = that zone's revision band `[lo, hi]` (OBS-03 "1층 구역
//!   폭", measured at the zone's own TF), with no member bands, no single-link chains and no core
//!   cap. The band is the hull with its members' anchors (a member anchored outside the revision
//!   band still lies inside its view) and is widened symmetrically to `min_w` when narrower (a view
//!   below the sTF floor has no step-6 holder and no measurable touch band).
//! - Step 6 (strongest band first, cut-out anchors join the stronger band, fragments below `min_w`
//!   absorbed) and step 7 (identity, grade · blocking) are unchanged, so the views stay disjoint.
//! - Width invariant of the arm: `min_w ≤ width ≤ W_raw + k·min_w`, where `W_raw` = the widest
//!   draft band of the build (stored as `ViewScales::max_width`) and `k` = the view's absorptions.
//!   The sTF bound `core_cap + 2·member_w` does not apply: a D1 or W1 zone is wider than 2·A_s.
use std::collections::BTreeMap;

use crypto_domain::ids::LevelId;
use crypto_domain::level::LevelZone;
use crypto_domain::num::Px;

use super::{Draft, ViewError, ViewScales, compute_draft_rank};
use crate::blocking::BlockingError;
use crate::member::MapMember;

/// Raw drafts (module rules) and `W_raw`, the widest draft band.
pub(super) fn build_raw_drafts(
    members: Vec<MapMember>,
    parents: &BTreeMap<LevelId, &LevelZone>,
    scales: &ViewScales,
) -> Result<(Vec<Draft>, Px), ViewError> {
    let mut by_parent: BTreeMap<LevelId, Vec<MapMember>> = BTreeMap::new();
    for member in members {
        by_parent.entry(member.parent).or_default().push(member);
    }
    let mut drafts = Vec::with_capacity(by_parent.len());
    let mut widest = scales.min_width;
    for (level_id, part) in by_parent {
        let rule = "a card member's first-layer zone is listed";
        let zone = parents
            .get(&level_id)
            .ok_or(BlockingError::Parent { level_id, rule })?;
        let (mut lo, mut hi) = (zone.lo, zone.hi);
        for member in &part {
            (lo, hi) = (lo.min(member.anchor), hi.max(member.anchor));
        }
        let short = scales.min_width.0 - (hi.0 - lo.0);
        if short > 0 {
            lo = lo.checked_sub(Px(short / 2))?;
            hi = lo.checked_add(scales.min_width)?;
        }
        widest = widest.max(Px(hi.0 - lo.0));
        let rank = compute_draft_rank(&part);
        drafts.push(Draft {
            lo,
            hi,
            members: part,
            rank,
            absorbed: 0,
        });
    }
    drafts.sort_by_key(|draft| (draft.lo, draft.hi));
    Ok((drafts, widest))
}
