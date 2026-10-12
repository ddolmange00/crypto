use super::{AdmissionPurpose, PackageRegistry, RegistryError, refused};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::strategy_activation::ActivePackage;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_scenario::recipe::package::{Lifecycle, ScenarioTf};
use std::collections::{BTreeMap, BTreeSet};

pub(super) fn order_active(mut active: Vec<ActivePackage>) -> Vec<ActivePackage> {
    active.sort_by(|a, b| b.priority.cmp(&a.priority).then(a.key.cmp(&b.key)));
    active
}

impl PackageRegistry {
    pub(super) fn capability_state(
        &self,
        symbol: Symbol,
        capability: Capability,
        observed: &BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    ) -> CapabilityState {
        observed
            .get(&(Some(symbol), capability))
            .or_else(|| observed.get(&(None, capability)))
            .or_else(|| {
                self.context
                    .as_ref()
                    .and_then(|context| context.capabilities.get(&(Some(symbol), capability)))
            })
            .or_else(|| {
                self.context
                    .as_ref()
                    .and_then(|context| context.capabilities.get(&(None, capability)))
            })
            .copied()
            .unwrap_or(CapabilityState::Missing)
    }

    pub(super) fn validate_active(
        &self,
        active: &[ActivePackage],
        observed: &BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    ) -> Result<(), RegistryError> {
        self.validate_active_bindings(active, Some(observed))
    }

    /// Immutable body/context validation, also used for historical checkpoint bindings.
    /// Current input readiness remains the responsibility of activation and increase gates.
    pub(super) fn validate_active_structure(
        &self,
        active: &[ActivePackage],
    ) -> Result<(), RegistryError> {
        self.validate_active_bindings(active, None)
    }

    fn validate_active_bindings(
        &self,
        active: &[ActivePackage],
        observed: Option<&BTreeMap<(Option<Symbol>, Capability), CapabilityState>>,
    ) -> Result<(), RegistryError> {
        let context = self
            .context
            .as_ref()
            .ok_or_else(|| refused("registry context is not configured"))?;
        let limits = self
            .limits
            .ok_or_else(|| refused("registry budgets are not configured"))?;
        if active.len() > limits.max_active {
            return Err(refused("active-set budget exceeded"));
        }
        let mut keys = BTreeSet::new();
        for binding in active {
            if !keys.insert(&binding.key) {
                return Err(refused("duplicate package key"));
            }
            let bundle = self
                .catalog
                .fetch(&binding.key)
                .ok_or_else(|| refused("unknown package version"))?;
            let (ir, manifest) = (bundle.ir(), bundle.manifest());
            if binding.content_hash != manifest.content_hash || binding.ir_hash != manifest.ir_hash
            {
                return Err(refused("package content/IR hash differs"));
            }
            if ir.engine_version != context.available.engine_version
                || ir.declaration.compatibility.primitives != context.available.versions
                || ir.common_policy_hash != context.common_policy_hash
            {
                return Err(refused("engine/primitive/common policy is incompatible"));
            }
            if binding.symbols.is_empty()
                || binding.scenario_tfs.is_empty()
                || !binding.symbols.is_subset(&context.symbols)
                || !binding.symbols.is_subset(&ir.declaration.scope.symbols)
                || !binding.scenario_tfs.is_subset(&context.scenario_tfs)
                || !binding.scenario_tfs.iter().all(|tf| match tf {
                    Tf::M15 => ir.declaration.scope.scenario_tfs.contains(&ScenarioTf::M15),
                    Tf::H1 => ir.declaration.scope.scenario_tfs.contains(&ScenarioTf::H1),
                    Tf::H4 => ir.declaration.scope.scenario_tfs.contains(&ScenarioTf::H4),
                    _ => false,
                })
            {
                return Err(refused("activation symbol/TF scope is invalid"));
            }
            if manifest.lifecycle == Lifecycle::Rejected {
                return Err(refused("rejected package lifecycle"));
            }
            if context.purpose == AdmissionPurpose::PromotedPaper {
                // R12 promotion admission must be supplied by a verified evidence reader. Labels/ref
                // strings are not proof. Research/framework admission never claims promotion.
                return Err(refused(
                    "verified paper promotion evidence is not yet supplied (R12)",
                ));
            }
            if let Some(observed) = observed {
                for symbol in &binding.symbols {
                    for capability in &ir.declaration.scope.required_capabilities {
                        if self.capability_state(*symbol, *capability, observed)
                            != CapabilityState::Ready
                        {
                            return Err(refused(format!(
                                "required capability {symbol:?}/{capability:?} is not READY"
                            )));
                        }
                    }
                }
            }
        }
        Ok(())
    }
}
