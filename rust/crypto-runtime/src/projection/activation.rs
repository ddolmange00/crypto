//! Bounded observation of original PackageActivation/P0 receipts, never an authority reducer.
//! Staging is invisible until the original input and decision-position owners commit.
mod proof;
mod rows;

use crate::chain::DurableTransition;
use crate::decision_tape::DecisionTapePosition;
use crate::kernel::Kernel;
use crate::replay::kernel_run::TapeStep;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::strategy_activation::PackageActivation;
use crypto_store::control_inbox::activation::{ActivationInboxRow, ActivationReadLimits};
use serde_json::{Map, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone)]
pub struct ActivationCutBefore {
    generation: u64,
    kill_epoch: u64,
    confirmed: bool,
}
impl ActivationCutBefore {
    pub fn capture(kernel: &Kernel<'_>) -> Self {
        let confirmation = kernel.confirmation();
        Self {
            generation: kernel.state().package_registry.snapshot().generation,
            kill_epoch: kernel.state().authority.kill_epoch,
            confirmed: confirmation.failed.is_none()
                && confirmation.queued_rows == 0
                && confirmation.pending_boundaries == 0,
        }
    }
}

#[derive(Clone)]
struct Transport {
    sequence: i64,
    requested_by: String,
    submitted_at: Ts,
}
struct Receipt {
    request: PackageActivation,
    request_hash: Digest32,
    observed_at: Ts,
    transport: Option<Transport>,
    proof: Option<Map<String, Value>>,
    bytes: usize,
    row_count: usize,
}
struct StagedProof {
    position: DecisionTapePosition,
    rows: Vec<(PackageActivation, Digest32, Map<String, Value>)>,
}

pub struct ActivationReceiptCache {
    limits: ActivationReadLimits,
    receipts: BTreeMap<Digest32, Receipt>,
    bytes: usize,
    row_count: usize,
    staged: Option<Result<StagedProof, String>>,
    error: Option<String>,
    evicted: u64,
    consumed: BTreeSet<Digest32>,
    history_complete: bool,
    history_truncated: bool,
}
impl ActivationReceiptCache {
    /// Existing native inbox/registry budgets, with escaped proof JSON overhead included.
    pub fn new(limits: ActivationReadLimits) -> Self {
        Self {
            limits,
            receipts: BTreeMap::new(),
            bytes: 0,
            row_count: 0,
            staged: None,
            error: None,
            evicted: 0,
            consumed: BTreeSet::new(),
            history_complete: false,
            history_truncated: false,
        }
    }

    pub fn observe_queued(&mut self, row: &ActivationInboxRow, observed_at: Ts) {
        if row.transport_seq <= 0
            || row.submitted_at > observed_at
            || request_hash(&row.request).ok() != Some(row.request_hash)
        {
            self.note_error("ORIGINAL_ACTIVATION_TRANSPORT_IDENTITY_DIFFERS");
            return;
        }
        self.retain(
            row.request.clone(),
            row.request_hash,
            observed_at,
            Some(Transport {
                sequence: row.transport_seq,
                requested_by: row.requested_by.clone(),
                submitted_at: row.submitted_at,
            }),
            None,
        );
    }

    /// Positive original journal evidence suppresses retry but cannot attest its old Tape cut.
    #[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident activation service and WAL recovery (live/recorder/resident/services/activation.rs, checkpoint/recovery).
    pub(crate) fn observe_journal_witness(
        &mut self,
        row: &ActivationInboxRow,
        receipt: &crypto_domain::strategy_activation::ActivationReceipt,
        at: Ts,
    ) {
        use crypto_domain::strategy_activation::ActivationVerdict;
        use serde_json::json;
        if receipt.request_hash != row.request_hash
            || receipt.command_id != row.request.command_id
            || receipt.nonce != row.request.nonce
            || receipt.applied_at > at
        {
            self.note_error("ACTIVATION_ORIGINAL_JOURNAL_IDENTITY_DIFFERS");
            return;
        }
        let verdict = match receipt.verdict {
            ActivationVerdict::Applied => "APPLIED",
            ActivationVerdict::Refused(_) => "REFUSED",
        };
        let Value::Object(proof) = json!({
            "state":"MISSING", "activation_verdict":verdict,
            "activation_applied_at_us":receipt.applied_at.0,
            "activation_generation":receipt.generation.to_string(),
            "active_hash":receipt.active_hash.to_hex(),
            "reason":"HISTORICAL_APPLICATION_CUT_PROOF_UNAVAILABLE",
            "receipt_detail":"ORIGINAL_NATIVE_JOURNAL;ORIGINAL_APPLICATION_CUT_PROOF_MISSING",
            "source_ref":"ORIGINAL_NATIVE_REGISTRY_JOURNAL",
        }) else {
            unreachable!("literal journal proof object")
        };
        self.observe_consumed_hash(row.request_hash);
        self.retain(row.request.clone(), row.request_hash, at, None, Some(proof));
    }

