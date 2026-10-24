//! D-58 ② broken-level ban (STRATEGY D-58 · SC-CORE 재진입, replacing "쿨다운 없음"): after a
//! campaign closes at a net loss through EMERGENCY, THESIS, STRUCTURE_STOP or SCOUT_UNCONFIRMED,
//! `(symbol, parent level_id, side)` is banned for new campaigns. The ban clears when the same
//! level is approached or touched from the side opposite the losing card's approach `a`
//! (polarity flip re-confirmed, Osler 2000) or when the level expires. Owned by `DecisionState`,
//! part of its checkpoint, bounded by `entry.level_ban_cap` (oldest evicted).
//!
//! Decisions (canon silent):
//! - "Loss" = net realized `realized − fees − funding < 0` of the closed campaign (a gross win
//!   eaten by costs still bans: the level did not pay).
//! - The ban is keyed by the parent `level_id` (`ViewId::level_id`), so a re-keyed sub-view of
//!   the same level stays banned.
//! - Eviction at the cap removes the oldest ban (`banned_at`, then key order).
//! - TRAIL_STOP (D-62) and every take-profit / checkpoint / kill exit never ban
//!   ([`is_banning_exit`] is an allowlist).
use std::collections::BTreeMap;

use crypto_domain::campaign::ExitReason;
use crypto_domain::ids::{CampaignId, LevelId};
use crypto_domain::level::ApproachSide;
use crypto_domain::num::{Money, Rate, Rounding, Ts};
use crypto_domain::scenario::{ScenarioCard, ZoneBand};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_scenario::trigger::SideSlotPolicy;
use serde::{Deserialize, Serialize};

/// `(symbol, parent level_id, side)` of a banned re-entry.
pub type LevelBanKey = (Symbol, LevelId, Side);

/// One ban: the losing card's approach side and when the ban began.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LevelBan {
    /// Approach side `a` of the losing card; an approach or touch from the other side clears it.
    pub approach: ApproachSide,
    pub banned_at: Ts,
    /// The campaign whose close set the ban (evidence).
    pub campaign_id: CampaignId,
    /// Lane (sTF) of that campaign: only this lane's LEVEL_EXPIRE clears the ban. `None` = a ban
    /// from before the field, cleared by any lane's expiry.
    #[serde(default)]
    pub stf: Option<Tf>,
}

/// The ban set of the decision state (module doc).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct LevelBanBook {
    bans: BTreeMap<LevelBanKey, LevelBan>,
}

/// D-58 ②: the exit reasons whose loss bans the level (allowlist).
pub fn is_banning_exit(reason: ExitReason) -> bool {
    matches!(
        reason,
        ExitReason::Emergency
            | ExitReason::Thesis(_)
            | ExitReason::StructureStop
            | ExitReason::ScoutUnconfirmed
    )
}

impl LevelBanBook {
    pub fn is_empty(&self) -> bool {
        self.bans.is_empty()
    }

    pub fn len(&self) -> usize {
        self.bans.len()
    }

    pub fn is_banned(&self, key: &LevelBanKey) -> bool {
        self.bans.contains_key(key)
    }

    /// Bans `key` (a later ban of the same key replaces the earlier one), then evicts the oldest
    /// bans while more than `cap` remain.
    pub fn record_ban(&mut self, key: LevelBanKey, ban: LevelBan, cap: usize) {
        self.bans.insert(key, ban);
        while self.bans.len() > cap {
            let Some(oldest) = self
                .bans
                .iter()
                .min_by_key(|(key, ban)| (ban.banned_at, **key))
                .map(|(key, _)| *key)
            else {
                break;
            };
            self.bans.remove(&oldest);
        }
    }

    /// Clears the bans of `(symbol, level_id)` (both sides) whose approach differs from the one
    /// now seen: the polarity flip is re-confirmed, whichever lane saw it.
    pub fn clear_level(&mut self, symbol: Symbol, level_id: LevelId, approach: ApproachSide) {
        self.bans.retain(|(s, level, _), ban| {
            *s != symbol || *level != level_id || approach == ban.approach
        });
    }

