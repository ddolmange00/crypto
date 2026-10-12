//! Explicit registry configuration + sealed bodies, loaded before deriving a run identity.
use super::{
    AdmissionPurpose, PackageRegistry, RegistryContext, RegistryError, RegistryLimits, refused,
};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::config::validate_config_tree;
use crypto_domain::fingerprint::SemanticFingerprint;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::strategy_activation::RegistrySnapshot;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_scenario::bundle::BundleCatalog;
use crypto_scenario::cards::policy::ScenarioPolicy;
use crypto_scenario::recipe::CampaignCommonBounds;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;
pub const SETUP_SCHEMA: &str = "crypto.v3.registry_setup.v1";
/// unverified initial parser resource ceiling, independent of untrusted file-declared budgets.
pub const MAX_SETUP_BYTES: usize = 128 * 1024;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RegistryDeclaration {
    pub schema: String,
    pub purpose: AdmissionPurpose,
    pub limits: RegistryLimits,
    pub initial: RegistrySnapshot,
}

/// Validated source snapshot. Identity and assembly use these exact same loaded bodies.
pub struct RegistrySetup {
    declaration: RegistryDeclaration,
    catalog: BundleCatalog,
}

#[derive(Serialize)]
#[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident auxiliary seed (live/recorder/resident/aux_seed.rs).
pub(crate) struct RegistrySetupCapture<'a> {
    declaration: &'a RegistryDeclaration,
    bundles: Vec<(
        &'a crypto_scenario::bundle::BundleIr,
        &'a crypto_scenario::bundle::BundleManifest,
    )>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
#[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident auxiliary seed (live/recorder/resident/aux_seed.rs).
pub(crate) struct RegistrySetupSnapshot {
    declaration: RegistryDeclaration,
    bundles: Vec<(
        crypto_scenario::bundle::BundleIr,
        crypto_scenario::bundle::BundleManifest,
    )>,
}

impl RegistrySetupSnapshot {
    /// Restore through the original frozen-body validator. This never re-reads declarations,
    /// changes membership, selects a newer version, or activates a registry command.
    #[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident auxiliary seed (live/recorder/resident/aux_seed.rs).
    pub(crate) fn restore(self) -> Result<RegistrySetup, RegistryError> {
        if self.declaration.schema != SETUP_SCHEMA
            || self.bundles.len() > self.declaration.limits.max_package_versions
            || self.declaration.initial.active
                != super::admission::order_active(self.declaration.initial.active.clone())
        {
            return Err(refused(
                "original registry declaration/membership budget differs",
            ));
        }
        let mut catalog = BundleCatalog::default();
        let mut remaining = self.declaration.limits.max_frozen_bytes;
        for (ir, manifest) in self.bundles {
            let bytes = crypto_domain::canonical::encode_canonical(
                &serde_json::to_value(&ir).map_err(|e| refused(e.to_string()))?,
            )
            .map_err(|e| refused(e.to_string()))?;
            remaining = remaining
                .checked_sub(bytes.len())
                .ok_or_else(|| refused("original catalog frozen-byte budget exceeded"))?;
            let available = AvailablePrimitives::v3_initial(&ir.engine_version);
            let bundle = crypto_scenario::bundle::load_frozen_bundle(
                &bytes,
                &available,
                &CampaignCommonBounds::INITIAL,
                &ScenarioPolicy::for_engine(&ir.engine_version),
            )
            .map_err(|e| refused(e.to_string()))?;
            if &manifest != bundle.manifest() {
                return Err(refused("original compiled bundle manifest/body differs"));
            }
            catalog.insert(bundle).map_err(|e| refused(e.to_string()))?;
        }
        Ok(RegistrySetup {
            declaration: self.declaration,
            catalog,
        })
    }
}

