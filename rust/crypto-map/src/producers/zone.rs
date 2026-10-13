//! First-layer zone state and its revisions (STRATEGY §3 OBS-04 1층 `LevelZone`).
//!
//! Decisions (canon silent, I23):
//! - Identity: `level_id` = first 8 bytes (big-endian) of `SHA-256("crypto.v3.map.LevelId.v1" ‖ 0x00
//!   ‖ canonical {symbol, founding member key})` (§5-6): the founding anchor's source, timeframe,
//!   formation time, kind and profile rank — never its price ("정체성에 가격을 넣지 않는다").
//!   `TouchId` is derived the same way from the touch's first pivot. A collision is an error.
//! - Band (OBS-03 "1층 구역 폭"): swing = `max(core span, map.member_w × ATR_rep)` with the ATR of
//!   the representative TF in force at the revision (its latest usable value, which stays in force
//!   across a GAPPED bar, `series::TfSeries::scale_at`), padded inward like OBS-04 view step 5 when the cluster
//!   is one-sided (lows only: up from the lowest pivot; highs only: down from the highest) and
//!   around the core middle when mixed; the other producers take the hull of their member bands.
//!   lo floor · hi ceil (§5-2); `mid` = integer middle of the band.
//! - `formed_at` = earliest member formation ever, `confirmed_at` = founding `available_at`,
//!   `available_at` = revision close. Representative TF = highest live member TF (OBS-04).
//! - Grade (`map.major_rule`): D1+ pivot or period-level member ∨ (H4 members ≥ `min_h4_members`
//!   ∧ an H4 pivot reaction ≥ `min_reaction_h4_atr` ATR_4H). OBS-04 "4H 구성원" is used where §12
//!   writes "4H 터치" (policy.rs `MajorRule`). There is no parent at the first layer.
//! - Blocking = the zone's producer rows of the OBS-04 blocking table before the sTF test and the
//!   `map.single_htf_pivot_blocking` arm, which the views apply: swing and period levels yes, VP
//!   only with an HVN member (the table does not list the POC), naked POC no. Only the v58
//!   `map.blocking_rule = TfFloor` arm reads it; D-45 views block by their own members.
//! - Strength `(TF 등급, 반응 × 유지율, 터치 피로도, 최근성)`: representative TF; largest reaction ×
//!   held share over the pivot members of the representative TF (0 when the zone has none: no
//!   reaction evidence, e.g. VP and period zones, whose touches are LSM events, OBS-05); touch
//!   count; latest member formation.
//! - Initial `structural_role`: HIGH founder = RESISTANCE, LOW = SUPPORT, CENTER = SUPPORT when the
//!   founding bar closed at or above the anchor. Producers never flip it (ROLE_FLIP is OBS-05 L10 ·
//!   L11), so `role_history` stays empty.
use crypto_domain::error::ContractError;
use crypto_domain::ids::{LevelId, Revision, TouchId, canonical_digest};
use crypto_domain::level::{
    Grade, LevelProducer, LevelZone, LevelZoneFields, ReactionRecord, Strength, StructuralRole,
    TouchRecord,
};
use crypto_domain::num::{NumError, Px, Rounding, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use serde::Serialize;

use super::observation::{MemberBand, MemberKey, Observation};
use super::series::SeriesSet;
use super::swing::{HeldState, Reaction, Touch};
use super::{MemberReaction, ProducerError, ZoneRevision};
use crate::member::{AnchorKind, MemberSource};
use crate::policy::{MajorRule, MapPolicy};

const LEVEL_ID_TAG: &str = "crypto.v3.map.LevelId.v1";
const TOUCH_ID_TAG: &str = "crypto.v3.map.TouchId.v1";

#[derive(Serialize)]
struct IdentityKey {
    symbol: Symbol,
    member: MemberKey,
}

fn compute_identity(tag: &str, symbol: Symbol, member: MemberKey) -> Result<u64, ContractError> {
    let digest = canonical_digest(tag, &IdentityKey { symbol, member })?;
    let [b0, b1, b2, b3, b4, b5, b6, b7, ..] = digest.0;
    Ok(u64::from_be_bytes([b0, b1, b2, b3, b4, b5, b6, b7]))
}

pub(crate) fn compute_level_id(
    symbol: Symbol,
    founder: MemberKey,
) -> Result<LevelId, ContractError> {
    compute_identity(LEVEL_ID_TAG, symbol, founder).map(LevelId)
}

pub(crate) fn compute_touch_id(symbol: Symbol, first: MemberKey) -> Result<TouchId, ContractError> {
    compute_identity(TOUCH_ID_TAG, symbol, first).map(TouchId)
}

/// Zone producer of a member source (`LevelProducer` rows 1~4).
pub(crate) fn producer_of(source: MemberSource) -> LevelProducer {
    match source {
        MemberSource::SwingPivot => LevelProducer::SwingPivot,
        MemberSource::PeriodHigh | MemberSource::PeriodLow | MemberSource::PeriodClose => {
            LevelProducer::PeriodLevel
        }
        MemberSource::VolumeHvn | MemberSource::VolumePoc => LevelProducer::VolumeProfile,
        MemberSource::NakedPoc => LevelProducer::NakedPoc,
        MemberSource::IndicatorLine => LevelProducer::IndicatorLine,
    }
}

/// One live member of a zone.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ZoneMember {
    pub observation: Observation,
    /// Pivot members only.
    pub reaction: Option<Reaction>,
}

