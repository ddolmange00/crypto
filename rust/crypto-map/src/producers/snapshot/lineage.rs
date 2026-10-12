//! Exact first-layer revisions; historical strength and reactions retain all bits.
use super::require;
use crate::producers::{HeldFacts, MemberReaction, ProducerError, ZoneLineage, ZoneRevision};
use crypto_domain::ids::{LevelId, Revision};
use crypto_domain::level::{
    Grade, LevelProducer, LevelZone, LevelZoneFields, ReactionRecord, Strength, StructuralRole,
    TouchRecord,
};
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use serde::{Deserialize, Serialize};

mod artifact;
mod prefix;
use prefix::PrefixDelta;

#[cfg(test)]
mod tests;

const PREFIX_ENCODING_VERSION: u32 = 2;
/// Retained contiguous suffix; the first record carries its original absolute revision number.
const SUFFIX_ENCODING_VERSION: u32 = 3;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ReactionSnapshot {
    at: Ts,
    #[serde(with = "super::exact_float")]
    magnitude: f64,
    held: bool,
}
impl ReactionSnapshot {
    fn capture(r: &ReactionRecord) -> Self {
        Self {
            at: r.at,
            magnitude: r.magnitude_f64,
            held: r.held,
        }
    }
    fn restore(self, at: Ts) -> Result<ReactionRecord, ProducerError> {
        require(
            self.at <= at && self.magnitude.is_finite() && self.magnitude >= 0.0,
            "snapshot reaction time/statistic differs",
        )?;
        Ok(ReactionRecord {
            at: self.at,
            magnitude_f64: self.magnitude,
            held: self.held,
        })
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct MemberReactionSnapshot {
    tf: Tf,
    kind: crate::member::AnchorKind,
    anchor: Px,
    formed_at: Ts,
    reaction: ReactionSnapshot,
}
impl MemberReactionSnapshot {
    fn capture(m: &MemberReaction) -> Self {
        Self {
            tf: m.tf,
            kind: m.kind,
            anchor: m.anchor,
            formed_at: m.formed_at,
            reaction: ReactionSnapshot::capture(&m.reaction),
        }
    }
    fn restore(self, at: Ts) -> Result<MemberReaction, ProducerError> {
        require(
            crate::producers::PIVOT_TFS.contains(&self.tf)
                && self.anchor.0 > 0
                && self.formed_at <= self.reaction.at,
            "snapshot member reaction identity/time differs",
        )?;
        Ok(MemberReaction {
            tf: self.tf,
            kind: self.kind,
            anchor: self.anchor,
            formed_at: self.formed_at,
            reaction: self.reaction.restore(at)?,
        })
    }
}

fn same_reaction(a: &ReactionRecord, b: &ReactionRecord) -> bool {
    a.at == b.at && a.magnitude_f64.to_bits() == b.magnitude_f64.to_bits() && a.held == b.held
}

fn same_member_reaction(a: &MemberReaction, b: &MemberReaction) -> bool {
    (a.tf, a.kind, a.anchor, a.formed_at) == (b.tf, b.kind, b.anchor, b.formed_at)
        && same_reaction(&a.reaction, &b.reaction)
}
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RevisionSnapshot {
    level_id: LevelId,
    revision: Revision,
    symbol: Symbol,
    producer: LevelProducer,
    tf: Tf,
    lo: Px,
    hi: Px,
    mid: Px,
    formed_at: Ts,
    confirmed_at: Ts,
    available_at: Ts,
    touches: PrefixDelta<TouchRecord>,
    reactions: PrefixDelta<ReactionSnapshot>,
    role: StructuralRole,
    #[serde(with = "super::exact_float")]
    reaction_x_hold: f64,
    touch_fatigue: u32,
    recency: Ts,
    blocking: bool,
    grade: Grade,
    member_reactions: PrefixDelta<MemberReactionSnapshot>,
    held: Option<HeldFacts>,
    dissolved: bool,
}
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct LineageSnapshot {
    encoding: u32,
    pub level_id: LevelId,
    pub producer: LevelProducer,
    pub revisions: Vec<RevisionSnapshot>,
}

impl LineageSnapshot {
    pub fn has_complete_revision_history(&self) -> bool {
        self.encoding == PREFIX_ENCODING_VERSION
    }

    pub fn capture(l: &ZoneLineage) -> Self {
        Self {
            encoding: if l.revisions.first().is_some_and(|r| r.zone.revision.0 != 0) {
                SUFFIX_ENCODING_VERSION
            } else {
                PREFIX_ENCODING_VERSION
            },
            level_id: l.level_id,
            producer: l.producer,
            revisions: l
                .revisions
                .iter()
                .enumerate()
                .map(|(index, r)| {
                    let z = &r.zone;
                    let previous = index.checked_sub(1).map(|i| &l.revisions[i]);
                    RevisionSnapshot {
                        level_id: z.level_id,
                        revision: z.revision,
                        symbol: z.symbol,
                        producer: z.producer,
                        tf: z.tf,
                        lo: z.lo,
                        hi: z.hi,
                        mid: z.mid,
                        formed_at: z.formed_at,
                        confirmed_at: z.confirmed_at,
                        available_at: z.available_at,
                        touches: PrefixDelta::capture(
                            previous.map_or(&[], |r| r.zone.touches.as_slice()),
                            &z.touches,
                            |a, b| a == b,
                            |t| *t,
                        ),
                        reactions: PrefixDelta::capture(
                            previous.map_or(&[], |r| r.zone.reactions.as_slice()),
                            &z.reactions,
                            same_reaction,
                            ReactionSnapshot::capture,
                        ),
                        role: z.structural_role,
                        reaction_x_hold: z.strength.reaction_x_hold_f64,
                        touch_fatigue: z.strength.touch_fatigue,
                        recency: z.strength.recency,
                        blocking: z.blocking,
                        grade: z.grade,
                        member_reactions: PrefixDelta::capture(
                            previous.map_or(&[], |r| r.member_reactions.as_slice()),
                            &r.member_reactions,
                            same_member_reaction,
                            MemberReactionSnapshot::capture,
                        ),
                        held: r.held,
                        dissolved: r.dissolved,
                    }
                })
                .collect(),
        }
    }
    pub fn allocation_count(&self) -> Option<usize> {
        if ![PREFIX_ENCODING_VERSION, SUFFIX_ENCODING_VERSION].contains(&self.encoding) {
            return None;
        }
        let mut previous = [0; 3];
        let mut total = self.revisions.len();
        for r in &self.revisions {
            previous = [
                r.touches.expanded_len(previous[0])?,
                r.reactions.expanded_len(previous[1])?,
                r.member_reactions.expanded_len(previous[2])?,
            ];
            for count in previous {
                total = total.checked_add(count)?;
            }
        }
        Some(total)
    }
    pub fn restore(self, symbol: Symbol, at: Ts) -> Result<ZoneLineage, ProducerError> {
        require(
            [PREFIX_ENCODING_VERSION, SUFFIX_ENCODING_VERSION].contains(&self.encoding)
                && !self.revisions.is_empty()
                && self.allocation_count().is_some(),
            "snapshot lineage encoding/revision/prefix differs",
        )?;
        let first = self
            .revisions
            .first()
            .ok_or(ProducerError::Book {
                rule: "snapshot lineage has no retained revision",
            })?
            .revision
            .0;
        require(
            (self.encoding == PREFIX_ENCODING_VERSION && first == 0)
                || (self.encoding == SUFFIX_ENCODING_VERSION && first > 0),
            "snapshot lineage retained origin differs from encoding",
        )?;
        let mut revisions: Vec<ZoneRevision> = Vec::with_capacity(self.revisions.len());
        let mut previous: Option<(Ts, bool)> = None;
        for (i, r) in self.revisions.into_iter().enumerate() {
            require(
                r.level_id == self.level_id
                    && r.producer == self.producer
                    && r.symbol == symbol
                    && first.checked_add(i as u64) == Some(r.revision.0)
                    && r.available_at <= at
                    && previous.is_none_or(|(last, dissolved)| last < r.available_at && !dissolved),
                "snapshot lineage identity/revision/PIT differs",
            )?;
            let prior = revisions.last();
            let touches = r
                .touches
                .restore(prior.map_or(&[], |r| r.zone.touches.as_slice()), Ok)?;
            let reactions = r.reactions.restore(
                prior.map_or(&[], |r| r.zone.reactions.as_slice()),
                |reaction| reaction.restore(r.available_at),
            )?;
            let member_reactions = r.member_reactions.restore(
                prior.map_or(&[], |r| r.member_reactions.as_slice()),
                |reaction| reaction.restore(r.available_at),
            )?;
            require(
                r.reaction_x_hold.is_finite()
                    && r.reaction_x_hold >= 0.0
                    && r.recency <= r.available_at
                    && r.lo <= r.hi
                    && r.hi
                        .0
                        .checked_sub(r.lo.0)
                        .and_then(|width| r.lo.0.checked_add(width / 2))
                        .map(Px)
                        == Some(r.mid)
                    && matches!(r.tf, Tf::MO1 | Tf::W1 | Tf::D1 | Tf::H4 | Tf::H1 | Tf::M15)
                    && touches.iter().all(|t| t.at <= r.available_at)
                    && r.held.is_none_or(|h| h.held_at <= r.available_at),
                "snapshot revision statistic/time/geometry differs",
            )?;
            let mut ids = std::collections::BTreeSet::new();
            require(
                touches.iter().all(|t| ids.insert(t.touch_id))
                    && (!r.dissolved || member_reactions.is_empty()),
                "snapshot duplicate touch or dissolved reactions",
            )?;
            let zone = LevelZone::try_from(LevelZoneFields {
                level_id: r.level_id,
                revision: r.revision,
                symbol,
                producer: r.producer,
                tf: r.tf,
                lo: r.lo,
                hi: r.hi,
                mid: r.mid,
                formed_at: r.formed_at,
                confirmed_at: r.confirmed_at,
                available_at: r.available_at,
                touches,
                reactions,
                structural_role: r.role,
                role_history: Vec::new(),
                strength: Strength {
                    tf_grade: r.tf,
                    reaction_x_hold_f64: r.reaction_x_hold,
                    touch_fatigue: r.touch_fatigue,
                    recency: r.recency,
                },
                blocking: r.blocking,
                grade: r.grade,
            })?;
            previous = Some((r.available_at, r.dissolved));
            revisions.push(ZoneRevision {
                zone,
                member_reactions,
                held: r.held,
                dissolved: r.dissolved,
            });
        }
        Ok(ZoneLineage {
            level_id: self.level_id,
            producer: self.producer,
            revisions,
        })
    }
}
