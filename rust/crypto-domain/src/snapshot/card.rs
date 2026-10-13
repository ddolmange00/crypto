use serde::{Deserialize, Serialize};

use super::EpisodeGeomSnapshot;
use crate::error::{ContractError, ensure};
use crate::ids::{CardId, EpisodeId, LevelTrackId, RecipeId, Revision, TouchId, ViewId};
use crate::level::{AnchorLine, StructuralRole};
use crate::num::{Px, Rate, Ts};
use crate::scenario::{
    AnchorStrength, CardKind, CardPin, CardTag, CardVariant, EntryStage, EvidenceItem,
    ScenarioCard, ScenarioCardFields, ScenarioLifecycle, Targets, ZoneBand,
};
use crate::symbol::{Side, Symbol};
use crate::time::Tf;
use crate::trend::{Alignment, ApproachCharacter, MapBiasSource, Rank};

/// Caller retention bounds, summed over all nested entries/text. An outer byte-bounded codec
/// must constrain allocation during deserialization before this checked restore runs.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SnapshotLimits {
    pub max_entries: usize,
    pub max_string_bytes: usize,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScenarioCardSnapshot {
    pub card_id: CardId,
    pub revision: Revision,
    pub symbol: Symbol,
    pub scenario_tf: Tf,
    pub view_id: ViewId,
    pub track_id: LevelTrackId,
    pub episode_id: EpisodeId,
    pub touch_id: Option<TouchId>,
    pub structural_role: StructuralRole,
    pub side: Side,
    pub kind: CardKind,
    pub variant: CardVariant,
    pub lifecycle: ScenarioLifecycle,
    pub alignment: Alignment,
    pub map_bias_source: MapBiasSource,
    pub rank: Rank,
    pub approach_character: Option<ApproachCharacter>,
    #[serde(with = "super::float_bits")]
    pub evidence_score_bits: u64,
    pub calibrated_probability: Option<Rate>,
    pub anchor_zone: ZoneBand,
    pub pinned_geometry: Option<EpisodeGeomSnapshot>,
    /// D-66; absent in checkpoints written before engine v61 (decodes as `None`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub anchor_strength: Option<AnchorStrength>,
    /// D-70; absent in checkpoints written before engine v62 (decodes as `None`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub anchor_line: Option<AnchorLine>,
    pub stages: Vec<EntryStage>,
    pub thesis_px: Px,
    pub emergency_px: Px,
    pub targets: Targets,
    pub net_room_r: Rate,
    pub allowed_recipes: Vec<RecipeId>,
    // EvidenceItem contains no floats: source/stance/provenance/available_at only.
    pub supporting_evidence: Vec<EvidenceItem>,
    pub conflicting_evidence: Vec<EvidenceItem>,
    /// Strictly ascending; decoding must not silently collapse repeated set entries.
    pub tags: Vec<CardTag>,
    pub ttl_bars: u32,
    // CardPin and its PackagePin also contain no float/stat_e8 fields.
    pub pin: CardPin,
    pub created_at: Ts,
    pub revised_at: Ts,
}

impl ScenarioCardSnapshot {
    pub fn capture(card: &ScenarioCard) -> Self {
        Self {
            card_id: card.card_id,
            revision: card.revision,
            symbol: card.symbol,
            scenario_tf: card.scenario_tf,
            view_id: card.view_id,
            track_id: card.track_id,
            episode_id: card.episode_id,
            touch_id: card.touch_id,
            structural_role: card.structural_role,
            side: card.side,
            kind: card.kind,
            variant: card.variant,
            lifecycle: card.lifecycle,
            alignment: card.alignment,
            map_bias_source: card.map_bias_source,
            rank: card.rank,
            approach_character: card.approach_character,
            evidence_score_bits: card.evidence_score_f64.to_bits(),
            calibrated_probability: card.calibrated_probability,
            anchor_zone: card.anchor_zone,
            pinned_geometry: card
                .pinned_geometry
                .as_ref()
                .map(EpisodeGeomSnapshot::capture),
            anchor_strength: card.anchor_strength,
            anchor_line: card.anchor_line,
            stages: card.stages.clone(),
            thesis_px: card.thesis_px,
            emergency_px: card.emergency_px,
            targets: card.targets,
            net_room_r: card.net_room_r,
            allowed_recipes: card.allowed_recipes.clone(),
            supporting_evidence: card.supporting_evidence.clone(),
            conflicting_evidence: card.conflicting_evidence.clone(),
            tags: card.tags.iter().copied().collect(),
            ttl_bars: card.ttl_bars,
            pin: card.pin.clone(),
            created_at: card.created_at,
            revised_at: card.revised_at,
        }
    }

