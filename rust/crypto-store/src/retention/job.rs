//! Archive job orchestrator (ARCHITECTURE.md §3-6 ②~⑦ · 멱등). The manifest is the truth:
//! every run performs only the next pending step of the job, so a run after a failure or crash
//! at any step converges to the same functional state as an uninterrupted run (same files, bytes,
//! job states and log actions; the time fields `*_at_ms` / `at_ms` carry the clock of the run
//! that did the step), and a run with nothing pending changes no byte.
use std::path::{Path, PathBuf};

use super::archive::{
    ArchiveBounds, ArchiveControl, ArchiveRequest, ArchiveStage, CopyExpectation, SealRecord,
    VerifyReport, apply_promotion, build_job_entry, compute_job_id, compute_seal,
    compute_seal_controlled, create_staged_copy, create_staged_copy_checked, is_same_partition,
    path_text, resolve_archive_path, validate_archive_copy, validate_archive_copy_controlled,
    validate_archive_request, validate_same_job,
};
use super::budget::{FreeSpaceProbe, validate_storage_budget};
use super::durable::{compute_file_sha256, remove_file_inside, temp_path_of};
use super::error::RetentionError;
use super::log::{RetentionAction, record_retention_applied, remove_torn_log_tail};
use super::manifest::{
    ArchiveJobEntry, ArchiveManifest, JobState, load_manifest, load_manifest_bounded,
    manifest_path, update_manifest_job, update_manifest_job_bounded,
};
use super::removal::{
    SourceDisposition, SourceRemoval, evaluate_source_disposition, execute_source_removal,
    remove_orphan_staging, require_generic_removal_authority,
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
/// Order: take the writer lock `archive_root/.writer.lock` (creates the archive root and the lock
/// file; held by another writer = [`RetentionError::WriterBusy`], no wait) → orphan cleanup
/// (abandoned staging directories, [`super::removal::find_orphan_staging`]; the manifest temp
/// file) → locate the job (seal the sources, or — when sources are already gone — the published
/// job recorded for exactly these source paths) → if not published: plan the entry (a source of
/// another published job of the partition = [`RetentionError::PartitionOverlap`]),
/// StorageBudget preflight (short = [`RetentionError::InsufficientSpace`]: nothing of the job is
/// written — no manifest entry, staging or log line; the lock file and the orphan cleanup above
/// already happened), reserve (`staged`), stage, promote, verify, record `verified` → remove a
/// torn log tail left by a crashed append ([`ArchiveOutcome::removed_log_tail_bytes`]) → the
/// post-publication steps shared with the maintenance run: log `archived` → if removal is due:
/// re-verify the copy, unlink the sources, record `source_removed` → log `source_removed`.
///
/// Hash mismatch = originals kept, job recorded `failed`, [`RetentionError::VerifyMismatch`]; the
/// next run retries the copy. The copy leaves the published tree only while the originals still
/// hold the sealed content, and a copy that verified once only when its bytes changed
/// (`record_failed_copy`).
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
    let grace_ms = request.source_removal_grace_ms;
    let recorded = apply_published_job(root, &mut manifest, &mut entry, grace_ms, now_ms)?;
    Ok(ArchiveOutcome {
        dst_path: resolve_archive_path(root, &entry.dst_path),
        source_disposition: evaluate_source_disposition(&entry, grace_ms, now_ms),
        state: entry.state,
        job_id: entry.job_id,
        recorded,
        removed_log_tail_bytes,
    })
}

/// A copy published under the archive lock. This receipt grants no source-removal permission.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PublishedArchiveCopy {
    pub entry: ArchiveJobEntry,
    pub generation: i64,
}

