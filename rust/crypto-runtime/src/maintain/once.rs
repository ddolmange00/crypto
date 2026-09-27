//! `crypto-runtime maintain --once` (ARCHITECTURE.md §3-6 · §3-7 · §4-2, PLAN I20-f C10-18): one
//! maintenance run, the body of the daily OS scheduled task.
//!
//! ① census — free bytes of the volume holding the repository root, bytes per zone and the B_v3
//!   total (the `maintain --plan` measurement), watermark step by the §3-7 rules with the policy
//!   values ([`evaluate_watermark`]);
//! ② due source removal — `crypto_store::retention::execute_archive_maintenance` on the archive
//!   root the policy declares (fixed prefix of its archive-tier row), each pending job first
//!   checked against its policy row ([`validate_pending_job`]);
//! ③ abandoned staging removed: the archive root's `_staging/` (same call), then the lake root's
//!   `_staging/` (ARCHITECTURE.md §3-2 row g, [`crypto_store::lake::staging_gc`]: a staging job,
//!   partial or compaction directory once quiet for 3 days, each file under `_download/` once its
//!   own age is 3 days). Lake root = fixed prefix of row f's part-file location
//!   (`data/lake/<venue>/…`), and its `_staging/` must lie under a row g location. The removal
//!   holds the lake writer lock of `lake ingest`; held = the lake part is skipped and reported
//!   (`lake_staging=writer_busy`), never waited for. The lake part runs after the archive part and
//!   never fails it: a lake root that cannot be located or listed is reported (`failed`);
//! ④ stalled jobs listed (same call as ②): `failed`, or `staged` as long as an abandoned staging
//!   directory — no run finishes them, only a new `archive seal` of the same sources, so every run
//!   lists them until then (sources that changed or are gone cannot be sealed again: the job stays
//!   listed until an operator disposal, not wired yet);
//! ⑤ a report whose last line is the summary (`--json`: one document).
//!
//! Writes stay inside that archive root and the lake root's `_staging/` (plus its writer lock
//! file); outside them only the manifest-recorded sources of a due job are unlinked, and they must
//! lie under the job's policy row locations. Nothing pending = no byte written. A plan that is not
//! clean (policy defect or ARCH mismatch) runs the census only. `--dry-run` = the census, the
//! pending work, the due staging of both roots and the stalled jobs, no lock, nothing written.
//! Runway needs the C10-04 sample series, so a one-shot census does not measure it
//! (`runway=unmeasured`) and the runway conditions of the watermarks are not evaluated.
//!
//! Exit code (the binary maps [`OnceReport::is_clean`]; dry run alike): 0 = no job refused,
//! `stalled=0` and the lake part not failed (a held lake writer lock is not a failure); 1 = a job
//! refused (`refused > 0`), a job stalled (`stalled > 0`, on every run until a new seal of the same
//! sources retries it), `lake_staging=failed` (a lake staging entry not removed — the next run
//! retries it — or a lake root not located or listed), or a plan that is not clean; 2 = error
//! before a report. A skipped run (plan not clean) counts nothing: its zero counts are not
//! measurements.
use std::path::{Path, PathBuf};

use crypto_store::lake::{
    LAKE_STORE_ROW, LakeStagingCleanup, STAGING_DIR, execute_lake_staging_cleanup,
    find_lake_orphan_staging,
};
use crypto_store::retention::maintenance::StalledJob;
use crypto_store::retention::{
    DEFAULT_SOURCE_REMOVAL_GRACE_MS, FreeSpaceProbe, MaintenanceOutcome, MaintenancePlan,
    PendingJob, PendingWork, RetentionError, StoragePolicy, WatermarkSpec,
    execute_archive_maintenance, load_storage_policy, plan_archive_maintenance,
};
use serde_json::{Value, json};

use super::disk_usage::{
    LOCATION_SEPARATOR, LocationPrefix, build_prefix_path, compute_location_prefix,
};
use super::plan_json::build_zone_json;
use super::{Plan, ZonePlan, build_policy_plan, build_size_text};
use crate::archive::{build_verify_line, find_policy_store, validate_source_locations};
use crate::error::StorageCommandError;
use crate::lake::LAKE_STAGING_ROW;

/// First template segment of row f's part-file location (`<prefix>/<venue>/<symbol>/<stream>/…`,
/// the lake layout of `crypto_store::lake::paths`).
const LAKE_PART_LAYOUT_SEGMENT: &str = "<venue>";

