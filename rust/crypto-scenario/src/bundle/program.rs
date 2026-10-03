//! Deterministic, bounded postfix evaluation. Unknown observations are never false-by-default.
use super::expression::{ConditionRef, Fact, Instruction, Program};
use super::recipe_ir::ResolvedCondition;
use crate::recipe::RecipeError;
use crypto_domain::num::Ts;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Truth {
    True,
    False,
    Unknown,
}
impl Truth {
    pub fn from_bool(value: bool) -> Self {
        if value { Self::True } else { Self::False }
    }
    pub fn negate(self) -> Self {
        match self {
            Self::True => Self::False,
            Self::False => Self::True,
            Self::Unknown => Self::Unknown,
        }
    }
    fn combine(self, other: Self, all: bool) -> Self {
        let deciding = if all { Self::False } else { Self::True };
        if self == deciding || other == deciding {
            deciding
        } else if self == Self::Unknown || other == Self::Unknown {
            Self::Unknown
        } else {
            self
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum FactIssue {
    Missing,
    Future,
    Expired,
    InvalidObservation,
    Ambiguous,
    Unsupported,
    RecordOnly,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct AtomReading {
    pub truth: Truth,
    pub available_at: Option<Ts>,
    pub valid_until: Option<Ts>,
    pub issue: Option<FactIssue>,
}
impl AtomReading {
    pub fn known(value: bool, at: Ts) -> Self {
        Self {
            truth: Truth::from_bool(value),
            available_at: Some(at),
            valid_until: None,
            issue: None,
        }
    }
    pub fn unknown(issue: FactIssue) -> Self {
        Self {
            truth: Truth::Unknown,
            available_at: None,
            valid_until: None,
            issue: Some(issue),
        }
    }
    /// Recheck the provider's time evidence at the evaluator boundary, including negated atoms.
    pub fn assess_at(mut self, at: Ts) -> Self {
        let issue = match (self.available_at, self.valid_until) {
            (Some(start), Some(end)) if end <= start => Some(FactIssue::InvalidObservation),
            (Some(start), _) if start > at => Some(FactIssue::Future),
            (_, Some(end)) if at >= end => Some(FactIssue::Expired),
            (None, _) if self.truth != Truth::Unknown => Some(FactIssue::Missing),
            _ => self.issue,
        };
        if let Some(issue) = issue {
            self.truth = Truth::Unknown;
            self.issue = Some(issue);
        }
        self
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum AtomReference {
    Fact(Fact),
    Condition(ConditionRef),
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AtomEvaluation {
    pub instruction: u32,
    pub reference: AtomReference,
    pub reading: AtomReading,
}
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ProgramEvaluation {
    pub truth: Truth,
    pub atoms: Vec<AtomEvaluation>,
}

fn invalid(detail: &str) -> RecipeError {
    RecipeError::rule("bundle.program", detail)
}

/// Atom callbacks read explicitly supplied producer facts. Every condition remains owner-bound.
pub fn evaluate_program<F, C>(
    program: &Program,
    conditions: &[ResolvedCondition],
    owner: Option<&str>,
    at: Ts,
    mut fact: F,
    mut condition: C,
) -> Result<ProgramEvaluation, RecipeError>
where
    F: FnMut(&Fact) -> AtomReading,
    C: FnMut(&ResolvedCondition) -> AtomReading,
{
    let capacity =
        usize::try_from(program.max_stack).map_err(|_| invalid("stack bound overflow"))?;
    if capacity == 0 || capacity > program.instructions.len() {
        return Err(invalid("invalid stack bound"));
    }
    let mut stack = Vec::with_capacity(capacity);
    let mut atoms = Vec::new();
    let mut maximum = 0;
    for (index, instruction) in program.instructions.iter().enumerate() {
        match instruction {
            Instruction::Fact(predicate) => {
                let reading = match predicate {
                    Fact::Evidence(_) => AtomReading::unknown(FactIssue::RecordOnly),
                    _ => fact(predicate).assess_at(at),
                };
                stack.push(reading.truth);
                atoms.push(AtomEvaluation {
                    instruction: u32::try_from(index)
                        .map_err(|_| invalid("instruction overflow"))?,
                    reference: AtomReference::Fact(predicate.clone()),
                    reading,
                });
            }
            Instruction::Condition(condition_index) => {
                let resolved = conditions
                    .get(
                        usize::try_from(*condition_index)
                            .map_err(|_| invalid("condition index overflow"))?,
                    )
                    .ok_or_else(|| invalid("condition index out of range"))?;
                if owner != Some(resolved.recipe_id.as_str()) {
                    return Err(invalid("condition owner differs"));
                }
                let reading = condition(resolved).assess_at(at);
                stack.push(reading.truth);
                atoms.push(AtomEvaluation {
                    instruction: u32::try_from(index)
                        .map_err(|_| invalid("instruction overflow"))?,
                    reference: AtomReference::Condition(ConditionRef {
                        recipe_id: resolved.recipe_id.clone(),
                        condition_id: resolved.condition.id.clone(),
                    }),
                    reading,
                });
            }
            Instruction::Not => {
                let value = stack.pop().ok_or_else(|| invalid("not stack underflow"))?;
                stack.push(value.negate());
            }
            Instruction::All(count) | Instruction::Any(count) => {
                let count =
                    usize::try_from(*count).map_err(|_| invalid("operand count overflow"))?;
                if count == 0 || count > stack.len() {
                    return Err(invalid("all/any stack underflow"));
                }
                let all = matches!(instruction, Instruction::All(_));
                let start = stack.len() - count;
                let value = stack[start..]
                    .iter()
                    .copied()
                    .fold(if all { Truth::True } else { Truth::False }, |a, b| {
                        a.combine(b, all)
                    });
                stack.truncate(start);
                stack.push(value);
            }
        }
        maximum = maximum.max(stack.len());
        if maximum > capacity {
            return Err(invalid("declared stack bound exceeded"));
        }
    }
    if stack.len() != 1 || maximum != capacity {
        return Err(invalid("stack result or bound differs"));
    }
    Ok(ProgramEvaluation {
        truth: stack[0],
        atoms,
    })
}