/// Publish only: the same stage/promotion/three-way verification primitives, with explicit
/// owner bounds and a second full source SHA/bytes/EOS seal before promotion. No original
/// removal, orphan GC, retention-log repair or post-publication maintenance is called.
pub fn publish_verified_copy(
    request: &ArchiveRequest,
    bounds: &ArchiveBounds,
    free_space: &dyn FreeSpaceProbe,
    now_ms: i64,
) -> Result<PublishedArchiveCopy, RetentionError> {
    publish_verified_copy_controlled(request, bounds, free_space, now_ms, None)
}
pub(crate) fn publish_verified_copy_controlled(
    request: &ArchiveRequest,
    bounds: &ArchiveBounds,
    free_space: &dyn FreeSpaceProbe,
    now_ms: i64,
    control: Option<&dyn ArchiveControl>,
) -> Result<PublishedArchiveCopy, RetentionError> {
    validate_archive_request(request)?;
    bounds.validate()?;
    let root = request.archive_root.as_path();
    let _writer_lock = create_writer_lock(root)?;
    if let Some(control) = control {
        control.reserve()?;
    }
    let mut manifest = load_manifest_bounded(root, &request.store, bounds)?;
    let seal = compute_seal_controlled(&request.sources, bounds, control)?;
    let job_id = compute_job_id(&request.store, &request.partition, &seal.input_gen)?;
    let entry = match manifest.find_job(&job_id) {
        Some(existing) if existing.state.is_published() => {
            validate_same_job(existing, request, &seal.sources)?;
            let expected = CopyExpectation {
                row_count: seal.row_count,
                logical_hash: seal.logical_hash.clone(),
                sha256: existing.dst_sha256.clone().ok_or_else(|| {
                    RetentionError::InvalidRequest("published archive has no SHA".into())
                })?,
            };
            let report = validate_archive_copy_controlled(
                &resolve_archive_path(root, &existing.dst_path),
                &expected,
                bounds,
                control,
            );
            if !report.is_match() {
                return Err(RetentionError::VerifyMismatch { job_id, report });
            }
            existing.clone()
        }
        _ => create_verified_copy_checked(
            request,
            free_space,
            &mut manifest,
            &seal,
            &job_id,
            now_ms,
            (Some(bounds), control),
        )?,
    };
    Ok(PublishedArchiveCopy {
        entry,
        generation: manifest.generation,
    })
}

/// Post-publication steps of a published job (caller holds the writer lock and has removed a
/// torn log tail), shared by [`execute_archive_job`] and the manifest-driven maintenance run:
/// log `archived` if missing → when the removal is due, or an interrupted unlink left sources:
/// re-verify the copy, unlink the sources, record `source_removed` → log `source_removed` if
/// missing. Returns the log actions appended. A copy that no longer verifies = job recorded
/// `failed` (copy handling: `record_failed_copy`), [`RetentionError::VerifyMismatch`]; nothing is
/// unlinked.
pub(crate) fn apply_published_job(
    root: &Path,
    manifest: &mut ArchiveManifest,
    entry: &mut ArchiveJobEntry,
    grace_ms: i64,
    now_ms: i64,
) -> Result<Vec<RetentionAction>, RetentionError> {
    if evaluate_source_disposition(entry, grace_ms, now_ms) == SourceDisposition::RemovalDue
        || entry.state == JobState::SourceRemoved
    {
        entry.validate_layout(root, &manifest.store)?;
        require_generic_removal_authority(&manifest.store, entry)?;
    }
    let mut recorded = Vec::new();
    if record_retention_applied(root, entry, RetentionAction::Archived, now_ms)? {
        recorded.push(RetentionAction::Archived);
    }
    let disposition = evaluate_source_disposition(entry, grace_ms, now_ms);
    if disposition == SourceDisposition::RemovalDue || has_interrupted_removal(entry)? {
        match execute_source_removal(root, &manifest.store, entry, grace_ms, now_ms)? {
            SourceRemoval::Removed { .. } => {
                if entry.state == JobState::Verified {
                    entry.transition_to_source_removed(now_ms);
                    update_manifest_job(root, manifest, entry)?;
                }
            }
            SourceRemoval::CopyMismatch(report) => {
                return Err(record_failed_copy(
                    root,
                    manifest,
                    entry,
                    report,
                    "archive copy failed re-verification before source removal",
                ));
            }
        }
    }
    if entry.state == JobState::SourceRemoved
        && record_retention_applied(root, entry, RetentionAction::SourceRemoved, now_ms)?
    {
        recorded.push(RetentionAction::SourceRemoved);
    }
    Ok(recorded)
}

