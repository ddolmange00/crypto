//! Live capture staging writer (ARCHITECTURE.md §3-2 rows f · g · §3-3 · §3-7; PLAN I34-a
//! C80-11): typed rollup rows of one (venue, symbol, stream) and window → one staging job
//! `<lake>/_staging/<job_id>/` (`job.json` + `part-000000.arrows`) that `crypto-runtime lake
//! ingest` accepts unchanged — the runtime never touches Arrow.
//!
//! The job is `available_at_rule = RECEIVED_AT` ([`super::staging`] module docs, "Live
//! `available_at` rule"): rows carry the receipt instant (checked `close <= available_at <=
//! created_at_us`), `publish_lag_us = 0`, and its single source `capture:<venue>/<stream>` has the
//! job's `staged_digest` as sha256, so the same rows always give the same `job_id` (re-staging is
//! idempotent: an existing job with the same digest = [`LiveStagingOutcome::AlreadyStaged`]).
//!
//! Order ([`write_live_staging_job`]): watermark (W4/W5 = [`LakeError::WatermarkStop`], §3-7
//! "나머지 중지") → rows checked in memory with the ingest row rules
//! ([`super::staged_rows::StagedRowCheck`] + value rules) → StorageBudget preflight (`[preflight]`)
//! → staging zone cap (bytes under `_staging/` + this job ≤ cap, row g on_cap "새 job 거부") →
//! files written and fsynced in `_staging/.partial-<job_id>-capture/` → rename to
//! `_staging/<job_id>/` → the job is re-read exactly as ingest reads it; a job that fails that
//! check is removed and the error returned. A crash leaves at most the `.partial-…` directory,
//! which the next write of the same job replaces and `maintain --once` collects after 3 quiet
//! days ([`super::staging_gc`]).
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use arrow::ipc::writer::StreamWriter;
use crypto_domain::canonical::{encode_canonical, encode_hex};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::{EpochUnit, LabelSemantics};
use sha2::{Digest, Sha256};

use super::error::LakeError;
use super::ingest::ZoneCap;
use super::paths::{JOB_FILE, STAGING_DIR, staging_job_dir};
use super::rows::LakeRow;
use super::schema::{LakeSchema, load_lake_schema, venue_name};
use super::staged_rows::{StagedFileReader, StagedRowCheck};
use super::staging::{
    AvailableAtRule, CAPTURE_URI_PREFIX, LIVE_CAPTURE_EVIDENCE, STAGING_JOB_SCHEMA, StagingFile,
    StagingJob, StagingSource, StagingWindow, compute_staged_digest, compute_staging_job_id,
    load_staging_job,
};
use crate::ledger::Watermark;
use crate::retention::budget::{FreeSpaceProbe, validate_storage_budget};
use crate::retention::durable::{
    create_dir_all, remove_dir_inside, sync_parent_dir, write_file_atomic,
};
use crate::retention::policy::Preflight;

/// The only data file of a live capture job.
pub const LIVE_STAGED_FILE: &str = "part-000000.arrows";
const PARTIAL_PREFIX: &str = ".partial-";
const PARTIAL_SUFFIX: &str = "-capture";

/// One live capture staging write.
#[derive(Debug, Clone)]
pub struct LiveStagingRequest<'a> {
    /// Absolute lake root (`data/lake` in production).
    pub lake_root: &'a Path,
    pub venue: Venue,
    pub symbol: Symbol,
    /// Half-open window the rows' `open_time` lie in (e.g. one UTC hour).
    pub window: StagingWindow,
    /// Program and version (`job.json` `producer`).
    pub producer: &'a str,
    /// Capture run identity (recorder boot id) = the source's `source_revision`.
    pub capture_id: &'a str,
    /// Epoch µs of the write (`created_at_us`, the source's `retrieved_at_us`).
    pub created_at_us: i64,
    /// Current census step of the runtime.
    pub watermark: Watermark,
    pub preflight: &'a Preflight,
    /// Zone lake staging counts against (storage policy row g `cap.zone`, Z7).
    pub staging_zone: &'a ZoneCap,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LiveStagingOutcome {
    Staged {
        job_id: String,
        job_dir: PathBuf,
        rows: u64,
        bytes: u64,
    },
    /// A job with this job_id and the same staged digest already waits for ingest.
    AlreadyStaged { job_id: String, job_dir: PathBuf },
}

