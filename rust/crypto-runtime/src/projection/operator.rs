//! Bounded causal command receipts. This observes the original native reducer; it never runs it.
//! A staged proof is invisible until the original session input/position commit succeeds.
use std::collections::BTreeMap;

use crypto_domain::authority::{AuthorityChanged, AuthorityState, OperatorCommand};
use crypto_domain::envelope::{EventClass, EventEnvelope, TapeOrderKey};
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind;
use crypto_store::control_inbox::InboxReadLimits;
use serde_json::{Map, Value, json};

use crate::chain::DurableTransition;
use crate::decision_tape::DecisionTapePosition;
use crate::kernel::Kernel;
use crate::kernel::event::EventPayload;
use crate::replay::kernel_run::TapeStep;

#[derive(Clone)]
pub struct OperatorCutBefore {
    cursor: Option<i64>,
    authority: AuthorityState,
    genesis: Ts,
    confirmed: bool,
}

impl OperatorCutBefore {
    pub fn capture(kernel: &Kernel<'_>) -> Self {
        let confirmation = kernel.confirmation();
        Self {
            cursor: kernel.state().last_inbox_seq,
            authority: kernel.state().authority.clone(),
            genesis: kernel.genesis_at(),
            confirmed: confirmation.failed.is_none()
                && confirmation.queued_rows == 0
                && confirmation.pending_boundaries == 0,
        }
    }
}

struct Receipt {
    command: OperatorCommand,
    observed_at: Ts,
    proof: Option<Map<String, Value>>,
    json_bytes: usize,
}

struct StagedProof {
    position: DecisionTapePosition,
    rows: Vec<(OperatorCommand, Map<String, Value>)>,
}

pub struct OperatorReceiptCache {
    limits: ReceiptBudget,
    receipts: BTreeMap<i64, Receipt>,
    text_bytes: usize,
    staged: Option<Result<StagedProof, String>>,
    error: Option<String>,
    evicted: u64,
}

struct ReceiptBudget {
    max_rows: usize,
    max_text_bytes: usize,
    max_single_text_bytes: usize,
}

impl OperatorReceiptCache {
    /// Reuse the existing inbox read budget; this is not a new authority or storage policy.
    pub fn new(limits: InboxReadLimits) -> Self {
        Self::from_native_budget(
            limits.max_rows,
            limits.max_text_bytes,
            limits.max_single_text_bytes,
        )
    }

    /// Cold reconstruction uses the existing native pending-input and snapshot resource bounds.
    pub(crate) fn from_native_budget(
        max_rows: usize,
        max_text_bytes: usize,
        max_single_text_bytes: usize,
    ) -> Self {
        Self {
            limits: ReceiptBudget {
                max_rows,
                max_text_bytes,
                max_single_text_bytes,
            },
            receipts: BTreeMap::new(),
            text_bytes: 0,
            staged: None,
            error: None,
            evicted: 0,
        }
    }

    #[cfg(feature = "live")]
    pub(crate) fn merge_recovered(&mut self, recovered: Self) {
        self.evicted = self.evicted.saturating_add(recovered.evicted);
        if let Some(error) = recovered.error {
            self.note_error(&error);
        }
        for receipt in recovered.receipts.into_values() {
            self.retain(receipt.command, receipt.observed_at, receipt.proof);
        }
    }

    pub fn observe_queued(&mut self, command: &OperatorCommand, observed_at: Ts) {
        self.retain(command.clone(), observed_at, None);
    }

    /// Called only with the actual enriched Step passed to Kernel after its native return.
    pub fn stage(
        &mut self,
        before: &OperatorCutBefore,
        step: &TapeStep,
        rows: &[DurableTransition],
        position: &DecisionTapePosition,
        kernel: &Kernel<'_>,
    ) {
        self.staged = Some(self.build_proof(before, step, rows, position, kernel));
    }

    /// The session calls this AFTER input.commit, original position installation and cut count.
    pub fn commit(&mut self, position: &DecisionTapePosition, kernel: &Kernel<'_>) {
        let confirmation = kernel.confirmation();
        if confirmation.failed.is_some()
            || confirmation.queued_rows != 0
            || confirmation.pending_boundaries != 0
            || kernel.state().last_decision_at != Some(position.decision_at)
        {
            self.note_error("NATIVE_CUT_NOT_FULLY_CONFIRMED");
            self.staged = None;
            return;
        }
        match self.staged.take() {
            Some(Ok(proof)) if proof.position == *position => {
                for (command, row) in proof.rows {
                    self.retain(command, position.decision_at, Some(row));
                }
            }
            Some(Ok(_)) => self.note_error("COMMITTED_TAPE_POSITION_DIFFERS"),
            Some(Err(reason)) => self.note_error(&reason),
            None => self.note_error("ORIGINAL_ENRICHED_COMMAND_CUT_UNOBSERVED"),
        }
    }