/// A `source_removed` job whose unlink was interrupted: some recorded source is still present.
pub(crate) fn has_interrupted_removal(entry: &ArchiveJobEntry) -> Result<bool, RetentionError> {
    Ok(entry.state == JobState::SourceRemoved && any_source_present(entry)?)
}

/// Verification failed: record the job `failed` (originals kept; the maintenance plan reports it
/// stalled until a new seal of the same sources retries it). The copy leaves the published tree
/// (the retry writes a new one at the reserved destination) when both hold — otherwise the copy of
/// a `failed` job stays under `<CLASS>/`, unpublished (the manifest no longer lists it as verified),
/// until a new seal replaces it:
/// - the originals still hold exactly the sealed content (every recorded source present with its
///   sealed sha256) — otherwise (an unlink was interrupted, a source is gone or changed) the copy
///   is the only trace of that content;
/// - the copy never verified (first verification), or its bytes changed since it verified
///   ([`is_copy_bytes_changed`]). A verified copy with its recorded bytes (a reader regression)
///   or that cannot be read (possibly transient) stays.
///
/// Returns the [`RetentionError::VerifyMismatch`] to report; an error while recording wins over
/// it. An entry whose paths leave the archive layout (`ArchiveJobEntry::validate_layout`) records
/// and removes nothing: that error is returned.
fn record_failed_copy(
    root: &Path,
    manifest: &mut ArchiveManifest,
    entry: &mut ArchiveJobEntry,
    report: VerifyReport,
    reason: &str,
) -> RetentionError {
    if let Err(error) = entry.validate_layout(root, &manifest.store) {
        return error;
    }
    let dst = resolve_archive_path(root, &entry.dst_path);
    let copy_disposable =
        !entry.state.is_published() || is_copy_bytes_changed(&dst, entry, &report);
    entry.transition_to_failed(report.clone(), reason);
    if let Err(error) = update_manifest_job(root, manifest, entry) {
        return error;
    }
    if copy_disposable {
        match are_sources_intact(entry) {
            Ok(true) => {
                if let Err(error) = remove_file_inside(root, &dst) {
                    return error;
                }
            }
            Ok(false) => {}
            Err(error) => return error,
        }
    }
    RetentionError::VerifyMismatch {
        job_id: entry.job_id.clone(),
        report,
    }
}

/// A verified copy that failed its re-verification has changed bytes: read in full, it hashes to
/// something other than the recorded `dst_sha256`. When the sha256 differs and a read error was
/// reported, the report does not tell whether the sha256 pass or only the Parquet pass failed, so
/// the file is hashed again; a copy that still cannot be read is not known to be changed.
fn is_copy_bytes_changed(dst: &Path, entry: &ArchiveJobEntry, report: &VerifyReport) -> bool {
    match (report.sha256_equal, &report.read_error) {
        (true, _) => false,
        (false, None) => true,
        (false, Some(_)) => compute_file_sha256(dst)
            .is_ok_and(|(sha256, _)| entry.dst_sha256.as_deref() != Some(sha256.as_str())),
    }
}

/// Every recorded source is present and hashes to its sealed sha256.
fn are_sources_intact(entry: &ArchiveJobEntry) -> Result<bool, RetentionError> {
    for source in &entry.sources {
        let path = Path::new(&source.path);
        if !path.try_exists().map_err(RetentionError::io(path))?
            || compute_file_sha256(path)?.0 != source.sha256
        {
            return Ok(false);
        }
    }
    Ok(true)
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
    create_verified_copy_checked(
        request,
        free_space,
        manifest,
        seal,
        job_id,
        now_ms,
        (None, None),
    )
}

