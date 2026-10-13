//! View strength summary for readers (STRATEGY D-48 "강도 노출", engine v60): which timeframes and
//! producers hold a view and how often its first-layer zones were touched and reacted. A function
//! of the view's members and the zones the caller supplies; never an input to grade or blocking.
//! D-66 (engine v61): a card pins [`ViewEntry::read_anchor_strength`] at creation and the entry
//! score reads it as a small feature — display and score only, never a gate (D-48).
use std::collections::BTreeSet;

use crypto_domain::ids::LevelId;
use crypto_domain::level::LevelZone;
use crypto_domain::scenario::AnchorStrength;
use crypto_domain::time::Tf;

use super::ViewEntry;
use crate::member::MemberSource;

/// Reader summary of one view (desk, reports; D-48 "강도 노출"): which timeframes and producers
/// hold it and how often its first-layer zones were touched and reacted. A deterministic function
/// of the view's members and the zones the caller supplies; it never feeds grade, blocking or any
/// trading decision. Counts compare, they are not summed into one score (OBS-04 강도).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, serde::Serialize)]
pub struct ViewStrength {
    /// Highest member TF; `None` only for a view without members (a built view always has one).
    pub top_tf: Option<Tf>,
    /// Members per map timeframe (views hold no member below the sTF, so no 5m · 1m count; 15m
    /// members exist only on a 15m card, D-50).
    pub mo1: u32,
    pub w1: u32,
    pub d1: u32,
    pub h4: u32,
    pub h1: u32,
    /// Not serialized at 0, so a 1H · 4H reader line is unchanged.
    #[serde(skip_serializing_if = "is_zero")]
    pub m15: u32,
    /// Confirmed swing pivots (OBS-03 #1).
    pub swing_pivots: u32,
    /// Previous-period high / low / close levels (OBS-03 #3).
    pub period_levels: u32,
    /// Volume-profile HVN / POC and naked POC members (OBS-03 #2 · #4).
    pub volume_nodes: u32,
    /// Distinct first-layer zones of the members, and how many of them the caller supplied.
    pub parents: u32,
    pub parents_read: u32,
    /// Touches, reactions and held reactions recorded on the zones read.
    pub touches: u32,
    pub reactions: u32,
    pub held_reactions: u32,
}

fn is_zero(count: &u32) -> bool {
    *count == 0
}

fn count_u32(count: usize) -> u32 {
    u32::try_from(count).unwrap_or(u32::MAX)
}

impl ViewEntry {
    /// D-66 (engine v61): the facts a card pins at creation — highest member TF, members and
    /// swing-pivot members; `None` for a view without members.
    pub fn read_anchor_strength(&self) -> Option<AnchorStrength> {
        let strength = self.compute_strength(|_| None);
        Some(AnchorStrength {
            top_tf: strength.top_tf?,
            members: count_u32(self.members.len()),
            swing_members: strength.swing_pivots,
        })
    }

    /// [`ViewStrength`] of this view. `read_parent` returns the first-layer zone in force for a
    /// member's parent id (e.g. `PitFacts::zone(id)` → `revision_at(T)` for whole-history touches
    /// and reactions, or the card-scoped parents a build used), `None` when the caller has none —
    /// that parent then adds no touch or reaction (`parents_read` tells how many were read).
    pub fn compute_strength<'z>(
        &self,
        read_parent: impl Fn(LevelId) -> Option<&'z LevelZone>,
    ) -> ViewStrength {
        let mut strength = ViewStrength::default();
        let mut parents = BTreeSet::new();
        for member in &self.members {
            // D-70: an overlay member is an indicator line, not structure; an overlay view has
            // no structure strength (its card pins none, D-66 `strength` reads 0).
            if member.source == MemberSource::IndicatorLine {
                continue;
            }
            strength.top_tf = strength.top_tf.max(Some(member.tf));
            let slot = match member.tf {
                Tf::MO1 => Some(&mut strength.mo1),
                Tf::W1 => Some(&mut strength.w1),
                Tf::D1 => Some(&mut strength.d1),
                Tf::H4 => Some(&mut strength.h4),
                Tf::H1 => Some(&mut strength.h1),
                Tf::M15 => Some(&mut strength.m15),
                Tf::M5 | Tf::M1 => None,
            };
            if let Some(slot) = slot {
                *slot = slot.saturating_add(1);
            }
            let kind = match member.source {
                MemberSource::SwingPivot => &mut strength.swing_pivots,
                MemberSource::PeriodHigh | MemberSource::PeriodLow | MemberSource::PeriodClose => {
                    &mut strength.period_levels
                }
                MemberSource::VolumeHvn | MemberSource::VolumePoc | MemberSource::NakedPoc => {
                    &mut strength.volume_nodes
                }
                MemberSource::IndicatorLine => continue,
            };
            *kind = kind.saturating_add(1);
            parents.insert(member.parent);
        }
        strength.parents = count_u32(parents.len());
        for zone in parents.into_iter().filter_map(read_parent) {
            let held = zone
                .reactions
                .iter()
                .filter(|reaction| reaction.held)
                .count();
            let s = &mut strength;
            s.parents_read = s.parents_read.saturating_add(1);
            s.touches = s.touches.saturating_add(count_u32(zone.touches.len()));
            s.reactions = s.reactions.saturating_add(count_u32(zone.reactions.len()));
            s.held_reactions = s.held_reactions.saturating_add(count_u32(held));
        }
        strength
    }
}