    pub fn stage(
        &mut self,
        before: &ActivationCutBefore,
        step: &TapeStep,
        rows: &[DurableTransition],
        position: &DecisionTapePosition,
        kernel: &Kernel<'_>,
    ) {
        self.staged = Some(self.build_proof(before, step, rows, position, kernel));
    }

    /// The caller must invoke this after original input.commit and position/cut installation.
    pub fn commit(&mut self, position: &DecisionTapePosition, kernel: &Kernel<'_>) {
        let confirmation = kernel.confirmation();
        if confirmation.failed.is_some()
            || confirmation.queued_rows != 0
            || confirmation.pending_boundaries != 0
            || kernel.state().last_decision_at != Some(position.decision_at)
        {
            self.staged = None;
            self.note_error("ACTIVATION_NATIVE_CUT_NOT_FULLY_CONFIRMED");
            return;
        }
        match self.staged.take() {
            Some(Ok(proof)) if proof.position == *position => {
                for (request, hash, row) in proof.rows {
                    self.observe_consumed_hash(hash);
                    self.retain(request, hash, position.decision_at, None, Some(row));
                }
            }
            Some(Ok(_)) => self.note_error("ACTIVATION_COMMITTED_TAPE_POSITION_DIFFERS"),
            Some(Err(reason)) => self.note_error(&reason),
            None => self.note_error("ORIGINAL_ACTIVATION_CUT_UNOBSERVED"),
        }
    }

    pub fn abort(&mut self, reason: &str) {
        self.staged = None;
        self.note_error(reason);
    }

    /// A retained actual P0 or original native journal witness, never transport sequence ACK.
    /// Absence is unknown, including eviction and pre-checkpoint unremembered refusals.
    pub fn has_committed_request(&self, hash: Digest32) -> bool {
        self.receipts
            .get(&hash)
            .is_some_and(|receipt| receipt.proof.is_some())
    }

    /// Only the original verified reader calls this for covered or fully committed cuts.
    /// This proves consumption, without inventing a historical application receipt.
    #[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident activation service and WAL recovery (live/recorder/resident/services/activation.rs, checkpoint/recovery).
    pub(crate) fn observe_consumed_step(&mut self, step: &TapeStep) -> Result<(), String> {
        for envelope in &step.batch.events {
            if let Some(crate::kernel::event::EventPayload::PackageActivation(request)) =
                step.payloads.get(&envelope.event_id)
            {
                self.observe_consumed_hash(request_hash(request)?);
            }
        }
        Ok(())
    }

    fn observe_consumed_hash(&mut self, hash: Digest32) {
        if !self.consumed.contains(&hash) {
            if self.consumed.len() >= self.limits.max_command_receipts {
                self.history_truncated = true;
                self.history_complete = false;
                self.note_error("ACTIVATION_CONSUMPTION_HISTORY_EXCEEDS_NATIVE_BUDGET");
            } else {
                self.consumed.insert(hash);
            }
        }
    }

    /// Called only for a fresh genesis or after the entire original prefix is verified.
    #[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident activation service and WAL recovery (live/recorder/resident/services/activation.rs, checkpoint/recovery).
    pub(crate) fn confirm_complete_history(&mut self) {
        self.history_complete = !self.history_truncated;
    }

    #[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident activation service and WAL recovery (live/recorder/resident/services/activation.rs, checkpoint/recovery).
    pub(crate) fn has_consumed_request(&self, hash: Digest32) -> bool {
        self.consumed.contains(&hash)
    }

    #[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident activation service and WAL recovery (live/recorder/resident/services/activation.rs, checkpoint/recovery).
    pub(crate) fn history_is_complete(&self) -> bool {
        self.history_complete && !self.history_truncated
    }

    #[cfg(feature = "live")]
    pub(crate) fn merge_recovered(&mut self, recovered: Self) {
        self.history_truncated |= recovered.history_truncated;
        self.history_complete = recovered.history_complete && !self.history_truncated;
        for hash in recovered.consumed {
            self.observe_consumed_hash(hash);
        }
        self.evicted = self.evicted.saturating_add(recovered.evicted);
        if let Some(error) = recovered.error {
            self.note_error(&error);
        }
        for receipt in recovered.receipts.into_values() {
            self.retain(
                receipt.request,
                receipt.request_hash,
                receipt.observed_at,
                receipt.transport,
                receipt.proof,
            );
        }
    }

    pub fn read_rows(&self, observed_at: Ts) -> Vec<Map<String, Value>> {
        let mut output = Vec::with_capacity(self.row_count + 1);
        output.push(rows::scope(
            observed_at,
            self.error.as_deref(),
            self.evicted,
        ));
        for receipt in self.receipts.values() {
            output.extend(rows::request_rows(
                &receipt.request,
                receipt.request_hash,
                receipt.observed_at,
                receipt.transport.as_ref(),
                receipt.proof.as_ref(),
            ));
        }
        output
    }

    fn note_error(&mut self, reason: &str) {
        let mut end = reason.len().min(self.limits.inbox.max_single_text_bytes);
        while !reason.is_char_boundary(end) {
            end -= 1;
        }
        self.error = Some(reason[..end].to_owned());
    }

