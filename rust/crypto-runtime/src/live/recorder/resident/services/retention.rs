//! Readonly audit ingress on the existing control cadence. The original kernel owns the cursor.
//! A queued P3 line is not a durable ACK; full checkpoints already refuse an uncommitted queue.
use super::*;

impl ResidentServices {
    pub(super) fn read_retention_audits(
        &mut self,
        kernel: &Kernel<'_>,
        at: Ts,
    ) -> Vec<EventPayload> {
        let read =
            crate::maintain::disk_usage::read_archive_root(&self.storage.stores, &self.repo_root)
                .map_err(|error| {
                    crypto_store::retention::RetentionError::InvalidRequest(error.to_string())
                })
                .and_then(|root| {
                    crypto_store::retention::read_retention_audit_batch(
                        &root,
                        kernel.state().retention_audit,
                        at,
                    )
                });
        match read {
            Ok(rows) => {
                self.retention_reason = None;
                self.retention_deferred = false;
                rows.into_iter().map(EventPayload::RetentionAudit).collect()
            }
            Err(crypto_store::retention::RetentionError::WriterBusy { .. }) => {
                self.retention_deferred = true;
                Vec::new()
            }
            Err(error) => {
                // Bounded health text, original error at first/change only; no new timer or task.
                let reason: String = error.to_string().chars().take(512).collect();
                if self.retention_reason.as_ref() != Some(&reason) {
                    eprintln!("resident retention audit refused: {reason}");
                }
                self.retention_reason = Some(reason);
                self.retention_deferred = false;
                Vec::new()
            }
        }
    }
}
