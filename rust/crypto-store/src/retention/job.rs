//! Archive job orchestrator (ARCHITECTURE.md §3-6 ②~⑦ · 멱등). The manifest is the truth:
//! every run performs only the next pending step of the job, so a run after a failure or crash
//! at any step converges to the same functional state as an uninterrupted run (same files, bytes,
//! job states and log actions; the time fields `*_at_ms` / `at_ms` carry the clock of the run
//! that did the step), and a run with nothing pending changes no byte.
use std::path::{Path, PathBuf};

use super::archive::{
    ArchiveRequest, CopyExpectation, SealRecord, apply_promotion, build_job_entry, compute_job_id,
    compute_seal, create_staged_copy, path_text, resolve_archive_path, validate_archive_copy,
    validate_archive_request, validate_same_job,
};
use super::budget::{FreeSpaceProbe, validate_storage_budget};
use super::durable::{remove_file_inside, temp_path_of};
use super::error::RetentionError;
use super::log::{RetentionAction, record_retention_applied, remove_torn_log_tail};
use super::manifest::{
    ArchiveJobEntry, ArchiveManifest, JobState, load_manifest, manifest_path, update_manifest_job,
};
use super::removal::{
    SourceDisposition, SourceRemoval, evaluate_source_disposition, execute_source_removal,
    remove_orphan_staging,
};
use super::writer_lock::create_writer_lock;

/// Result of one [`execute_archive_job`] run.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ArchiveOutcome {
    pub job_id: String,
    pub state: JobState,
    pub dst_path: PathBuf,
    /// `RetentionApplied` lines appended by this run (empty = no-op run).
    pub recorded: Vec<RetentionAction>,
    pub source_disposition: SourceDisposition,
    /// Bytes of a torn `retention_log.jsonl` tail (an append that crashed before its fsync
    /// returned, so never committed) this run removed before verifying the log; 0 = none. The
    /// record it held is appended again from the manifest in the same run.
    pub removed_log_tail_bytes: u64,
}

/// Runs one archive job at `now_ms` (injected clock); `free_space` answers the StorageBudget
/// preflight ([`super::budget::SystemFreeSpaceProbe`] in production).
///
/// Order: take the writer lock `archive_root/.writer.lock` (held by another writer =
/// [`RetentionError::WriterBusy`], no wait) → orphan cleanup (other jobs' staging older than 24h,
/// the manifest temp file) → locate the job (seal the sources, or — when sources are already
/// gone — the published job recorded for exactly these source paths) → if not published: plan
/// the entry (a source of another published job of the partition =
/// [`RetentionError::PartitionOverlap`]), StorageBudget preflight (short =
/// [`RetentionError::InsufficientSpace`], nothing written), reserve (`staged`), stage, promote,
/// verify, record `verified` → remove a torn log tail left by a crashed append
/// ([`ArchiveOutcome::removed_log_tail_bytes`]) → log `archived` → if removal is due: re-verify
/// the copy, unlink the sources, record `source_removed` → log `source_removed`.
///
/// Hash mismatch = originals kept, job recorded `failed`, [`RetentionError::VerifyMismatch`];
/// the next run retries the copy.
pub fn execute_archive_job(
    request: &ArchiveRequest,
    free_space: &dyn FreeSpaceProbe,
    now_ms: i64,
) -> Result<ArchiveOutcome, RetentionError> {
    validate_archive_request(request)?;
    let root = request.archive_root.as_path();
    let _writer_lock = create_writer_lock(root)?;
    let mut manifest = load_manifest(root, &request.store)?;
    remove_orphan_staging(root, now_ms)?;
    remove_file_inside(root, &temp_path_of(&manifest_path(root, &request.store)))?;

    let mut entry = if all_sources_present(&request.sources)? {
        let seal = compute_seal(&request.sources)?;
        let job_id = compute_job_id(&request.store, &request.partition, &seal.input_gen)?;
        match manifest.find_job(&job_id) {
            Some(existing) if existing.state.is_published() => {
                validate_same_job(existing, request, &seal.sources)?;
                existing.clone()
            }
            _ => create_verified_copy(request, free_space, &mut manifest, &seal, &job_id, now_ms)?,
        }
    } else {
        find_published_job_by_sources(&manifest, request)?
    };

    let removed_log_tail_bytes = remove_torn_log_tail(root)?;
    let mut recorded = Vec::new();
    if record_retention_applied(root, &entry, RetentionAction::Archived, now_ms)? {
        recorded.push(RetentionAction::Archived);
    }
    let grace_ms = request.source_removal_grace_ms;
    let disposition = evaluate_source_disposition(&entry, grace_ms, now_ms);
    let interrupted_removal = entry.state == JobState::SourceRemoved && any_source_present(&entry)?;
    if disposition == SourceDisposition::RemovalDue || interrupted_removal {
        match execute_source_removal(root, &entry, grace_ms, now_ms)? {
            SourceRemoval::Removed { .. } => {
                if entry.state == JobState::Verified {
                    entry.transition_to_source_removed(now_ms);
                    update_manifest_job(root, &mut manifest, &entry)?;
                }
            }
            SourceRemoval::CopyMismatch(report) => {
                entry.transition_to_failed(
                    report.clone(),
                    "archive copy changed before source removal",
                );
                update_manifest_job(root, &mut manifest, &entry)?;
                return Err(RetentionError::VerifyMismatch {
                    job_id: entry.job_id,
                    report,
                });
            }
        }
    }
    if entry.state == JobState::SourceRemoved
        && record_retention_applied(root, &entry, RetentionAction::SourceRemoved, now_ms)?
    {
        recorded.push(RetentionAction::SourceRemoved);
    }
    Ok(ArchiveOutcome {
        dst_path: resolve_archive_path(root, &entry.dst_path),
        source_disposition: evaluate_source_disposition(&entry, grace_ms, now_ms),
        state: entry.state,
        job_id: entry.job_id,
        recorded,
        removed_log_tail_bytes,
    })
}

