//! Manifest-driven archive maintenance (ARCHITECTURE.md §3-6 ⑥·⑦ · §4-2 보존 집행, PLAN I20-f
//! C10-18): the work `crypto-runtime maintain --once` runs without an archive request. For each
//! given store the manifest is the job list; every published job that still owes work gets the
//! post-publication steps of [`super::job::execute_archive_job`] — a missing `RetentionApplied`
//! line is appended, sources whose removal came due are unlinked (copy and every source hash
//! re-verified first), an interrupted unlink is finished. Abandoned staging directories are
//! removed as well ([`find_orphan_staging`]). Jobs no run can finish — `failed`, or `staged` as
//! long as an abandoned staging directory — are reported as stalled ([`StalledJob`]) by every
//! plan and run until a new `archive seal` of the same sources retries them
//! (a job whose sources changed or are gone cannot be sealed again and stays stalled — its disposal is an operator decision, not wired yet).
use std::path::{Path, PathBuf};

use super::archive::is_name;
use super::durable::{remove_file_inside, temp_path_of};
use super::error::RetentionError;
use super::job::{apply_published_job, has_interrupted_removal};
use super::log::{
    RetentionAction, RetentionLogSummary, remove_torn_log_tail, validate_retention_log,
};
use super::manifest::{ArchiveJobEntry, ArchiveManifest, JobState, load_manifest, manifest_path};
use super::removal::{
    SourceDisposition, evaluate_source_disposition, find_orphan_staging, is_marked_staging_expired,
    remove_orphan_staging,
};
use super::writer_lock::create_writer_lock;

/// Work a published job still owes.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PendingWork {
    /// The source removal is due (verified, grace elapsed, the job's rule allows it), or an
    /// interrupted unlink left sources behind.
    SourceRemoval,
    /// Only a `RetentionApplied` line is missing (a crash between the manifest and the log).
    LogRecord,
}

impl PendingWork {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::SourceRemoval => "source_removal",
            Self::LogRecord => "log_record",
        }
    }
}

/// A published job with pending work, as its store manifest records it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PendingJob {
    pub store: String,
    pub work: PendingWork,
    pub entry: ArchiveJobEntry,
}

/// Why a job is stalled; the text is its manifest state.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StallKind {
    /// A verification failed: originals kept.
    Failed,
    /// Still `staged` once its reservation is as old as an abandoned staging directory: the run
    /// that reserved it stopped before a verified copy.
    Staged,
}

impl StallKind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Failed => "failed",
            Self::Staged => "staged",
        }
    }
}

/// A job no maintenance run finishes: only a new `archive seal` of the same sources retries it
/// (reusing its reserved `part_gen` and `dst_path`), so every plan and run reports it until then. A
/// job whose sources changed or are gone cannot be sealed again and stays stalled — its disposal is
/// an operator decision, not wired yet.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StalledJob {
    pub store: String,
    pub kind: StallKind,
    pub entry: ArchiveJobEntry,
}

/// What a maintenance run would do at a given time (read-only answer).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct MaintenancePlan {
    /// In the given store order, then `part_gen` order.
    pub pending: Vec<PendingJob>,
    pub orphan_staging: Vec<PathBuf>,
    /// Same order as `pending`; reported, never worked on.
    pub stalled: Vec<StalledJob>,
}

impl MaintenancePlan {
    /// A run has work: a pending job or an abandoned staging directory (stalled jobs are only
    /// reported).
    pub fn has_work(&self) -> bool {
        !self.pending.is_empty() || !self.orphan_staging.is_empty()
    }
}

/// A pending job whose work ran: the `RetentionApplied` actions appended for it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AppliedJob {
    pub job: PendingJob,
    pub recorded: Vec<RetentionAction>,
}

/// A pending job left with its sources: refused by the caller's guard, or failed — copy no longer
/// verifies (job recorded `failed`, stalled from then on), source changed since sealing, I/O.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RefusedJob {
    pub job: PendingJob,
    pub reason: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct MaintenanceOutcome {
    /// Bytes of a torn `retention_log.jsonl` tail removed before the log was verified.
    pub removed_log_tail_bytes: u64,
    pub removed_staging: Vec<PathBuf>,
    pub applied: Vec<AppliedJob>,
    pub refused: Vec<RefusedJob>,
    /// Stalled jobs as the run leaves the manifests (a job that failed in this run is also in
    /// `refused`).
    pub stalled: Vec<StalledJob>,
}

/// Read-only: the pending jobs of `stores` (archive store names = storage policy row ids), the
/// stalled jobs and the abandoned staging directories at `now_ms`. Takes no lock, so a concurrent
/// writer may change the answer; [`execute_archive_maintenance`] recomputes it under the lock. A
/// torn or broken retention log is [`RetentionError::LogInvalid`] (a write run removes a torn
/// tail first).
pub fn plan_archive_maintenance(
    archive_root: &Path,
    stores: &[&str],
    grace_ms: i64,
    now_ms: i64,
) -> Result<MaintenancePlan, RetentionError> {
    validate_maintenance_args(archive_root, stores, grace_ms)?;
    let log = validate_retention_log(archive_root)?;
    let mut plan = MaintenancePlan::default();
    for store in stores {
        let manifest = load_manifest(archive_root, store)?;
        plan.pending
            .extend(find_pending_jobs(&manifest, &log, grace_ms, now_ms)?);
        plan.stalled.extend(find_stalled_jobs(&manifest, now_ms));
    }
    plan.orphan_staging = find_orphan_staging(archive_root, now_ms)?;
    Ok(plan)
}

