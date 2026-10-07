//! Pure full-package registry. Bodies are shared and retained across deactivation; no effects.
mod admission;
mod cards;
mod checkpoint;
mod commands;
mod readiness;
mod selection;
pub use cards::RegistryCardSelector;
pub use checkpoint::RegistryOwnerSnapshot;
pub mod bootstrap;
pub use commands::CommandResult;
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::strategy_activation::{ActivationReceipt, RegistrySnapshot};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_scenario::bundle::BundleCatalog;
use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AdmissionPurpose {
    Research,
    FrameworkQualification,
    PromotedPaper,
}

/// Supplied by trusted assembly, never read from a strategy declaration.
#[derive(Debug, Clone)]
pub struct RegistryContext {
    pub available: AvailablePrimitives,
    pub common_policy_hash: Digest32,
    pub policy_fingerprint: Digest32,
    pub config_hash: Digest32,
    pub symbols: BTreeSet<Symbol>,
    pub scenario_tfs: BTreeSet<Tf>,
    pub capabilities: BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    pub purpose: AdmissionPurpose,
}

/// Explicit memory budgets. Exhaustion refuses changes; it never forgets nonce evidence.
#[derive(Debug, Clone, Copy, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RegistryLimits {
    pub max_package_versions: usize,
    pub max_frozen_bytes: usize,
    pub max_active: usize,
    pub max_command_receipts: usize,
    pub max_request_bytes: usize,
}

#[derive(Debug, thiserror::Error)]
#[error("package registry: {0}")]
pub struct RegistryError(pub String);
pub(super) fn refused(reason: impl Into<String>) -> RegistryError {
    RegistryError(reason.into())
}

#[derive(Debug, Clone, Default, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RegistryJournal {
    pub snapshot: RegistrySnapshot,
    pub receipts: BTreeMap<String, ActivationReceipt>,
    pub generations: BTreeMap<u64, Vec<crypto_domain::strategy_activation::ActivePackage>>,
}

#[derive(Debug, Clone, Default)]
pub struct PackageRegistry {
    catalog: Arc<BundleCatalog>,
    program_support: Arc<BTreeMap<crypto_domain::strategy::PackageKey, Result<(), String>>>,
    context: Option<Arc<RegistryContext>>,
    limits: Option<RegistryLimits>,
    journal: Arc<RegistryJournal>,
}

impl PackageRegistry {
    pub fn create(
        catalog: BundleCatalog,
        context: RegistryContext,
        limits: RegistryLimits,
        initial: RegistrySnapshot,
    ) -> Result<Self, RegistryError> {
        if limits.max_active == 0
            || limits.max_command_receipts == 0
            || limits.max_request_bytes == 0
            || catalog.len() > limits.max_package_versions
        {
            return Err(refused("invalid or exceeded registry memory budget"));
        }
        let bytes = catalog.iter().try_fold(0usize, |total, (_, bundle)| {
            total
                .checked_add(bundle.frozen().len())
                .ok_or_else(|| refused("catalog byte overflow"))
        })?;
        if bytes > limits.max_frozen_bytes {
            return Err(refused("catalog frozen-byte budget exceeded"));
        }
        let program_support = catalog
            .iter()
            .map(|(key, bundle)| {
                (
                    key.clone(),
                    crypto_scenario::bundle::support::validate_program_support(bundle.ir()),
                )
            })
            .collect();
        let mut result = Self {
            catalog: Arc::new(catalog),
            program_support: Arc::new(program_support),
            context: Some(Arc::new(context)),
            limits: Some(limits),
            journal: Arc::new(RegistryJournal::default()),
        };
        result.validate_active(&initial.active, &BTreeMap::new())?;
        let snapshot = RegistrySnapshot {
            generation: initial.generation,
            active: admission::order_active(initial.active),
        };
        if snapshot.generation != 0 || !snapshot.active.is_empty() {
            Arc::make_mut(&mut result.journal)
                .generations
                .insert(snapshot.generation, snapshot.active.clone());
        }
        Arc::make_mut(&mut result.journal).snapshot = snapshot;
        result.active_hash()?;
        Ok(result)
    }
    pub fn journal(&self) -> &RegistryJournal {
        &self.journal
    }
    pub fn snapshot(&self) -> &RegistrySnapshot {
        &self.journal.snapshot
    }
    pub fn read_limits(&self) -> Option<RegistryLimits> {
        self.limits
    }
    pub fn is_pristine(&self) -> bool {
        self.journal.as_ref() == &RegistryJournal::default()
    }
    pub fn state_hash(&self) -> Result<Digest32, RegistryError> {
        canonical_digest("crypto.v3.RegistryJournal.v1", self.journal.as_ref())
            .map_err(|e| refused(e.to_string()))
    }
    pub fn active_hash(&self) -> Result<Digest32, RegistryError> {
        canonical_digest("crypto.v3.RegistryActive.v1", self.snapshot())
            .map_err(|e| refused(e.to_string()))
    }
    /// Recovery verifies every original request by replay; this is a cross-check, not a trust API.
    pub fn validate_journal(&self, expected: &RegistryJournal) -> Result<(), RegistryError> {
        if self.journal.as_ref() != expected {
            return Err(refused("replayed registry journal differs"));
        }
        Ok(())
    }
}
