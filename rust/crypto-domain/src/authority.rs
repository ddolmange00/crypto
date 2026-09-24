//! Kill authority contract (ARCHITECTURE.md §2 · §4-3 · §6-3; STRATEGY §8 RISK-00 5 · RISK-06). No IO.
//!
//! Only types and their invariants live here. The single writer of the inbox is
//! `python/src/crypto_contracts/operator_inbox.py::operator_command()`; the single place that
//! turns inbox rows into [`AuthorityChanged`] and raises `kill_epoch` is `crypto-runtime::control`.
use serde::{Deserialize, Serialize};

use crate::error::{ContractError, ensure};
use crate::num::Ts;

/// Reason of the genesis state (§6-3 rule 1).
pub const GENESIS_REASON: &str = "genesis";
/// Reason when the inbox cannot be read while CLEAR (§6-3 rule 4).
pub const INBOX_UNREADABLE_REASON: &str = "inbox_unreadable";

/// Kill mode. `KILL_ENTRIES` and `KILL_FLATTEN` both refuse new risk; `KILL_FLATTEN` also
/// reduce-only exits every campaign and stays latched until `KILL_CLEAR` (RISK-00 5).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum KillMode {
    #[serde(rename = "CLEAR")]
    Clear,
    #[serde(rename = "KILL_ENTRIES")]
    Entries,
    #[serde(rename = "KILL_FLATTEN")]
    Flatten,
}

impl KillMode {
    /// New risk (entry, BUILD, PYRAMID) is allowed only in `CLEAR`.
    pub const fn allows_new_risk(self) -> bool {
        matches!(self, KillMode::Clear)
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AuthorityStateFields {
    pub kill_epoch: u64,
    pub mode: KillMode,
    pub reason: String,
    pub tripped_at: Ts,
    pub available_at: Ts,
}

fn check_authority_state(fields: &AuthorityStateFields) -> Result<(), ContractError> {
    ensure(
        fields.kill_epoch >= 1,
        "AuthorityState",
        "kill_epoch starts at 1 (genesis)",
    )?;
    ensure(
        has_non_whitespace(&fields.reason),
        "AuthorityState",
        "reason is not blank",
    )
}

validated_contract!(
    /// Current authority (`kill_epoch: u64`, mode CLEAR | KILL_ENTRIES | KILL_FLATTEN).
    #[derive(Debug, Clone, PartialEq, Eq)]
    AuthorityState,
    AuthorityStateFields,
    check_authority_state
);

impl AuthorityState {
    /// Genesis state `KILL_ENTRIES{epoch 1, reason "genesis"}` (§6-3 rule 1): a fresh v3 boot
    /// takes no new risk until a `KILL_CLEAR` row is applied (T127).
    pub fn genesis(genesis_at: Ts) -> AuthorityState {
        AuthorityState(AuthorityStateFields {
            kill_epoch: 1,
            mode: KillMode::Entries,
            reason: GENESIS_REASON.to_string(),
            tripped_at: genesis_at,
            available_at: genesis_at,
        })
    }
}

/// Inbox command (`command TEXT CHECK(command IN ('KILL_ENTRIES','KILL_FLATTEN','KILL_CLEAR'))`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum OperatorCommandKind {
    KillEntries,
    KillFlatten,
    KillClear,
}

impl OperatorCommandKind {
    /// Mode this command requests on its own. It is NOT the applied authority: a `KILL_ENTRIES`
    /// arriving while the authority is `Flatten` keeps `Flatten` until a `KILL_CLEAR`
    /// (STRATEGY RISK-06; the reducer that owns this transition lands with plan C90-10 ③).
    pub const fn target_mode(self) -> KillMode {
        match self {
            OperatorCommandKind::KillEntries => KillMode::Entries,
            OperatorCommandKind::KillFlatten => KillMode::Flatten,
            OperatorCommandKind::KillClear => KillMode::Clear,
        }
    }
}

/// One `operator_command` inbox row, field for field the schema
/// `rust/crypto-domain/schemas/control/operator_command.v1.json` (every field required; the text
/// fields hold a non-whitespace character; `seq >= 1`; `requested_at_us >= 0`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OperatorCommandFields {
    pub seq: i64,
    pub nonce: String,
    pub command: OperatorCommandKind,
    pub reason: String,
    pub requested_by: String,
    pub requested_at_us: Ts,
}

/// JSON Schema `"pattern": "\\S"`: at least one non-whitespace character.
fn has_non_whitespace(text: &str) -> bool {
    text.chars().any(|c| !c.is_whitespace())
}

fn check_operator_command(fields: &OperatorCommandFields) -> Result<(), ContractError> {
    const OBJECT: &str = "OperatorCommand";
    ensure(
        fields.seq >= 1,
        OBJECT,
        "seq is an AUTOINCREMENT key (>= 1)",
    )?;
    ensure(
        has_non_whitespace(&fields.nonce),
        OBJECT,
        "nonce is not blank",
    )?;
    ensure(
        has_non_whitespace(&fields.reason),
        OBJECT,
        "reason is NOT NULL and not blank",
    )?;
    ensure(
        has_non_whitespace(&fields.requested_by),
        OBJECT,
        "requested_by (the allowlisted caller) is not blank",
    )?;
    ensure(
        fields.requested_at_us.0 >= 0,
        OBJECT,
        "requested_at_us >= 0",
    )
}

validated_contract!(
    #[derive(Debug, Clone, PartialEq, Eq)]
    OperatorCommand,
    OperatorCommandFields,
    check_operator_command
);

impl OperatorCommand {
    /// §6-3 rule 3: only rows requested at or after the v3 genesis apply (a kill-clear written
    /// before v3 existed is no consent to run v3).
    pub fn applies_after_genesis(&self, genesis_at: Ts) -> bool {
        self.requested_at_us >= genesis_at
    }
}

/// Durable transition `AuthorityChanged{inbox_seq}` (§4-3, §6-1): the state after applying inbox
/// row `inbox_seq`, or `None` for genesis and `inbox_unreadable` transitions.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AuthorityChanged {
    pub inbox_seq: Option<i64>,
    pub state: AuthorityState,
}
