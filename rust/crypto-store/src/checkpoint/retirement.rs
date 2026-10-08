//! Byte-preserving replacement under an explicitly approved native plan. Caller holds the
//! original ledger lease and supplies freshly checked current/monthly/seed/dependency exclusions.
//! Prepared receipts live in the existing archive log; no second ledger writer or per-job files.
mod cancellation;
mod journal;
mod validation;
pub use cancellation::{
    CheckpointRetirementCancellationOutcome, CheckpointRetirementCancellationRequest,
    cancel_checkpoint_retirement, read_checkpoint_retirement_cancellation,
};

use super::{CheckpointLimits, PackedCheckpointReceipt};
use crate::retention::{
    CHECKPOINT_REPLACEMENT_POLICY, CheckpointRetirementApproval, CheckpointRetirementProof,
    RetentionAction, RetentionAppliedRecord, RetentionAuditCursor, RetentionClass, SourceRole,
    checkpoint_retirement_source_digest,
};
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use journal::Journal;
use serde::Serialize;
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

pub type CheckpointRetirementResult<T> = Result<T, super::CheckpointError>;
fn fail(error: impl std::fmt::Display) -> super::CheckpointError {
    super::CheckpointError::Format(format!("checkpoint retirement: {error}"))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CheckpointRetirementBinding {
    pub run_key: Digest32,
    pub ledger_seq: u64,
    pub decision_hash: Digest32,
}

pub struct CheckpointRetirementRequest {
    pub checkpoint_root: PathBuf,
    pub checkpoint_directory: String,
    pub archive_root: PathBuf,
    pub approved_plan: Digest32,
    pub current_plan: Digest32,
    pub binding: CheckpointRetirementBinding,
    /// Already validated DERIVED candidates, including absent originals on an interrupted retry.
    pub eligible: Vec<PackedCheckpointReceipt>,
    /// Runtime owns monthly/current/seed/aux and all transitive dependencies. Never infer approval.
    pub protected: BTreeSet<String>,
    pub checkpoint_limits: CheckpointLimits,
    pub max_catalog_bytes: usize,
    pub max_journal_bytes: usize,
    pub now_ms: i64,
}

#[derive(Debug, Serialize)]
pub struct CheckpointRetirementOutcome {
    pub approved_plan: Digest32,
    pub prepared_sources: usize,
    pub completed_sources: usize,
    pub files_unlinked_this_call: usize,
    pub bytes_unlinked_this_call: u64,
    pub already_absent_sources: usize,
    pub removed_uncommitted_log_tail_bytes: u64,
    pub audit_cursor: RetentionAuditCursor,
    /// Log fsync is not a native P3 ACK; R11 -> kernel -> common ledger must still consume it.
    pub native_p3_commit_verified: bool,
}

/// The only replacement executor; native CLI composition supplies approval, original writer
/// ownership, storage preflight and protection closure. This does not start/resume the engine.
pub fn execute_checkpoint_retirement(
    request: &CheckpointRetirementRequest,
    admit: impl FnOnce(u64, &CheckpointRetirementApproval) -> CheckpointRetirementResult<()>,
) -> CheckpointRetirementResult<CheckpointRetirementOutcome> {
    execute_with_admission(request, admit, |_| Ok(()))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum RetirementBoundary {
    PreparedSource,
    Prepared,
    Unlinked,
    Completed,
}

fn execute_with_admission(
    request: &CheckpointRetirementRequest,
    admit: impl FnOnce(u64, &CheckpointRetirementApproval) -> CheckpointRetirementResult<()>,
    mut observer: impl FnMut(RetirementBoundary) -> CheckpointRetirementResult<()>,
) -> CheckpointRetirementResult<CheckpointRetirementOutcome> {
    let now = Ts(request
        .now_ms
        .checked_mul(1000)
        .filter(|n| *n >= 0)
        .ok_or_else(|| fail("invalid current time"))?);
    validation::validate_request(request)?;
    let _archive_lease =
        crate::retention::writer_lock::create_writer_lock(&request.archive_root).map_err(fail)?;
    let mut journal = Journal::open(
        &request.archive_root,
        request.approved_plan,
        request.max_journal_bytes,
        now,
    )?;
    let proofs = validation::read_approved_proofs(request, &journal)?;
    let approved_sources: Vec<_> = proofs.iter().map(|p| p.receipt.clone()).collect();
    let mut work = Vec::with_capacity(proofs.len());
    let mut remaining_records = Vec::new();
    for (index, proof) in proofs.into_iter().enumerate() {
        let (source, present, sha) = validation::verify_source(request, &proof, &journal)?;
        let mut prepare = build_record(
            &proof,
            &sha,
            RetentionAction::CheckpointRetirementPrepared,
            request.now_ms,
        )?;
        if index == 0 {
            prepare
                .checkpoint_retirement
                .as_mut()
                .ok_or_else(|| fail("typed preparation proof missing"))?
                .prepared_source_set = Some(approved_sources.clone());
        }
        let complete = build_record(&proof, &sha, RetentionAction::SourceRemoved, request.now_ms)?;
        if !journal.prepared.contains_key(&proof.receipt.original.path) {
            remaining_records.push(prepare.clone());
        }
        if !journal.removed.contains_key(&proof.receipt.original.path) {
            remaining_records.push(complete.clone());
        }
        work.push((proof, source, present, prepare, complete));
    }
    // Reserve the whole final log before any intent or unlink; no hoped-for deletion credited.
    let planned = journal.reserve(&remaining_records, now)?;
    // The caller's current physical census/preflight runs under BOTH original writer leases.
    let approval = &work
        .first()
        .ok_or_else(|| fail("approved source set is empty"))?
        .0
        .approval;
    admit(planned, approval)?;
    for (proof, _, _, prepare, _) in &work {
        if !journal.prepared.contains_key(&proof.receipt.original.path) {
            journal.append(&request.archive_root, prepare.clone(), now)?;
            observer(RetirementBoundary::PreparedSource)?;
        }
    }
    observer(RetirementBoundary::Prepared)?;
    let mut outcome = CheckpointRetirementOutcome {
        approved_plan: request.approved_plan,
        prepared_sources: work.len(),
        completed_sources: 0,
        files_unlinked_this_call: 0,
        bytes_unlinked_this_call: 0,
        already_absent_sources: 0,
        removed_uncommitted_log_tail_bytes: journal.removed_torn_bytes,
        audit_cursor: journal.cursor,
        native_p3_commit_verified: false,
    };
    for (proof, source, present, _, complete) in work {
        if present {
            // Recheck the exact path after intent fsync; only native owner can mutate under its lease.
            validation::authenticate_raw(
                &request.checkpoint_root,
                &proof.receipt.original,
                request.checkpoint_limits,
            )?;
            std::fs::remove_file(&source)?;
            crate::retention::durable::sync_parent_dir(&source).map_err(fail)?;
            outcome.files_unlinked_this_call += 1;
            outcome.bytes_unlinked_this_call += proof.receipt.original.bytes;
        } else {
            outcome.already_absent_sources += 1;
        }
        observer(RetirementBoundary::Unlinked)?;
        if !journal.removed.contains_key(&proof.receipt.original.path) {
            journal.append(&request.archive_root, complete, now)?;
        }
        outcome.completed_sources += 1;
        observer(RetirementBoundary::Completed)?;
    }
    outcome.audit_cursor = journal.cursor;
    Ok(outcome)
}

fn build_record(
    proof: &CheckpointRetirementProof,
    plain_sha: &str,
    action: RetentionAction,
    now_ms: i64,
) -> CheckpointRetirementResult<RetentionAppliedRecord> {
    let source_bytes = i64::try_from(proof.receipt.original.bytes).map_err(fail)?;
    let copy_bytes = i64::try_from(proof.receipt.physical.bytes).map_err(fail)?;
    let before = source_bytes
        .checked_add(copy_bytes)
        .ok_or_else(|| fail("physical byte overflow"))?;
    let after = if action == RetentionAction::SourceRemoved {
        copy_bytes
    } else {
        before
    };
    Ok(RetentionAppliedRecord {
        action,
        policy_id: CHECKPOINT_REPLACEMENT_POLICY.into(),
        class: RetentionClass::DerivedRebuildable,
        source_role: SourceRole::Original,
        job_id: proof.job_id().map_err(fail)?,
        src_paths: vec![proof.source_path()],
        src_bytes: source_bytes,
        logical_hash: proof.receipt.original.sha256.to_hex(),
        dst_path: proof.destination_path(),
        dst_sha256: plain_sha.into(),
        bytes_before: before,
        bytes_after: after,
        tier: "LOCAL".into(),
        prev_sha256: Digest32([0; 32]).to_hex(),
        at_ms: now_ms,
        checkpoint_retirement: Some(Box::new(proof.clone())),
    })
}

fn root_wire(root: &Path) -> CheckpointRetirementResult<String> {
    let path = root.canonicalize()?;
    Ok(path
        .to_str()
        .ok_or_else(|| fail("non-UTF8 checkpoint root"))?
        .replace('\\', "/"))
}

#[cfg(test)]
mod tests;
