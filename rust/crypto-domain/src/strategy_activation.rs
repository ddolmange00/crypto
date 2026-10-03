//! Full-package activation and immutable pin contracts. No execution or risk approval authority.
use crate::ids::Digest32;
use crate::num::Ts;
use crate::strategy::{PackageKey, Primitive};
use crate::symbol::Symbol;
use crate::time::Tf;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

pub const ACTIVATION_SCHEMA: &str = "crypto.v3.package_activation.v1";
pub const REGISTRY_SCHEMA: &str = "crypto.v3.package_registry.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ActivePackage {
    pub key: PackageKey,
    pub content_hash: Digest32,
    pub ir_hash: Digest32,
    pub priority: i32,
    pub symbols: BTreeSet<Symbol>,
    pub scenario_tfs: BTreeSet<Tf>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RegistrySnapshot {
    pub generation: u64,
    pub active: Vec<ActivePackage>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PackageActivation {
    pub schema: String,
    pub command_id: String,
    pub nonce: String,
    pub requested_at: Ts,
    pub expected_generation: u64,
    pub expected_kill_epoch: u64,
    pub active: Vec<ActivePackage>,
}

/// Permanent decision identity. Active generation may change without rewriting this pin.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PackagePin {
    pub key: PackageKey,
    pub content_hash: Digest32,
    pub ir_hash: Digest32,
    pub ir_schema: String,
    pub engine_version: String,
    pub primitive_versions: BTreeMap<Primitive, String>,
    pub common_policy_hash: Digest32,
    pub policy_fingerprint: Digest32,
    pub config_hash: Digest32,
    pub registry_generation: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ActivationVerdict {
    Applied,
    Refused(String),
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ActivationReceipt {
    pub command_id: String,
    pub nonce: String,
    pub request_hash: Digest32,
    pub applied_at: Ts,
    pub generation: u64,
    pub active_hash: Digest32,
    pub verdict: ActivationVerdict,
}
