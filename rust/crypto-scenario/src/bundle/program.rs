//! Deterministic, bounded postfix evaluation. Unknown observations are never false-by-default.
use super::expression::{ConditionRef, EvidencePhase, Fact, Instruction, Program};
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
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub evidence: Option<crate::evidence::context::EvidenceObservation>,
}
impl AtomReading {
    pub fn known(value: bool, at: Ts) -> Self {
        Self {
            truth: Truth::from_bool(value),
            available_at: Some(at),
            valid_until: None,
            issue: None,
            evidence: None,
        }
    }
    pub fn unknown(issue: FactIssue) -> Self {
        Self {
            truth: Truth::Unknown,
            available_at: None,
            valid_until: None,
            issue: Some(issue),
            evidence: None,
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
    /// Expiry of the known proof that decides `truth`; Unknown carries no permission proof.
    /// None on a known result means its deciding proof has no observation expiry.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub valid_until: Option<Ts>,
}

#[derive(Clone, Copy)]
struct ProgramValue {
    truth: Truth,
    valid_until: Option<Ts>,
}
impl ProgramValue {
    fn from_reading(reading: AtomReading) -> Self {
        Self {
            truth: reading.truth,
            valid_until: if reading.truth == Truth::Unknown {
                None
            } else {
                reading.valid_until
            },
        }
    }
    fn combine(self, other: Self, all: bool) -> Self {
        let truth = self.truth.combine(other.truth, all);
        let deciding = if all { Truth::False } else { Truth::True };
        let valid_until = if truth == Truth::Unknown {
            None
        } else if truth == deciding {
            if self.truth != deciding {
                other.valid_until
            } else if other.truth != deciding {
                self.valid_until
            } else {
                match (self.valid_until, other.valid_until) {
                    (Some(a), Some(b)) => Some(a.max(b)),
                    _ => None,
                }
            }
        } else {
            match (self.valid_until, other.valid_until) {
                (Some(a), Some(b)) => Some(a.min(b)),
                (value, None) | (None, value) => value,
            }
        };
        Self { truth, valid_until }
    }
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
    fact: F,
    condition: C,
) -> Result<ProgramEvaluation, RecipeError>
where
    F: FnMut(&Fact) -> AtomReading,
    C: FnMut(&ResolvedCondition) -> AtomReading,
{
    evaluate_program_checked(program, conditions, owner, at, None, fact, condition)
}

pub fn evaluate_program_for_phase<F, C>(
    program: &Program,
    conditions: &[ResolvedCondition],
    owner: Option<&str>,
    at: Ts,
    phase: EvidencePhase,
    fact: F,
    condition: C,
) -> Result<ProgramEvaluation, RecipeError>
where
    F: FnMut(&Fact) -> AtomReading,
    C: FnMut(&ResolvedCondition) -> AtomReading,
{
    evaluate_program_checked(program, conditions, owner, at, Some(phase), fact, condition)
}

fn evaluate_program_checked<F, C>(
    program: &Program,
    conditions: &[ResolvedCondition],
    owner: Option<&str>,
    at: Ts,
    phase: Option<EvidencePhase>,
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
                    Fact::Evidence(evidence) if !evidence.is_selected_for(phase) => {
                        AtomReading::unknown(FactIssue::RecordOnly)
                    }
                    Fact::Evidence(selection) => {
                        validate_context_reading(selection, fact(predicate), at)
                    }
                    _ => fact(predicate).assess_at(at),
                };
                stack.push(ProgramValue::from_reading(reading));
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
                stack.push(ProgramValue::from_reading(reading));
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
                stack.push(ProgramValue {
                    truth: value.truth.negate(),
                    ..value
                });
            }
            Instruction::All(count) | Instruction::Any(count) => {
                let count =
                    usize::try_from(*count).map_err(|_| invalid("operand count overflow"))?;
                if count == 0 || count > stack.len() {
                    return Err(invalid("all/any stack underflow"));
                }
                let all = matches!(instruction, Instruction::All(_));
                let start = stack.len() - count;
                let value = stack[start..].iter().copied().fold(
                    ProgramValue {
                        truth: if all { Truth::True } else { Truth::False },
                        valid_until: None,
                    },
                    |a, b| a.combine(b, all),
                );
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
        truth: stack[0].truth,
        atoms,
        valid_until: stack[0].valid_until,
    })
}

fn validate_context_reading(
    selection: &super::expression::EvidenceFact,
    reading: AtomReading,
    at: Ts,
) -> AtomReading {
    use crate::evidence::EvidenceVerdict as V;
    use crypto_domain::scenario::EvidenceStance as S;
    let Some(observation) = reading.evidence else {
        return if reading.truth == Truth::Unknown {
            reading.assess_at(at)
        } else {
            AtomReading::unknown(FactIssue::InvalidObservation)
        };
    };
    let directional = matches!(
        (observation.verdict, selection.stance),
        (V::Supporting, S::Supporting) | (V::Conflicting, S::Conflicting)
    );
    let expected = if observation.verdict == V::Unknown {
        Truth::Unknown
    } else {
        Truth::from_bool(directional)
    };
    if selection.provider() != Some(observation.provider)
        || observation.source != selection.source
        || observation.family != observation.provider.family()
        || observation.source_ref.provider() != observation.provider
        || reading.available_at != observation.available_at
        || reading.valid_until != observation.valid_until
        || reading.truth != expected
        || (observation.verdict == V::Unknown) != observation.unknown_reason.is_some()
        || (observation.verdict == V::Unknown
            && (observation.value_e8.is_some() || observation.provenance.is_some()))
        || (observation.verdict != V::Unknown
            && (observation.value_e8.is_none()
                || observation.assessed_at > at
                || observation.provenance != Some(crypto_domain::envelope::Provenance::CModelled)
                || observation
                    .source_at
                    .is_none_or(|v| v > observation.assessed_at)
                || observation
                    .available_at
                    .is_none_or(|v| v > observation.assessed_at)
                || observation.source_at > observation.available_at
                || observation
                    .valid_until
                    .is_none_or(|v| observation.available_at.is_none_or(|a| v <= a))))
    {
        return AtomReading {
            evidence: Some(observation),
            ..AtomReading::unknown(FactIssue::InvalidObservation)
        };
    }
    reading.assess_at(at)
}
