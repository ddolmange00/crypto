//! `crypto-runtime lake ingest`: one staging job → new Parquet parts + a new manifest generation
//! (ARCHITECTURE.md §3-0 DP-1 · DP-4 · DP-7 · DP-9 · §3-2 rows f·g · §3-6 · §3-7, C20-02 · C20-12).
//!
//! Order ([`execute_lake_ingest`]): boot check of the lake schemas → `job.json` and directory
//! listing ([`super::staging::load_staging_job`]) → StorageBudget preflight (planned write = the
//! staged bytes; short = nothing written, not even the lock file) → zone cap of row f (listed lake
//! bytes of every venue manifest + `_catalog*` + planned write ≤ the zone cap, ARCHITECTURE.md
//! §3-0 DP-5; over = refused, no lock) → writer lock `<lake>/.writer.lock` (held elsewhere =
//! refused, no wait) → manifest → an applied job_id with the recorded `staged_digest` is a no-op
//! for the lake (its files are re-verified and the staging directory removed; another digest is
//! refused) → one pass over
//! the staged files in listed order: every row rule, then per UTC month the merge with the listed
//! rows of that partition (same key and values = `rows_already_present`; same key, other values =
//! the whole job refused), new rows → one part file per month in `<job>/.inflight/` → the series
//! day leaves and `content_root`, the seal → rename into the lake tree and re-verify
//! (`super::publish`) → manifest generation (temp + rename, `previous_sha256`) → staging job
//! directory removed (row g: job-owned).
//!
//! Crash at any step: the manifest is the truth, the staging job stays until the manifest names the
//! job, and a rerun converges on the same final state (an in-flight directory is removed first;
//! renamed-but-unlisted parts of the crashed run are replaced only by identical bytes).
use std::fs;
use std::path::{Path, PathBuf};

use crypto_domain::symbol::{Symbol, Venue};

use super::context_rows::{FundingRow, OpenInterestHistRow, PositioningRow};
use super::error::LakeError;
use super::generation::{build_next_manifest, to_u64};
use super::hl_rows::HlAssetCtxRow;
use super::manifest::{
    FileEntry, JobEntry, LakeManifest, SeriesEntry, load_venue_manifest, write_lake_manifest,
};
use super::months::{WriteContext, build_inflight_plan, series_error};
use super::part::verify_part_file;
use super::paths::{CATALOG_PREFIX, INFLIGHT_DIR, MAX_GENERATION, STAGING_DIR, is_strictly_inside};
use super::publish::{discard_inflight, publish_new_parts};
use super::rows::{BarRow, LakeRow, MarkRow};
use super::sample_rows::{OpenInterestRow, PremiumRow, TradeRow};
use super::schema::{LAKE_VENUES, LakeStream, validate_lake_schemas};
use super::staging::{AvailableAtRule, StagedJob, compute_staged_digest, load_staging_job};
use crate::retention::budget::{FreeSpaceProbe, validate_storage_budget};
use crate::retention::durable::{create_dir_all, remove_dir_inside};
use crate::retention::policy::Preflight;
use crate::retention::writer_lock::create_writer_lock;

/// `writer` of a manifest generation written by an ingest.
pub const INGEST_WRITER: &str = "crypto-runtime lake ingest";

/// One `lake ingest` run.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct IngestRequest {
    /// Absolute lake root (`data/lake` in production).
    pub lake_root: PathBuf,
    /// Absolute staging job directory; must be `<lake_root>/_staging/<job_id>`.
    pub job_dir: PathBuf,
    /// StorageBudget preflight values (`[preflight]` of the storage policy).
    pub preflight: Preflight,
    /// Zone the lake counts against (storage policy row f `cap.zone`).
    pub zone_cap: ZoneCap,
}

/// A storage zone and its cap in bytes (ARCHITECTURE.md §3-7; the lake = Z1).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ZoneCap {
    pub zone: String,
    pub cap_bytes: u64,
}

/// What a `lake ingest` run did.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct IngestOutcome {
    pub job_id: String,
    pub venue: Venue,
    pub symbol: Symbol,
    pub stream: LakeStream,
    pub rows_added: u64,
    pub rows_already_present: u64,
    /// Part files written by the job's generation.
    pub files: usize,
    /// The job's generation (for an already applied job: the generation that applied it).
    pub generation: i64,
    /// The job_id was already in the manifest: nothing was written to the lake.
    pub already_applied: bool,
    /// `seal.content_hash` of the current manifest.
    pub seal_content_hash: String,
}

