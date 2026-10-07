//! Recipe stage feeds AND the owner-bound bundle stage program; evaluation has no effects.
use super::compile::BundleIr;
use super::conditions::{ConditionEvaluation, EntryConditionFrame, SetupEvaluation};
use super::expression::{Fact, Instruction};
use super::program::{
    AtomReading, ProgramEvaluation, Truth, evaluate_program_for_phase as evaluate_program,
};
use crate::recipe::RecipeError;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

/// Runtime's P2 receipt and the desk/research read contract. Entry eligibility and the
/// readiness of all execution consumers are distinct; this record grants no effect authority.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PackageEntryRecord {
    pub schema: String,
    pub at: crypto_domain::num::Ts,
    pub card_id: crypto_domain::ids::CardId,
    pub card_revision: crypto_domain::ids::Revision,
    pub package: Box<crypto_domain::strategy_activation::PackagePin>,
    pub recipe: crypto_domain::ids::RecipeId,
    pub stage: crypto_domain::scenario::EntryStage,
    pub trigger: crypto_domain::trigger::TriggerEvent,
    pub evaluation: EntryProgramEvaluation,
    /// Static consumer support only. The separate package_readiness receipt carries input,
    /// common approval and research judgments; this pre-approval flag is never a grant.
    pub execution_ready: bool,
}

/// A candidate that could not reach program evaluation (including an already consumed hit).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PackageCandidateRejection {
    pub schema: String,
    pub at: crypto_domain::num::Ts,
    pub card_id: crypto_domain::ids::CardId,
    pub card_revision: crypto_domain::ids::Revision,
    pub package: Box<crypto_domain::strategy_activation::PackagePin>,
    pub recipe: crypto_domain::ids::RecipeId,
    pub stage: crypto_domain::scenario::EntryStage,
    pub trigger: Option<crypto_domain::trigger::TriggerEvent>,
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct EntryProgramEvaluation {
    pub setup: SetupEvaluation,
    pub recipe_truth: Truth,
    pub conditions: Vec<ConditionEvaluation>,
    pub program: ProgramEvaluation,
    pub eligible: bool,
}

pub fn evaluate_entry_program(
    ir: &BundleIr,
    frame: &EntryConditionFrame<'_>,
    mut fact: impl FnMut(&Fact) -> AtomReading,
) -> Result<EntryProgramEvaluation, RecipeError> {
    evaluate_entry_program_from_creation(ir, frame, None, &mut fact)
}

/// Only the retained CREATED cause opens the pre-close evidence window. The trigger itself
/// still must be available at/after card creation; no historical trigger is retroactively posted.
pub fn evaluate_entry_program_from_creation(
    ir: &BundleIr,
    frame: &EntryConditionFrame<'_>,
    origin: Option<crypto_domain::level::LevelEventKey>,
    mut fact: impl FnMut(&Fact) -> AtomReading,
) -> Result<EntryProgramEvaluation, RecipeError> {
    let created_at = frame.card_created_at;
    let start = origin
        .and_then(|key| {
            frame.level_events.iter().find(|event| {
                event.idempotency_key() == key
                    && event.track_id == frame.card.track_id
                    && event.stf == frame.card.stf
                    && event.bar_ref.symbol == frame.card.symbol
                    && !event.gapped
                    && event.available_at <= created_at
                    && event.bar_ref.close_time <= event.available_at
                    && matches!(
                        event.kind,
                        crypto_domain::level::LevelEventKind::LevelApproach
                            | crypto_domain::level::LevelEventKind::Touch
                    )
            })
        })
        .map_or(created_at, |event| event.available_at);
    let frame = EntryConditionFrame {
        card_created_at: start,
        ..*frame
    };
    let error = |detail| RecipeError::rule("bundle.entry_evaluation", detail);
    let recipe_id = &frame.card.recipe_id.0;
    let recipe = ir
        .recipes
        .get(recipe_id)
        .ok_or_else(|| error("missing recipe"))?;
    let entry = ir
        .entry
        .iter()
        .find(|entry| &entry.recipe_id == recipe_id && entry.stage == frame.hit.stage)
        .ok_or_else(|| error("missing stage program"))?;
    let stage = recipe
        .stages
        .get(&frame.hit.stage)
        .ok_or_else(|| error("missing stage feed"))?;
    let mut used: BTreeSet<_> = stage.iter().copied().collect();
    used.extend(
        entry
            .when
            .instructions
            .iter()
            .filter_map(|instruction| match instruction {
                Instruction::Condition(index) => Some(*index),
                _ => None,
            }),
    );
    let mut readings = BTreeMap::new();
    for index in used {
        let resolved = ir
            .conditions
            .get(usize::try_from(index).map_err(|_| error("condition index overflow"))?)
            .filter(|c| &c.recipe_id == recipe_id)
            .ok_or_else(|| error("condition owner/index differs"))?;
        readings.insert(index, frame.evaluate(&resolved.condition));
    }
    let mut recipe_truth = Truth::False;
    for index in stage {
        let reading = readings
            .get(index)
            .ok_or_else(|| error("stage condition owner/index differs"))?;
        match reading.reading.truth {
            Truth::True => {
                recipe_truth = Truth::True;
                break;
            }
            Truth::Unknown => recipe_truth = Truth::Unknown,
            Truth::False => {}
        }
    }
    let program = evaluate_program(
        &entry.when,
        &ir.conditions,
        Some(recipe_id),
        frame.decision_at,
        super::expression::EvidencePhase::Entry,
        &mut fact,
        |resolved| frame.evaluate(&resolved.condition).reading,
    )?;
    let conditions = readings.into_values().collect();
    let setup = frame.evaluate_setup(&recipe.package.setup);
    Ok(EntryProgramEvaluation {
        eligible: frame.hit.event.available_at >= created_at
            && setup.reading.truth == Truth::True
            && recipe_truth == Truth::True
            && program.truth == Truth::True,
        setup,
        recipe_truth,
        conditions,
        program,
    })
}
