//! `crypto-runtime maintain --once` (ARCHITECTURE.md §3-6 · §3-7 · §4-2, PLAN I20-f C10-18): one
//! maintenance run, the body of the daily OS scheduled task.
//!
//! ① census — free bytes of the volume holding the repository root, bytes per zone and the B_v3
//!   total (the `maintain --plan` measurement), watermark step by the §3-7 rules with the policy
//!   values ([`evaluate_watermark`]);
//! ② due source removal — `crypto_store::retention::execute_archive_maintenance` on the archive
//!   root the policy declares (fixed prefix of its archive-tier row), each pending job first
//!   checked against its policy row ([`validate_pending_job`]);
//! ③ abandoned staging directories removed (same call);
//! ④ stalled jobs listed (same call): `failed`, or `staged` as long as an abandoned staging
//!   directory — no run finishes them, only a new `archive seal` of the same sources, so every run
//!   lists them until then (sources that changed or are gone cannot be sealed again: the job stays
//!   listed until an operator disposal, not wired yet);
//! ⑤ a report whose last line is the summary (`--json`: one document).
//!
//! Writes stay inside that archive root; outside it only the manifest-recorded sources of a due
//! job are unlinked, and they must lie under the job's policy row locations. Nothing pending = no
//! byte written. A plan that is not clean (policy defect or ARCH mismatch) runs the census only.
//! `--dry-run` = the census, the pending work and the stalled jobs, no lock, nothing written.
//! Runway needs the C10-04 sample series, so a one-shot census does not measure it
//! (`runway=unmeasured`) and the runway conditions of the watermarks are not evaluated.
//!
//! Exit code (the binary maps [`OnceReport::is_clean`]; dry run alike): 0 = no job refused and
//! `stalled=0`; 1 = a job refused (`refused > 0`), a job stalled (`stalled > 0`, on every run
//! until a new seal of the same sources retries it), or a plan that is not clean; 2 = error before
//! a report. A skipped run (plan not clean) counts nothing: its zero counts are not measurements.
use std::path::{Path, PathBuf};

use crypto_store::retention::maintenance::StalledJob;
use crypto_store::retention::{
    DEFAULT_SOURCE_REMOVAL_GRACE_MS, FreeSpaceProbe, MaintenanceOutcome, MaintenancePlan,
    PendingJob, PendingWork, StoragePolicy, WatermarkSpec, execute_archive_maintenance,
    load_storage_policy, plan_archive_maintenance,
};
use serde_json::{Value, json};

use super::disk_usage::build_prefix_path;
use super::plan_json::build_zone_json;
use super::{Plan, ZonePlan, build_policy_plan, build_size_text};
use crate::archive::{build_verify_line, validate_source_locations};
use crate::error::StorageCommandError;

/// Inputs of `maintain --once`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OnceCommand {
    pub policy_path: PathBuf,
    pub arch_path: PathBuf,
    /// Repository root the policy locations (and so the archive root) are relative to.
    pub repo_root: PathBuf,
    /// Census and pending work only: no lock, nothing written.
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

/// ②·③ of the run.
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

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OnceReport {
    pub dry_run: bool,
    pub census: Census,
    /// `None` when the maintenance was skipped.
    pub archive_root: Option<PathBuf>,
    pub maintenance: MaintenanceStatus,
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
    /// Abandoned staging directories removed (dry run: due).
    pub orphan_staging: usize,
    /// Jobs left with their sources: refused by the policy check or failed (dry run: would be
    /// refused by the policy check).
    pub refused: usize,
    /// Jobs no run finishes ([`OnceReport::stalled`]).
    pub stalled: usize,
    pub removed_log_tail_bytes: u64,
}

impl OnceReport {
    /// Exit 0 condition: the maintenance ran (or would run) without a refused job and no job is
    /// stalled; a plan that is not clean never is.
    pub fn is_clean(&self) -> bool {
        let no_refusal = match &self.maintenance {
            MaintenanceStatus::Done(outcome) => outcome.refused.is_empty(),
            MaintenanceStatus::Planned { refusals, .. } => refusals.is_empty(),
            MaintenanceStatus::SkippedPlanNotClean => return false,
        };
        no_refusal && self.stalled().is_empty()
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
    Ok(OnceReport {
        dry_run: command.dry_run,
        census,
        archive_root: Some(archive_root),
        maintenance,
    })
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

/// Text report: census problems, one line per job, staging directory and stalled job, summary
/// line last.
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
    lines.extend(report.stalled().iter().map(build_stalled_text));
    lines.push(build_once_summary_line(report));
    let mut out = lines.join("\n");
    out.push('\n');
    out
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
/// source_removals=<n> source_bytes=<n> log_records=<n> orphan_staging=<n> refused=<n>
/// stalled=<n> removed_log_tail_bytes=<n>`.
pub fn build_once_summary_line(report: &OnceReport) -> String {
    let census = &report.census;
    let summary = report.summary();
    format!(
        "mode={} watermark={} free_bytes={} budget_used_bytes={} budget_total_bytes={} runway=unmeasured maintenance={} source_removals={} source_bytes={} log_records={} orphan_staging={} refused={} stalled={} removed_log_tail_bytes={}",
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
        summary.refused,
        summary.stalled,
        summary.removed_log_tail_bytes,
    )
}

/// `--once --json`: census, maintenance jobs, stalled jobs and summary as one document.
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
        },
        "summary": {
            "source_removals": summary.source_removals,
            "source_bytes": summary.source_bytes,
            "log_records": summary.log_records,
            "orphan_staging": summary.orphan_staging,
            "refused": summary.refused,
            "stalled": summary.stalled,
            "removed_log_tail_bytes": summary.removed_log_tail_bytes,
        },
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