    fn retain(
        &mut self,
        request: PackageActivation,
        hash: Digest32,
        at: Ts,
        transport: Option<Transport>,
        proof: Option<Map<String, Value>>,
    ) {
        let mut at = at;
        let mut transport = transport;
        let mut proof = proof;
        if let Some(previous) = self.receipts.get(&hash) {
            if previous.request != request {
                self.note_error("ORIGINAL_ACTIVATION_HASH_CONTENT_CONFLICT");
                return;
            }
            if let (Some(old), Some(new)) = (&previous.transport, &transport)
                && (old.sequence != new.sequence
                    || old.requested_by != new.requested_by
                    || old.submitted_at != new.submitted_at)
            {
                self.note_error("ORIGINAL_ACTIVATION_TRANSPORT_CONTENT_CONFLICT");
                return;
            }
            at = previous.observed_at;
            transport = transport.or_else(|| previous.transport.clone());
            // Preserve the first actual application cut. An authenticated recovery suffix may
            // upgrade an earlier journal-only observation without inventing that older cut.
            proof = if previous
                .proof
                .as_ref()
                .is_some_and(|row| row.contains_key("confirmed_cut_us"))
            {
                previous.proof.clone()
            } else {
                proof.or_else(|| previous.proof.clone())
            };
        }
        if !rows::request_text_fits(
            &request,
            transport.as_ref(),
            self.limits.inbox.max_single_text_bytes,
        ) {
            self.note_error("ORIGINAL_ACTIVATION_TEXT_EXCEEDS_NATIVE_BUDGET");
            return;
        }
        let Some(request_bytes) = json_bytes(&request) else {
            self.note_error("ACTIVATION_REQUEST_SIZE_UNAVAILABLE");
            return;
        };
        let output = rows::request_rows(&request, hash, at, transport.as_ref(), proof.as_ref());
        let Some(bytes) = json_bytes(&output).and_then(|bytes| bytes.checked_add(request_bytes))
        else {
            self.note_error("ACTIVATION_RECEIPT_JSON_SIZE_UNAVAILABLE");
            return;
        };
        if request_bytes > self.limits.max_request_bytes
            || output.len() > self.limits.inbox.max_rows
            || bytes > self.limits.inbox.max_text_bytes
            || self.limits.max_command_receipts == 0
        {
            self.note_error("ACTIVATION_RECEIPT_NATIVE_BUDGET_EXCEEDED");
            return;
        }
        if let Some(old) = self.receipts.remove(&hash) {
            self.bytes -= old.bytes;
            self.row_count -= old.row_count;
        }
        while self.receipts.len() >= self.limits.max_command_receipts
            || self.row_count.saturating_add(output.len()) > self.limits.inbox.max_rows
            || self.bytes.saturating_add(bytes) > self.limits.inbox.max_text_bytes
        {
            // Evict oldest original observation; hash order is not event chronology.
            let Some(key) = self
                .receipts
                .iter()
                .min_by_key(|(_, r)| r.observed_at)
                .map(|(key, _)| *key)
            else {
                break;
            };
            if let Some(old) = self.receipts.remove(&key) {
                self.bytes -= old.bytes;
                self.row_count -= old.row_count;
            }
            self.evicted = self.evicted.saturating_add(1);
        }
        self.bytes += bytes;
        self.row_count += output.len();
        self.receipts.insert(
            hash,
            Receipt {
                request,
                request_hash: hash,
                observed_at: at,
                transport,
                proof,
                bytes,
                row_count: output.len(),
            },
        );
    }
}

pub fn request_hash(request: &PackageActivation) -> Result<Digest32, String> {
    canonical_digest("crypto.v3.PackageActivation.v1", request).map_err(|error| error.to_string())
}

/// A journal receipt authenticates processing but does not manufacture its historical R11 cut.
pub fn read_original_journal_receipt<'a>(
    kernel: &'a Kernel<'_>,
    request: &PackageActivation,
) -> Result<Option<&'a crypto_domain::strategy_activation::ActivationReceipt>, String> {
    let confirmation = kernel.confirmation();
    if confirmation.failed.is_some()
        || confirmation.queued_rows != 0
        || confirmation.pending_boundaries != 0
    {
        return Err("ACTIVATION_REGISTRY_OWNER_NOT_FULLY_CONFIRMED".into());
    }
    let hash = request_hash(request)?;
    Ok(kernel
        .state()
        .package_registry
        .journal()
        .receipts
        .values()
        .find(|receipt| {
            receipt.command_id == request.command_id
                && receipt.nonce == request.nonce
                && receipt.request_hash == hash
        }))
}

/// Count escaped JSON without allocating another body/proof serialization buffer.
fn json_bytes(value: &impl serde::Serialize) -> Option<usize> {
    struct Counter(usize);
    impl std::io::Write for Counter {
        fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
            self.0 = self
                .0
                .checked_add(bytes.len())
                .ok_or_else(|| std::io::Error::other("activation JSON byte count overflow"))?;
            Ok(bytes.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }
    let mut counter = Counter(0);
    serde_json::to_writer(&mut counter, value).ok()?;
    Some(counter.0)
}
