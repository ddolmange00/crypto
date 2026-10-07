//! Activation transport shares the original control cadence and native input owner.
use super::*;
use crypto_store::control_inbox::activation::{ActivationReadLimits, read_activation_rows};

pub(super) struct ActivationIngress {
    pub(super) receipts: crate::projection::activation::ActivationReceiptCache,
    limits: ActivationReadLimits,
    after_transport_seq: i64,
}

pub(super) struct ActivationRead {
    pub(super) rows: Vec<EventPayload>,
    pub(super) reason: Option<String>,
}

impl ResidentServices {
    pub(super) fn bind_activation(&mut self, kernel: &Kernel<'_>) -> Result<(), String> {
        if self.activation.is_some() {
            return Ok(());
        }
        let native = kernel
            .state()
            .package_registry
            .read_limits()
            .ok_or("activation_registry_budget_unconfigured")?;
        let limits = ActivationReadLimits {
            inbox: self.control.read_limits(),
            max_request_bytes: native.max_request_bytes,
            max_command_receipts: native.max_command_receipts,
        };
        let mut receipts = crate::projection::activation::ActivationReceiptCache::new(limits);
        if kernel.state().last_decision_at.is_none()
            && kernel
                .state()
                .package_registry
                .journal()
                .receipts
                .is_empty()
        {
            receipts.confirm_complete_history();
        }
        self.activation = Some(ActivationIngress {
            receipts,
            limits,
            after_transport_seq: 0,
        });
        Ok(())
    }

    pub(super) fn read_activations(
        &mut self,
        kernel: &Kernel<'_>,
        at: Ts,
    ) -> Result<ActivationRead, String> {
        self.bind_activation(kernel)?;
        let ingress = self
            .activation
            .as_mut()
            .ok_or("activation_binding_missing")?;
        let read = read_activation_rows(
            self.control.path(),
            ingress.after_transport_seq,
            ingress.limits,
        )
        .map_err(|error| format!("activation_inbox_{error}"))?;
        let mut output = Vec::with_capacity(read.rows.len());
        let mut reason = read
            .more_pending
            .then(|| "activation_batch_not_drained".into());
        for row in read.rows {
            if row.submitted_at > at || row.request.requested_at > at {
                reason = Some("activation_future_request_deferred".into());
                break;
            }
            ingress.receipts.observe_queued(&row, at);
            let journal =
                crate::projection::activation::read_original_journal_receipt(kernel, &row.request)?;
            if let Some(receipt) = journal {
                ingress.receipts.observe_journal_witness(&row, receipt, at);
            } else if !ingress.receipts.has_consumed_request(row.request_hash)
                && !ingress.receipts.has_committed_request(row.request_hash)
            {
                // Only a complete original prefix proves this request has never been consumed.
                if !ingress.receipts.history_is_complete() {
                    reason = Some("activation_original_consumption_history_unavailable".into());
                    break;
                }
                output.push(EventPayload::PackageActivation(row.request));
            }
            ingress.after_transport_seq = row.transport_seq;
        }
        // This is a bounded transport read cursor, never a native consumption/authority ACK.
        Ok(ActivationRead {
            rows: output,
            reason,
        })
    }
}