/// Plan → preflight → reserve → stage → promote → verify → record. Returns the `verified` entry.
fn create_verified_copy(
    request: &ArchiveRequest,
    free_space: &dyn FreeSpaceProbe,
    manifest: &mut ArchiveManifest,
    seal: &SealRecord,
    job_id: &str,
    now_ms: i64,
) -> Result<ArchiveJobEntry, RetentionError> {
    let root = request.archive_root.as_path();
    let mut entry = build_job_entry(request, manifest, seal, job_id, now_ms)?;
    let planned_write_bytes = u64::try_from(entry.source_bytes()).map_err(|_| {
        RetentionError::InvalidRequest(format!(
            "job {job_id} has negative source bytes {}",
            entry.source_bytes()
        ))
    })?;
    validate_storage_budget(free_space, root, &request.preflight, planned_write_bytes)?;
    update_manifest_job(root, manifest, &entry)?;
    let staged = create_staged_copy(request, &entry, seal)?;
    let dst = apply_promotion(root, &entry, &staged)?;
    let expected = CopyExpectation {
        row_count: seal.row_count,
        logical_hash: seal.logical_hash.clone(),
        sha256: staged.sha256.clone(),
    };
    let report = validate_archive_copy(&dst, &expected);
    if report.is_match() {
        entry.transition_to_verified(&staged, report, now_ms)?;
        update_manifest_job(root, manifest, &entry)?;
        return Ok(entry);
    }
    entry.transition_to_failed(report.clone(), "archive copy does not match its sources");
    update_manifest_job(root, manifest, &entry)?;
    Err(RetentionError::VerifyMismatch {
        job_id: entry.job_id,
        report,
    })
}

/// Sources already (partly) removed: the job must be the latest published one recorded for
/// exactly these source paths in this partition.
fn find_published_job_by_sources(
    manifest: &ArchiveManifest,
    request: &ArchiveRequest,
) -> Result<ArchiveJobEntry, RetentionError> {
    let paths = request
        .sources
        .iter()
        .map(|p| path_text(p))
        .collect::<Result<Vec<_>, _>>()?;
    let found = manifest
        .jobs
        .iter()
        .filter(|job| {
            job.state.is_published()
                && job.partition == request.partition
                && job.sources.iter().map(|s| &s.path).eq(paths.iter())
        })
        .max_by_key(|job| job.part_gen);
    match found {
        Some(job) => {
            validate_same_job(job, request, &job.sources)?;
            Ok(job.clone())
        }
        None => {
            let missing = first_missing_source(&request.sources)?;
            Err(RetentionError::SourceMissing { path: missing })
        }
    }
}

fn all_sources_present(sources: &[PathBuf]) -> Result<bool, RetentionError> {
    for source in sources {
        if !source.try_exists().map_err(RetentionError::io(source))? {
            return Ok(false);
        }
    }
    Ok(true)
}

fn any_source_present(entry: &ArchiveJobEntry) -> Result<bool, RetentionError> {
    for source in &entry.sources {
        let path = Path::new(&source.path);
        if path.try_exists().map_err(RetentionError::io(path))? {
            return Ok(true);
        }
    }
    Ok(false)
}

fn first_missing_source(sources: &[PathBuf]) -> Result<PathBuf, RetentionError> {
    for source in sources {
        if !source.try_exists().map_err(RetentionError::io(source))? {
            return Ok(source.clone());
        }
    }
    Err(RetentionError::InvalidRequest(
        "sources vanished while the job was located".to_string(),
    ))
}
