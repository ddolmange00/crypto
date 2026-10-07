//! Five independent judgments. Pending approval never means permission to create an effect.
use serde::{Deserialize, Serialize};

/// The observed producer slice is authoritative even when registry admission declared READY.
pub fn assess_required_capabilities(
    ir: &super::BundleIr,
    facts: &super::facts::FactSnapshot<'_>,
    at: crypto_domain::num::Ts,
) -> Judgment {
    use super::expression::{CapabilityFact, Fact};
    use crypto_domain::capability::CapabilityState;
    for &capability in &ir.declaration.scope.required_capabilities {
        let reading = facts.read(
            &Fact::Capability(CapabilityFact {
                capability,
                state: CapabilityState::Ready,
            }),
            at,
        );
        if reading.truth != super::program::Truth::True {
            let observed = facts.capabilities.and_then(|caps| match capability {
                crypto_domain::capability::Capability::Ohlcv1m => {
                    caps.bars.get(&crypto_domain::time::Tf::M1).copied()
                }
                crypto_domain::capability::Capability::BookTicker => Some(caps.book),
                crypto_domain::capability::Capability::Funding => Some(caps.funding),
                _ => None,
            });
            return Judgment::refused(format!(
                "PACKAGE_REQUIRED_CAPABILITY_INPUT:{capability:?}:{observed:?}:{:?}",
                reading.issue
            ));
        }
    }
    Judgment::Passed
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "status", rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Judgment {
    Passed,
    Refused { reason: String },
    NotEvaluated { reason: String },
}
impl Judgment {
    pub fn refused(reason: impl Into<String>) -> Self {
        Self::Refused {
            reason: reason.into(),
        }
    }
    pub fn pending(reason: impl Into<String>) -> Self {
        Self::NotEvaluated {
            reason: reason.into(),
        }
    }
    pub fn reason(&self) -> Option<&str> {
        match self {
            Self::Refused { reason } => Some(reason),
            _ => None,
        }
    }
    pub fn passed(&self) -> bool {
        matches!(self, Self::Passed)
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ResearchJudgment {
    pub judgment: Judgment,
    pub purpose: String,
    pub lifecycle: Option<super::super::recipe::package::Lifecycle>,
    pub economic_status: Option<super::source::EconomicStatus>,
    pub promoted: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PackageReadiness {
    pub compatibility: Judgment,
    pub programs: Judgment,
    pub inputs: Judgment,
    pub approval: Judgment,
    pub research: ResearchJudgment,
}
impl PackageReadiness {
    pub fn missing_pin() -> Self {
        Self {
            compatibility: Judgment::refused("PACKAGE_COMPATIBILITY:NO_PACKAGE_PIN"),
            programs: Judgment::pending("PACKAGE_BODY_REQUIRED"),
            inputs: Judgment::pending("DECISION_INPUTS_REQUIRED"),
            approval: Judgment::pending("COMMON_APPROVAL_REQUIRED"),
            research: ResearchJudgment {
                judgment: Judgment::pending("PACKAGE_BODY_REQUIRED"),
                purpose: "UNBOUND".into(),
                lifecycle: None,
                economic_status: None,
                promoted: false,
            },
        }
    }
    pub fn refusal(&self) -> Option<&str> {
        [
            &self.compatibility,
            &self.programs,
            &self.inputs,
            &self.approval,
            &self.research.judgment,
        ]
        .into_iter()
        .find_map(Judgment::reason)
    }
    pub fn ready(&self) -> bool {
        [
            &self.compatibility,
            &self.programs,
            &self.inputs,
            &self.approval,
            &self.research.judgment,
        ]
        .into_iter()
        .all(Judgment::passed)
    }
}
