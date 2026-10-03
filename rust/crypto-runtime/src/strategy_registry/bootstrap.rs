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

impl RegistrySetup {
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