impl RegistrySetup {
    #[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident auxiliary seed (live/recorder/resident/aux_seed.rs).
    pub(crate) fn capture(&self) -> RegistrySetupCapture<'_> {
        RegistrySetupCapture {
            declaration: &self.declaration,
            bundles: self
                .catalog
                .iter()
                .map(|(_, bundle)| (bundle.ir(), bundle.manifest()))
                .collect(),
        }
    }
    pub fn load(path: &Path, packages: &Path) -> Result<Self, RegistryError> {
        let bytes = crate::bundle_cli::read_bounded(path, MAX_SETUP_BYTES)
            .map_err(|e| refused(e.to_string()))?;
        let text = std::str::from_utf8(&bytes).map_err(|e| refused(e.to_string()))?;
        let table: toml::Table = text
            .parse()
            .map_err(|e: toml::de::Error| refused(e.to_string()))?;
        let tree = serde_json::to_value(table).map_err(|e| refused(e.to_string()))?;
        validate_config_tree(&tree).map_err(|e| refused(e.to_string()))?;
        let mut declaration: RegistryDeclaration =
            serde_json::from_value(tree).map_err(|e| refused(e.to_string()))?;
        if declaration.schema != SETUP_SCHEMA {
            return Err(refused("unsupported registry setup schema"));
        }
        declaration.initial.active = super::admission::order_active(declaration.initial.active);
        let catalog = crate::bundle_cli::load_bundle_catalog_bounded(
            packages,
            declaration.limits.max_package_versions,
            declaration.limits.max_frozen_bytes,
        )
        .map_err(|e| refused(e.to_string()))?;
        Ok(Self {
            declaration,
            catalog,
        })
    }
    /// Parsed controls + complete catalog membership. Comments/path names do not change semantics.
    pub fn identity_hash(&self) -> Result<Digest32, RegistryError> {
        let members: Vec<_> = self
            .catalog
            .iter()
            .map(|(key, bundle)| {
                (
                    key,
                    bundle.manifest().content_hash,
                    bundle.manifest().ir_hash,
                )
            })
            .collect();
        canonical_digest("crypto.v3.RegistrySetup.v1", &(&self.declaration, members))
            .map_err(|e| refused(e.to_string()))
    }

    /// Selected immutable bodies only; no provider files or current registry are re-read.
    pub fn read_selected_context_providers(
        &self,
    ) -> Result<BTreeSet<crypto_scenario::evidence::EvidenceProvider>, RegistryError> {
        let mut providers = BTreeSet::new();
        for active in &self.declaration.initial.active {
            let bundle = self.catalog.fetch(&active.key)
                .ok_or_else(|| refused("selected context package body missing"))?;
            if bundle.manifest().content_hash != active.content_hash
                || bundle.manifest().ir_hash != active.ir_hash
                || bundle.ir().engine_version != crate::replay::kernel_run::KERNEL_ENGINE_VERSION {
                return Err(refused("selected context package identity/engine differs"));
            }
            providers.extend(crypto_scenario::bundle::support::read_selected_context_providers(bundle.ir())
                .map_err(refused)?);
        }
        Ok(providers)
    }

    /// The run's lanes (STRATEGY D-50): `base` (the run's declared sTFs) with every scenario TF an
    /// initially active binding declares added, ascending (`Tf` order: 15m < 1H < 4H). A registry
    /// whose bindings stay within `base` (every 1H · 4H registry over a 1H · 4H run) returns `base`
    /// unchanged; a binding with `scenario_tfs = ["M15"]` adds the 15m lane. Admission still checks
    /// each binding against the package's declared scope; a declared TF that is no scenario TF is
    /// not added (admission refuses that binding).
    pub fn compute_run_stfs(&self, base: &[Tf]) -> Vec<Tf> {
        let mut stfs: BTreeSet<Tf> = base.iter().copied().collect();
        for active in &self.declaration.initial.active {
            let declared = active.scenario_tfs.iter().copied();
            stfs.extend(declared.filter(|tf| crypto_domain::level::is_scenario_tf(*tf)));
        }
        stfs.into_iter().collect()
    }

    pub fn assemble(
        self,
        fingerprint: &SemanticFingerprint,
        config_hash: Digest32,
        symbols: BTreeSet<Symbol>,
        scenario_tfs: BTreeSet<Tf>,
        common: &ScenarioPolicy,
        capabilities: BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    ) -> Result<PackageRegistry, RegistryError> {
        if fingerprint.config_hashes.get("registry_input") != Some(&self.identity_hash()?) {
            return Err(refused("registry setup changed before assembly"));
        }
        let context = RegistryContext {
            available: AvailablePrimitives::v3_initial(&fingerprint.engine_version),
            common_policy_hash: canonical_digest(
                "crypto.v3.BundleCommonPolicy.v1",
                &(common, CampaignCommonBounds::INITIAL),
            )
            .map_err(|e| refused(e.to_string()))?,
            policy_fingerprint: fingerprint
                .policy_fingerprint()
                .map_err(|e| refused(e.to_string()))?,
            config_hash,
            symbols,
            scenario_tfs,
            capabilities,
            purpose: self.declaration.purpose,
        };
        PackageRegistry::create(
            self.catalog,
            context,
            self.declaration.limits,
            self.declaration.initial,
        )
    }
}
