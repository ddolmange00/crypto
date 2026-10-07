//! Rebind a checked journal to the exact trusted bootstrap catalog/context. This imports no
//! declaration or executable body. The outer checkpoint owns artifact/ledger authenticity.
use super::*;
use crypto_domain::num::Ts;
use crypto_domain::strategy_activation::ActivationVerdict;
use serde::{Deserialize, Serialize};

const SCHEMA: &str = "crypto.v3.RegistryOwnerSnapshot.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RegistryOwnerSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub binding_hash: Digest32,
    pub journal: RegistryJournal,
}

impl PackageRegistry {
    /// Includes every retained body and trusted input default, not only currently active keys.
    fn binding_hash(&self) -> Result<Digest32, RegistryError> {
        let bodies: Vec<_> = self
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
        let context = self.context.as_ref().map(|c| {
            (
                (&c.available.engine_version, &c.available.versions),
                c.common_policy_hash,
                c.policy_fingerprint,
                c.config_hash,
                &c.symbols,
                &c.scenario_tfs,
                c.capabilities.iter().collect::<Vec<_>>(),
                c.purpose,
            )
        });
        canonical_digest(
            "crypto.v3.RegistryOwnerBinding.v1",
            &(bodies, context, self.limits),
        )
        .map_err(|e| refused(e.to_string()))
    }

    pub fn capture_owner_snapshot(&self, at: Ts) -> Result<RegistryOwnerSnapshot, RegistryError> {
        if self.journal.receipts.values().any(|r| r.applied_at > at) {
            return Err(refused("future registry receipt at checkpoint cut"));
        }
        Ok(RegistryOwnerSnapshot {
            schema: SCHEMA.into(),
            captured_at: at,
            binding_hash: self.binding_hash()?,
            journal: self.journal.as_ref().clone(),
        })
    }

    /// `self` is the trusted original bootstrap (or a verified earlier prefix). Journal replay
    /// authority comes from the outer immutable checkpoint; structural checks cannot establish it.
    pub fn restore_owner_snapshot_checked(
        &self,
        snapshot: RegistryOwnerSnapshot,
        at: Ts,
    ) -> Result<Self, RegistryError> {
        if snapshot.schema != SCHEMA
            || snapshot.captured_at != at
            || snapshot.binding_hash != self.binding_hash()?
        {
            return Err(refused(
                "registry snapshot schema/cut/catalog/context differs",
            ));
        }
        self.validate_checkpoint_journal(&snapshot.journal, at)?;
        let mut restored = self.clone();
        restored.journal = Arc::new(snapshot.journal);
        Ok(restored)
    }

    fn validate_checkpoint_journal(
        &self,
        journal: &RegistryJournal,
        at: Ts,
    ) -> Result<(), RegistryError> {
        let Some(limits) = self.limits else {
            return if journal == &RegistryJournal::default() {
                Ok(())
            } else {
                Err(refused(
                    "unconfigured registry cannot import an active journal",
                ))
            };
        };
        if journal.receipts.len() > limits.max_command_receipts
            || journal.generations.len() > limits.max_command_receipts.saturating_add(1)
            || journal.snapshot.generation < self.snapshot().generation
            || !self
                .journal
                .receipts
                .iter()
                .all(|(id, receipt)| journal.receipts.get(id) == Some(receipt))
            || !self
                .journal
                .generations
                .iter()
                .all(|(g, active)| journal.generations.get(g) == Some(active))
        {
            return Err(refused(
                "registry journal exceeds budget or changes original prefix",
            ));
        }
        self.validate_active_structure(&journal.snapshot.active)?;
        if journal.snapshot.active != admission::order_active(journal.snapshot.active.clone()) {
            return Err(refused(
                "current active bindings are not in deterministic order",
            ));
        }
        if journal.snapshot.generation == 0
            && journal.snapshot.active.is_empty()
            && journal.generations.is_empty()
        {
            // Empty genesis may still remember refused commands at generation zero.
        } else if journal.generations.last_key_value()
            != Some((&journal.snapshot.generation, &journal.snapshot.active))
        {
            return Err(refused(
                "current registry generation differs from retained history",
            ));
        }
        let mut last = None;
        let added = journal
            .generations
            .keys()
            .filter(|g| **g > self.snapshot().generation)
            .count();
        if u64::try_from(added).ok()
            != journal
                .snapshot
                .generation
                .checked_sub(self.snapshot().generation)
        {
            return Err(refused("registry generation prefix is missing"));
        }
        for (generation, active) in &journal.generations {
            self.validate_active_structure(active)?;
            if active != &admission::order_active(active.clone())
                || last.is_some_and(|last: u64| last.checked_add(1) != Some(*generation))
            {
                return Err(refused("registry generation gap or unordered bindings"));
            }
            last = Some(*generation);
        }
        self.validate_checkpoint_receipts(journal, at, limits)
    }

    fn validate_checkpoint_receipts(
        &self,
        journal: &RegistryJournal,
        at: Ts,
        limits: RegistryLimits,
    ) -> Result<(), RegistryError> {
        let mut nonces = BTreeSet::new();
        let mut applied = BTreeMap::new();
        for (id, receipt) in &journal.receipts {
            if id != &receipt.command_id
                || id.trim().is_empty()
                || receipt.nonce.trim().is_empty()
                || !nonces.insert(&receipt.nonce)
                || id.len() > limits.max_request_bytes
                || receipt.nonce.len() > limits.max_request_bytes
                || receipt.applied_at > at
                || receipt.generation > journal.snapshot.generation
            {
                return Err(refused("invalid registry receipt identity/time/budget"));
            }
            let active = match journal.generations.get(&receipt.generation) {
                Some(active) => active.clone(),
                None if receipt.generation == 0
                    && self.snapshot().generation == 0
                    && self.snapshot().active.is_empty() =>
                {
                    Vec::new()
                }
                _ => return Err(refused("receipt generation was not retained")),
            };
            let hash = canonical_digest(
                "crypto.v3.RegistryActive.v1",
                &RegistrySnapshot {
                    generation: receipt.generation,
                    active,
                },
            )
            .map_err(|e| refused(e.to_string()))?;
            if hash != receipt.active_hash {
                return Err(refused("receipt active hash differs"));
            }
            match &receipt.verdict {
                ActivationVerdict::Applied => {
                    if (receipt.generation <= self.snapshot().generation
                        && self.journal.receipts.get(id) != Some(receipt))
                        || applied
                            .insert(receipt.generation, receipt.applied_at)
                            .is_some()
                    {
                        return Err(refused(
                            "multiple applied commands for one registry generation",
                        ));
                    }
                }
                ActivationVerdict::Refused(reason) if reason.len() > limits.max_request_bytes => {
                    return Err(refused("registry refusal exceeds text budget"));
                }
                ActivationVerdict::Refused(_) => {}
            }
        }
        for generation in journal
            .generations
            .keys()
            .filter(|g| **g > self.snapshot().generation)
        {
            if !applied.contains_key(generation) {
                return Err(refused("generation has no original applied receipt"));
            }
        }
        if applied
            .values()
            .zip(applied.values().skip(1))
            .any(|(a, b)| a > b)
        {
            return Err(refused("applied registry times regress"));
        }
        Ok(())
    }
}