/// One maintenance run at `now_ms` (injected clock). A read-only look comes first: no work = no
/// lock taken and no byte written (the archive root is not even created); the look's stalled
/// jobs are returned. Otherwise, under the writer lock ([`RetentionError::WriterBusy`] when
/// held): remove a torn log tail → remove abandoned staging directories and the stores' manifest
/// temp files → for each store, each pending job in order: `guard` (`Err(reason)` = refused,
/// untouched) → the post-publication steps of [`super::job::execute_archive_job`] → the store's
/// stalled jobs as the run leaves its manifest. A job that fails is refused and the run goes on;
/// errors of the whole run (lock, log, a manifest that does not load) end it.
pub fn execute_archive_maintenance(
    archive_root: &Path,
    stores: &[&str],
    guard: &dyn Fn(&PendingJob) -> Result<(), String>,
    grace_ms: i64,
    now_ms: i64,
) -> Result<MaintenanceOutcome, RetentionError> {
    validate_maintenance_args(archive_root, stores, grace_ms)?;
    if let Ok(plan) = plan_archive_maintenance(archive_root, stores, grace_ms, now_ms)
        && !plan.has_work()
    {
        return Ok(MaintenanceOutcome {
            stalled: plan.stalled,
            ..MaintenanceOutcome::default()
        });
    }
    let _writer_lock = create_writer_lock(archive_root)?;
    let mut outcome = MaintenanceOutcome {
        removed_log_tail_bytes: remove_torn_log_tail(archive_root)?,
        removed_staging: remove_orphan_staging(archive_root, now_ms)?,
        ..MaintenanceOutcome::default()
    };
    let log = validate_retention_log(archive_root)?;
    for store in stores {
        let mut manifest = load_manifest(archive_root, store)?;
        remove_file_inside(
            archive_root,
            &temp_path_of(&manifest_path(archive_root, store)),
        )?;
        for job in find_pending_jobs(&manifest, &log, grace_ms, now_ms)? {
            if let Err(reason) = guard(&job) {
                outcome.refused.push(RefusedJob { job, reason });
                continue;
            }
            let mut entry = job.entry.clone();
            match apply_published_job(archive_root, &mut manifest, &mut entry, grace_ms, now_ms) {
                Ok(recorded) => outcome.applied.push(AppliedJob { job, recorded }),
                Err(error) => outcome.refused.push(RefusedJob {
                    job,
                    reason: error.to_string(),
                }),
            }
        }
        outcome.stalled.extend(find_stalled_jobs(&manifest, now_ms));
    }
    Ok(outcome)
}

fn validate_maintenance_args(
    archive_root: &Path,
    stores: &[&str],
    grace_ms: i64,
) -> Result<(), RetentionError> {
    let invalid = |reason: String| Err(RetentionError::InvalidRequest(reason));
    if !archive_root.is_absolute() {
        return invalid(format!(
            "archive root {} is not absolute",
            archive_root.display()
        ));
    }
    if grace_ms <= 0 {
        return invalid(format!(
            "source_removal_grace_ms {grace_ms} must be positive"
        ));
    }
    match stores.iter().find(|store| !is_name(store, false)) {
        Some(store) => invalid(format!("store {store:?} is not [A-Za-z0-9_-]+")),
        None => Ok(()),
    }
}

/// Published jobs of `manifest` that owe work at `now_ms`, in `part_gen` order.
fn find_pending_jobs(
    manifest: &ArchiveManifest,
    log: &RetentionLogSummary,
    grace_ms: i64,
    now_ms: i64,
) -> Result<Vec<PendingJob>, RetentionError> {
    let mut pending = Vec::new();
    for entry in manifest.jobs.iter().filter(|job| job.state.is_published()) {
        let removal_due =
            evaluate_source_disposition(entry, grace_ms, now_ms) == SourceDisposition::RemovalDue;
        let work = if removal_due || has_interrupted_removal(entry)? {
            PendingWork::SourceRemoval
        } else if is_log_record_missing(entry, log) {
            PendingWork::LogRecord
        } else {
            continue;
        };
        pending.push(PendingJob {
            store: manifest.store.clone(),
            work,
            entry: entry.clone(),
        });
    }
    Ok(pending)
}

fn is_log_record_missing(entry: &ArchiveJobEntry, log: &RetentionLogSummary) -> bool {
    let recorded = |action| log.recorded.contains(&(entry.job_id.clone(), action));
    !recorded(RetentionAction::Archived)
        || (entry.state == JobState::SourceRemoved && !recorded(RetentionAction::SourceRemoved))
}

/// Stalled jobs of `manifest` at `now_ms`, in `part_gen` order.
fn find_stalled_jobs(manifest: &ArchiveManifest, now_ms: i64) -> Vec<StalledJob> {
    manifest
        .jobs
        .iter()
        .filter_map(|entry| {
            evaluate_stall(entry, now_ms).map(|kind| StalledJob {
                store: manifest.store.clone(),
                kind,
                entry: entry.clone(),
            })
        })
        .collect()
}

/// `failed` = stalled at once. `staged` = stalled once its reservation is as old as an abandoned
/// staging directory ([`is_marked_staging_expired`] of `staged_at_ms`, the time its staging
/// marker carries): a younger one may belong to a seal still in flight. Published = never.
fn evaluate_stall(entry: &ArchiveJobEntry, now_ms: i64) -> Option<StallKind> {
    match entry.state {
        JobState::Failed => Some(StallKind::Failed),
        JobState::Staged if is_marked_staging_expired(entry.staged_at_ms, now_ms) => {
            Some(StallKind::Staged)
        }
        JobState::Staged | JobState::Verified | JobState::SourceRemoved => None,
    }
}
