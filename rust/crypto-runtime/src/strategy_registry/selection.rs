use super::{PackageRegistry, RegistryError, refused};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::scenario::{CardKind, CardVariant};
use crypto_domain::strategy_activation::PackagePin;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_scenario::bundle::CompiledBundle;
use std::collections::BTreeMap;

impl PackageRegistry {
    /// I41 can bind immutable identities, but the I42/I43 program consumers are not
    /// integrated yet. Technical activation must never authorize a common-policy
    /// fallback that ignores the package's declared regime, entry or management.
    pub fn require_entry_programs(&self, pin: &PackagePin) -> Result<(), RegistryError> {
        self.fetch_pinned(pin)?;
        Err(refused(
            "PACKAGE_PROGRAMS_UNBOUND: I42/I43 execution is unavailable",
        ))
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
                || bundle
                    .ir()
                    .declaration
                    .scope
                    .required_capabilities
                    .iter()
                    .any(|cap| {
                        self.capability_state(symbol, *cap, observed) != CapabilityState::Ready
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