    pub fn abort(&mut self, reason: &str) {
        self.staged = None;
        self.note_error(reason);
    }

    pub fn read_rows(&self, cursor: Option<i64>, observed_at: Ts) -> Vec<Map<String, Value>> {
        let mut rows = Vec::with_capacity(self.receipts.len() + 1);
        rows.push(object(json!({
            "key":"observed:operator-receipts", "kind":"OPERATOR_RECEIPT_SCOPE",
            "observed_at_us":observed_at.0, "applied_inbox_seq":cursor.map(|v|v.to_string()),
            "state":if self.error.is_some() || self.evicted != 0 {"MISSING"}else{"BOUNDED_RECENT"},
            "history_scope":"CURRENT_SESSION_AND_VERIFIED_RECOVERY_SUFFIX;CHECKPOINT_PRIOR_APPLICATION_PROOF_UNAVAILABLE",
            "evicted_receipts":self.evicted.to_string(),
            "reason":self.error.as_deref().unwrap_or(if self.evicted != 0 {
                "COMMAND_RECEIPT_HISTORY_EVICTED_BY_NATIVE_BUDGET"
            } else {"HISTORICAL_APPLICATION_CUT_NOT_IN_CURRENT_CACHE"}),
        })));
        for receipt in self.receipts.values() {
            let mut row = command_row(&receipt.command, receipt.observed_at);
            if let Some(proof) = &receipt.proof {
                row.extend(proof.clone());
            } else if cursor.is_some_and(|seq| receipt.command.seq <= seq) {
                row.insert("state".into(), json!("MISSING"));
                row.insert(
                    "reason".into(),
                    json!("EXACT_APPLICATION_PROOF_UNAVAILABLE"),
                );
            }
            rows.push(row);
        }
        rows
    }

    fn note_error(&mut self, reason: &str) {
        let mut end = reason.len().min(self.limits.max_single_text_bytes);
        while !reason.is_char_boundary(end) {
            end -= 1;
        }
        self.error = Some(reason[..end].to_owned());
    }

    fn retain(&mut self, command: OperatorCommand, at: Ts, proof: Option<Map<String, Value>>) {
        let mut observed_at = at;
        if let Some(previous) = self.receipts.get(&command.seq) {
            if previous.command != command {
                self.note_error("ORIGINAL_COMMAND_SEQUENCE_CONTENT_CONFLICT");
                return;
            }
            if previous.proof.is_some() || proof.is_none() {
                return;
            }
            observed_at = previous.observed_at;
        }
        if [&command.nonce, &command.reason, &command.requested_by]
            .iter()
            .any(|value| value.len() > self.limits.max_single_text_bytes)
        {
            self.note_error("ORIGINAL_COMMAND_TEXT_EXCEEDS_NATIVE_BUDGET");
            return;
        }
        let Some(bytes) = receipt_json_bytes(&command, observed_at, proof.as_ref()) else {
            self.note_error("COMMAND_RECEIPT_JSON_SIZE_UNAVAILABLE");
            return;
        };
        if self.limits.max_rows == 0 || bytes > self.limits.max_text_bytes {
            self.note_error("COMMAND_RECEIPT_BUDGET_EXCEEDED");
            return;
        }
        if let Some(previous) = self.receipts.remove(&command.seq) {
            self.text_bytes -= previous.json_bytes;
        }
        while self.receipts.len() >= self.limits.max_rows
            || self.text_bytes.saturating_add(bytes) > self.limits.max_text_bytes
        {
            let Some((_, old)) = self.receipts.pop_first() else {
                break;
            };
            self.text_bytes -= old.json_bytes;
            self.evicted = self.evicted.saturating_add(1);
        }
        self.text_bytes += bytes;
        self.receipts.insert(
            command.seq,
            Receipt {
                command,
                observed_at,
                proof,
                json_bytes: bytes,
            },
        );
    }

