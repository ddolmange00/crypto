//! Durable transitions and the DecisionHash chain of a run (ARCHITECTURE.md §5-6 · §5-7 · §6-1;
//! PLAN I32 C80-06, T38 · T92).
//!
//! A [`DurableTransition`] is one §6-1 fact: its kind, its `available_at` (the step's
//! `decision_at`) and a canonical-JSON payload object (§5-6 subset: no floats, integers within
//! i64). The chain input `H(canonical(transition_n))` is the one the ledger writer hashes
//! (`crypto_store::ledger` record module: the canonical object `{"available_at", "kind",
//! "payload"}` under `crypto_domain::fingerprint::TRANSITION_TAG`), so a run's in-memory chain and
//! its ledger `chain_head` are the same value at every ordinal (test `golden_decision_tape`).
//!
//! Ids serialize as 16 lowercase hex digits (every `u64_id!` type, lead decision 2026-09-27), so a
//! payload holds no id integers; any other integer outside i64 is refused by the canonical check
//! (fail-closed, never rewritten).
//!
//! [`HashChain`] is `crypto_domain::fingerprint::DecisionChain` from `h_0 = H(genesis ‖ RunKey)`,
//! pushed with the chained ordinal 1, 2, 3, … (§5-7: `Checkpoint` rows stay outside the chain;
//! the ledger's `chain_seq`). A checkpoint is never pushed.
use crypto_domain::canonical::{encode_canonical, tagged_hash};
use crypto_domain::fingerprint::{DecisionChain, RunKey, TRANSITION_TAG};
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind;
use crypto_store::ledger::TransitionRecord;
use serde::Serialize;
use serde_json::{Map, Value};

/// Why a transition could not be built or chained.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ChainError {
    #[error("{kind:?} payload: {reason}")]
    Payload {
        kind: DurableTransitionKind,
        reason: String,
    },
    #[error("a Checkpoint is outside the DecisionHash chain (ARCHITECTURE §5-7)")]
    CheckpointChained,
    #[error(transparent)]
    Order(#[from] crypto_domain::fingerprint::ChainOrderError),
}

/// One durable transition (§6-1).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DurableTransition {
    pub kind: DurableTransitionKind,
    pub available_at: Ts,
    /// Canonical-JSON-compatible object.
    pub payload: Value,
}

fn payload_error(kind: DurableTransitionKind, reason: impl ToString) -> ChainError {
    ChainError::Payload {
        kind,
        reason: reason.to_string(),
    }
}

/// Serde name of a kind (`"OrderIntent"`).
pub fn read_kind_name(kind: DurableTransitionKind) -> Result<String, ChainError> {
    match serde_json::to_value(kind) {
        Ok(Value::String(name)) => Ok(name),
        _ => Err(payload_error(kind, "kind does not serialize to a string")),
    }
}

impl DurableTransition {
    /// Serializes `payload` and checks the §5-6 subset (an object, encodable canonically).
    pub fn build<T: Serialize>(
        kind: DurableTransitionKind,
        available_at: Ts,
        payload: &T,
    ) -> Result<DurableTransition, ChainError> {
        let payload = serde_json::to_value(payload).map_err(|e| payload_error(kind, e))?;
        if !payload.is_object() {
            return Err(payload_error(kind, "payload is not a JSON object"));
        }
        encode_canonical(&payload).map_err(|e| payload_error(kind, e))?;
        Ok(DurableTransition {
            kind,
            available_at,
            payload,
        })
    }

    /// `H(canonical({"available_at", "kind", "payload"}))` (module docs).
    pub fn digest(&self) -> Result<Digest32, ChainError> {
        let mut object = Map::new();
        object.insert("available_at".to_string(), Value::from(self.available_at.0));
        object.insert(
            "kind".to_string(),
            Value::String(read_kind_name(self.kind)?),
        );
        object.insert("payload".to_string(), self.payload.clone());
        let mut bytes =
            encode_canonical(&Value::Object(object)).map_err(|e| payload_error(self.kind, e))?;
        // Small transitions keep the original encoding and hot-path cost. A large payload's
        // wire CAS reference enters the same chain with and without a writer/recovery sink.
        if bytes.len() > crypto_store::ledger::ROW_PAYLOAD_LIMIT_BYTES {
            let stored = self
                .to_record()
                .storage_record()
                .map_err(|e| payload_error(self.kind, e))?;
            if stored.payload != self.payload {
                let mut wire = Map::new();
                wire.insert("available_at".into(), Value::from(self.available_at.0));
                wire.insert("kind".into(), Value::String(read_kind_name(self.kind)?));
                wire.insert("payload".into(), stored.payload);
                bytes = encode_canonical(&Value::Object(wire))
                    .map_err(|e| payload_error(self.kind, e))?;
            }
        }
        Ok(Digest32(tagged_hash(TRANSITION_TAG, &bytes)))
    }

    /// The ledger record of this transition.
    pub fn to_record(&self) -> TransitionRecord {
        TransitionRecord {
            kind: self.kind,
            available_at: self.available_at,
            payload: self.payload.clone(),
        }
    }
}

/// The running DecisionHash chain of a run (module docs).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct HashChain {
    chain: DecisionChain,
}

impl HashChain {
    pub fn genesis(run_key: &RunKey) -> HashChain {
        HashChain {
            chain: DecisionChain::genesis(run_key),
        }
    }

    /// Resumes at a verified `(ordinal, head)` (recovery).
    pub fn resume(last_seq: u64, head: Digest32) -> HashChain {
        HashChain {
            chain: DecisionChain { last_seq, head },
        }
    }

    /// Appends `transition` at the next ordinal and returns the new head.
    pub fn push(&mut self, transition: &DurableTransition) -> Result<Digest32, ChainError> {
        if transition.kind == DurableTransitionKind::Checkpoint {
            return Err(ChainError::CheckpointChained);
        }
        let digest = transition.digest()?;
        Ok(self.chain.push(self.chain.last_seq + 1, digest)?)
    }

    pub fn head(&self) -> Digest32 {
        self.chain.head
    }

    /// Chained transitions so far (the ordinal of the head).
    pub fn count(&self) -> u64 {
        self.chain.last_seq
    }
}
