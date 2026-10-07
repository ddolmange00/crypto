//! Ordered recipe qualification and package evaluation. No consumption or effect authority.
use super::BundleIr;
use super::conditions::EntryConditionFrame;
use super::entry::{EntryProgramEvaluation, evaluate_entry_program_from_creation};
use super::expression::Fact;
use super::program::AtomReading;
use super::stages::tighten_entry_policy;
use crate::cards::{ScenarioPolicy, compute_build_zone, is_build_zone_short_of_target};
use crate::recipe::RecipeError;
use crate::room_gate::AnchorGeometry;
use crate::trigger::{
    CardContext, EntryRules, Qualification, StageInputs, TriggerHit, TriggerLedger,
};
use crypto_domain::ids::{RecipeId, RecipeVersion};
use crypto_domain::num::{Px, Ts};
use crypto_domain::scenario::EntryStage;

pub struct CandidateRequest<'a> {
    pub context: &'a CardContext,
    pub recipes: &'a [RecipeVersion],
    pub stage: EntryStage,
    pub card_created_at: Ts,
    pub t1_near: Px,
    pub inputs: &'a StageInputs<'a>,
    pub ledger: &'a TriggerLedger,
    pub rules: &'a EntryRules<'a>,
}

/// A refusal carries its recipe and reason even when no trigger exists. Qualified candidates
/// also retain the complete program reading, including eligible lower-priority alternatives.
#[derive(Debug, Clone)]
pub struct CandidateAssessment {
    pub recipe: RecipeId,
    pub policy: ScenarioPolicy,
    pub reason: Option<String>,
    pub hit: Option<TriggerHit>,
    pub evaluation: Option<EntryProgramEvaluation>,
}

pub fn evaluate_candidates(
    ir: &BundleIr,
    request: &CandidateRequest<'_>,
    mut fact: impl FnMut(&Fact) -> AtomReading,
) -> Result<Vec<CandidateAssessment>, RecipeError> {
    evaluate_candidates_from_creation(ir, request, None, &mut fact)
}

/// Runtime supplies the immutable CREATED cause retained by ScenarioBook.
pub fn evaluate_candidates_from_creation(
    ir: &BundleIr,
    request: &CandidateRequest<'_>,
    origin: Option<crypto_domain::level::LevelEventKey>,
    mut fact: impl FnMut(&Fact) -> AtomReading,
) -> Result<Vec<CandidateAssessment>, RecipeError> {
    let error = |detail| RecipeError::rule("bundle.entry_candidates", detail);
    for version in request.recipes {
        if ir
            .recipes
            .get(&version.recipe_id.0)
            .is_none_or(|recipe| recipe.package.version != version.version)
        {
            return Err(error("pinned recipe version differs"));
        }
    }
    let mut context = request.context.clone();
    let mut assessments = Vec::new();
    for entry in &ir.entry {
        if entry.stage != request.stage
            || !request
                .recipes
                .iter()
                .any(|version| version.recipe_id.0 == entry.recipe_id)
        {
            continue;
        }
        let recipe = ir
            .recipes
            .get(&entry.recipe_id)
            .ok_or_else(|| error("missing recipe"))?;
        if !recipe.stages.contains_key(&entry.stage)
            || recipe.package.stages.skipped.contains(&entry.stage)
        {
            return Err(error("fed stage differs from pinned program"));
        }
        let policy = tighten_entry_policy(recipe, request.rules.card)?;
        context.recipe_id = RecipeId(entry.recipe_id.clone());
        let mut assessment = CandidateAssessment {
            recipe: context.recipe_id.clone(),
            policy,
            reason: None,
            hit: None,
            evaluation: None,
        };
        if request.stage == EntryStage::Conviction
            && !has_build_room(&context, &policy, request.t1_near)?
        {
            assessment.reason = Some("BUILD_ZONE_NO_ROOM".into());
        } else {
            evaluate_candidate(ir, request, &context, origin, &mut assessment, &mut fact)?;
        }
        assessments.push(assessment);
    }
    Ok(assessments)
}

fn has_build_room(
    context: &CardContext,
    policy: &ScenarioPolicy,
    target: Px,
) -> Result<bool, RecipeError> {
    let geometry = &context.geometry;
    let anchor = AnchorGeometry {
        lo: geometry.lo,
        hi: geometry.hi,
        eps: geometry.eps,
        a: geometry.a_f64,
    };
    let zone = compute_build_zone(context.side(), &anchor, policy.build_zone_k)
        .map_err(|error| RecipeError::rule("bundle.entry_candidates", error.to_string()))?;
    Ok(is_build_zone_short_of_target(context.side(), zone, target))
}

fn evaluate_candidate(
    ir: &BundleIr,
    request: &CandidateRequest<'_>,
    context: &CardContext,
    origin: Option<crypto_domain::level::LevelEventKey>,
    assessment: &mut CandidateAssessment,
    fact: &mut impl FnMut(&Fact) -> AtomReading,
) -> Result<(), RecipeError> {
    let rules = EntryRules {
        entry: request.rules.entry,
        lsm: request.rules.lsm,
        card: &assessment.policy,
    };
    let hit = match crate::trigger::qualify_stage(context, request.stage, request.inputs, &rules) {
        Ok(Qualification::Qualified(hit)) => hit,
        Ok(Qualification::NotQualified(reason)) => {
            assessment.reason = Some(format!("NOT_QUALIFIED:{reason:?}"));
            return Ok(());
        }
        Err(error) => {
            assessment.reason = Some(format!("TRIGGER_ERROR:{error}"));
            return Ok(());
        }
    };
    if request.ledger.is_consumed(&hit.event.consume_key) {
        assessment.reason = Some("TRIGGER_CONSUMED".into());
        assessment.hit = Some(hit);
        return Ok(());
    }
    let evaluation = evaluate_entry_program_from_creation(
        ir,
        &EntryConditionFrame {
            card: context,
            card_created_at: request.card_created_at,
            hit: &hit,
            level_events: request.inputs.level_events,
            triggered_by: request.inputs.triggered_by,
            decision_at: request.inputs.decision_at,
            ledger: request.ledger,
        },
        origin,
        fact,
    )?;
    assessment.hit = Some(hit);
    assessment.evaluation = Some(evaluation);
    Ok(())
}
