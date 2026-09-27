//! Run identity and the decision hash chain (ARCHITECTURE.md §2 · §5-6 · §5-7). No IO.
//!
//! - `policy_fingerprint` = SemanticFingerprint without `latency_model_version` (§5-7).
//! - `RunKey = H(tape_hash, fingerprint, package_set_hash, capability_mask_hash)`; the release
//!   bundle is recorded in the run manifest, never hashed into the RunKey.
//! - `h_0 = H("crypto.v3.chain.genesis" ‖ RunKey)`,
//!   `h_n = H("crypto.v3.chain" ‖ h_{n-1} ‖ seq_n (u64 BE) ‖ H(canonical(transition_n)))` over the
//!   durable transitions in ledger order (checkpoint pointers excluded).
//!
//! `H(tag ‖ bytes)` is [`tagged_hash`] = `SHA-256(tag ‖ 0x00 ‖ bytes)`. The chain tags are the
//! §5-7 literals; the other tags follow the §5-6 form `crypto.v3.<Object>.v<N>`.
use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::canonical::{encode_canonical, tagged_hash};
use crate::error::ContractError;
use crate::ids::{Digest32, canonical_digest};

pub const SEMANTIC_FINGERPRINT_TAG: &str = "crypto.v3.SemanticFingerprint.v1";
pub const POLICY_FINGERPRINT_TAG: &str = "crypto.v3.PolicyFingerprint.v1";
pub const RUN_KEY_TAG: &str = "crypto.v3.RunKey.v1";
/// Inner `H(canonical(transition_n))`.
pub const TRANSITION_TAG: &str = "crypto.v3.DurableTransition.v1";
pub const CHAIN_GENESIS_TAG: &str = "crypto.v3.chain.genesis";
pub const CHAIN_TAG: &str = "crypto.v3.chain";

/// Semantic fingerprint (§5-7 list).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SemanticFingerprint {
    pub engine_version: String,
    pub domain_schema_hash: Digest32,
    pub map_policy_version: String,
    pub lsm_policy_version: String,
    pub trend_policy_version: String,
    pub scenario_policy_version: String,
    pub recipe_set_hash: Digest32,
    pub campaign_policy_version: String,
    pub execution_model_version: String,
    pub cost_model_version: String,
    /// Per-section `config_hash` (`config/v3/ops/` excluded, §5-6).
    pub config_hashes: BTreeMap<String, Digest32>,
    pub calibration_versions: BTreeMap<String, String>,
    pub numeric_contract_version: String,
    pub time_contract_version: String,
    pub ordering_contract_version: String,
    pub latency_model_version: String,
    pub capability_mask_hash: Digest32,
    pub calibration_set_hash: Digest32,
}

impl SemanticFingerprint {
    pub fn digest(&self) -> Result<Digest32, ContractError> {
        canonical_digest(SEMANTIC_FINGERPRINT_TAG, self)
    }

    /// Digest without `latency_model_version` (the M1 judgement target; latency is a Tape
    /// property, §5-7).
    pub fn policy_fingerprint(&self) -> Result<Digest32, ContractError> {
        let json = serde_json::to_value(self).map_err(|error| ContractError::Serialize {
            detail: error.to_string(),
        })?;
        let Value::Object(mut object) = json else {
            return Err(ContractError::Serialize {
                detail: "SemanticFingerprint did not serialize to a JSON object".to_string(),
            });
        };
        object.remove("latency_model_version");
        let bytes = encode_canonical(&Value::Object(object))?;
        Ok(Digest32(tagged_hash(POLICY_FINGERPRINT_TAG, &bytes)))
    }
}

/// Run key (§5-7).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(transparent)]
pub struct RunKey(pub Digest32);

impl RunKey {
    /// `H(RUN_KEY_TAG ‖ tape_hash ‖ fingerprint ‖ package_set_hash ‖ capability_mask_hash)`,
    /// each input its 32 raw bytes in that order.
    pub fn derive(
        tape_hash: Digest32,
        fingerprint: Digest32,
        package_set_hash: Digest32,
        capability_mask_hash: Digest32,
    ) -> RunKey {
        let mut bytes = Vec::with_capacity(128);
        for digest in [
            tape_hash,
            fingerprint,
            package_set_hash,
            capability_mask_hash,
        ] {
            bytes.extend_from_slice(&digest.0);
        }
        RunKey(Digest32(tagged_hash(RUN_KEY_TAG, &bytes)))
    }
}

/// `H(canonical(transition))` of a durable transition payload.
pub fn transition_digest<T: Serialize>(transition: &T) -> Result<Digest32, ContractError> {
    canonical_digest(TRANSITION_TAG, transition)
}

/// A transition was pushed out of ledger order.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("decision chain seq {seq} does not follow {last}")]
pub struct ChainOrderError {
    pub last: u64,
    pub seq: u64,
}

/// Running DecisionHash chain.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DecisionChain {
    /// Ledger seq of the last pushed transition (0 = genesis).
    pub last_seq: u64,
    pub head: Digest32,
}

impl DecisionChain {
    pub fn genesis(run_key: &RunKey) -> DecisionChain {
        DecisionChain {
            last_seq: 0,
            head: Digest32(tagged_hash(CHAIN_GENESIS_TAG, &run_key.0.0)),
        }
    }

    /// Appends transition `seq` and returns the new head. `seq` is the chained-transition ordinal
    /// (1, 2, 3 … over chained rows only, ARCHITECTURE §5-7 "Checkpoint는 체인에서 빼고"), not the ledger
    /// row seq, so checkpoint placement never changes the chain (`crypto_store::ledger` `chain_seq`).
    /// A strictly increasing `seq` is still all this function requires.
    pub fn push(
        &mut self,
        seq: u64,
        transition_digest: Digest32,
    ) -> Result<Digest32, ChainOrderError> {
        if seq <= self.last_seq {
            return Err(ChainOrderError {
                last: self.last_seq,
                seq,
            });
        }
        let mut bytes = Vec::with_capacity(72);
        bytes.extend_from_slice(&self.head.0);
        bytes.extend_from_slice(&seq.to_be_bytes());
        bytes.extend_from_slice(&transition_digest.0);
        self.head = Digest32(tagged_hash(CHAIN_TAG, &bytes));
        self.last_seq = seq;
        Ok(self.head)
    }
}

/// Release bundle, recorded in the run manifest only (§5-7).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReleaseBundle {
    pub git_tree_hash: String,
    pub toolchain: String,
    pub cargo_lock_sha256: Digest32,
    pub uv_lock_sha256: Digest32,
    pub schema_hash: Digest32,
    /// Binary and wheel checksums by file name.
    pub artifact_checksums: BTreeMap<String, Digest32>,
    pub package_set_hash: Digest32,
    /// Dataset manifest hashes by dataset name.
    pub dataset_manifests: BTreeMap<String, Digest32>,
}
