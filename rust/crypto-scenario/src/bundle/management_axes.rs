//! The entry owner's five recipe axes. Optional RF absence is recorded, never an increase grant.
use super::binding::read_management_recipe;
use super::compile::BundleIr;
use super::expression::ConditionRef;
use super::program::{AtomReading, FactIssue, Truth};
use super::recipe_ir::ResolvedCondition;
use crate::recipe::{RecipeError, package::Predicate};
use crypto_domain::{campaign::CampaignPin, num::Ts};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ManagementAxis {
    Hard,
    Emergency,
    Soft,
    Add,
    Continuation,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AxisConditionEvaluation {
    pub reference: ConditionRef,
    pub reading: AtomReading,
    pub optional: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AxisEvaluation {
    pub truth: Truth,
    pub required_unknown: bool,
    pub conditions: Vec<AxisConditionEvaluation>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ManagementAxesEvaluation {
    pub hard: AxisEvaluation,
    pub emergency: AxisEvaluation,
    pub soft: AxisEvaluation,
    pub add: AxisEvaluation,
    pub continuation: AxisEvaluation,
}

/// Only restrictive gates. Common hard/emergency rules remain unconditional.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct ManagementAxisGates {
    pub add_blocked: bool,
    pub required_unknown: bool,
    pub continuation: bool,
}

impl ManagementAxesEvaluation {
    pub fn gates(&self) -> ManagementAxisGates {
        let blockers = [&self.hard, &self.emergency, &self.soft, &self.add];
        ManagementAxisGates {
            add_blocked: blockers.iter().any(|axis| axis.truth == Truth::True),
            required_unknown: blockers.iter().any(|axis| axis.required_unknown),
            continuation: self.continuation.truth == Truth::True,
        }
    }
}

pub fn evaluate_management_axes(
    ir: &BundleIr,
    pin: &CampaignPin,
    at: Ts,
    mut read: impl FnMut(ManagementAxis, &ResolvedCondition) -> AtomReading,
) -> Result<ManagementAxesEvaluation, RecipeError> {
    let recipe = read_management_recipe(ir, pin)?;
    let mut evaluate = |axis, indices: &[u32]| evaluate_axis(ir, pin, at, axis, indices, &mut read);
    Ok(ManagementAxesEvaluation {
        hard: evaluate(ManagementAxis::Hard, &recipe.axes.hard_invalidations)?,
        emergency: evaluate(
            ManagementAxis::Emergency,
            &recipe.axes.emergency_invalidations,
        )?,
        soft: evaluate(ManagementAxis::Soft, &recipe.axes.soft_disqualifiers)?,
        add: evaluate(ManagementAxis::Add, &recipe.axes.add_blockers)?,
        continuation: evaluate(
            ManagementAxis::Continuation,
            &recipe.axes.continuation_proofs,
        )?,
    })
}

/// Also used at the already-mandatory protection fill boundary; never authorizes its effect.
pub fn evaluate_emergency_axis(
    ir: &BundleIr,
    pin: &CampaignPin,
    at: Ts,
    mut read: impl FnMut(ManagementAxis, &ResolvedCondition) -> AtomReading,
) -> Result<AxisEvaluation, RecipeError> {
    let recipe = read_management_recipe(ir, pin)?;
    evaluate_axis(
        ir,
        pin,
        at,
        ManagementAxis::Emergency,
        &recipe.axes.emergency_invalidations,
        &mut read,
    )
}

fn evaluate_axis(
    ir: &BundleIr,
    pin: &CampaignPin,
    at: Ts,
    axis: ManagementAxis,
    indices: &[u32],
    read: &mut impl FnMut(ManagementAxis, &ResolvedCondition) -> AtomReading,
) -> Result<AxisEvaluation, RecipeError> {
    let recipe = read_management_recipe(ir, pin)?;
    let owner = recipe.package.id.as_str();
    let mut conditions = Vec::with_capacity(indices.len());
    for index in indices {
        let condition = usize::try_from(*index)
            .ok()
            .and_then(|i| ir.conditions.get(i))
            .filter(|c| c.recipe_id == owner)
            .ok_or_else(|| {
                RecipeError::rule("bundle.management.axes", "condition index/owner differs")
            })?;
        let optional = matches!(axis, ManagementAxis::Soft | ManagementAxis::Add)
            && matches!(condition.condition.predicate, Predicate::EvidenceConflict(provider)
                if recipe.package.scope.optional_evidence.contains(&provider));
        let reading = if matches!(
            condition.condition.predicate,
            Predicate::EvidenceConflict(_)
        ) && !optional
        {
            AtomReading::unknown(FactIssue::RecordOnly)
        } else {
            read(axis, condition).assess_at(at)
        };
        conditions.push(AxisConditionEvaluation {
            reference: ConditionRef {
                recipe_id: owner.into(),
                condition_id: condition.condition.id.clone(),
            },
            reading,
            optional,
        });
    }
    let truth = if conditions.iter().any(|c| c.reading.truth == Truth::True) {
        Truth::True
    } else if conditions.iter().any(|c| c.reading.truth == Truth::Unknown) {
        Truth::Unknown
    } else {
        Truth::False
    };
    let required_unknown = conditions
        .iter()
        .any(|c| !c.optional && c.reading.truth == Truth::Unknown);
    Ok(AxisEvaluation {
        truth,
        required_unknown,
        conditions,
    })
}