/// Inputs of `maintain --once`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OnceCommand {
    pub policy_path: PathBuf,
    pub arch_path: PathBuf,
    /// Repository root the policy locations (and so the archive and lake roots) are relative to.
    pub repo_root: PathBuf,
    /// Census, pending work and due staging only: no lock, nothing written.
    pub dry_run: bool,
}

/// Watermark step of a census and why it holds (empty = the mildest step, nothing holds).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WatermarkLevel {
    pub id: String,
    pub reasons: Vec<String>,
}

/// ① of the run.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Census {
    /// Free bytes of the volume holding the repository root; `None` = the reading failed.
    pub free_bytes: Option<u64>,
    pub free_error: Option<String>,
    pub budget_total: u64,
    pub budget_used: u64,
    /// Some zone has an unmeasured location: `budget_used` is a lower bound.
    pub budget_partial: bool,
    /// `None` = the policy declares no watermark.
    pub watermark: Option<WatermarkLevel>,
    /// Policy `[census]` cadence of the resident maintenance task (reported; a one-shot run does
    /// not schedule).
    pub free_space_interval_ms: i64,
    pub zone_bytes_interval_ms: i64,
    pub zones: Vec<ZonePlan>,
}

/// ②·③ of the run for the archive root.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MaintenanceStatus {
    /// The write run happened (an empty outcome = nothing was pending, nothing written).
    Done(MaintenanceOutcome),
    /// Dry run: the pending work, and the jobs the policy check would refuse with the reason.
    Planned {
        plan: MaintenancePlan,
        refusals: Vec<(PendingJob, String)>,
    },
    /// The storage plan has a defect or an ARCH mismatch: census only.
    SkippedPlanNotClean,
}

/// ③ of the run for the lake root's `_staging/` (ARCHITECTURE.md §3-2 row g).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LakeStagingStatus {
    /// Write run: removed entries and failed removals (nothing due = no lock, nothing written), or
    /// skipped because the lake writer lock is held.
    Done(LakeStagingCleanup),
    /// Dry run: the entries due.
    Planned(Vec<PathBuf>),
    /// The lake root could not be located or its staging area not listed: nothing removed.
    Failed(String),
    /// The storage plan has a defect or an ARCH mismatch: census only.
    SkippedPlanNotClean,
}

impl LakeStagingStatus {
    /// The part could not run, or a due entry was not removed (the next run retries it).
    pub fn is_failed(&self) -> bool {
        match self {
            Self::Done(LakeStagingCleanup::Removed { failed, .. }) => !failed.is_empty(),
            Self::Failed(_) => true,
            Self::Done(LakeStagingCleanup::WriterBusy { .. })
            | Self::Planned(_)
            | Self::SkippedPlanNotClean => false,
        }
    }

