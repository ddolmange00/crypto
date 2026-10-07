//! Owner-bound management filters. These permissions never authorize an order or suppress safety.
use super::binding::read_management_recipe;
use super::compile::BundleIr;
use super::expression::Fact;
use super::program::{
    AtomReading, ProgramEvaluation, Truth, evaluate_program_for_phase as evaluate_program,
};
use super::recipe_ir::ResolvedCondition;
use super::take_profit::{TakeProfitContract, bind_take_profit_contract};
use crate::recipe::RecipeError;
use crate::recipe::package::{AnswerStatus, PyramidEvent};
use crypto_domain::campaign::CampaignPin;
use crypto_domain::num::Ts;
use serde::{Deserialize, Serialize};

/// Optional actions only; common protection, death, reductions and risk gates remain mandatory.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct ManagementPermissions {
    pub build: bool,
    pub pyramid_accept: bool,
    pub pyramid_pullback: bool,
    pub promote: bool,
    pub replan: bool,
}
impl ManagementPermissions {
    /// Primitive-only callers have no package filter. Package runtime must supply its evaluation.
    pub const COMMON: Self = Self {
        build: true,
        pyramid_accept: true,
        pyramid_pullback: true,
        promote: true,
        replan: true,
    };
    pub const DENIED: Self = Self {
        build: false,
        pyramid_accept: false,
        pyramid_pullback: false,
        promote: false,
        replan: false,
    };
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ManagementProgramEvaluation {
    pub take_profit: TakeProfitContract,
    pub build: ProgramEvaluation,
    pub pyramid: ProgramEvaluation,
    pub promote: ProgramEvaluation,
    pub replan: ProgramEvaluation,
    pub permissions: ManagementPermissions,
}

pub fn evaluate_management_programs(
    ir: &BundleIr,
    pin: &CampaignPin,
    at: Ts,
    mut fact: impl FnMut(&Fact) -> AtomReading,
    mut condition: impl FnMut(&ResolvedCondition) -> AtomReading,
) -> Result<ManagementProgramEvaluation, RecipeError> {
    let take_profit = bind_take_profit_contract(ir, pin)?;
    let recipe = read_management_recipe(ir, pin)?;
    let owner = recipe.package.id.as_str();
    let programs = ir.management.get(owner).ok_or_else(|| {
        RecipeError::rule(
            "bundle.management",
            "management program missing for entry owner",
        )
    })?;
    let mut evaluate = |program| {
        evaluate_program(
            program,
            &ir.conditions,
            Some(owner),
            at,
            super::expression::EvidencePhase::Management,
            &mut fact,
            &mut condition,
        )
    };
    let build = evaluate(&programs.build)?;
    let pyramid = evaluate(&programs.pyramid)?;
    let promote = evaluate(&programs.promote)?;
    let replan = evaluate(&programs.replan)?;
    let plan = &recipe.package.pyramid;
    let pyramid_allowed = pyramid.truth == Truth::True && plan.status == AnswerStatus::Declared;
    let permissions = ManagementPermissions {
        build: build.truth == Truth::True,
        pyramid_accept: pyramid_allowed && plan.events.contains(&PyramidEvent::RetestAfterTAccept),
        pyramid_pullback: pyramid_allowed && plan.events.contains(&PyramidEvent::PullbackResume),
        promote: promote.truth == Truth::True,
        replan: replan.truth == Truth::True,
    };
    Ok(ManagementProgramEvaluation {
        take_profit,
        build,
        pyramid,
        promote,
        replan,
        permissions,
    })
}
