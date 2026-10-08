//! Isolated durable crash fixture. Production preparation fault injection lives in crypto-store.
use crypto_domain::{canonical::encode_canonical, ids::Digest32, num::Ts};
use crypto_store::checkpoint::{CheckpointRetirementBinding, PackedCheckpointReceipt};
use crypto_store::retention::{
    CHECKPOINT_REPLACEMENT_POLICY, CheckpointRetirementApproval, CheckpointRetirementProof,
    RetentionAction, RetentionAppliedRecord, RetentionAuditCursor, RetentionAuditFact,
    RetentionClass, SourceRole, WRITER_LOCK_FILE, checkpoint_retirement_source_digest,
    compute_file_sha256, retention_log_path,
};
use std::{fs::File, io::Write, path::Path};

/// Materialize only the first committed preparation of a batch, with all originals untouched.
pub fn write_prepared_fixture(
    root: &Path,
    archive: &Path,
    approved: Digest32,
    binding: CheckpointRetirementBinding,
    mut sources: Vec<PackedCheckpointReceipt>,
    now_ms: i64,
) -> Result<RetentionAuditFact, Box<dyn std::error::Error>> {
    sources.sort_by(|a, b| a.original.path.cmp(&b.original.path));
    let receipt = sources.first().ok_or("fixture sources absent")?.clone();
    let proof = CheckpointRetirementProof {
        approval: CheckpointRetirementApproval {
            plan_digest: approved,
            run_key: binding.run_key,
            ledger_seq: binding.ledger_seq,
            decision_hash: binding.decision_hash,
            source_set_digest: checkpoint_retirement_source_digest(&sources)?,
            source_count: sources.len(),
            checkpoint_root: root
                .canonicalize()?
                .to_str()
                .ok_or("UTF8 root")?
                .replace('\\', "/"),
        },
        receipt: receipt.clone(),
        prepared_source_set: Some(sources),
        cancellation_reason: None,
    };
    let physical = receipt.original.bytes + receipt.physical.bytes;
    let fact = RetentionAuditFact {
        previous: RetentionAuditCursor::default(),
        record: RetentionAppliedRecord {
            action: RetentionAction::CheckpointRetirementPrepared,
            policy_id: CHECKPOINT_REPLACEMENT_POLICY.into(),
            class: RetentionClass::DerivedRebuildable,
            source_role: SourceRole::Original,
            job_id: proof.job_id()?,
            src_paths: vec![proof.source_path()],
            src_bytes: i64::try_from(receipt.original.bytes)?,
            logical_hash: receipt.original.sha256.to_hex(),
            dst_path: proof.destination_path(),
            dst_sha256: compute_file_sha256(&root.join(&receipt.physical.path))?.0,
            bytes_before: i64::try_from(physical)?,
            bytes_after: i64::try_from(physical)?,
            tier: "LOCAL".into(),
            prev_sha256: Digest32([0; 32]).to_hex(),
            at_ms: now_ms,
            checkpoint_retirement: Some(Box::new(proof)),
        },
    };
    fact.next_cursor(Ts(now_ms * 1000))?;
    let mut log = File::create_new(retention_log_path(archive))?;
    log.write_all(&encode_canonical(&serde_json::to_value(&fact.record)?)?)?;
    log.write_all(b"\n")?;
    log.sync_all()?;
    File::options()
        .write(true)
        .create(true)
        .truncate(false)
        .open(archive.join(WRITER_LOCK_FILE))?;
    Ok(fact)
}
