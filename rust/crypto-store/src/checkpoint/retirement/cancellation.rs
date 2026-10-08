//! Durable revocation of an unfinished approved batch. No new original is unlinked here.
use super::*;
use crate::retention::checkpoint_audit::MAX_CHECKPOINT_CANCELLATION_REASON_BYTES;

pub struct CheckpointRetirementCancellationRequest {
    pub checkpoint_root: PathBuf,
    pub checkpoint_directory: String,
    pub archive_root: PathBuf,
    pub approved_plan: Digest32,
    pub binding: CheckpointRetirementBinding,
    pub checkpoint_limits: CheckpointLimits,
    pub max_catalog_bytes: usize,
    pub max_journal_bytes: usize,
    pub now_ms: i64,
    pub reason: String,
}

#[derive(Debug, Serialize)]
pub struct CheckpointRetirementCancellationOutcome {
    pub approved_plan: Digest32,
    pub cancelled: bool,
    /// The reason actually committed on the first cancellation, including idempotent retries.
    pub recorded_reason: Option<String>,
    pub approved_sources: usize,
    pub completed_sources: usize,
    pub completed_records_recovered_this_call: usize,
    pub files_unlinked_this_call: usize,
    pub bytes_unlinked_this_call: u64,
    pub audit_cursor: RetentionAuditCursor,
    pub native_p3_commit_verified: bool,
}

pub fn cancel_checkpoint_retirement(
    request: &CheckpointRetirementCancellationRequest,
    admit: impl FnOnce(u64, &CheckpointRetirementApproval) -> CheckpointRetirementResult<()>,
) -> CheckpointRetirementResult<CheckpointRetirementCancellationOutcome> {
    let now = validate_request(request)?;
    let _lease =
        crate::retention::writer_lock::create_writer_lock(&request.archive_root).map_err(fail)?;
    let mut journal = Journal::open(
        &request.archive_root,
        request.approved_plan,
        request.max_journal_bytes,
        now,
    )?;
    let proofs =
        validation::read_prepared_proofs(&request.checkpoint_root, &request.binding, &journal)?
            .ok_or_else(|| fail("cancellation requires this plan's durable preparation"))?;
    let approval = &proofs
        .first()
        .ok_or_else(|| fail("approved manifest empty"))?
        .approval;
    let mut records = if journal.cancelled.is_some() {
        Vec::new()
    } else {
        recover_missing_completions(request, &proofs, &journal)?
    };
    let recovered = records.len();
    let completed = journal.removed.len() + recovered;
    let cancelled = journal.cancelled.is_some() || completed < proofs.len();
    let recorded_reason = if let Some(record) = &journal.cancelled {
        record
            .checkpoint_retirement
            .as_ref()
            .and_then(|proof| proof.cancellation_reason.clone())
    } else {
        cancelled.then(|| request.reason.clone())
    };
    if journal.cancelled.is_none() && cancelled {
        records.push(build_cancellation(request, &journal)?);
    }
    let planned = journal.reserve(&records, now)?;
    // Authenticate the original approved ledger prefix even on an idempotent no-write retry.
    admit(planned, approval)?;
    for record in records {
        journal.append(&request.archive_root, record, now)?;
    }
    Ok(CheckpointRetirementCancellationOutcome {
        approved_plan: request.approved_plan,
        cancelled,
        recorded_reason,
        approved_sources: proofs.len(),
        completed_sources: completed,
        completed_records_recovered_this_call: recovered,
        files_unlinked_this_call: 0,
        bytes_unlinked_this_call: 0,
        audit_cursor: journal.cursor,
        native_p3_commit_verified: false,
    })
}

fn validate_request(r: &CheckpointRetirementCancellationRequest) -> CheckpointRetirementResult<Ts> {
    r.checkpoint_limits.validate()?;
    if [r.approved_plan, r.binding.run_key].contains(&Digest32([0; 32]))
        || r.binding.ledger_seq == 0
        || r.max_catalog_bytes == 0
        || r.max_journal_bytes == 0
        || r.reason.trim().is_empty()
        || r.reason.len() > MAX_CHECKPOINT_CANCELLATION_REASON_BYTES
        || r.reason.chars().any(char::is_control)
    {
        return Err(fail("invalid cancellation binding, limits or reason"));
    }
    validation::validate_owner_paths(&r.checkpoint_root, &r.checkpoint_directory, &r.archive_root)?;
    r.now_ms
        .checked_mul(1000)
        .filter(|t| *t >= 0)
        .map(Ts)
        .ok_or_else(|| fail("invalid cancellation clock"))
}