impl ZoneMember {
    /// Reaction size in ATR units of the member timeframe (at its confirmation).
    pub fn reaction_magnitude(&self) -> Option<f64> {
        self.reaction
            .map(|reaction| Px(reaction.excursion).to_f64() / self.observation.atr)
    }
}

/// Mutable state of one first-layer zone (its recorded revisions live in the book's shared
/// [`ZoneLineage`](super::ZoneLineage), `cluster`).
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ZoneState {
    pub level_id: LevelId,
    pub producer: LevelProducer,
    pub confirmed_at: Ts,
    pub formed_at: Ts,
    pub role: StructuralRole,
    pub members: Vec<ZoneMember>,
    pub touches: Vec<Touch>,
    pub held: Option<HeldState>,
    pub band: (Px, Px),
    pub rep_tf: Tf,
    pub dissolved: bool,
    pub changed: bool,
}

impl ZoneState {
    /// Empty zone founded by `founder` at `at`; the founder is admitted by the caller.
    pub fn create(level_id: LevelId, founder: &Observation, at: Ts) -> ZoneState {
        ZoneState {
            level_id,
            producer: producer_of(founder.key.source),
            confirmed_at: at,
            formed_at: founder.key.formed_at,
            role: evaluate_initial_role(founder),
            members: Vec::new(),
            touches: Vec::new(),
            held: None,
            band: (founder.anchor, founder.anchor),
            rep_tf: founder.key.tf,
            dissolved: false,
            changed: true,
        }
    }

    /// Anchor range of the live members.
    pub fn core(&self) -> Option<(Px, Px)> {
        let anchors = self.members.iter().map(|member| member.observation.anchor);
        Some((anchors.clone().min()?, anchors.max()?))
    }

    /// Distance from `anchor` to the core when it may join: within `map.link × ruler` of the core
    /// and the joined core within `map.core_cap × ruler` (OBS-04 view steps 3~4, first layer).
    pub fn evaluate_join(&self, anchor: Px, ruler: f64, policy: &MapPolicy) -> Option<i64> {
        let (core_lo, core_hi) = self.core()?;
        let distance = (core_lo.0 - anchor.0).max(anchor.0 - core_hi.0).max(0);
        let span = core_hi.0.max(anchor.0) - core_lo.0.min(anchor.0);
        let fits = Px(distance).to_f64() <= policy.link.to_f64() * ruler
            && Px(span).to_f64() <= policy.core_cap.to_f64() * ruler;
        fits.then_some(distance)
    }

    /// Representative TF and band after a membership change at `at`.
    pub fn update_geometry(
        &mut self,
        at: Ts,
        series: &SeriesSet<'_>,
        policy: &MapPolicy,
    ) -> Result<(), ProducerError> {
        let geometry_error = ProducerError::Book {
            rule: "geometry of a zone without live members",
        };
        let rep_tf = self
            .members
            .iter()
            .map(|member| member.observation.key.tf)
            .max()
            .ok_or(geometry_error)?;
        self.rep_tf = rep_tf;
        self.band = if self.producer == LevelProducer::SwingPivot {
            let atr = series
                .get(rep_tf)?
                .scale_at(at)
                .ok_or(ProducerError::AtrUnavailable { tf: rep_tf, at })?;
            compute_swing_band(&self.members, policy.member_w.to_f64() * atr)?
        } else {
            compute_hull_band(&self.members)?
        };
        Ok(())
    }

