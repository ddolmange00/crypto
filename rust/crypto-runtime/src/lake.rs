//! `crypto-runtime lake ingest|verify` (ARCHITECTURE.md §3-2 rows f·g · §3-7 · §3-8, PLAN I21
//! C20-02 · I22 C20-12). The lake steps are `crypto_store::lake`; this module checks the storage
//! policy (a policy with defects refuses; rows f and g must exist; the lake root must lie under a
//! location of row f and the job directory under a location of row g; row f's class must be the
//! retention class of every lake schema), builds the ingest request with the policy's
//! `[preflight]`, and formats the one-line results.
use std::path::{Path, PathBuf};

use crypto_store::lake::{
    IngestOutcome, IngestRequest, LAKE_STORE_ROW, LakeStream, LakeVerifyReport, ZoneCap,
    execute_lake_ingest, load_lake_schema, venue_name, verify_lake_manifest,
};
use crypto_store::retention::{
    FreeSpaceProbe, StoragePolicy, StoreSpec, load_storage_policy, validate_storage_policy,
};
use serde_json::{Value, json};

use crate::archive::{find_policy_store, validate_source_locations};
use crate::error::StorageCommandError;

/// Storage contract row of the lake staging area (ARCHITECTURE.md §3-2 row g).
pub const LAKE_STAGING_ROW: &str = "g";

/// Inputs of `lake ingest`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LakeIngestCommand {
    /// Staging job directory `<lake root>/_staging/<job_id>`.
    pub job_dir: PathBuf,
    pub lake_root: PathBuf,
    pub policy_path: PathBuf,
    /// Repository root the policy row locations are relative to.
    pub repo_root: PathBuf,
}

/// Runs one staging job with `free_space` answering the StorageBudget preflight and `now_us` as
/// the manifest `written_at_us`. Refused before the lake is touched: a policy with any defect, a
/// missing row f or g, row f without a zone cap, a lake schema class other than row f's class, a
/// lake root or job directory outside its row's locations.
pub fn execute_lake_ingest_command(
    command: &LakeIngestCommand,
    free_space: &dyn FreeSpaceProbe,
    now_us: i64,
) -> Result<IngestOutcome, StorageCommandError> {
    let policy = load_storage_policy(&command.policy_path)?;
    let defects = validate_storage_policy(&policy);
    if !defects.is_empty() {
        return Err(StorageCommandError::PolicyDefects(defects));
    }
    let lake_row = find_policy_store(&policy, LAKE_STORE_ROW)?;
    let staging_row = find_policy_store(&policy, LAKE_STAGING_ROW)?;
    for stream in LakeStream::ALL {
        let schema_class = load_lake_schema(stream)?.retention_class;
        if schema_class != lake_row.class {
            return Err(StorageCommandError::LakeClassMismatch {
                stream: stream.name().to_string(),
                schema_class: schema_class.as_str().to_string(),
                policy_class: lake_row.class.as_str().to_string(),
            });
        }
    }
    let repo_root = build_absolute_path(&command.repo_root)?;
    let lake_root = build_absolute_path(&command.lake_root)?;
    let job_dir = build_absolute_path(&command.job_dir)?;
    validate_source_locations(lake_row, std::slice::from_ref(&lake_root), &repo_root)?;
    validate_source_locations(staging_row, std::slice::from_ref(&job_dir), &repo_root)?;
    let request = IngestRequest {
        lake_root,
        job_dir,
        preflight: policy.preflight.clone(),
        zone_cap: find_lake_zone_cap(&policy, lake_row)?,
    };
    Ok(execute_lake_ingest(&request, free_space, now_us)?)
}

/// The cap new ingests are bounded by (ARCHITECTURE.md §3-0 DP-5, row f `on_cap`): the zone that
/// row f's `cap.zone` names, or row f's own `cap.bytes` when that is smaller.
pub(crate) fn find_lake_zone_cap(
    policy: &StoragePolicy,
    lake_row: &StoreSpec,
) -> Result<ZoneCap, StorageCommandError> {
    let missing = || StorageCommandError::LakeZoneMissing {
        store: lake_row.id.clone(),
    };
    let zone_id = lake_row.cap.zone.as_deref().ok_or_else(missing)?;
    let zone = policy
        .zones
        .iter()
        .find(|zone| zone.id == zone_id)
        .ok_or_else(missing)?;
    let row_cap = lake_row.cap.bytes.map_or(u64::MAX, |bytes| bytes.0);
    Ok(ZoneCap {
        zone: zone.id.clone(),
        cap_bytes: zone.cap.0.min(row_cap),
    })
}

/// Verifies the venue manifest `manifest` (`<lake root>/_manifests/<venue>.json`).
pub fn execute_lake_verify_command(
    manifest: &Path,
) -> Result<LakeVerifyReport, StorageCommandError> {
    Ok(verify_lake_manifest(&build_absolute_path(manifest)?)?)
}

/// `lake ingest job=<id> venue=<v> symbol=<s> stream=<st> rows_added=<n> rows_already_present=<n>
/// files=<n> generation=<g> outcome=<ingested|already_applied> seal content_hash=<hex>`.
pub fn build_ingest_line(outcome: &IngestOutcome) -> String {
    format!(
        "lake ingest job={} venue={} symbol={} stream={} rows_added={} rows_already_present={} files={} generation={} outcome={} seal content_hash={}",
        outcome.job_id,
        venue_name(outcome.venue),
        outcome.symbol,
        outcome.stream.name(),
        outcome.rows_added,
        outcome.rows_already_present,
        outcome.files,
        outcome.generation,
        if outcome.already_applied {
            "already_applied"
        } else {
            "ingested"
        },
        outcome.seal_content_hash
    )
}

/// `lake verify venue=<v> generation=<g> series=<n> files=<n> rows=<n> orphans=<n>
/// integrity=PASS|FAIL seal content_hash=<recomputed hex, or "unavailable" when a file could not be
/// decoded>`.
pub fn build_lake_verify_line(report: &LakeVerifyReport) -> String {
    format!(
        "lake verify venue={} generation={} series={} files={} rows={} orphans={} integrity={} seal content_hash={}",
        venue_name(report.venue),
        report.generation,
        report.series,
        report.files,
        report.rows,
        report.orphans.len(),
        integrity_text(report),
        match &report.computed_seal {
            Some(seal) => seal.as_str(),
            None => "unavailable",
        }
    )
}

/// The verify report as one JSON document (`--json`).
pub fn build_lake_verify_json(report: &LakeVerifyReport) -> Value {
    let failures: Vec<Value> = report
        .failures
        .iter()
        .map(|f| json!({"subject": f.subject, "check": f.check, "expected": f.expected, "actual": f.actual}))
        .collect();
    json!({
        "venue": venue_name(report.venue),
        "generation": report.generation,
        "manifest_sha256": report.manifest_sha256,
        "series": report.series,
        "files": report.files,
        "rows": report.rows,
        "integrity": integrity_text(report),
        "seal": {"recorded": report.recorded_seal, "computed": report.computed_seal},
        "orphans": report.orphans,
        "failures": failures,
    })
}

fn integrity_text(report: &LakeVerifyReport) -> &'static str {
    if report.is_pass() { "PASS" } else { "FAIL" }
}

fn build_absolute_path(path: &Path) -> Result<PathBuf, StorageCommandError> {
    std::path::absolute(path).map_err(StorageCommandError::io(path))
}