    fn build_proof(
        &self,
        before: &OperatorCutBefore,
        step: &TapeStep,
        rows: &[DurableTransition],
        position: &DecisionTapePosition,
        kernel: &Kernel<'_>,
    ) -> Result<StagedProof, String> {
        let confirmation = kernel.confirmation();
        if !before.confirmed
            || confirmation.failed.is_some()
            || confirmation.queued_rows != 0
            || confirmation.pending_boundaries != 0
            || position.decision_at != step.batch.decision_at
            || kernel.state().last_decision_at != Some(position.decision_at)
            || position.first_seq == 0
            || position.last_seq < position.first_seq
            || position.prefix_first_seq != 1
        {
            return Err("ORIGINAL_NATIVE_CUT_NOT_FULLY_CONFIRMED".into());
        }
        let mut commands = Vec::new();
        for envelope in &step.batch.events {
            if let Some(EventPayload::Operator(command)) = step.payloads.get(&envelope.event_id) {
                let key = TapeOrderKey::new(
                    envelope.available_at,
                    EventClass::AuthorityChanged,
                    None,
                    None,
                    Some(envelope.venue),
                    envelope.venue_seq,
                    envelope.ingest_seq,
                );
                commands.push((key, envelope, command));
            }
        }
        commands.sort_by(|a, b| a.0.cmp(&b.0).then(a.1.event_id.cmp(&b.1.event_id)));
        // Native apply_authority uses the original chronological authority stream when an
        // inbox observation is present; its original command-only branch uses stable seq order.
        // Observe that existing order without evaluating a command's target mode again.
        if !step
            .payloads
            .values()
            .any(|body| matches!(body, EventPayload::InboxAvailability(_)))
        {
            commands.sort_by_key(|(_, _, command)| command.seq);
        }
        // Repeated inbox reads can retain several original observation envelopes in one cut.
        // Budget distinct original commands, preserve the first native consuming witness, and
        // refuse conflicting content instead of treating a later duplicate as a new receipt.
        let mut unique = BTreeMap::new();
        let mut bytes = 0usize;
        for (_, _, command) in &commands {
            if let Some(previous) = unique.insert(command.seq, *command) {
                if previous != *command {
                    return Err("ORIGINAL_COMMAND_SEQUENCE_CONTENT_CONFLICT".into());
                }
            } else {
                bytes = bytes.saturating_add(command_text_bytes(command));
                if unique.len() > self.limits.max_rows || bytes > self.limits.max_text_bytes {
                    return Err("COMMAND_CUT_RECEIPT_BUDGET_EXCEEDED".into());
                }
            }
        }
        let mut changes = BTreeMap::new();
        for row in rows
            .iter()
            .filter(|row| row.kind == DurableTransitionKind::AuthorityChanged)
        {
            if row.available_at != position.decision_at {
                return Err("AUTHORITY_ROW_IS_NOT_FROM_ORIGINAL_CUT".into());
            }
            let change = serde_json::from_value::<AuthorityChanged>(row.payload.clone())
                .map_err(|_| "AUTHORITY_ROW_INVALID".to_owned())?;
            if let Some(seq) = change.inbox_seq
                && changes.insert(seq, change).is_some()
            {
                return Err("DUPLICATE_AUTHORITY_CHANGE_FOR_COMMAND".into());
            }
        }
        let mut cursor = before.cursor;
        let mut output = BTreeMap::new();
        let mut proof_bytes = 0usize;
        for (_, envelope, command) in commands {
            let mut proof = proof_row(before, kernel, position, envelope);
            let state = if command.requested_at_us < before.genesis {
                proof.insert("reason".into(), json!("REQUESTED_BEFORE_NATIVE_GENESIS"));
                "STALE"
            } else if cursor.is_some_and(|seq| command.seq <= seq) {
                proof.insert(
                    "reason".into(),
                    json!("SEQUENCE_ALREADY_CONSUMED;ORIGINAL_APPLICATION_CUT_UNAVAILABLE"),
                );
                "REFUSED"
            } else {
                if kernel
                    .state()
                    .last_inbox_seq
                    .is_none_or(|seq| seq < command.seq)
                {
                    return Err("ORIGINAL_COMMAND_NOT_IN_NATIVE_AFTER_CURSOR".into());
                }
                cursor = Some(command.seq);
                let change = changes.get(&command.seq);
                proof.insert("mode_changed".into(), json!(change.is_some()));
                proof.insert(
                    "receipt_detail".into(),
                    json!(if change.is_none() {
                        "NO_OP"
                    } else {
                        "MODE_CHANGED"
                    }),
                );
                proof.insert(
                    "reason".into(),
                    json!(if change.is_none() {
                        "CONSUMED_WITHOUT_AUTHORITY_CHANGED"
                    } else {
                        "ORIGINAL_AUTHORITY_CHANGED"
                    }),
                );
                if let Some(change) = change {
                    proof.insert("applied_authority_mode".into(), json!(change.state.mode));
                    proof.insert(
                        "applied_kill_epoch".into(),
                        json!(change.state.kill_epoch.to_string()),
                    );
                }
                "APPLIED"
            };
            proof.insert("state".into(), json!(state));
            if let std::collections::btree_map::Entry::Vacant(entry) = output.entry(command.seq) {
                proof_bytes = proof_bytes
                    .checked_add(
                        receipt_json_bytes(command, position.decision_at, Some(&proof))
                            .ok_or("COMMAND_RECEIPT_JSON_SIZE_UNAVAILABLE")?,
                    )
                    .ok_or("COMMAND_CUT_RECEIPT_JSON_BUDGET_EXCEEDED")?;
                if proof_bytes > self.limits.max_text_bytes {
                    return Err("COMMAND_CUT_RECEIPT_JSON_BUDGET_EXCEEDED".into());
                }
                entry.insert((command.clone(), proof));
            }
        }
        if cursor != kernel.state().last_inbox_seq {
            return Err("NATIVE_COMMAND_CURSOR_HAS_NO_ORIGINAL_CUT_WITNESS".into());
        }
        Ok(StagedProof {
            position: position.clone(),
            rows: output.into_values().collect(),
        })
    }
}