/// Runs one staging job at `now_us` (manifest `written_at_us`); `free_space` answers the
/// StorageBudget preflight. See the module docs for the order and the crash behaviour.
pub fn execute_lake_ingest(
    request: &IngestRequest,
    free_space: &dyn FreeSpaceProbe,
    now_us: i64,
) -> Result<IngestOutcome, LakeError> {
    validate_lake_schemas()?;
    validate_ingest_paths(&request.lake_root, &request.job_dir)?;
    let staged = load_staging_job(&request.job_dir)?;
    let planned = staged.planned_write_bytes();
    validate_storage_budget(free_space, &request.lake_root, &request.preflight, planned)?;
    validate_zone_cap(&request.lake_root, &request.zone_cap, planned)?;
    let _writer_lock = create_writer_lock(&request.lake_root)?;
    match staged.stream {
        LakeStream::Bars1m => ingest_locked::<BarRow>(&request.lake_root, &staged, now_us),
        LakeStream::Mark1m => ingest_locked::<MarkRow>(&request.lake_root, &staged, now_us),
        LakeStream::Trades1m => ingest_locked::<TradeRow>(&request.lake_root, &staged, now_us),
        LakeStream::OpenInterest1m => {
            ingest_locked::<OpenInterestRow>(&request.lake_root, &staged, now_us)
        }
        LakeStream::Premium1m => ingest_locked::<PremiumRow>(&request.lake_root, &staged, now_us),
        LakeStream::Funding1m => ingest_locked::<FundingRow>(&request.lake_root, &staged, now_us),
        LakeStream::Positioning1m => {
            ingest_locked::<PositioningRow>(&request.lake_root, &staged, now_us)
        }
        LakeStream::OpenInterestHist1m => {
            ingest_locked::<OpenInterestHistRow>(&request.lake_root, &staged, now_us)
        }
        LakeStream::HlAssetCtx1m => {
            ingest_locked::<HlAssetCtxRow>(&request.lake_root, &staged, now_us)
        }
    }
}

/// Refuses the job when the lake's listed bytes plus the planned write exceed the zone cap
/// (row f `on_cap`: "신규 ingest 거부").
fn validate_zone_cap(
    lake_root: &Path,
    zone_cap: &ZoneCap,
    planned_bytes: u64,
) -> Result<(), LakeError> {
    let lake_bytes = compute_lake_zone_bytes(lake_root)?;
    if lake_bytes.saturating_add(planned_bytes) > zone_cap.cap_bytes {
        return Err(LakeError::ZoneCapExceeded {
            zone: zone_cap.zone.clone(),
            cap_bytes: zone_cap.cap_bytes,
            lake_bytes,
            planned_bytes,
        });
    }
    Ok(())
}

/// Bytes the lake holds against its zone: every part file the venue manifests list, plus the
/// DuckDB catalog files `_catalog*` at the lake root.
fn compute_lake_zone_bytes(lake_root: &Path) -> Result<u64, LakeError> {
    let mut total: u64 = 0;
    for venue in LAKE_VENUES {
        if let Some(loaded) = load_venue_manifest(lake_root, venue)? {
            let listed = loaded.manifest.series.iter().flat_map(|s| &s.files);
            total = listed
                .map(|file| file.bytes.unsigned_abs())
                .fold(total, u64::saturating_add);
        }
    }
    for entry in fs::read_dir(lake_root).map_err(LakeError::io(lake_root))? {
        let entry = entry.map_err(LakeError::io(lake_root))?;
        let path = entry.path();
        let is_catalog = entry
            .file_name()
            .to_string_lossy()
            .starts_with(CATALOG_PREFIX);
        if is_catalog && entry.file_type().map_err(LakeError::io(&path))?.is_file() {
            let bytes = entry.metadata().map_err(LakeError::io(&path))?.len();
            total = total.saturating_add(bytes);
        }
    }
    Ok(total)
}

fn validate_ingest_paths(lake_root: &Path, job_dir: &Path) -> Result<(), LakeError> {
    let staging = lake_root.join(STAGING_DIR);
    let valid = lake_root.is_absolute()
        && job_dir.is_absolute()
        && job_dir.parent() == Some(staging.as_path())
        && is_strictly_inside(lake_root, job_dir);
    if valid {
        Ok(())
    } else {
        Err(LakeError::JobInvalid {
            path: job_dir.to_path_buf(),
            field: "--job".to_string(),
            reason: format!(
                "the job directory must be an absolute <lake_root>/{STAGING_DIR}/<job_id> under lake root {}",
                lake_root.display()
            ),
        })
    }
}