/// Writes one live capture staging job of `rows` (sorted by `(open_time, revision)`, revision 0).
pub fn write_live_staging_job<R: LakeRow>(
    request: &LiveStagingRequest<'_>,
    rows: &[R],
    free_space: &dyn FreeSpaceProbe,
) -> Result<LiveStagingOutcome, LakeError> {
    if request.watermark.is_ledger_p0_p1_only() {
        return Err(LakeError::WatermarkStop {
            watermark: request.watermark,
        });
    }
    let schema = load_lake_schema(R::STREAM)?;
    let file_bytes = encode_staged_file(&schema, rows)?;
    let job = build_capture_job(request, &schema, rows, &file_bytes)?;
    validate_rows(&job, &schema, rows)?;
    let planned = file_bytes.len() as u64;
    validate_storage_budget(free_space, request.lake_root, request.preflight, planned)?;
    validate_staging_zone(request.lake_root, request.staging_zone, planned)?;
    let target = staging_job_dir(request.lake_root, &job.job_id);
    if target.exists() {
        return compare_existing(&target, &job);
    }
    publish_job(request.lake_root, &target, &job, &file_bytes)?;
    if let Err(error) = verify_as_ingest::<R>(&target) {
        remove_dir_inside(&request.lake_root.join(STAGING_DIR), &target)?;
        return Err(error);
    }
    Ok(LiveStagingOutcome::Staged {
        job_id: job.job_id,
        job_dir: target,
        rows: rows.len() as u64,
        bytes: planned,
    })
}

fn encode_staged_file<R: LakeRow>(schema: &LakeSchema, rows: &[R]) -> Result<Vec<u8>, LakeError> {
    let path = Path::new(LIVE_STAGED_FILE);
    if rows.is_empty() {
        return Err(LakeError::LiveStagingInvalid {
            reason: "no rows".to_string(),
        });
    }
    let batch = R::build_batch(rows, &schema.arrow_schema).map_err(LakeError::arrow(path))?;
    let mut writer =
        StreamWriter::try_new(Vec::new(), &schema.arrow_schema).map_err(LakeError::arrow(path))?;
    writer.write(&batch).map_err(LakeError::arrow(path))?;
    writer.finish().map_err(LakeError::arrow(path))?;
    writer.into_inner().map_err(LakeError::arrow(path))
}

fn build_capture_job<R: LakeRow>(
    request: &LiveStagingRequest<'_>,
    schema: &LakeSchema,
    rows: &[R],
    file_bytes: &[u8],
) -> Result<StagingJob, LakeError> {
    let invalid = |reason: String| LakeError::LiveStagingInvalid { reason };
    let empty_interval = *schema.empty_interval.get(&request.venue).ok_or_else(|| {
        invalid(format!(
            "venue {} is not a venue of {}",
            venue_name(request.venue),
            R::STREAM.name()
        ))
    })?;
    let (first, last) = match (rows.first(), rows.last()) {
        (Some(first), Some(last)) => (first.open_time_us(), last.open_time_us()),
        _ => return Err(invalid("no rows".to_string())),
    };
    let files = vec![StagingFile {
        path: LIVE_STAGED_FILE.to_string(),
        rows: i64::try_from(rows.len()).map_err(|_| invalid("too many rows".to_string()))?,
        bytes: i64::try_from(file_bytes.len()).map_err(|_| invalid("file too large".into()))?,
        sha256: encode_hex(&Sha256::digest(file_bytes)),
        min_open_time_us: first,
        max_open_time_us: last,
    }];
    let digest = compute_staged_digest(&files);
    let job_id = compute_staging_job_id(request.venue, request.symbol, R::STREAM, &[&digest]);
    Ok(StagingJob {
        schema: STAGING_JOB_SCHEMA.to_string(),
        job_id,
        created_at_us: request.created_at_us,
        producer: request.producer.to_string(),
        venue: request.venue,
        symbol: request.symbol,
        stream: R::STREAM.name().to_string(),
        lake_schema: R::STREAM.schema_id().to_string(),
        lake_schema_sha256: schema.sha256.clone(),
        // Binance times are ms; minute-aligned µs values round-trip through MILLIS.
        source_time_unit: EpochUnit::Millis,
        label_semantics: LabelSemantics::Start,
        empty_interval_semantics: empty_interval,
        publish_lag_us: 0,
        publish_lag_evidence: LIVE_CAPTURE_EVIDENCE.to_string(),
        available_at_rule: AvailableAtRule::ReceivedAt,
        window: request.window,
        sources: vec![StagingSource {
            uri: format!(
                "{CAPTURE_URI_PREFIX}{}/{}",
                venue_name(request.venue),
                R::STREAM.name()
            ),
            sha256: digest,
            bytes: files[0].bytes,
            source_revision: request.capture_id.to_string(),
            retrieved_at_us: request.created_at_us,
        }],
        files,
    })
}