    /// Clears the bans of `(symbol, level_id)` (both sides) on the level's expiry in the `stf`
    /// lane: the bans set by a campaign of that lane, and bans without a lane. Another lane's view
    /// of the level vanishing (lookback, width split, drift) leaves the level banned (2026-10-14
    /// pre-shadow review E-7).
    pub fn clear_level_expired(&mut self, symbol: Symbol, level_id: LevelId, stf: Tf) {
        self.bans.retain(|(s, level, _), ban| {
            *s != symbol || *level != level_id || ban.stf.is_some_and(|lane| lane != stf)
        });
    }

    /// Checkpoint form, in key order.
    pub fn capture_snapshot(&self) -> Vec<(LevelBanKey, LevelBan)> {
        self.bans.iter().map(|(key, ban)| (*key, *ban)).collect()
    }

    /// Restores a checkpointed set: keys strictly ordered, at most `cap` entries, no ban after
    /// the cut `at`.
    pub fn restore_snapshot_checked(
        entries: Vec<(LevelBanKey, LevelBan)>,
        cap: usize,
        at: Ts,
    ) -> Result<LevelBanBook, &'static str> {
        if !entries.windows(2).all(|w| w[0].0 < w[1].0) {
            return Err("level bans unordered or duplicated");
        }
        if entries.len() > cap || entries.iter().any(|(_, ban)| ban.banned_at > at) {
            return Err("level bans above the cap or after the cut");
        }
        Ok(LevelBanBook {
            bans: entries.into_iter().collect(),
        })
    }
}

/// ⑦ → ⑨ hand-off of one symbol whose book stepped (D-58 ②, `entry.broken_level_ban` on): first
/// clears the bans this step's LevelEvents lift — `LEVEL_APPROACH` / `TOUCH` of a banned level
/// from the side opposite the ban (the track's approach `a` now), `LEVEL_EXPIRE` of the level —
/// then bans the level of every closed campaign the book reads now for the first time
/// (`closure_reported` still false) that closed at a net loss through a banning exit. Clearing
/// first keeps a ban set in this hand-off until a later event lifts it.
pub(crate) fn update_level_bans(
    state: &mut crate::kernel::state::DecisionState,
    policy: &crypto_scenario::trigger::EntryPolicy,
    lane: &crate::kernel::symbol::SymbolLane<'_>,
    out: &crate::kernel::symbol::SymbolStepOut,
    views: &BTreeMap<Symbol, Vec<crypto_domain::campaign::CampaignView>>,
    at: Ts,
) -> Result<(), crate::kernel::KernelError> {
    use crypto_domain::level::LevelEventKind as K;
    let symbol = lane.symbol();
    let lanes = lane.lanes();
    for event in &out.events {
        let level_id = event.view_id.level_id;
        match event.kind {
            K::LevelExpire => state
                .level_bans
                .clear_level_expired(symbol, level_id, event.stf),
            K::LevelApproach | K::Touch => {
                let approach = lanes
                    .iter()
                    .find(|l| l.stf == event.stf)
                    .and_then(|l| l.lsm.read_track(event.view_id))
                    .map(|track| track.state.a);
                if let Some(approach) = approach {
                    state.level_bans.clear_level(symbol, level_id, approach);
                }
            }
            _ => {}
        }
    }
    record_closed_level_bans(state, policy, symbol, views, at)
}