fn create_verified_copy_checked(
    request: &ArchiveRequest,
    free_space: &dyn FreeSpaceProbe,
    manifest: &mut ArchiveManifest,
    seal: &SealRecord,
    job_id: &str,
    now_ms: i64,
    checked: (Option<&ArchiveBounds>, Option<&dyn ArchiveControl>),
) -> Result<ArchiveJobEntry, RetentionError> {
    let (bounds, control) = checked;
    let root = request.archive_root.as_path();
    let mut entry = build_job_entry(request, manifest, seal, job_id, now_ms)?;
    let planned_write_bytes = u64::try_from(entry.source_bytes()).map_err(|_| {
        RetentionError::InvalidRequest(format!(
            "job {job_id} has negative source bytes {}",
            entry.source_bytes()
        ))
    })?;
    let planned_write_bytes = if let Some(bounds) = bounds {
        bounds
            .max_copy_bytes
            .checked_add(bounds.max_manifest_bytes.checked_mul(2).ok_or_else(|| {
                RetentionError::InvalidRequest("archive peak budget overflows".into())
            })?)
            .ok_or_else(|| RetentionError::InvalidRequest("archive peak budget overflows".into()))?
    } else {
        planned_write_bytes
    };
    validate_storage_budget(free_space, root, &request.preflight, planned_write_bytes)?;
    update_copy_manifest(root, manifest, &entry, bounds)?;
    let staged = if let Some(bounds) = bounds {
        let staged = create_staged_copy_checked(request, &entry, seal, Some(bounds), control)?;
        let actual = compute_seal_controlled(&request.sources, bounds, control)?;
        if actual.sources != seal.sources
            || actual.schema != seal.schema
            || actual.row_count != seal.row_count
            || actual.logical_hash != seal.logical_hash
            || actual.input_gen != seal.input_gen
        {
            return Err(RetentionError::InvalidRequest(
                "archive source changed during bounded conversion".into(),
            ));
        }
        staged
    } else {
        create_staged_copy(request, &entry, seal)?
    };
    if let Some(control) = control {
        control.checkpoint(ArchiveStage::Publish)?;
    }
    let dst = apply_promotion(root, &request.store, &entry, &staged)?;
    let expected = CopyExpectation {
        row_count: seal.row_count,
        logical_hash: seal.logical_hash.clone(),
        sha256: staged.sha256.clone(),
    };
    let report = if let Some(bounds) = bounds {
        validate_archive_copy_controlled(&dst, &expected, bounds, control)
    } else {
        validate_archive_copy(&dst, &expected)
    };
    if report.is_match() {
        if let Some(control) = control {
            control.checkpoint(ArchiveStage::Publish)?;
        }
        entry.transition_to_verified(&staged, report, now_ms)?;
        update_copy_manifest(root, manifest, &entry, bounds)?;
        return Ok(entry);
    }
    if bounds.is_some() {
        entry.transition_to_failed(
            report.clone(),
            "bounded archive copy does not match its sources",
        );
        update_copy_manifest(root, manifest, &entry, bounds)?;
        return Err(RetentionError::VerifyMismatch {
            job_id: entry.job_id,
            report,
        });
    }
    Err(record_failed_copy(
        root,
        manifest,
        &mut entry,
        report,
        "archive copy does not match its sources",
    ))
}

fn update_copy_manifest(
    root: &Path,
    manifest: &mut ArchiveManifest,
    entry: &ArchiveJobEntry,
    bounds: Option<&ArchiveBounds>,
) -> Result<bool, RetentionError> {
    if let Some(bounds) = bounds {
        update_manifest_job_bounded(root, manifest, entry, bounds)
    } else {
        update_manifest_job(root, manifest, entry)
    }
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
                && is_same_partition(&job.partition, &request.partition)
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
