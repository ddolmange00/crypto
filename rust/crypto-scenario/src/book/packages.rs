//! Pure package binding supplied by the assembly owner at card creation. No effects or IO.
use crate::bundle::facts::FactSnapshot;
use crate::bundle::program::ProgramEvaluation;
use crate::bundle::source::ScenarioLimits;
use crypto_domain::ids::RecipeVersion;
use crypto_domain::ids::{CardId, LevelTrackId, Revision, ViewId};
use crypto_domain::level::LevelEventKey;
use crypto_domain::num::{Rate, Ts};
use crypto_domain::scenario::{CardKind, CardVariant};
use crypto_domain::strategy_activation::PackagePin;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::trend::Alignment;
use serde::{Deserialize, Serialize};

use super::BookError;

#[derive(Debug, Clone, Copy)]
pub struct CardPackageRequest<'a> {
    pub decision_at: Ts,
    pub symbol: Symbol,
    pub scenario_tf: Tf,
    pub variant: CardVariant,
    pub kind: CardKind,
    pub alignment: Alignment,
    pub facts: FactSnapshot<'a>,
}

#[derive(Debug, Clone)]
pub struct CardPackageBinding {
    pub pin: PackagePin,
    pub recipes: Vec<RecipeVersion>,
    pub limits: ScenarioLimits,
}

/// All attempted candidates, including refusals, remain visible to the assembly writer.
#[derive(Debug, Clone, Default)]
pub struct CardPackageSelection {
    pub binding: Option<CardPackageBinding>,
    pub assessments: Vec<CardPackageAssessment>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct CardPackageAssessment {
    pub limits: ScenarioLimits,
    pub package: Box<PackagePin>,
    pub regime: ProgramEvaluation,
    pub create: ProgramEvaluation,
    pub eligible: bool,
    pub readiness: crate::bundle::readiness::PackageReadiness,
    /// Eligible alternatives are still evaluated; only the highest priority/key binds.
    pub drop_reason: Option<String>,
}

/// Candidate context identifies the producer facts even when no card was admitted.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PackageDecisionRecord {
    pub schema: String,
    pub at: Ts,
    pub symbol: Symbol,
    pub stf: Tf,
    pub track_id: LevelTrackId,
    pub view_id: ViewId,
    pub kind: CardKind,
    pub cause: LevelEventKey,
    pub assessment: CardPackageAssessment,
}

#[derive(Debug, Clone, Copy)]
pub struct CardPackageReviewRequest<'a> {
    pub decision_at: Ts,
    pub pin: &'a PackagePin,
    pub facts: FactSnapshot<'a>,
}

/// Pinned body evaluation, independent of the currently active package selection.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct CardPackageReview {
    pub limits: ScenarioLimits,
    pub invalidate: ProgramEvaluation,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PackageReviewRecord {
    pub schema: String,
    pub at: Ts,
    /// The next scenario close or the expiry of the deciding invalidation proof, whichever is sooner.
    pub valid_until: Ts,
    pub card_id: CardId,
    pub card_revision: Revision,
    pub map_revision: Revision,
    pub symbol: Symbol,
    pub stf: Tf,
    pub track_id: LevelTrackId,
    pub view_id: ViewId,
    pub package: Box<PackagePin>,
    pub assessment: CardPackageReview,
    pub net_room_r: Rate,
    pub invalidation_latched: bool,
    pub entry_allowed: bool,
}

impl PackageReviewRecord {
    pub fn allows_entry(&self, card: &crypto_domain::scenario::ScenarioCard, at: Ts) -> bool {
        self.at <= at
            && at < self.valid_until
            && self.entry_allowed
            && self.card_id == card.card_id
            && self.card_revision == card.revision
            && card.pin.package.as_deref() == Some(self.package.as_ref())
    }
}

pub trait CardPackageSelector: std::fmt::Debug {
    fn read_stage_plan(
        &self,
        pin: &PackagePin,
        request: &crate::bundle::stages::PackageStageRequest<'_>,
    ) -> Result<Vec<crate::cards::StagePlanEntry>, BookError>;
    fn select(&self, request: CardPackageRequest<'_>) -> Result<CardPackageSelection, BookError>;
    fn review(&self, request: CardPackageReviewRequest<'_>)
    -> Result<CardPackageReview, BookError>;
    fn read_limits(&self, pin: &PackagePin) -> Result<ScenarioLimits, BookError>;
}

/// A diagnostic driver with no configured package has no authority to create new cards.
#[derive(Debug)]
pub struct NoPackages;

impl CardPackageSelector for NoPackages {
    fn read_stage_plan(
        &self,
        _: &PackagePin,
        _: &crate::bundle::stages::PackageStageRequest<'_>,
    ) -> Result<Vec<crate::cards::StagePlanEntry>, BookError> {
        Err(super::input_error(
            "pinned stage plan requires its configured body",
        ))
    }
    fn select(&self, _: CardPackageRequest<'_>) -> Result<CardPackageSelection, BookError> {
        Ok(CardPackageSelection::default())
    }
    fn review(&self, _: CardPackageReviewRequest<'_>) -> Result<CardPackageReview, BookError> {
        Err(super::input_error(
            "pinned package review requires its configured body",
        ))
    }
    fn read_limits(&self, _: &PackagePin) -> Result<ScenarioLimits, BookError> {
        Err(super::input_error(
            "pinned package limits require its configured body",
        ))
    }
}