/// The recording half of [`update_level_bans`]: bans the level of every closed campaign of
/// `symbol` in `views` whose closure the book has not read yet, when it closed at a net loss
/// through a banning exit.
pub fn record_closed_level_bans(
    state: &mut crate::kernel::state::DecisionState,
    policy: &crypto_scenario::trigger::EntryPolicy,
    symbol: Symbol,
    views: &BTreeMap<Symbol, Vec<crypto_domain::campaign::CampaignView>>,
    at: Ts,
) -> Result<(), crate::kernel::KernelError> {
    let error =
        |e: crypto_domain::num::NumError| crate::kernel::KernelError::Campaign(e.to_string());
    let cap = usize::try_from(policy.level_ban_cap).unwrap_or(usize::MAX);
    for view in views.get(&symbol).into_iter().flatten() {
        let Some(campaign) = state.campaigns.get(&view.campaign_id) else {
            continue;
        };
        let Some(reason) = campaign.closed else {
            continue;
        };
        if campaign.closure_reported || !is_banning_exit(reason) {
            continue;
        }
        let net = campaign
            .ledger
            .realized()
            .map_err(error)?
            .checked_sub(campaign.ledger.fees_paid())
            .map_err(error)?
            .checked_sub(campaign.ledger.funding_paid().map_err(error)?)
            .map_err(error)?;
        if net.0 >= 0 {
            continue;
        }
        let key = (campaign.symbol, campaign.entry_view.level_id, campaign.side);
        let ban = LevelBan {
            approach: campaign.card.kind.approach_side(),
            banned_at: at,
            campaign_id: campaign.campaign_id,
            stf: Some(campaign.stf),
        };
        state.level_bans.record_ban(key, ban, cap);
    }
    Ok(())
}

/// D-58 ① · D-86 ①: a campaign of the `(symbol, side)` has filled.
pub const SYMBOL_SIDE_OPEN: &str = "SYMBOL_SIDE_OPEN";
/// D-86 ②: `entry.side_slot.max_unfilled` campaigns with no fill already wait.
pub const SIDE_UNFILLED_CAP: &str = "SIDE_UNFILLED_CAP";
/// D-86 ③: the waiting campaigns' `R0_plan` sum with the new one exceeds the side cap.
pub const SIDE_PENDING_RISK_CAP: &str = "SIDE_PENDING_RISK_CAP";
/// D-86 ④: the new card's zone overlaps a waiting sibling's.
pub const SIDE_ZONE_OVERLAP: &str = "SIDE_ZONE_OVERLAP";
/// D-86 ⑥: a waiting sibling's working leg is cancelled because the side's joint position with it
/// would liquidate before its outermost emergency line (`campaign::siblings`).
pub const SIBLING_LIQ_INFEASIBLE: &str = "SIBLING_LIQ_INFEASIBLE";
/// D-58 ②.
pub const LEVEL_BANNED: &str = "LEVEL_BANNED";

/// A risk-increasing BUILD stage of a campaign not opened yet (D-58 ② · D-86).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NewCampaign {
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub side: Side,
    /// Parent `level_id` of the card's view.
    pub level_id: LevelId,
    /// The card's fixed zone ([`read_card_zone`]).
    pub zone: ZoneBand,
    /// The campaign's `R0_plan` once sized (approval); `None` before sizing (the trigger-stage
    /// check), when D-86 ③ is not evaluated.
    pub r0_plan: Option<Money>,
}

/// A NEW campaign approved earlier in the same step (D-86 accumulation per `(symbol, side)`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SideClaim {
    pub r0_plan: Money,
    pub zone: ZoneBand,
}

/// This step's approved NEW campaigns per `(symbol, side)`, keyed by campaign (several legs of
/// one campaign claim once).
pub type SideClaims = BTreeMap<(Symbol, Side), BTreeMap<CampaignId, SideClaim>>;

/// D-86 ④ / D-60 ①: the card's fixed zone — the TOUCH-frozen geometry, else the anchor zone at
/// creation (the zone the entry score reads, `entry::package`); never a current-view re-lookup.
pub fn read_card_zone(card: &ScenarioCard) -> ZoneBand {
    card.pinned_geometry
        .map_or(card.anchor_zone, |geometry| ZoneBand {
            lo: geometry.lo,
            hi: geometry.hi,
        })
}

/// D-86 ③ cap in money: `max_pending_risk_r × risk.r_fraction × Equity_snapshot` (floor).
pub fn compute_pending_risk_cap(
    slot: &SideSlotPolicy,
    equity: Money,
    r_fraction: Rate,
) -> Result<Money, crypto_domain::num::NumError> {
    equity
        .mul_rate(r_fraction, Rounding::Floor)?
        .mul_rate(slot.max_pending_risk_r, Rounding::Floor)
}