/// The ingest row rules, before anything is written.
fn validate_rows<R: LakeRow>(
    job: &StagingJob,
    schema: &LakeSchema,
    rows: &[R],
) -> Result<(), LakeError> {
    let mut check = StagedRowCheck::new(job, schema);
    let path = Path::new(LIVE_STAGED_FILE);
    for (index, row) in rows.iter().enumerate() {
        check.validate(path, index as u64, row)?;
    }
    Ok(())
}

fn validate_staging_zone(
    lake_root: &Path,
    zone: &ZoneCap,
    planned_bytes: u64,
) -> Result<(), LakeError> {
    let staging_bytes = compute_tree_bytes(&lake_root.join(STAGING_DIR))?;
    if staging_bytes.saturating_add(planned_bytes) > zone.cap_bytes {
        return Err(LakeError::StagingZoneFull {
            zone: zone.zone.clone(),
            cap_bytes: zone.cap_bytes,
            staging_bytes,
            planned_bytes,
        });
    }
    Ok(())
}

/// Bytes of the regular files below `dir` (links not followed); a missing directory = 0.
pub(crate) fn compute_tree_bytes(dir: &Path) -> Result<u64, LakeError> {
    let entries = match fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(0),
        Err(error) => return Err(LakeError::io(dir)(error)),
    };
    let mut total: u64 = 0;
    for entry in entries {
        let entry = entry.map_err(LakeError::io(dir))?;
        let path = entry.path();
        let kind = entry.file_type().map_err(LakeError::io(&path))?;
        if kind.is_dir() {
            total = total.saturating_add(compute_tree_bytes(&path)?);
        } else if kind.is_file() {
            let bytes = entry.metadata().map_err(LakeError::io(&path))?.len();
            total = total.saturating_add(bytes);
        }
    }
    Ok(total)
}

fn compare_existing(target: &Path, job: &StagingJob) -> Result<LiveStagingOutcome, LakeError> {
    let existing = load_staging_job(target)?;
    if compute_staged_digest(&existing.job.files) != compute_staged_digest(&job.files) {
        return Err(LakeError::LiveStagingInvalid {
            reason: format!(
                "{} exists with other content (job_id collision)",
                target.display()
            ),
        });
    }
    Ok(LiveStagingOutcome::AlreadyStaged {
        job_id: job.job_id.clone(),
        job_dir: target.to_path_buf(),
    })
}

fn publish_job(
    lake_root: &Path,
    target: &Path,
    job: &StagingJob,
    file_bytes: &[u8],
) -> Result<(), LakeError> {
    let staging = lake_root.join(STAGING_DIR);
    let partial = staging.join(format!("{PARTIAL_PREFIX}{}{PARTIAL_SUFFIX}", job.job_id));
    remove_dir_inside(&staging, &partial)?;
    create_dir_all(&partial)?;
    write_file_atomic(&partial.join(LIVE_STAGED_FILE), file_bytes)?;
    let value = serde_json::to_value(job).map_err(|e| LakeError::LiveStagingInvalid {
        reason: e.to_string(),
    })?;
    let mut json = encode_canonical(&value)?;
    json.push(b'\n');
    write_file_atomic(&partial.join(JOB_FILE), &json)?;
    fs::rename(&partial, target).map_err(LakeError::io(target))?;
    sync_parent_dir(target)?;
    Ok(())
}

/// Reads the job back the way `lake ingest` does: `job.json`, listing, every row rule, file
/// sha256 and end-of-stream marker.
fn verify_as_ingest<R: LakeRow>(target: &Path) -> Result<(), LakeError> {
    let staged = load_staging_job(target)?;
    let mut check = StagedRowCheck::new(&staged.job, &staged.schema);
    for file in &staged.job.files {
        let path = staged.file_path(file);
        let mut reader = StagedFileReader::<R>::open(&path, &staged.schema)?;
        while let Some((first, rows)) = reader.read_next()? {
            for (offset, row) in rows.iter().enumerate() {
                check.validate(&path, first + offset as u64, row)?;
            }
        }
        let (sha256, bytes) = reader.finish()?;
        if sha256 != file.sha256 || i64::try_from(bytes).ok() != Some(file.bytes) {
            return Err(LakeError::StagedFileMismatch {
                path,
                field: "sha256/bytes".to_string(),
                expected: format!("{} / {}", file.sha256, file.bytes),
                actual: format!("{sha256} / {bytes}"),
            });
        }
    }
    Ok(())
}
