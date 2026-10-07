use super::{PackageRegistry, RegistryError, refused};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::scenario::{CardKind, CardVariant};
use crypto_domain::strategy_activation::PackagePin;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_scenario::bundle::CompiledBundle;
use std::collections::BTreeMap;

impl PackageRegistry {
    /// Static compatibility and consumer support only; never an input or capital approval.
    pub fn require_entry_programs(&self, pin: &PackagePin) -> Result<(), RegistryError> {
        let bundle = self
            .fetch_pinned(pin)
            .map_err(|e| refused(format!("PACKAGE_COMPATIBILITY:{e}")))?;
        self.validate_current_compatibility(bundle)?;
        self.program_support
            .get(&pin.key)
            .ok_or_else(|| refused("PACKAGE_PROGRAM_UNSUPPORTED:body"))?
            .clone()
            .map_err(refused)
    }

    pub(super) fn validate_current_compatibility(
        &self,
        bundle: &CompiledBundle,
    ) -> Result<(), RegistryError> {
        let context = self
            .context
            .as_ref()
            .ok_or_else(|| refused("PACKAGE_COMPATIBILITY:context"))?;
        let ir = bundle.ir();
        if ir.schema != crypto_domain::strategy::BUNDLE_IR_SCHEMA
            || ir.engine_version != context.available.engine_version
            || ir.declaration.compatibility.primitives != context.available.versions
            || ir.common_policy_hash != context.common_policy_hash
        {
            return Err(refused(
                "PACKAGE_COMPATIBILITY:engine/schema/primitive/common_policy",
            ));
        }
        Ok(())
    }

    /// Ordered by declared priority, then immutable key; input directory order has no authority.
    pub fn select_pins(
        &self,
        symbol: Symbol,
        tf: Tf,
        variant: CardVariant,
        kind: CardKind,
        observed: &BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    ) -> Result<Vec<PackagePin>, RegistryError> {
        Ok(self
            .select_scoped_pins(symbol, tf, variant, kind)?
            .into_iter()
            .filter(|pin| {
                self.assess_increase_inputs(pin, symbol, tf, observed)
                    .passed()
            })
            .collect())
    }

    pub(super) fn select_scoped_pins(
        &self,
        symbol: Symbol,
        tf: Tf,
        variant: CardVariant,
        kind: CardKind,
    ) -> Result<Vec<PackagePin>, RegistryError> {
        let context = self
            .context
            .as_ref()
            .ok_or_else(|| refused("registry context is not configured"))?;
        let mut pins = Vec::new();
        for binding in &self.snapshot().active {
            let bundle = self
                .catalog
                .fetch(&binding.key)
                .ok_or_else(|| refused("active package body missing"))?;
            if !binding.symbols.contains(&symbol)
                || !binding.scenario_tfs.contains(&tf)
                || !bundle.ir().declaration.scope.variants.contains(&variant)
                || !bundle.ir().recipes.values().any(|recipe| {
                    recipe.package.scope.card_kinds.contains(&kind)
                        && recipe.package.scope.variants.contains(&variant)
                })
            {
                continue;
            }
            pins.push(PackagePin {
                key: binding.key.clone(),
                content_hash: binding.content_hash,
                ir_hash: binding.ir_hash,
                ir_schema: bundle.ir().schema.clone(),
                engine_version: bundle.ir().engine_version.clone(),
                primitive_versions: bundle.ir().declaration.compatibility.primitives.clone(),
                common_policy_hash: bundle.ir().common_policy_hash,
                policy_fingerprint: context.policy_fingerprint,
                config_hash: context.config_hash,
                registry_generation: self.snapshot().generation,
            });
        }
        Ok(pins)
    }
    pub fn fetch_pinned(&self, pin: &PackagePin) -> Result<&CompiledBundle, RegistryError> {
        if self
            .journal
            .generations
            .get(&pin.registry_generation)
            .is_none_or(|bindings| {
                !bindings.iter().any(|binding| {
                    binding.key == pin.key
                        && binding.content_hash == pin.content_hash
                        && binding.ir_hash == pin.ir_hash
                })
            })
        {
            return Err(refused(
                "pin does not belong to a retained registry generation: protect only",
            ));
        }
        let context = self
            .context
            .as_ref()
            .ok_or_else(|| refused("registry context is not configured"))?;
        let bundle = self
            .catalog
            .fetch(&pin.key)
            .ok_or_else(|| refused("pinned package body missing: protect only"))?;
        let (ir, manifest) = (bundle.ir(), bundle.manifest());
        if manifest.content_hash != pin.content_hash
            || manifest.ir_hash != pin.ir_hash
            || ir.schema != pin.ir_schema
            || ir.engine_version != pin.engine_version
            || ir.declaration.compatibility.primitives != pin.primitive_versions
            || ir.common_policy_hash != pin.common_policy_hash
            || context.config_hash != pin.config_hash
            || context.policy_fingerprint != pin.policy_fingerprint
        {
            return Err(refused("pinned identity differs: protect only"));
        }
        Ok(bundle)
    }
    /// Deactivation stops risk increase, never this pin's body lookup for reduction/protection.
    pub fn can_increase(
        &self,
        pin: &PackagePin,
        symbol: Symbol,
        tf: Tf,
        observed: &BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    ) -> bool {
        if Self::has_process_data_gap(observed) || self.assess_readiness(pin).refusal().is_some() {
            return false;
        }
        let Ok(bundle) = self.fetch_pinned(pin) else {
            return false;
        };
        self.snapshot().active.iter().any(|binding| {
            binding.key == pin.key
                && binding.content_hash == pin.content_hash
                && binding.ir_hash == pin.ir_hash
                && binding.symbols.contains(&symbol)
                && binding.scenario_tfs.contains(&tf)
        }) && bundle
            .ir()
            .declaration
            .scope
            .required_capabilities
            .iter()
            .all(|cap| self.capability_state(symbol, *cap, observed) == CapabilityState::Ready)
    }
}