/// Count exact escaped JSON bytes without allocating another serialized proof buffer.
/// This includes keys, separators, integer/boolean values and all original/proof text.
fn receipt_json_bytes(
    command: &OperatorCommand,
    at: Ts,
    proof: Option<&Map<String, Value>>,
) -> Option<usize> {
    struct Counter(usize);
    impl std::io::Write for Counter {
        fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
            self.0 = self
                .0
                .checked_add(bytes.len())
                .ok_or_else(|| std::io::Error::other("command receipt JSON size overflow"))?;
            Ok(bytes.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }
    let mut row = command_row(command, at);
    if let Some(proof) = proof {
        row.extend(proof.clone());
    }
    let mut counter = Counter(0);
    serde_json::to_writer(&mut counter, &row).ok()?;
    Some(counter.0)
}

fn command_text_bytes(command: &OperatorCommand) -> usize {
    command
        .nonce
        .len()
        .saturating_add(command.reason.len())
        .saturating_add(command.requested_by.len())
}
fn object(value: Value) -> Map<String, Value> {
    match value {
        Value::Object(row) => row,
        _ => unreachable!("literal JSON object"),
    }
}
fn command_row(command: &OperatorCommand, at: Ts) -> Map<String, Value> {
    object(json!({
        "key":format!("observed:operator:{}",command.seq), "kind":"OPERATOR_RECEIPT", "state":"QUEUED",
        "inbox_seq":command.seq.to_string(), "nonce":command.nonce, "command":command.command,
        "requested_by":command.requested_by, "requested_at_us":command.requested_at_us.0,
        "operator_reason":command.reason, "observed_at_us":at.0,
        "reason":"AWAITING_COMPLETED_NATIVE_CUT",
    }))
}
fn proof_row(
    before: &OperatorCutBefore,
    kernel: &Kernel<'_>,
    position: &DecisionTapePosition,
    envelope: &EventEnvelope,
) -> Map<String, Value> {
    let confirmation = kernel.confirmation();
    object(json!({
        "confirmed_cut_us":position.decision_at.0,
        "before_inbox_seq":before.cursor.map(|v|v.to_string()),
        "applied_inbox_seq":kernel.state().last_inbox_seq.map(|v|v.to_string()),
        "cut_authority_before":before.authority.mode, "cut_authority_after":kernel.state().authority.mode,
        "cut_epoch_before":before.authority.kill_epoch.to_string(), "cut_epoch_after":kernel.state().authority.kill_epoch.to_string(),
        "confirmed_chain_seq":confirmation.chain_seq.to_string(), "confirmed_decision_hash":confirmation.chain_head.to_hex(),
        "source_event_id":envelope.event_id.0.to_hex(), "source_payload_hash":envelope.payload_hash.to_hex(),
        "source_received_at_us":envelope.received_at.0, "source_available_at_us":envelope.available_at.0,
        "source_ingest_seq":envelope.ingest_seq.map(|v|v.to_string()),
        "tape_first_seq":position.first_seq.to_string(), "tape_last_seq":position.last_seq.to_string(),
        "tape_content_digest":position.content_digest.to_hex(), "tape_prefix_digest":position.prefix_digest.to_hex(),
        "source_ref":"ORIGINAL_R11_NATIVE_STEP_AND_COMMITTED_SESSION_POSITION",
    }))
}