    /// Structural restoration only. Durable checkpoint callers use the bounded variant.
    pub fn restore_checked(self) -> Result<ScenarioCard, ContractError> {
        ensure(
            f64::from_bits(self.evidence_score_bits).is_finite(),
            "ScenarioCardSnapshot",
            "evidence score is finite",
        )?;
        ensure(
            self.tags.windows(2).all(|pair| pair[0] < pair[1]),
            "ScenarioCardSnapshot",
            "tags strictly ascending without duplicates",
        )?;
        ScenarioCard::try_from(ScenarioCardFields {
            card_id: self.card_id,
            revision: self.revision,
            symbol: self.symbol,
            scenario_tf: self.scenario_tf,
            view_id: self.view_id,
            track_id: self.track_id,
            episode_id: self.episode_id,
            touch_id: self.touch_id,
            structural_role: self.structural_role,
            side: self.side,
            kind: self.kind,
            variant: self.variant,
            lifecycle: self.lifecycle,
            alignment: self.alignment,
            map_bias_source: self.map_bias_source,
            rank: self.rank,
            approach_character: self.approach_character,
            evidence_score_f64: f64::from_bits(self.evidence_score_bits),
            calibrated_probability: self.calibrated_probability,
            anchor_zone: self.anchor_zone,
            pinned_geometry: self
                .pinned_geometry
                .map(EpisodeGeomSnapshot::restore_checked)
                .transpose()?,
            anchor_strength: self.anchor_strength,
            anchor_line: self.anchor_line,
            stages: self.stages,
            thesis_px: self.thesis_px,
            emergency_px: self.emergency_px,
            targets: self.targets,
            net_room_r: self.net_room_r,
            allowed_recipes: self.allowed_recipes,
            supporting_evidence: self.supporting_evidence,
            conflicting_evidence: self.conflicting_evidence,
            tags: self.tags.into_iter().collect(),
            ttl_bars: self.ttl_bars,
            pin: self.pin,
            created_at: self.created_at,
            revised_at: self.revised_at,
        })
    }

    pub fn restore_checked_with_limits(
        self,
        limits: SnapshotLimits,
    ) -> Result<ScenarioCard, ContractError> {
        self.validate_limits(limits)?;
        self.restore_checked()
    }

    fn validate_limits(&self, limits: SnapshotLimits) -> Result<(), ContractError> {
        const OBJECT: &str = "ScenarioCardSnapshot";
        ensure(
            limits.max_entries > 0 && limits.max_string_bytes > 0,
            OBJECT,
            "positive snapshot limits",
        )?;
        let mut remaining = limits.max_entries;
        for count in [
            self.stages.len(),
            self.allowed_recipes.len(),
            self.supporting_evidence.len(),
            self.conflicting_evidence.len(),
            self.tags.len(),
            self.pin.recipe_versions.len(),
            self.pin
                .package
                .as_ref()
                .map_or(0, |pin| pin.primitive_versions.len()),
        ] {
            remaining = remaining
                .checked_sub(count)
                .ok_or(ContractError::Invariant {
                    object: OBJECT,
                    rule: "snapshot entry limit exceeded",
                })?;
        }
        let mut remaining = limits.max_string_bytes;
        let mut charge = |text: &str| -> Result<(), ContractError> {
            remaining = remaining
                .checked_sub(text.len())
                .ok_or(ContractError::Invariant {
                    object: OBJECT,
                    rule: "snapshot string byte limit exceeded",
                })?;
            Ok(())
        };
        for recipe in &self.allowed_recipes {
            charge(&recipe.0)?;
        }
        for version in &self.pin.recipe_versions {
            charge(&version.recipe_id.0)?;
            charge(&version.version)?;
        }
        if let Some(artifact) = &self.pin.calibration_artifact_id {
            charge(&artifact.0)?;
        }
        if let Some(pin) = &self.pin.package {
            for text in [
                &pin.key.id,
                &pin.key.version,
                &pin.ir_schema,
                &pin.engine_version,
            ] {
                charge(text)?;
            }
            for version in pin.primitive_versions.values() {
                charge(version)?;
            }
        }
        Ok(())
    }
}