fn ingest_locked<R: LakeRow>(
    lake_root: &Path,
    staged: &StagedJob,
    now_us: i64,
) -> Result<IngestOutcome, LakeError> {
    let job = &staged.job;
    let loaded = load_venue_manifest(lake_root, job.venue)?;
    let manifest = loaded.as_ref().map(|loaded| &loaded.manifest);
    let series = manifest.and_then(|m| m.find_series(job.symbol, staged.stream));
    if let (Some(manifest), Some(series)) = (manifest, series) {
        validate_series_contract(series, staged)?;
        if let Some(applied) = series.find_job(&job.job_id) {
            return complete_applied_job::<R>(lake_root, staged, manifest, series, applied);
        }
    }
    let generation = manifest.map_or(1, |m| m.generation + 1);
    if generation > MAX_GENERATION {
        return Err(series_error(
            staged,
            format!("generation {generation} exceeds {MAX_GENERATION}"),
        ));
    }
    let inflight = staged.dir.join(INFLIGHT_DIR);
    remove_dir_inside(lake_root, &inflight)?;
    create_dir_all(&inflight)?;
    let context = WriteContext {
        lake_root,
        staged,
        series,
        generation,
        inflight: &inflight,
    };
    let prepared = build_inflight_plan::<R>(&context).and_then(|plan| {
        let next = build_next_manifest::<R>(&context, loaded.as_ref(), &plan, now_us)?;
        publish_new_parts::<R>(lake_root, &staged.schema, &plan.parts)?;
        Ok((plan, next))
    });
    let (plan, next) = prepared.map_err(|error| discard_inflight(lake_root, &inflight, error))?;
    write_lake_manifest(lake_root, &next)?;
    remove_dir_inside(lake_root, &staged.dir)?;
    Ok(IngestOutcome {
        job_id: job.job_id.clone(),
        venue: job.venue,
        symbol: job.symbol,
        stream: staged.stream,
        rows_added: plan.rows_added,
        rows_already_present: plan.rows_already_present,
        files: plan.parts.len(),
        generation,
        already_applied: false,
        seal_content_hash: next.seal.content_hash,
    })
}

/// A later job of an existing series must carry the series' lake schema, empty-interval semantics
/// and publish lag (one publish_lag_us per series; a live capture job has no lag to compare).
fn validate_series_contract(series: &SeriesEntry, staged: &StagedJob) -> Result<(), LakeError> {
    let job = &staged.job;
    if series.lake_schema_sha256 != staged.schema.sha256 {
        return Err(series_error(
            staged,
            format!(
                "was written with lake schema sha256 {}, this writer validates {} (a schema change needs a migration)",
                series.lake_schema_sha256, staged.schema.sha256
            ),
        ));
    }
    // A live capture job has no publish lag (its rows carry received_at); the series keeps the
    // lag and evidence of its historical jobs.
    let lag_differs = job.available_at_rule == AvailableAtRule::PublishLag
        && series.publish_lag_us != job.publish_lag_us;
    if series.empty_interval_semantics != job.empty_interval_semantics || lag_differs {
        return Err(series_error(
            staged,
            format!(
                "keeps empty_interval_semantics {:?} and publish_lag_us {}; the job has {:?} and {}",
                series.empty_interval_semantics,
                series.publish_lag_us,
                job.empty_interval_semantics,
                job.publish_lag_us
            ),
        ));
    }
    Ok(())
}

/// Rerun of an applied job: nothing is written to the lake; staging files other than the applied
/// ones (another `staged_digest`) are refused, else the files of the job's generation are
/// re-verified and the staging job directory is removed.
fn complete_applied_job<R: LakeRow>(
    lake_root: &Path,
    staged: &StagedJob,
    manifest: &LakeManifest,
    series: &SeriesEntry,
    applied: &JobEntry,
) -> Result<IngestOutcome, LakeError> {
    let staged_digest = compute_staged_digest(&staged.job.files);
    if applied.staged_digest != staged_digest {
        return Err(LakeError::AppliedJobChanged {
            job_id: applied.job_id.clone(),
            recorded: applied.staged_digest.clone(),
            staged: staged_digest,
        });
    }
    let files: Vec<&FileEntry> = series
        .files
        .iter()
        .filter(|file| file.generation == applied.generation)
        .collect();
    let reasons: Vec<String> = files
        .iter()
        .flat_map(|file| verify_part_file::<R>(lake_root, &staged.schema, file).0)
        .map(|failure| failure.to_string())
        .collect();
    if !reasons.is_empty() {
        return Err(LakeError::IngestVerifyFailed { reasons });
    }
    remove_dir_inside(lake_root, &staged.dir)?;
    Ok(IngestOutcome {
        job_id: applied.job_id.clone(),
        venue: manifest.venue,
        symbol: series.symbol,
        stream: staged.stream,
        rows_added: to_u64(applied.rows_added)?,
        rows_already_present: to_u64(applied.rows_already_present)?,
        files: files.len(),
        generation: applied.generation,
        already_applied: true,
        seal_content_hash: manifest.seal.content_hash.clone(),
    })
}