    /// Appends the revision of `at` to `revisions` (this zone's chain) and clears the change flag.
    pub fn record_revision(
        &mut self,
        at: Ts,
        (symbol, policy): (Symbol, &MapPolicy),
        revisions: &mut Vec<ZoneRevision>,
    ) -> Result<(), ProducerError> {
        // A resident may release historical revisions after all readers have their own pinned
        // snapshot. Identity follows the last published revision, never the retained Vec length.
        let revision = next_revision(revisions)?;
        let zone = if self.dissolved {
            build_dissolved_zone(revisions, at, revision)?
        } else {
            self.build_live_zone(at, symbol, policy, revision)?
        };
        let member_reactions = if self.dissolved {
            Vec::new()
        } else {
            self.build_member_reactions()
        };
        revisions.push(ZoneRevision {
            zone,
            member_reactions,
            held: self.held.map(|state| state.facts),
            dissolved: self.dissolved,
        });
        self.changed = false;
        Ok(())
    }

    fn build_member_reactions(&self) -> Vec<MemberReaction> {
        self.members
            .iter()
            .filter_map(|member| {
                let reaction = member.reaction?;
                Some(MemberReaction {
                    tf: member.observation.key.tf,
                    kind: member.observation.key.kind,
                    anchor: member.observation.anchor,
                    formed_at: member.observation.key.formed_at,
                    reaction: ReactionRecord {
                        at: reaction.published_at,
                        magnitude_f64: member.reaction_magnitude()?,
                        held: reaction.held,
                    },
                })
            })
            .collect()
    }

    fn build_live_zone(
        &self,
        at: Ts,
        symbol: Symbol,
        policy: &MapPolicy,
        revision: Revision,
    ) -> Result<LevelZone, ProducerError> {
        let (lo, hi) = self.band;
        let reactions = self
            .members
            .iter()
            .filter_map(|member| {
                let reaction = member.reaction?;
                Some(ReactionRecord {
                    at: reaction.published_at,
                    magnitude_f64: member.reaction_magnitude()?,
                    held: reaction.held,
                })
            })
            .collect();
        let fields = LevelZoneFields {
            level_id: self.level_id,
            revision,
            symbol,
            producer: self.producer,
            tf: self.rep_tf,
            lo,
            hi,
            mid: Px(lo.0 + (hi.0 - lo.0) / 2),
            formed_at: self.formed_at,
            confirmed_at: self.confirmed_at,
            available_at: at,
            touches: self
                .touches
                .iter()
                .map(|touch| TouchRecord {
                    touch_id: touch.id,
                    at: touch.at,
                })
                .collect(),
            reactions,
            structural_role: self.role,
            role_history: Vec::new(),
            strength: self.compute_strength()?,
            blocking: self.is_blocking(),
            grade: self.evaluate_grade(&policy.major_rule),
        };
        Ok(LevelZone::try_from(fields)?)
    }

    fn evaluate_grade(&self, rule: &MajorRule) -> Grade {
        let daily_or_higher = self.members.iter().any(|member| {
            let key = member.observation.key;
            key.tf >= Tf::D1
                && matches!(
                    key.source,
                    MemberSource::SwingPivot
                        | MemberSource::PeriodHigh
                        | MemberSource::PeriodLow
                        | MemberSource::PeriodClose
                )
        });
        if daily_or_higher {
            return Grade::Major;
        }
        let h4_members = self
            .members
            .iter()
            .filter(|member| member.observation.key.tf == Tf::H4);
        let reacted = h4_members
            .clone()
            .filter_map(ZoneMember::reaction_magnitude)
            .any(|magnitude| magnitude >= rule.min_reaction_h4_atr.to_f64());
        if reacted && h4_members.count() >= rule.min_h4_members as usize {
            Grade::Major
        } else {
            Grade::Minor
        }
    }

