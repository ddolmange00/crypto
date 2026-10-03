use super::admission::order_active;
use super::{PackageRegistry, RegistryError, refused};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::canonical_digest;
use crypto_domain::num::Ts;
use crypto_domain::strategy_activation::{
    ACTIVATION_SCHEMA, ActivationReceipt, ActivationVerdict, PackageActivation,
};
use crypto_domain::symbol::Symbol;
use std::collections::BTreeMap;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CommandResult {
    pub receipt: ActivationReceipt,
    pub duplicate: bool,
}

impl PackageRegistry {
    /// Step boundary only. A refused change never partially changes the active generation.
    pub fn apply_activation(
        &mut self,
        request: &PackageActivation,
        at: Ts,
        genesis: Ts,
        kill_epoch: u64,
        observed: &BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    ) -> Result<CommandResult, RegistryError> {
        if let Some(limits) = self.limits {
            if request.active.len() > limits.max_active
                || request.command_id.len() > limits.max_request_bytes
                || request.nonce.len() > limits.max_request_bytes
            {
                return Err(refused("activation request exceeds memory budget"));
            }
            let bytes = serde_json::to_vec(request).map_err(|e| refused(e.to_string()))?;
            if bytes.len() > limits.max_request_bytes {
                return Err(refused("activation request byte budget exceeded"));
            }
        }
        let request_hash = canonical_digest("crypto.v3.PackageActivation.v1", request)
            .map_err(|e| refused(e.to_string()))?;
        let previous = self.journal.receipts.values().find(|receipt| {
            receipt.command_id == request.command_id || receipt.nonce == request.nonce
        });
        if let Some(previous) = previous {
            if previous.request_hash == request_hash {
                return Ok(CommandResult {
                    receipt: previous.clone(),
                    duplicate: true,
                });
            }
            return self.refuse_request(
                request,
                request_hash,
                at,
                "command ID/nonce was reused with different content",
                false,
            );
        }
        let reason = self
            .validate_request(request, at, genesis, kill_epoch, observed)
            .err()
            .map(|e| e.0);
        if let Some(reason) = reason {
            return self.refuse_request(request, request_hash, at, &reason, true);
        }
        let next = self
            .snapshot()
            .generation
            .checked_add(1)
            .ok_or_else(|| refused("registry generation overflow"))?;
        let snapshot = crypto_domain::strategy_activation::RegistrySnapshot {
            generation: next,
            active: order_active(request.active.clone()),
        };
        let active_hash = canonical_digest("crypto.v3.RegistryActive.v1", &snapshot)
            .map_err(|e| refused(e.to_string()))?;
        let receipt = ActivationReceipt {
            command_id: request.command_id.clone(),
            nonce: request.nonce.clone(),
            request_hash,
            applied_at: at,
            generation: next,
            active_hash,
            verdict: ActivationVerdict::Applied,
        };
        let journal = std::sync::Arc::make_mut(&mut self.journal);
        journal.generations.insert(next, snapshot.active.clone());
        journal.snapshot = snapshot;
        journal
            .receipts
            .insert(request.command_id.clone(), receipt.clone());
        Ok(CommandResult {
            receipt,
            duplicate: false,
        })
    }
    fn validate_request(
        &self,
        request: &PackageActivation,
        at: Ts,
        genesis: Ts,
        kill_epoch: u64,
        observed: &BTreeMap<(Option<Symbol>, Capability), CapabilityState>,
    ) -> Result<(), RegistryError> {
        if request.schema != ACTIVATION_SCHEMA
            || request.command_id.trim().is_empty()
            || request.nonce.trim().is_empty()
        {
            return Err(refused("invalid activation schema or blank ID/nonce"));
        }
        if request.requested_at < genesis || request.requested_at > at {
            return Err(refused(
                "activation request time is outside genesis/decision boundary",
            ));
        }
        if request.expected_generation != self.snapshot().generation {
            return Err(refused("registry generation conflict"));
        }
        if request.expected_kill_epoch != kill_epoch {
            return Err(refused("authority epoch conflict"));
        }
        if self
            .limits
            .is_none_or(|limits| self.journal.receipts.len() >= limits.max_command_receipts)
        {
            return Err(refused("command receipt budget exhausted or unconfigured"));
        }
        self.validate_active(&request.active, observed)
    }
    fn refuse_request(
        &mut self,
        request: &PackageActivation,
        request_hash: crypto_domain::ids::Digest32,
        at: Ts,
        reason: &str,
        remember: bool,
    ) -> Result<CommandResult, RegistryError> {
        let receipt = ActivationReceipt {
            command_id: request.command_id.clone(),
            nonce: request.nonce.clone(),
            request_hash,
            applied_at: at,
            generation: self.snapshot().generation,
            active_hash: self.active_hash()?,
            verdict: ActivationVerdict::Refused(reason.to_string()),
        };
        if remember
            && !request.command_id.trim().is_empty()
            && !request.nonce.trim().is_empty()
            && self
                .limits
                .is_some_and(|limits| self.journal.receipts.len() < limits.max_command_receipts)
        {
            std::sync::Arc::make_mut(&mut self.journal)
                .receipts
                .insert(request.command_id.clone(), receipt.clone());
        }
        Ok(CommandResult {
            receipt,
            duplicate: false,
        })
    }
}