fn is_zone_overlapping(a: ZoneBand, b: ZoneBand) -> bool {
    a.lo <= b.hi && b.lo <= a.hi
}

/// D-86 (replacing D-58 ①) and D-58 ② at entry for a NEW campaign (no campaign of its card yet);
/// a stage, ladder leg or PYRAMID of an existing campaign is never refused here. In order:
/// ① an open campaign of the `(symbol, side)` has filled (`opened_at` or inventory) →
/// `SYMBOL_SIDE_OPEN` — invariant, whatever `entry.side_slot` (the v59 arm included);
/// with `entry.side_slot` on:
/// the waiting siblings = the open campaigns of the `(symbol, side)` with no fill plus the NEW
/// campaigns `claimed` earlier in this step (each campaign once);
/// ② siblings + this one above `max_unfilled` → `SIDE_UNFILLED_CAP`;
/// ③ with `new.r0_plan` and `pending_risk_cap` known, the siblings' `R0_plan` sum + this one above
/// the cap → `SIDE_PENDING_RISK_CAP`;
/// ④ `zone_disjoint` and the zone overlaps a sibling's ([`read_card_zone`]) → `SIDE_ZONE_OVERLAP`.
/// Then the parent level banned for that side → `LEVEL_BANNED`.
pub fn assess_new_campaign(
    state: &crate::kernel::state::DecisionState,
    policy: &crypto_scenario::trigger::EntryPolicy,
    new: NewCampaign,
    claimed: &SideClaims,
    pending_risk_cap: Option<Money>,
) -> Option<&'static str> {
    if state.campaigns.contains_key(&new.campaign_id) {
        return None;
    }
    let same_side = || {
        state
            .campaigns
            .values()
            .filter(|c| c.is_open() && c.symbol == new.symbol && c.side == new.side)
    };
    if same_side().any(|c| c.opened_at.is_some() || c.inventory().0 > 0) {
        return Some(SYMBOL_SIDE_OPEN);
    }
    if let Some(slot) = policy.side_slot {
        let mut siblings: BTreeMap<CampaignId, SideClaim> = same_side()
            .map(|c| {
                let claim = SideClaim {
                    r0_plan: c.r0_plan,
                    zone: read_card_zone(&c.card),
                };
                (c.campaign_id, claim)
            })
            .collect();
        for (id, claim) in claimed.get(&(new.symbol, new.side)).into_iter().flatten() {
            siblings.entry(*id).or_insert(*claim);
        }
        siblings.remove(&new.campaign_id);
        let waiting = u32::try_from(siblings.len()).unwrap_or(u32::MAX);
        if waiting >= slot.max_unfilled {
            return Some(SIDE_UNFILLED_CAP);
        }
        if let (Some(r0_plan), Some(cap)) = (new.r0_plan, pending_risk_cap) {
            let total = siblings
                .values()
                .try_fold(r0_plan, |sum, claim| sum.checked_add(claim.r0_plan).ok());
            if total.is_none_or(|total| total > cap) {
                return Some(SIDE_PENDING_RISK_CAP);
            }
        }
        if slot.zone_disjoint
            && siblings
                .values()
                .any(|claim| is_zone_overlapping(claim.zone, new.zone))
        {
            return Some(SIDE_ZONE_OVERLAP);
        }
    }
    let key = (new.symbol, new.level_id, new.side);
    if policy.broken_level_ban && state.level_bans.is_banned(&key) {
        return Some(LEVEL_BANNED);
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::campaign::{CheckpointOutcome, ThesisDeath};

    fn ban(approach: ApproachSide, at: i64, campaign: u64) -> LevelBan {
        LevelBan {
            approach,
            banned_at: Ts(at),
            campaign_id: CampaignId(campaign),
            stf: None,
        }
    }

    const SOL_SHORT: LevelBanKey = (Symbol::SOL, LevelId(7), Side::Short);

    /// The allowlist: EMERGENCY · THESIS · STRUCTURE_STOP · SCOUT_UNCONFIRMED ban; take-profit,
    /// checkpoint and kill exits do not.
    #[test]
    fn only_the_d58_exit_reasons_ban() {
        assert!(is_banning_exit(ExitReason::Emergency));
        assert!(is_banning_exit(ExitReason::StructureStop));
        assert!(is_banning_exit(ExitReason::ScoutUnconfirmed));
        assert!(is_banning_exit(ExitReason::Thesis(ThesisDeath::BreakFail)));
        assert!(!is_banning_exit(ExitReason::TacticalTp));
        assert!(!is_banning_exit(ExitReason::KillFlatten));
        assert!(!is_banning_exit(ExitReason::Checkpoint(
            CheckpointOutcome::Exit
        )));
    }

    /// Same-side approaches keep the ban; an approach from the other side or the level's expiry
    /// lifts it; another level or symbol is untouched.
    #[test]
    fn ban_clears_on_the_opposite_approach_or_expiry() {
        let mut book = LevelBanBook::default();
        book.record_ban(SOL_SHORT, ban(ApproachSide::Below, 10, 1), 8);
        let other = (Symbol::SOL, LevelId(8), Side::Short);
        book.record_ban(other, ban(ApproachSide::Below, 11, 2), 8);
        book.clear_level(Symbol::SOL, LevelId(7), ApproachSide::Below);
        assert!(book.is_banned(&SOL_SHORT));
        book.clear_level(Symbol::XRP, LevelId(7), ApproachSide::Above);
        assert!(book.is_banned(&SOL_SHORT));
        book.clear_level(Symbol::SOL, LevelId(7), ApproachSide::Above);
        assert!(!book.is_banned(&SOL_SHORT));
        assert!(book.is_banned(&other));
        book.clear_level_expired(Symbol::SOL, LevelId(8), Tf::H1);
        assert!(book.is_empty());
    }

    /// E-7: a ban set by a 1H campaign survives the level's expiry in the 15m and 4H lanes and
    /// clears on the 1H lane's expiry.
    #[test]
    fn ban_clears_only_on_the_expiry_of_its_own_lane() {
        let mut book = LevelBanBook::default();
        let mut h1 = ban(ApproachSide::Below, 10, 1);
        h1.stf = Some(Tf::H1);
        book.record_ban(SOL_SHORT, h1, 8);
        book.clear_level_expired(Symbol::SOL, LevelId(7), Tf::M15);
        book.clear_level_expired(Symbol::SOL, LevelId(7), Tf::H4);
        assert!(book.is_banned(&SOL_SHORT));
        book.clear_level_expired(Symbol::SOL, LevelId(7), Tf::H1);
        assert!(!book.is_banned(&SOL_SHORT));
    }

    /// The cap evicts the oldest ban; the checkpoint form restores equal and a snapshot above the
    /// cap, unordered or after the cut is refused.
    #[test]
    fn cap_evicts_the_oldest_and_the_snapshot_round_trips() {
        let mut book = LevelBanBook::default();
        for (level, at) in [(1, 30), (2, 10), (3, 20)] {
            book.record_ban(
                (Symbol::BTC, LevelId(level), Side::Long),
                ban(ApproachSide::Above, at, level),
                2,
            );
        }
        assert_eq!(book.len(), 2);
        assert!(!book.is_banned(&(Symbol::BTC, LevelId(2), Side::Long)));
        let snapshot = book.capture_snapshot();
        assert_eq!(
            LevelBanBook::restore_snapshot_checked(snapshot.clone(), 2, Ts(30)),
            Ok(book.clone())
        );
        assert!(LevelBanBook::restore_snapshot_checked(snapshot.clone(), 1, Ts(30)).is_err());
        assert!(LevelBanBook::restore_snapshot_checked(snapshot.clone(), 2, Ts(29)).is_err());
        let mut reversed = snapshot;
        reversed.reverse();
        assert!(LevelBanBook::restore_snapshot_checked(reversed, 2, Ts(30)).is_err());
    }
}
