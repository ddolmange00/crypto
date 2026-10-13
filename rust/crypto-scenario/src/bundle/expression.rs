//! Typed boolean expressions compiled to a postfix program. No string eval, IO or data reads.
use crate::recipe::error::RecipeError;
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::level::{AnchorLine, Grade, LevelEventKind, LsmPhase};
use crypto_domain::scenario::{CardVariant, EvidenceSource, EvidenceStance};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Direction, Health, Maturity};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrendFact<T> {
    pub timeframe: Tf,
    pub value: T,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CapabilityFact {
    pub capability: Capability,
    pub state: CapabilityState,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EvidenceFact {
    pub source: EvidenceSource,
    pub stance: EvidenceStance,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub phase: Option<EvidencePhase>,
    #[serde(default, skip_serializing_if = "is_required")]
    pub optional: bool,
}
fn is_required(optional: &bool) -> bool {
    !*optional
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EvidencePhase {
    Regime,
    ScenarioCreate,
    ScenarioInvalidate,
    Entry,
    Management,
}
impl EvidenceFact {
    pub fn provider(&self) -> Option<crate::evidence::EvidenceProvider> {
        crate::evidence::EvidenceProvider::from_source(self.source).filter(|p| p.is_context())
    }
    pub fn is_selected_for(&self, phase: Option<EvidencePhase>) -> bool {
        self.optional && self.phase.is_some() && self.phase == phase && self.provider().is_some()
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Fact {
    Always(bool),
    Direction(TrendFact<Direction>),
    Health(TrendFact<Health>),
    Maturity(TrendFact<Maturity>),
    Alignment(Alignment),
    Grade(Grade),
    /// D-71: the anchor view is a structure zone or an indicator overlay line (D-70).
    AnchorLine(AnchorLine),
    LevelPhase(LsmPhase),
    LevelEvent(LevelEventKind),
    Variant(CardVariant),
    Capability(CapabilityFact),
    Evidence(EvidenceFact),
}

#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ConditionRef {
    pub recipe_id: String,
    pub condition_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Expression {
    Fact(Fact),
    Condition(ConditionRef),
    All(Vec<Expression>),
    Any(Vec<Expression>),
    Not(Box<Expression>),
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Instruction {
    Fact(Fact),
    Condition(u32),
    All(u32),
    Any(u32),
    Not,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Program {
    pub instructions: Vec<Instruction>,
    pub max_stack: u32,
}

enum Task<'a> {
    Visit(&'a Expression),
    Emit(Instruction),
}

/// Postorder without recursive compilation. Empty conjunction/disjunction is never a hidden default.
pub fn compile_expression(
    expression: &Expression,
    conditions: &BTreeMap<ConditionRef, u32>,
    condition_owner: Option<&str>,
) -> Result<Program, RecipeError> {
    compile_expression_checked(expression, conditions, condition_owner, None)
}

pub fn compile_expression_for_phase(
    expression: &Expression,
    conditions: &BTreeMap<ConditionRef, u32>,
    condition_owner: Option<&str>,
    phase: EvidencePhase,
) -> Result<Program, RecipeError> {
    compile_expression_checked(expression, conditions, condition_owner, Some(phase))
}

fn compile_expression_checked(
    expression: &Expression,
    conditions: &BTreeMap<ConditionRef, u32>,
    condition_owner: Option<&str>,
    phase: Option<EvidencePhase>,
) -> Result<Program, RecipeError> {
    let mut work = vec![Task::Visit(expression)];
    let mut instructions = Vec::new();
    while let Some(task) = work.pop() {
        match task {
            Task::Emit(instruction) => instructions.push(instruction),
            Task::Visit(Expression::Fact(fact)) => {
                if matches!(fact, Fact::Evidence(evidence) if !evidence.is_selected_for(phase)) {
                    return Err(RecipeError::rule(
                        "bundle.evidence_authority",
                        "I48 context requires an optional selected provider in its actual phase; other raw evidence remains record-only",
                    ));
                }
                instructions.push(Instruction::Fact(fact.clone()))
            }
            Task::Visit(Expression::Condition(reference)) => {
                let index = conditions
                    .get(reference)
                    .filter(|_| condition_owner == Some(reference.recipe_id.as_str()))
                    .ok_or_else(|| {
                        RecipeError::rule(
                            "bundle.condition",
                            format!("unavailable condition {reference:?}"),
                        )
                    })?;
                instructions.push(Instruction::Condition(*index));
            }
            Task::Visit(Expression::Not(inner)) => {
                work.push(Task::Emit(Instruction::Not));
                work.push(Task::Visit(inner));
            }
            Task::Visit(node @ (Expression::All(_) | Expression::Any(_))) => {
                let (items, all) = match node {
                    Expression::All(items) => (items, true),
                    Expression::Any(items) => (items, false),
                    _ => unreachable!(),
                };
                let count = u32::try_from(items.len())
                    .map_err(|_| RecipeError::rule("bundle.expression", "too many operands"))?;
                if count == 0 {
                    return Err(RecipeError::rule(
                        "bundle.expression",
                        "all/any must not be empty",
                    ));
                }
                work.push(Task::Emit(if all {
                    Instruction::All(count)
                } else {
                    Instruction::Any(count)
                }));
                for item in items.iter().rev() {
                    work.push(Task::Visit(item));
                }
            }
        }
    }
    let mut stack = 0u32;
    let mut max_stack = 0;
    for instruction in &instructions {
        match instruction {
            Instruction::Fact(_) | Instruction::Condition(_) => {
                stack = stack
                    .checked_add(1)
                    .ok_or_else(|| RecipeError::rule("bundle.expression", "stack overflow"))?
            }
            Instruction::All(n) | Instruction::Any(n) => stack = stack - n + 1,
            Instruction::Not => {}
        }
        max_stack = max_stack.max(stack);
    }
    Ok(Program {
        instructions,
        max_stack,
    })
}