fn recover_missing_completions(
    r: &CheckpointRetirementCancellationRequest,
    proofs: &[CheckpointRetirementProof],
    journal: &Journal,
) -> CheckpointRetirementResult<Vec<RetentionAppliedRecord>> {
    // Only the existing verifier receives this view. It grants no execution/eligibility approval.
    let verification = CheckpointRetirementRequest {
        checkpoint_root: r.checkpoint_root.clone(),
        checkpoint_directory: r.checkpoint_directory.clone(),
        archive_root: r.archive_root.clone(),
        approved_plan: r.approved_plan,
        current_plan: r.approved_plan,
        binding: r.binding.clone(),
        eligible: Vec::new(),
        protected: BTreeSet::new(),
        checkpoint_limits: r.checkpoint_limits,
        max_catalog_bytes: r.max_catalog_bytes,
        max_journal_bytes: r.max_journal_bytes,
        now_ms: r.now_ms,
    };
    let mut records = Vec::new();
    for proof in proofs {
        let path = &proof.receipt.original.path;
        if !journal.prepared.contains_key(path) || journal.removed.contains_key(path) {
            continue;
        }
        if validation::validate_path(&r.checkpoint_root, path, true, false)? {
            continue;
        }
        if journal.prepared.len() != proofs.len() {
            return Err(fail(
                "missing original precedes complete batch preparation; cancellation cannot attribute it",
            ));
        }
        // Crash after unlink but before completion: authenticate the original replacement and
        // exact preparation before recording the already-observed effect, with no new unlink.
        let (_, present, sha) = validation::verify_source(&verification, proof, journal)?;
        if present {
            return Err(fail("original reappeared during cancellation"));
        }
        records.push(build_record(
            proof,
            &sha,
            RetentionAction::SourceRemoved,
            r.now_ms,
        )?);
    }
    Ok(records)
}

fn build_cancellation(
    request: &CheckpointRetirementCancellationRequest,
    journal: &Journal,
) -> CheckpointRetirementResult<RetentionAppliedRecord> {
    let mut record = journal
        .prepared
        .first_key_value()
        .ok_or_else(|| fail("cancellation lacks first preparation"))?
        .1
        .clone();
    let proof = record
        .checkpoint_retirement
        .as_mut()
        .ok_or_else(|| fail("cancellation proof missing"))?;
    proof.prepared_source_set = None;
    proof.cancellation_reason = Some(request.reason.clone());
    record.action = RetentionAction::CheckpointRetirementCancelled;
    record.at_ms = request.now_ms;
    // Revoking permission is a zero-effect metadata event. Historical removals stay separate.
    record.src_bytes = 0;
    record.bytes_before = 0;
    record.bytes_after = 0;
    Ok(record)
}

/// Read-only plan nonce: a committed cancellation makes a subsequent plan distinct even if
/// the files and ledger did not change. Absence preserves existing approved plan digests.
pub fn read_checkpoint_retirement_cancellation(
    archive_root: &Path,
    run_key: Digest32,
    now: Ts,
    max_journal_bytes: usize,
) -> CheckpointRetirementResult<Option<RetentionAuditCursor>> {
    use std::{fs::File, io::Read};
    if max_journal_bytes == 0 {
        return Err(fail("cancellation scan budget is zero"));
    }
    if !archive_root.try_exists()? {
        return Ok(None);
    }
    validation::validate_directory(archive_root)?;
    for name in [
        crate::retention::WRITER_LOCK_FILE,
        crate::retention::RETENTION_LOG_FILE,
    ] {
        validation::validate_path(archive_root, name, true, false)?;
    }
    let path = crate::retention::retention_log_path(archive_root);
    let file = match File::open(&path) {
        Ok(file) => file,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(error.into()),
    };
    let lease = File::open(archive_root.join(crate::retention::WRITER_LOCK_FILE))?;
    lease.try_lock_shared().map_err(fail)?;
    let mut bytes = Vec::new();
    file.take(max_journal_bytes as u64 + 1)
        .read_to_end(&mut bytes)?;
    if bytes.len() > max_journal_bytes {
        return Err(fail("cancellation scan exceeds journal budget"));
    }
    // Only newline-committed history affects a plan. A torn suffix is left untouched for the
    // existing original writer recovery, so planning cannot prevent that recovery from running.
    let kept = bytes
        .iter()
        .rposition(|b| *b == b'\n')
        .map_or(0, |last| last + 1);
    crate::retention::log::validate_log_bytes(&path, &bytes[..kept]).map_err(fail)?;
    let mut cursor = RetentionAuditCursor::default();
    let mut last = None;
    for line in bytes[..kept].split_inclusive(|b| *b == b'\n') {
        let row = crate::retention::RetentionAuditFact {
            previous: cursor,
            record: serde_json::from_slice(&line[..line.len() - 1]).map_err(fail)?,
        };
        cursor = row.next_cursor(now).map_err(fail)?;
        if row.record.action == RetentionAction::CheckpointRetirementCancelled
            && row
                .record
                .checkpoint_retirement
                .as_ref()
                .is_some_and(|p| p.approval.run_key == run_key)
        {
            last = Some(cursor);
        }
    }
    Ok(last)
}
