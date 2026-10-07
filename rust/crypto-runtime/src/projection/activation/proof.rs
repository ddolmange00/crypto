use super::*;
use crate::kernel::event::EventPayload;
use crypto_domain::strategy_activation::{ActivationReceipt, ActivationVerdict};
use crypto_domain::transition::DurableTransitionKind;
use serde_json::json;

impl ActivationReceiptCache {
    pub(super) fn build_proof(
        &self,
        before: &ActivationCutBefore,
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
            return Err("ACTIVATION_ORIGINAL_NATIVE_CUT_NOT_FULLY_CONFIRMED".into());
        }
        let mut original_rows = BTreeMap::<Digest32, ActivationReceipt>::new();
        let mut original_bytes = 0usize;
        for row in rows
            .iter()
            .filter(|row| row.kind == DurableTransitionKind::PackageActivation)
        {
            if row.available_at != position.decision_at {
                return Err("ACTIVATION_P0_ROW_CUT_DIFFERS".into());
            }
            original_bytes = original_bytes
                .checked_add(json_bytes(&row.payload).ok_or("ACTIVATION_P0_JSON_SIZE_UNAVAILABLE")?)
                .ok_or("ACTIVATION_P0_JSON_BYTE_COUNT_OVERFLOW")?;
            if original_bytes > self.limits.inbox.max_text_bytes
                || original_rows.len() >= self.limits.inbox.max_rows
                || original_rows.len() >= self.limits.max_command_receipts
            {
                return Err("ACTIVATION_P0_RECEIPT_NATIVE_BUDGET_EXCEEDED".into());
            }
            let receipt: ActivationReceipt = serde_json::from_value(row.payload.clone())
                .map_err(|_| "ORIGINAL_ACTIVATION_P0_RECEIPT_INVALID")?;
            if receipt.applied_at != position.decision_at {
                return Err("ACTIVATION_RECEIPT_APPLICATION_CUT_DIFFERS".into());
            }
            if let Some(previous) = original_rows.insert(receipt.request_hash, receipt.clone())
                && previous != receipt
            {
                return Err("ORIGINAL_ACTIVATION_RECEIPT_HASH_CONFLICT".into());
            }
        }
        let mut output = BTreeMap::new();
        let mut bytes = 0usize;
        let mut row_count = 0usize;
        for envelope in &step.batch.events {
            let Some(EventPayload::PackageActivation(request)) =
                step.payloads.get(&envelope.event_id)
            else {
                continue;
            };
            let hash = request_hash(request)?;
            if let Some((previous, _, _)) = output.get(&hash) {
                if previous != request {
                    return Err("ORIGINAL_ACTIVATION_REQUEST_HASH_CONFLICT".into());
                }
                continue;
            }
            if envelope.symbol.is_some()
                || envelope.available_at > position.decision_at
                || envelope.source_event_time != Some(request.requested_at)
                || !rows::request_text_fits(request, None, self.limits.inbox.max_single_text_bytes)
            {
                return Err("ORIGINAL_ACTIVATION_ENVELOPE_OR_TEXT_DIFFERS".into());
            }
            let p0 = original_rows.get(&hash);
            let journal = read_original_journal_receipt(kernel, request)?;
            let receipt = p0
                .or(journal)
                .ok_or("ACTIVATION_NATIVE_RESULT_HAS_NO_ORIGINAL_WITNESS")?;
            if receipt.command_id != request.command_id
                || receipt.nonce != request.nonce
                || receipt.request_hash != hash
                || receipt.applied_at > position.decision_at
            {
                return Err("ACTIVATION_NATIVE_RESULT_IDENTITY_DIFFERS".into());
            }
            let (verdict, reason) = match &receipt.verdict {
                ActivationVerdict::Applied => (
                    "APPLIED",
                    if p0.is_some() {
                        "ORIGINAL_PACKAGE_ACTIVATION_P0"
                    } else {
                        "ORIGINAL_NATIVE_JOURNAL;HISTORICAL_APPLICATION_CUT_PROOF_UNAVAILABLE"
                    },
                ),
                ActivationVerdict::Refused(reason) => ("REFUSED", reason.as_str()),
            };
            if reason.len() > self.limits.inbox.max_single_text_bytes {
                return Err("ACTIVATION_ORIGINAL_VERDICT_TEXT_EXCEEDS_NATIVE_BUDGET".into());
            }
            let mut proof = Map::new();
            proof.insert(
                "state".into(),
                json!(if p0.is_some() { verdict } else { "MISSING" }),
            );
            proof.insert("activation_verdict".into(), json!(verdict));
            proof.insert(
                "activation_applied_at_us".into(),
                json!(receipt.applied_at.0),
            );
            proof.insert(
                "activation_generation".into(),
                json!(receipt.generation.to_string()),
            );
            proof.insert("active_hash".into(), json!(receipt.active_hash.to_hex()));
            proof.insert("reason".into(), json!(reason));
            proof.insert(
                "before_registry_generation".into(),
                json!(before.generation.to_string()),
            );
            proof.insert(
                "cut_epoch_before".into(),
                json!(before.kill_epoch.to_string()),
            );
            proof.insert(
                "cut_epoch_after".into(),
                json!(kernel.state().authority.kill_epoch.to_string()),
            );
            proof.insert(
                "source_event_id".into(),
                json!(envelope.event_id.0.to_hex()),
            );
            proof.insert(
                "source_payload_hash".into(),
                json!(envelope.payload_hash.to_hex()),
            );
            proof.insert(
                "source_received_at_us".into(),
                json!(envelope.received_at.0),
            );
            proof.insert(
                "source_available_at_us".into(),
                json!(envelope.available_at.0),
            );
            proof.insert(
                "source_ingest_seq".into(),
                json!(envelope.ingest_seq.map(|value| value.to_string())),
            );
            if p0.is_some() {
                proof.insert(
                    "receipt_detail".into(),
                    json!("ORIGINAL_P0_ACTIVATION_RESULT"),
                );
                proof.insert(
                    "source_ref".into(),
                    json!("ORIGINAL_PACKAGE_ACTIVATION_P0_AND_COMMITTED_R11_POSITION"),
                );
                proof.insert("confirmed_cut_us".into(), json!(position.decision_at.0));
                proof.insert(
                    "confirmed_chain_seq".into(),
                    json!(confirmation.chain_seq.to_string()),
                );
                proof.insert(
                    "confirmed_decision_hash".into(),
                    json!(confirmation.chain_head.to_hex()),
                );
                proof.insert(
                    "tape_first_seq".into(),
                    json!(position.first_seq.to_string()),
                );
                proof.insert("tape_last_seq".into(), json!(position.last_seq.to_string()));
                proof.insert(
                    "tape_content_digest".into(),
                    json!(position.content_digest.to_hex()),
                );
                proof.insert(
                    "tape_prefix_digest".into(),
                    json!(position.prefix_digest.to_hex()),
                );
            } else {
                proof.insert(
                    "receipt_detail".into(),
                    json!(
                        "DUPLICATE_NATIVE_JOURNAL_RECEIPT;ORIGINAL_APPLICATION_CUT_PROOF_MISSING"
                    ),
                );
                proof.insert("source_ref".into(), json!("ORIGINAL_NATIVE_REGISTRY_JOURNAL;CURRENT_R11_REOBSERVATION_IS_NOT_APPLICATION_CUT"));
            }
            let request_bytes = json_bytes(request).ok_or("ACTIVATION_REQUEST_SIZE_UNAVAILABLE")?;
            let projected =
                rows::request_rows(request, hash, position.decision_at, None, Some(&proof));
            bytes = bytes
                .checked_add(request_bytes)
                .and_then(|value| json_bytes(&projected).and_then(|size| value.checked_add(size)))
                .ok_or("ACTIVATION_CUT_RECEIPT_JSON_SIZE_OVERFLOW")?;
            row_count = row_count
                .checked_add(projected.len())
                .ok_or("ACTIVATION_CUT_ROW_COUNT_OVERFLOW")?;
            if request_bytes > self.limits.max_request_bytes
                || bytes > self.limits.inbox.max_text_bytes
                || row_count > self.limits.inbox.max_rows
                || output.len() >= self.limits.max_command_receipts
            {
                return Err("ACTIVATION_CUT_RECEIPT_NATIVE_BUDGET_EXCEEDED".into());
            }
            output.insert(hash, (request.clone(), hash, proof));
        }
        if original_rows.keys().any(|hash| !output.contains_key(hash)) {
            return Err("ACTIVATION_P0_RESULT_HAS_NO_ORIGINAL_REQUEST_WITNESS".into());
        }
        Ok(StagedProof {
            position: position.clone(),
            rows: output.into_values().collect(),
        })
    }
}