    /// `done` · `planned` · `writer_busy` · `failed` ([`LakeStagingStatus::is_failed`]) ·
    /// `skipped_plan_not_clean`.
    pub fn as_str(&self) -> &'static str {
        if self.is_failed() {
            return "failed";
        }
        match self {
            Self::Done(LakeStagingCleanup::Removed { .. }) => "done",
            Self::Done(LakeStagingCleanup::WriterBusy { .. }) => "writer_busy",
            Self::Planned(_) => "planned",
            Self::Failed(_) => "failed",
            Self::SkippedPlanNotClean => "skipped_plan_not_clean",
        }
    }

    /// Listed entries: removed (dry run: due; writer busy: due and kept).
    pub fn paths(&self) -> &[PathBuf] {
        match self {
            Self::Done(LakeStagingCleanup::Removed { removed, .. }) => removed,
            Self::Done(LakeStagingCleanup::WriterBusy { due, .. }) | Self::Planned(due) => due,
            Self::Failed(_) | Self::SkippedPlanNotClean => &[],
        }
    }

    /// Entries removed (dry run: due); 0 when the part was skipped or failed before a removal.
    fn count(&self) -> usize {
        match self {
            Self::Done(LakeStagingCleanup::Removed { removed, .. }) => removed.len(),
            Self::Planned(due) => due.len(),
            Self::Done(LakeStagingCleanup::WriterBusy { .. })
            | Self::Failed(_)
            | Self::SkippedPlanNotClean => 0,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OnceReport {
    pub dry_run: bool,
    pub census: Census,
    /// `None` when the maintenance was skipped.
    pub archive_root: Option<PathBuf>,
    pub maintenance: MaintenanceStatus,
    /// `None` when the maintenance was skipped or the lake root could not be located.
    pub lake_root: Option<PathBuf>,
    pub lake_staging: LakeStagingStatus,
}

/// Counters of the summary line.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct OnceSummary {
    /// Jobs whose sources were unlinked (dry run: whose removal is pending).
    pub source_removals: usize,
    /// Recorded bytes of those jobs' sources.
    pub source_bytes: i64,
    /// `RetentionApplied` lines appended (dry run: jobs that owe only a line).
    pub log_records: usize,
    /// Abandoned staging directories of the archive root removed (dry run: due).
    pub orphan_staging: usize,
    /// Abandoned lake staging entries (directories and download files) removed (dry run: due).
    pub lake_orphan_staging: usize,
    /// Jobs left with their sources: refused by the policy check or failed (dry run: would be
    /// refused by the policy check).
    pub refused: usize,
    /// Jobs no run finishes ([`OnceReport::stalled`]).
    pub stalled: usize,
    pub removed_log_tail_bytes: u64,
}

impl OnceReport {
    /// Exit 0 condition: the maintenance ran (or would run) without a refused job, no job is
    /// stalled and the lake part did not fail; a plan that is not clean never is.
    pub fn is_clean(&self) -> bool {
        let no_refusal = match &self.maintenance {
            MaintenanceStatus::Done(outcome) => outcome.refused.is_empty(),
            MaintenanceStatus::Planned { refusals, .. } => refusals.is_empty(),
            MaintenanceStatus::SkippedPlanNotClean => return false,
        };
        no_refusal && self.stalled().is_empty() && !self.lake_staging.is_failed()
    }

    /// `failed` jobs and jobs `staged` as long as an abandoned staging directory, as the run
    /// leaves the manifests (dry run: as they are); none when the maintenance was skipped.
    pub fn stalled(&self) -> &[StalledJob] {
        match &self.maintenance {
            MaintenanceStatus::Done(outcome) => &outcome.stalled,
            MaintenanceStatus::Planned { plan, .. } => &plan.stalled,
            MaintenanceStatus::SkippedPlanNotClean => &[],
        }
    }

    pub fn summary(&self) -> OnceSummary {
        match &self.maintenance {
            MaintenanceStatus::Done(outcome) => {
                let removals: Vec<&PendingJob> = outcome
                    .applied
                    .iter()
                    .map(|applied| &applied.job)
                    .filter(|job| job.work == PendingWork::SourceRemoval)
                    .collect();
                OnceSummary {
                    source_removals: removals.len(),
                    source_bytes: sum_source_bytes(&removals),
                    log_records: outcome
                        .applied
                        .iter()
                        .map(|applied| applied.recorded.len())
                        .sum(),
                    orphan_staging: outcome.removed_staging.len(),
                    lake_orphan_staging: self.lake_staging.count(),
                    refused: outcome.refused.len(),
                    stalled: outcome.stalled.len(),
                    removed_log_tail_bytes: outcome.removed_log_tail_bytes,
                }
            }
            MaintenanceStatus::Planned { plan, refusals } => {
                let removals: Vec<&PendingJob> = plan
                    .pending
                    .iter()
                    .filter(|job| job.work == PendingWork::SourceRemoval)
                    .collect();
                OnceSummary {
                    source_removals: removals.len(),
                    source_bytes: sum_source_bytes(&removals),
                    log_records: plan
                        .pending
                        .iter()
                        .filter(|job| job.work == PendingWork::LogRecord)
                        .count(),
                    orphan_staging: plan.orphan_staging.len(),
                    lake_orphan_staging: self.lake_staging.count(),
                    refused: refusals.len(),
                    stalled: plan.stalled.len(),
                    removed_log_tail_bytes: 0,
                }
            }
            MaintenanceStatus::SkippedPlanNotClean => OnceSummary::default(),
        }
    }
}

fn sum_source_bytes(jobs: &[&PendingJob]) -> i64 {
    jobs.iter().fold(0i64, |sum, job| {
        sum.saturating_add(job.entry.source_bytes())
    })
}

/// Runs `maintain --once` at `now_ms` (injected clock); `free_space` answers the census free-bytes
/// reading ([`crypto_store::retention::SystemFreeSpaceProbe`] in production).
pub fn execute_maintenance_once(
    command: &OnceCommand,
    free_space: &dyn FreeSpaceProbe,
    now_ms: i64,
) -> Result<OnceReport, StorageCommandError> {
    let policy = load_storage_policy(&command.policy_path)?;
    let repo_root = std::path::absolute(&command.repo_root)
        .map_err(StorageCommandError::io(&command.repo_root))?;
    let plan = build_policy_plan(&policy, &command.arch_path, &repo_root)?;
    let census = compute_census(&policy, &plan, free_space, &repo_root);
    if !plan.is_clean() {
        return Ok(OnceReport {
            dry_run: command.dry_run,
            census,
            archive_root: None,
            maintenance: MaintenanceStatus::SkippedPlanNotClean,
            lake_root: None,
            lake_staging: LakeStagingStatus::SkippedPlanNotClean,
        });
    }
    let archive_root = locate_archive_root(&plan, &repo_root)?;
    let stores: Vec<&str> = policy
        .stores
        .iter()
        .map(|store| store.id.as_str())
        .collect();
    let guard = |job: &PendingJob| validate_pending_job(&policy, job, &repo_root);
    let grace_ms = DEFAULT_SOURCE_REMOVAL_GRACE_MS;
    let maintenance = if command.dry_run {
        let plan = plan_archive_maintenance(&archive_root, &stores, grace_ms, now_ms)?;
        let refusals = plan
            .pending
            .iter()
            .filter_map(|job| guard(job).err().map(|reason| (job.clone(), reason)))
            .collect();
        MaintenanceStatus::Planned { plan, refusals }
    } else {
        MaintenanceStatus::Done(execute_archive_maintenance(
            &archive_root,
            &stores,
            &guard,
            grace_ms,
            now_ms,
        )?)
    };
    let (lake_root, lake_staging) =
        execute_lake_staging(&policy, &repo_root, command.dry_run, now_ms);
    Ok(OnceReport {
        dry_run: command.dry_run,
        census,
        archive_root: Some(archive_root),
        maintenance,
        lake_root,
        lake_staging,
    })
}

/// ③ for the lake root, after the archive part and never an error of the run: the dry run lists
/// the due entries, a run removes them ([`execute_lake_staging_cleanup`]; a held lake writer lock
/// skips it). A lake root that cannot be located or listed is reported as failed.
fn execute_lake_staging(
    policy: &StoragePolicy,
    repo_root: &Path,
    dry_run: bool,
    now_ms: i64,
) -> (Option<PathBuf>, LakeStagingStatus) {
    let lake_root = match locate_lake_root(policy, repo_root) {
        Ok(lake_root) => lake_root,
        Err(error) => return (None, LakeStagingStatus::Failed(error.to_string())),
    };
    let status = if dry_run {
        find_lake_orphan_staging(&lake_root, now_ms).map(LakeStagingStatus::Planned)
    } else {
        execute_lake_staging_cleanup(&lake_root, now_ms).map(LakeStagingStatus::Done)
    };
    let status = status.unwrap_or_else(|error| LakeStagingStatus::Failed(error.to_string()));
    (Some(lake_root), status)
}

/// The lake root = `repo_root` + the fixed prefix of row f's only part-file location
/// (`data/lake/<venue>/…`, like [`locate_archive_root`]); its `_staging/` — the only place the
/// lake part deletes — must lie under a location of row g.
pub(crate) fn locate_lake_root(
    policy: &StoragePolicy,
    repo_root: &Path,
) -> Result<PathBuf, StorageCommandError> {
    let lake_row = find_policy_store(policy, LAKE_STORE_ROW)?;
    let roots: Vec<PathBuf> = lake_row
        .path
        .split(LOCATION_SEPARATOR)
        .filter_map(|location| match compute_location_prefix(location) {
            LocationPrefix::Relative(prefix) if is_lake_part_location(location, &prefix) => {
                Some(build_prefix_path(repo_root, &prefix))
            }
            LocationPrefix::Relative(_) | LocationPrefix::Unmeasured(_) => None,
        })
        .collect();
    let [lake_root] = roots.as_slice() else {
        return Err(RetentionError::Policy(format!(
            "row {LAKE_STORE_ROW} declares {} lake part-file locations (`<prefix>/{LAKE_PART_LAYOUT_SEGMENT}/…`); maintain --once needs exactly one",
            roots.len()
        ))
        .into());
    };
    let staging_row = find_policy_store(policy, LAKE_STAGING_ROW)?;
    validate_source_locations(staging_row, &[lake_root.join(STAGING_DIR)], repo_root)?;
    Ok(lake_root.clone())
}

/// A location whose first segment after the fixed prefix is [`LAKE_PART_LAYOUT_SEGMENT`].
fn is_lake_part_location(location: &str, prefix: &str) -> bool {
    location
        .trim()
        .split('/')
        .filter(|segment| *segment != ".")
        .nth(prefix.split('/').count())
        == Some(LAKE_PART_LAYOUT_SEGMENT)
}

/// ① Free bytes (a failed reading is kept as the error text), zone totals from the plan,
/// watermark step, census cadence of the policy.
pub fn compute_census(
    policy: &StoragePolicy,
    plan: &Plan,
    free_space: &dyn FreeSpaceProbe,
    repo_root: &Path,
) -> Census {
    let (free_bytes, free_error) = match free_space.read_available_bytes(repo_root) {
        Ok(bytes) => (Some(bytes), None),
        Err(error) => (None, Some(format!("{}: {error}", repo_root.display()))),
    };
    let budget = plan.budget_usage();
    Census {
        watermark: evaluate_watermark(
            &policy.watermarks,
            budget.used,
            plan.budget_total,
            free_bytes,
        ),
        free_bytes,
        free_error,
        budget_total: plan.budget_total,
        budget_used: budget.used,
        budget_partial: budget.partial,
        free_space_interval_ms: policy.census.free_space_interval.0,
        zone_bytes_interval_ms: policy.census.zone_bytes_interval.0,
        zones: plan.zones.clone(),
    }
}

/// The most severe step that holds (§3-7: the policy lists the steps mildest first; a step holds
/// when any of its present conditions does — B_v3 use ≥ `budget_used_pct_at_least`, free <
/// `free_below`; runway conditions are not evaluated, an `on_write_failure` step (W5) never
/// applies to a census). Unreadable free bytes = at least the first step that has a condition
/// (§4-2 "census 실패 = W1 취급"). Nothing holds = the first listed step. `None` = no step declared.
pub fn evaluate_watermark(
    watermarks: &[WatermarkSpec],
    budget_used: u64,
    budget_total: u64,
    free_bytes: Option<u64>,
) -> Option<WatermarkLevel> {
    let mut chosen: Option<(usize, Vec<String>)> = None;
    for (index, step) in watermarks.iter().enumerate() {
        if step.on_write_failure {
            continue;
        }
        let mut reasons = Vec::new();
        if let Some(pct) = step
            .budget_used_pct_at_least
            .and_then(|pct| u64::try_from(pct).ok())
            && budget_total > 0
            && u128::from(budget_used) * 100 >= u128::from(pct) * u128::from(budget_total)
        {
            reasons.push(format!("budget_used>={pct}%"));
        }
        if let (Some(limit), Some(free)) = (step.free_below, free_bytes)
            && free < limit.0
        {
            reasons.push(format!("free<{}", build_size_text(limit.0)));
        }
        if !reasons.is_empty() {
            chosen = Some((index, reasons));
        }
    }
    if free_bytes.is_none() {
        let first_alarm = watermarks.iter().position(|step| {
            !step.on_write_failure
                && (step.budget_used_pct_at_least.is_some()
                    || step.free_below.is_some()
                    || step.runway_days_below.is_some())
        });
        if let Some(first) = first_alarm
            && chosen.as_ref().is_none_or(|(index, _)| *index < first)
        {
            chosen = Some((first, vec!["census_failed".to_string()]));
        }
    }
    let (index, reasons) = chosen.unwrap_or((0, Vec::new()));
    watermarks.get(index).map(|step| WatermarkLevel {
        id: step.id.clone(),
        reasons,
    })
}

/// The archive root = `repo_root` + the fixed prefix of the policy's only archive-tier location
/// (row s `data/archive/<class>/<store>/…`).
fn locate_archive_root(plan: &Plan, repo_root: &Path) -> Result<PathBuf, StorageCommandError> {
    match plan.archives.as_slice() {
        [archive] => Ok(build_prefix_path(repo_root, &archive.prefix)),
        archives => Err(StorageCommandError::ArchiveRootNotDeclared {
            count: archives.len(),
        }),
    }
}

/// A pending job may be touched only while its policy row still says what the job recorded:
/// same class and source role, and — for a source removal — every recorded source under a
/// location of the row (the `archive seal` rule, [`validate_source_locations`]).
pub fn validate_pending_job(
    policy: &StoragePolicy,
    job: &PendingJob,
    repo_root: &Path,
) -> Result<(), String> {
    let Some(store) = policy.stores.iter().find(|store| store.id == job.store) else {
        return Err(format!("store {} is not a policy row", job.store));
    };
    if store.class != job.entry.class || store.source_role != job.entry.source_role {
        return Err(format!(
            "job recorded {} {}, policy row {} is {} {}",
            job.entry.class.as_str(),
            job.entry.source_role.as_str(),
            store.id,
            store.class.as_str(),
            store.source_role.as_str()
        ));
    }
    if job.work == PendingWork::SourceRemoval {
        let sources: Vec<PathBuf> = job
            .entry
            .sources
            .iter()
            .map(|source| PathBuf::from(&source.path))
            .collect();
        validate_source_locations(store, &sources, repo_root).map_err(|error| error.to_string())?;
    }
    Ok(())
}

/// Text report: census problems, one line per job, archive staging directory, lake staging entry
/// (`build_lake_staging_lines`) and stalled job, summary line last.
pub fn build_once_report(report: &OnceReport) -> String {
    let mut lines = Vec::new();
    let census = &report.census;
    if let Some(error) = &census.free_error {
        lines.push(format!("census_error free bytes unreadable: {error}"));
    }
    for zone in census.zones.iter().filter(|zone| zone.used > zone.cap) {
        lines.push(format!(
            "zone {} over cap: {} > {}",
            zone.id,
            build_size_text(zone.used),
            build_size_text(zone.cap)
        ));
    }
    let job_text =
        |job: &PendingJob| format!("{} {} {}", job.work.as_str(), job.store, job.entry.job_id);
    match &report.maintenance {
        MaintenanceStatus::Done(outcome) => {
            for applied in &outcome.applied {
                let actions: Vec<&str> = applied.recorded.iter().map(|a| a.as_str()).collect();
                lines.push(format!(
                    "applied {} logged [{}]",
                    job_text(&applied.job),
                    actions.join(",")
                ));
            }
            for refused in &outcome.refused {
                lines.push(format!(
                    "refused {}: {}",
                    job_text(&refused.job),
                    refused.reason
                ));
            }
            for dir in &outcome.removed_staging {
                lines.push(format!("removed_staging {}", dir.display()));
            }
        }
        MaintenanceStatus::Planned { plan, refusals } => {
            for job in &plan.pending {
                lines.push(format!("pending {}", job_text(job)));
            }
            for (job, reason) in refusals {
                lines.push(format!("would_refuse {}: {reason}", job_text(job)));
            }
            for dir in &plan.orphan_staging {
                lines.push(format!("due_staging {}", dir.display()));
            }
        }
        MaintenanceStatus::SkippedPlanNotClean => lines.push(
            "maintenance skipped: the storage plan is not clean (see maintain --plan)".to_string(),
        ),
    }
    lines.extend(build_lake_staging_lines(&report.lake_staging));
    lines.extend(report.stalled().iter().map(build_stalled_text));
    lines.push(build_once_summary_line(report));
    let mut out = lines.join("\n");
    out.push('\n');
    out
}

/// Lake staging lines: `due_staging <path>` (dry run) or `removed_staging <path>` per entry,
/// `lake_staging failed <path>: <error>` per entry not removed, `lake_staging skipped: …` and the
/// kept `due_staging` entries while the writer lock is held, `lake_staging failed: <reason>` when
/// the part could not run.
fn build_lake_staging_lines(status: &LakeStagingStatus) -> Vec<String> {
    let listed = |label: &str, paths: &[PathBuf]| -> Vec<String> {
        paths
            .iter()
            .map(|path| format!("{label} {}", path.display()))
            .collect()
    };
    match status {
        LakeStagingStatus::Planned(due) => listed("due_staging", due),
        LakeStagingStatus::Done(LakeStagingCleanup::Removed { removed, failed }) => {
            let mut lines = listed("removed_staging", removed);
            lines.extend(
                failed.iter().map(|(path, error)| {
                    format!("lake_staging failed {}: {error}", path.display())
                }),
            );
            lines
        }
        LakeStagingStatus::Done(LakeStagingCleanup::WriterBusy { lock, due }) => {
            let mut lines = vec![format!(
                "lake_staging skipped: writer lock {} is held (lake ingest or compaction running); the next run retries",
                lock.display()
            )];
            lines.extend(listed("due_staging", due));
            lines
        }
        LakeStagingStatus::Failed(reason) => vec![format!("lake_staging failed: {reason}")],
        LakeStagingStatus::SkippedPlanNotClean => Vec::new(),
    }
}

/// `stalled <failed|staged> <store> <job_id> staged_at_ms=<n>`, then for a failed job
/// `: <failure> (<verify flags>)` and the read error when there was one.
fn build_stalled_text(job: &StalledJob) -> String {
    let entry = &job.entry;
    let mut text = format!(
        "stalled {} {} {} staged_at_ms={}",
        job.kind.as_str(),
        job.store,
        entry.job_id,
        entry.staged_at_ms
    );
    if let Some(failure) = &entry.failure {
        text.push_str(": ");
        text.push_str(failure);
    }
    if let Some(verify) = &entry.verify {
        text.push_str(" (");
        text.push_str(&build_verify_line(verify));
        text.push(')');
        if let Some(read_error) = &verify.read_error {
            text.push_str(" read_error: ");
            text.push_str(read_error);
        }
    }
    text
}

/// `mode=<once|dry_run> watermark=<id> free_bytes=<n|unmeasured> budget_used_bytes=<n>
/// budget_total_bytes=<n> runway=unmeasured maintenance=<done|planned|skipped_plan_not_clean>
/// source_removals=<n> source_bytes=<n> log_records=<n> orphan_staging=<n>
/// lake_staging=<done|planned|writer_busy|failed|skipped_plan_not_clean> lake_orphan_staging=<n>
/// refused=<n> stalled=<n> removed_log_tail_bytes=<n>` (`orphan_staging` = archive root,
/// `lake_orphan_staging` = lake root entries).
pub fn build_once_summary_line(report: &OnceReport) -> String {
    let census = &report.census;
    let summary = report.summary();
    format!(
        "mode={} watermark={} free_bytes={} budget_used_bytes={} budget_total_bytes={} runway=unmeasured maintenance={} source_removals={} source_bytes={} log_records={} orphan_staging={} lake_staging={} lake_orphan_staging={} refused={} stalled={} removed_log_tail_bytes={}",
        build_mode_text(report),
        census
            .watermark
            .as_ref()
            .map_or("none", |level| level.id.as_str()),
        census
            .free_bytes
            .map_or_else(|| "unmeasured".to_string(), |bytes| bytes.to_string()),
        census.budget_used,
        census.budget_total,
        build_status_text(&report.maintenance),
        summary.source_removals,
        summary.source_bytes,
        summary.log_records,
        summary.orphan_staging,
        report.lake_staging.as_str(),
        summary.lake_orphan_staging,
        summary.refused,
        summary.stalled,
        summary.removed_log_tail_bytes,
    )
}

/// `--once --json`: census, maintenance jobs, archive staging, stalled jobs, lake staging
/// (`build_lake_staging_json`) and summary as one document.
pub fn build_once_json(report: &OnceReport) -> Value {
    let census = &report.census;
    let summary = report.summary();
    let job_json = |job: &PendingJob, result: &str, recorded: Vec<&str>, reason: Option<&str>| {
        json!({
            "store": job.store,
            "job_id": job.entry.job_id,
            "work": job.work.as_str(),
            "class": job.entry.class.as_str(),
            "source_role": job.entry.source_role.as_str(),
            "source_bytes": job.entry.source_bytes(),
            "result": result,
            "recorded": recorded,
            "reason": reason,
        })
    };
    let (jobs, staging): (Vec<Value>, Vec<String>) = match &report.maintenance {
        MaintenanceStatus::Done(outcome) => (
            outcome
                .applied
                .iter()
                .map(|applied| {
                    let recorded = applied.recorded.iter().map(|a| a.as_str()).collect();
                    job_json(&applied.job, "applied", recorded, None)
                })
                .chain(outcome.refused.iter().map(|refused| {
                    job_json(&refused.job, "refused", Vec::new(), Some(&refused.reason))
                }))
                .collect(),
            outcome
                .removed_staging
                .iter()
                .map(|dir| dir.display().to_string())
                .collect(),
        ),
        MaintenanceStatus::Planned { plan, refusals } => (
            plan.pending
                .iter()
                .map(|job| {
                    let refusal = refusals
                        .iter()
                        .find(|(refused, _)| refused == job)
                        .map(|(_, reason)| reason.as_str());
                    let result = if refusal.is_some() {
                        "would_refuse"
                    } else {
                        "pending"
                    };
                    job_json(job, result, Vec::new(), refusal)
                })
                .collect(),
            plan.orphan_staging
                .iter()
                .map(|dir| dir.display().to_string())
                .collect(),
        ),
        MaintenanceStatus::SkippedPlanNotClean => (Vec::new(), Vec::new()),
    };
    let stalled: Vec<Value> = report
        .stalled()
        .iter()
        .map(|job| {
            json!({
                "store": job.store,
                "job_id": job.entry.job_id,
                "state": job.kind.as_str(),
                "class": job.entry.class.as_str(),
                "source_role": job.entry.source_role.as_str(),
                "source_bytes": job.entry.source_bytes(),
                "staged_at_ms": job.entry.staged_at_ms,
                "failure": job.entry.failure,
                "verify": job.entry.verify,
            })
        })
        .collect();
    let (watermark, watermark_reasons) = match &census.watermark {
        Some(level) => (Some(level.id.as_str()), level.reasons.clone()),
        None => (None, Vec::new()),
    };
    json!({
        "mode": build_mode_text(report),
        "clean": report.is_clean(),
        "census": {
            "free_bytes": census.free_bytes,
            "free_error": census.free_error,
            "budget_total_bytes": census.budget_total,
            "budget_used_bytes": census.budget_used,
            "budget_partial": census.budget_partial,
            "runway_days": Value::Null,
            "watermark": watermark,
            "watermark_reasons": watermark_reasons,
            "free_space_interval_ms": census.free_space_interval_ms,
            "zone_bytes_interval_ms": census.zone_bytes_interval_ms,
            "zones": census.zones.iter().map(build_zone_json).collect::<Vec<_>>(),
        },
        "maintenance": {
            "status": build_status_text(&report.maintenance),
            "archive_root": report.archive_root.as_ref().map(|root| root.display().to_string()),
            "jobs": jobs,
            "staging": staging,
            "stalled": stalled,
            "lake_root": report.lake_root.as_ref().map(|root| root.display().to_string()),
            "lake_staging": build_lake_staging_json(&report.lake_staging),
        },
        "summary": {
            "source_removals": summary.source_removals,
            "source_bytes": summary.source_bytes,
            "log_records": summary.log_records,
            "orphan_staging": summary.orphan_staging,
            "lake_staging": report.lake_staging.as_str(),
            "lake_orphan_staging": summary.lake_orphan_staging,
            "refused": summary.refused,
            "stalled": summary.stalled,
            "removed_log_tail_bytes": summary.removed_log_tail_bytes,
        },
    })
}

/// `maintenance.lake_staging`: the summary status, `paths` as the text lines list them (removed;
/// dry run and writer busy: due), entries not removed with their error, and the reason of a
/// skipped or failed part.
fn build_lake_staging_json(status: &LakeStagingStatus) -> Value {
    let (failed, reason): (Vec<Value>, Option<String>) = match status {
        LakeStagingStatus::Done(LakeStagingCleanup::Removed { failed, .. }) => (
            failed
                .iter()
                .map(|(path, error)| json!({"path": path.display().to_string(), "error": error}))
                .collect(),
            None,
        ),
        LakeStagingStatus::Done(LakeStagingCleanup::WriterBusy { lock, .. }) => (
            Vec::new(),
            Some(format!("writer lock {} is held", lock.display())),
        ),
        LakeStagingStatus::Failed(reason) => (Vec::new(), Some(reason.clone())),
        LakeStagingStatus::Planned(_) | LakeStagingStatus::SkippedPlanNotClean => {
            (Vec::new(), None)
        }
    };
    let paths: Vec<String> = status
        .paths()
        .iter()
        .map(|path| path.display().to_string())
        .collect();
    json!({
        "status": status.as_str(),
        "paths": paths,
        "failed": failed,
        "reason": reason,
    })
}

fn build_mode_text(report: &OnceReport) -> &'static str {
    if report.dry_run { "dry_run" } else { "once" }
}

fn build_status_text(status: &MaintenanceStatus) -> &'static str {
    match status {
        MaintenanceStatus::Done(_) => "done",
        MaintenanceStatus::Planned { .. } => "planned",
        MaintenanceStatus::SkippedPlanNotClean => "skipped_plan_not_clean",
    }
}