    fn compute_strength(&self) -> Result<Strength, ProducerError> {
        let representative: Vec<(f64, bool)> = self
            .members
            .iter()
            .filter(|member| member.observation.key.tf == self.rep_tf)
            .filter_map(|member| Some((member.reaction_magnitude()?, member.reaction?.held)))
            .collect();
        let reaction_x_hold = if representative.is_empty() {
            0.0
        } else {
            let largest = representative
                .iter()
                .map(|(magnitude, _)| *magnitude)
                .fold(0.0_f64, f64::max);
            let held = representative.iter().filter(|(_, held)| *held).count();
            largest * (held as f64 / representative.len() as f64)
        };
        let recency = self
            .members
            .iter()
            .map(|member| member.observation.key.formed_at)
            .max()
            .ok_or(ProducerError::Book {
                rule: "strength of a zone without live members",
            })?;
        let touch_fatigue = u32::try_from(self.touches.len())
            .map_err(|_| NumError::Overflow { op: "touch count" })?;
        Ok(Strength {
            tf_grade: self.rep_tf,
            reaction_x_hold_f64: reaction_x_hold,
            touch_fatigue,
            recency,
        })
    }

    fn is_blocking(&self) -> bool {
        match self.producer {
            LevelProducer::SwingPivot | LevelProducer::PeriodLevel => true,
            LevelProducer::VolumeProfile => self
                .members
                .iter()
                .any(|member| member.observation.key.source == MemberSource::VolumeHvn),
            LevelProducer::NakedPoc | LevelProducer::IndicatorLine => false,
        }
    }
}

/// The last live geometry of `revisions`, re-dated to the dissolving close.
fn next_revision(revisions: &[ZoneRevision]) -> Result<Revision, ProducerError> {
    match revisions.last() {
        None => Ok(Revision(0)),
        Some(last) => {
            last.zone
                .revision
                .0
                .checked_add(1)
                .map(Revision)
                .ok_or(ProducerError::Book {
                    rule: "zone revision identity exhausted",
                })
        }
    }
}

fn build_dissolved_zone(
    revisions: &[ZoneRevision],
    at: Ts,
    revision: Revision,
) -> Result<LevelZone, ProducerError> {
    let last = revisions.last().ok_or(ProducerError::Book {
        rule: "a zone dissolves only after a live revision",
    })?;
    let mut fields = last.zone.clone().into_fields();
    fields.revision = revision;
    fields.available_at = at;
    Ok(LevelZone::try_from(fields)?)
}

fn evaluate_initial_role(founder: &Observation) -> StructuralRole {
    match founder.key.kind {
        AnchorKind::High => StructuralRole::Resistance,
        AnchorKind::Low => StructuralRole::Support,
        AnchorKind::Center if founder.reference_close >= founder.anchor => StructuralRole::Support,
        AnchorKind::Center => StructuralRole::Resistance,
    }
}

fn compute_swing_band(members: &[ZoneMember], width: f64) -> Result<(Px, Px), ProducerError> {
    let anchors = members.iter().map(|member| member.observation.anchor);
    let (Some(core_lo), Some(core_hi)) = (anchors.clone().min(), anchors.max()) else {
        return Err(ProducerError::Book {
            rule: "band of a zone without live members",
        });
    };
    if Px(core_hi.0 - core_lo.0).to_f64() >= width {
        return Ok((core_lo, core_hi));
    }
    let has_kind = |kind: AnchorKind| {
        members
            .iter()
            .any(|member| member.observation.key.kind == kind)
    };
    let (lo, hi) = match (has_kind(AnchorKind::High), has_kind(AnchorKind::Low)) {
        (false, true) => (
            core_lo,
            Px::from_stat(core_lo.to_f64() + width, Rounding::Ceil)?,
        ),
        (true, false) => (
            Px::from_stat(core_hi.to_f64() - width, Rounding::Floor)?,
            core_hi,
        ),
        _ => {
            let middle = (core_lo.to_f64() + core_hi.to_f64()) / 2.0;
            (
                Px::from_stat(middle - width / 2.0, Rounding::Floor)?,
                Px::from_stat(middle + width / 2.0, Rounding::Ceil)?,
            )
        }
    };
    Ok((lo.min(core_lo), hi.max(core_hi)))
}

fn compute_hull_band(members: &[ZoneMember]) -> Result<(Px, Px), ProducerError> {
    let mut hull: Option<(Px, Px)> = None;
    for member in members {
        let MemberBand::Fixed { lo, hi } = member.observation.band else {
            return Err(ProducerError::Book {
                rule: "a pivot member in a non-swing zone",
            });
        };
        hull = Some(hull.map_or((lo, hi), |(low, high)| (low.min(lo), high.max(hi))));
    }
    hull.ok_or(ProducerError::Book {
        rule: "band of a zone without live members",
    })
}
