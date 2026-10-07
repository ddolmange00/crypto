//! Authored package registry for an isolated normal-history kernel, never operational activation.
use super::{Fallible, first_trade_fixture, kernel_fixture};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::strategy_activation::{ActivePackage, RegistrySnapshot};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_runtime::bundle_cli::load_bundle_catalog;
use crypto_runtime::kernel::KernelConfig;
use crypto_runtime::replay::kernel_run::KERNEL_ENGINE_VERSION;
use crypto_runtime::strategy_registry::{
    AdmissionPurpose, PackageRegistry, RegistryContext, RegistryLimits,
};
use crypto_scenario::bundle::BundleCatalog;
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::recipe::CampaignCommonBounds;
use std::collections::BTreeSet;

pub(super) fn config(id: &str, symbol: Symbol) -> Fallible<KernelConfig> {
    // Keep F1's actual common sizing/allocation policies and exchange specs unchanged.
    let mut config = first_trade_fixture::config()?;
    let loaded = load_bundle_catalog(&kernel_fixture::repo_root().join("strategies"))?;
    let bundle = loaded
        .iter()
        .find(|(key, bundle)| {
            key.id == id
                && key.version == "1.0.8"
                && bundle.ir().engine_version == KERNEL_ENGINE_VERSION
        })
        .map(|(_, bundle)| bundle)
        .ok_or("authored current-engine frozen package")?;
    let active = ActivePackage {
        key: bundle.manifest().key.clone(),
        content_hash: bundle.manifest().content_hash,
        ir_hash: bundle.manifest().ir_hash,
        priority: 5,
        symbols: BTreeSet::from([symbol]),
        scenario_tfs: BTreeSet::from([Tf::H1, Tf::H4]),
    };
    let mut catalog = BundleCatalog::default();
    catalog.insert(bundle.clone())?;
    config.package_registry = PackageRegistry::create(
        catalog,
        RegistryContext {
            available: AvailablePrimitives::v3_initial(KERNEL_ENGINE_VERSION),
            common_policy_hash: canonical_digest(
                "crypto.v3.BundleCommonPolicy.v1",
                &(ScenarioPolicy::v3_initial(), CampaignCommonBounds::INITIAL),
            )?,
            policy_fingerprint: Digest32([3; 32]),
            config_hash: config.config_hash,
            symbols: BTreeSet::from([Symbol::BTC, Symbol::ETH]),
            scenario_tfs: BTreeSet::from([Tf::H1, Tf::H4]),
            capabilities: [Symbol::BTC, Symbol::ETH]
                .into_iter()
                .map(|symbol| ((Some(symbol), Capability::Ohlcv1m), CapabilityState::Ready))
                .collect(),
            purpose: AdmissionPurpose::FrameworkQualification,
        },
        RegistryLimits {
            max_package_versions: 4,
            max_frozen_bytes: 256 * 1024,
            max_active: 4,
            max_command_receipts: 8,
            max_request_bytes: 64 * 1024,
        },
        RegistrySnapshot {
            generation: 0,
            active: vec![active],
        },
    )?;
    assert!(config.injections.is_empty() && config.recipes.is_empty());
    Ok(config)
}
