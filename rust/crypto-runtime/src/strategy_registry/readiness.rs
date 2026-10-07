use super::{AdmissionPurpose, PackageRegistry};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::strategy_activation::PackagePin;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_scenario::bundle::readiness::{Judgment, PackageReadiness, ResearchJudgment};
use crypto_scenario::recipe::package::Lifecycle;
use std::collections::BTreeMap;

impl PackageRegistry {
    /// Process DATA_GAP is independent of package capability declarations and symbol overrides.
    pub(super) fn has_process_data_gap(
        observed: &BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    ) -> bool {
        observed
            .get(&(None, Capability::Ohlcv1m))
            .is_some_and(|state| *state != CapabilityState::Ready)
    }

    pub fn assess_readiness(&self, pin: &PackagePin) -> PackageReadiness {
        let mut result = PackageReadiness {
            compatibility: Judgment::Passed,
            programs: Judgment::pending("COMPATIBILITY_REQUIRED"),
            inputs: Judgment::pending("DECISION_INPUTS_REQUIRED"),
            approval: Judgment::pending("COMMON_APPROVAL_REQUIRED"),
            research: ResearchJudgment {
                judgment: Judgment::pending("COMPATIBILITY_REQUIRED"),
                purpose: self
                    .context
                    .as_ref()
                    .map_or("UNCONFIGURED", |c| match c.purpose {
                        AdmissionPurpose::FrameworkQualification => "FRAMEWORK_QUALIFICATION",
                        AdmissionPurpose::Research => "RESEARCH",
                        AdmissionPurpose::PromotedPaper => "PROMOTED_PAPER",
                    })
                    .into(),
                lifecycle: None,
                economic_status: None,
                promoted: false,
            },
        };
        let bundle = match self.fetch_pinned(pin) {
            Ok(bundle) => bundle,
            Err(error) => {
                result.compatibility = Judgment::refused(format!("PACKAGE_COMPATIBILITY:{error}"));
                return result;
            }
        };
        if let Err(error) = self.validate_current_compatibility(bundle) {
            result.compatibility = Judgment::refused(error.0);
        }
        result.programs = match self.program_support.get(&pin.key) {
            Some(Ok(())) => Judgment::Passed,
            Some(Err(error)) => Judgment::refused(error.clone()),
            None => Judgment::refused("PACKAGE_PROGRAM_UNSUPPORTED:body"),
        };
        let d = &bundle.ir().declaration;
        result.research.lifecycle = Some(d.lifecycle);
        result.research.economic_status = Some(d.verification.economic_status);
        result.research.judgment = match self.context.as_ref().map(|c| c.purpose) {
            _ if d.lifecycle == Lifecycle::Rejected => {
                Judgment::refused("PACKAGE_RESEARCH_REJECTED")
            }
            Some(AdmissionPurpose::FrameworkQualification | AdmissionPurpose::Research) => {
                Judgment::Passed
            }
            _ => Judgment::refused("PACKAGE_RESEARCH_PROMOTION_UNVERIFIED"),
        };
        result
    }

    pub fn assess_increase_inputs(
        &self,
        pin: &PackagePin,
        symbol: Symbol,
        tf: Tf,
        observed: &BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    ) -> Judgment {
        if Self::has_process_data_gap(observed) {
            return Judgment::refused("PROCESS_DATA_GAP");
        }
        let bundle = match self.fetch_pinned(pin) {
            Ok(bundle) => bundle,
            Err(error) => return Judgment::refused(format!("PACKAGE_COMPATIBILITY:{error}")),
        };
        if !self.snapshot().active.iter().any(|b| {
            b.key == pin.key
                && b.content_hash == pin.content_hash
                && b.ir_hash == pin.ir_hash
                && b.symbols.contains(&symbol)
                && b.scenario_tfs.contains(&tf)
        }) {
            return Judgment::refused("PACKAGE_INACTIVE_OR_OUT_OF_SCOPE");
        }
        for capability in &bundle.ir().declaration.scope.required_capabilities {
            let value = self.capability_state(symbol, *capability, observed);
            if value != CapabilityState::Ready {
                return Judgment::refused(format!(
                    "PACKAGE_REQUIRED_CAPABILITY:{capability:?}:{value:?}"
                ));
            }
        }
        Judgment::Passed
    }
}
