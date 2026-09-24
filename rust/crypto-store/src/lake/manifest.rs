//! Lake manifest `crypto.v3.lake.manifest.v1` (`rust/crypto-domain/schemas/lake/manifest.v1.json`):
//! one file per venue, `_manifests/<venue>.json`, canonical JSON bytes (§5-6), replaced as a whole
//! by temp + rename under the writer lock. Loading refuses non-canonical bytes and every entry the
//! contract does not allow, including any part path whose shape is not exactly
//! `<venue>/<symbol>/<stream>/year=<yyyy>/month=<mm>/part-<gen:06>-<seq:04>.parquet`.
use std::fs;
use std::io;
use std::path::Path;

use crypto_domain::canonical::{encode_canonical, encode_hex};
use crypto_domain::symbol::{Symbol, Venue};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use super::error::LakeError;
use super::paths::{MAX_GENERATION, MonthPartition, PartPath, lake_manifest_path};
use super::schema::{EmptyIntervalSemantics, LakeStream, load_lake_schema, series_order_key};
use super::seal::SEAL_TAG;
use super::staging::StagingWindow;
use crate::retention::durable::{create_dir_all, write_file_atomic};

pub const LAKE_MANIFEST_SCHEMA: &str = "crypto.v3.lake.manifest.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LakeManifest {
    pub schema: String,
    pub venue: Venue,
    pub generation: i64,
    pub previous_sha256: Option<String>,
    pub written_at_us: i64,
    pub writer: String,
    pub series: Vec<SeriesEntry>,
    pub seal: SealEntry,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SeriesEntry {
    pub symbol: Symbol,
    pub stream: String,
    pub registry_stream: String,
    pub lake_schema: String,
    pub lake_schema_sha256: String,
    pub empty_interval_semantics: EmptyIntervalSemantics,
    pub publish_lag_us: i64,
    pub publish_lag_evidence: String,
    pub files: Vec<FileEntry>,
    pub rows: i64,
    pub min_open_time_us: Option<i64>,
    pub max_open_time_us: Option<i64>,
    pub day_count: i64,
    pub content_root: String,
    pub sources: Vec<SourceEntry>,
    pub jobs: Vec<JobEntry>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FileEntry {
    pub path: String,
    pub partition: String,
    pub rows: i64,
    pub bytes: i64,
    pub sha256: String,
    pub content_hash: String,
    pub min_open_time_us: i64,
    pub max_open_time_us: i64,
    pub min_revision: i64,
    pub max_revision: i64,
    pub generation: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SourceEntry {
    pub uri: String,
    pub sha256: String,
    pub bytes: i64,
    pub source_revision: String,
    pub retrieved_at_us: i64,
    pub job_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct JobEntry {
    pub job_id: String,
    pub generation: i64,
    pub rows_added: i64,
    pub rows_already_present: i64,
    /// The job's `window` `[t0_us, t1_us)`: the span its sources cover. The union of the windows
    /// of a series is what the reader treats as collected.
    pub window: StagingWindow,
    /// `super::staging::compute_staged_digest` of the staging files the job applied.
    pub staged_digest: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SealEntry {
    pub algorithm: String,
    pub content_hash: String,
}

impl LakeManifest {
    pub fn find_series(&self, symbol: Symbol, stream: LakeStream) -> Option<&SeriesEntry> {
        self.series
            .iter()
            .find(|series| series.symbol == symbol && series.stream == stream.name())
    }
}

impl SeriesEntry {
    /// The stream of a loaded (validated) entry.
    pub fn lake_stream(&self) -> Result<LakeStream, LakeError> {
        LakeStream::parse(&self.stream)
    }

    pub fn find_job(&self, job_id: &str) -> Option<&JobEntry> {
        self.jobs.iter().find(|job| job.job_id == job_id)
    }

    /// Files of `partition` (`year=<yyyy>/month=<mm>`).
    pub fn files_in(&self, partition: &str) -> Vec<&FileEntry> {
        self.files
            .iter()
            .filter(|file| file.partition == partition)
            .collect()
    }

    /// Distinct partitions, ascending.
    pub fn partitions(&self) -> Vec<String> {
        let mut partitions: Vec<String> = self.files.iter().map(|f| f.partition.clone()).collect();
        partitions.sort();
        partitions.dedup();
        partitions
    }
}

/// A validated manifest and the sha256 of its bytes (`previous_sha256` of the next generation).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LoadedManifest {
    pub manifest: LakeManifest,
    pub sha256: String,
}

/// Loads and validates the manifest file `path` of `venue`.
pub fn load_lake_manifest(path: &Path, venue: Venue) -> Result<LoadedManifest, LakeError> {
    let bytes = fs::read(path).map_err(LakeError::io(path))?;
    parse_lake_manifest(path, &bytes, venue)
}

/// The venue manifest under `lake_root`; a missing file is `None` (no generation yet).
pub fn load_venue_manifest(
    lake_root: &Path,
    venue: Venue,
) -> Result<Option<LoadedManifest>, LakeError> {
    let path = lake_manifest_path(lake_root, venue);
    match fs::read(&path) {
        Ok(bytes) => parse_lake_manifest(&path, &bytes, venue).map(Some),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(LakeError::io(&path)(e)),
    }
}

fn parse_lake_manifest(
    path: &Path,
    bytes: &[u8],
    venue: Venue,
) -> Result<LoadedManifest, LakeError> {
    let invalid = LakeError::manifest(path);
    let manifest: LakeManifest = match serde_json::from_slice(bytes) {
        Ok(manifest) => manifest,
        Err(e) => return Err(invalid(e.to_string())),
    };
    if encode_lake_manifest(&manifest)? != bytes {
        return Err(LakeError::manifest(path)(
            "bytes are not the canonical JSON encoding (ARCHITECTURE.md §5-6)".to_string(),
        ));
    }
    validate_lake_manifest(&manifest, venue).map_err(LakeError::manifest(path))?;
    Ok(LoadedManifest {
        manifest,
        sha256: encode_hex(&Sha256::digest(bytes)),
    })
}

/// Canonical JSON bytes of `manifest`.
pub fn encode_lake_manifest(manifest: &LakeManifest) -> Result<Vec<u8>, LakeError> {
    let value = serde_json::to_value(manifest).map_err(|e| LakeError::SeriesContract {
        series: "manifest".to_string(),
        reason: format!("manifest does not serialize: {e}"),
    })?;
    Ok(encode_canonical(&value)?)
}

/// Writes `manifest` over `_manifests/<venue>.json` (temp + fsync + rename), reads it back and
/// returns the sha256 of its bytes. The caller holds the writer lock.
pub(crate) fn write_lake_manifest(
    lake_root: &Path,
    manifest: &LakeManifest,
) -> Result<String, LakeError> {
    validate_lake_manifest(manifest, manifest.venue).map_err(|reason| {
        LakeError::ManifestInvalid {
            path: lake_manifest_path(lake_root, manifest.venue),
            reason: format!("refusing to write an invalid generation: {reason}"),
        }
    })?;
    let path = lake_manifest_path(lake_root, manifest.venue);
    if let Some(parent) = path.parent() {
        create_dir_all(parent)?;
    }
    let bytes = encode_lake_manifest(manifest)?;
    write_file_atomic(&path, &bytes)?;
    let written = fs::read(&path).map_err(LakeError::io(&path))?;
    if written != bytes {
        return Err(LakeError::IntegrityMismatch {
            path,
            reason: "manifest bytes read back differ from the bytes written".to_string(),
        });
    }
    Ok(encode_hex(&Sha256::digest(&bytes)))
}

pub(crate) fn is_hex64(text: &str) -> bool {
    text.len() == 64 && text.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

pub(crate) fn has_text(text: &str) -> bool {
    text.chars().any(|c| !c.is_whitespace())
}

/// Every rule of `manifest.v1.json` that can be checked without reading part files.
pub fn validate_lake_manifest(manifest: &LakeManifest, venue: Venue) -> Result<(), String> {
    if manifest.schema != LAKE_MANIFEST_SCHEMA || manifest.venue != venue {
        return Err(format!(
            "schema/venue {:?}/{:?} are not {LAKE_MANIFEST_SCHEMA:?}/{venue:?}",
            manifest.schema, manifest.venue
        ));
    }
    if !(1..=MAX_GENERATION).contains(&manifest.generation) {
        return Err(format!(
            "generation {} is outside 1..=999999",
            manifest.generation
        ));
    }
    let previous_ok = match (&manifest.previous_sha256, manifest.generation) {
        (None, 1) => true,
        (Some(sha), generation) => generation > 1 && is_hex64(sha),
        (None, _) => false,
    };
    if !previous_ok || manifest.written_at_us < 0 || !has_text(&manifest.writer) {
        return Err(
            "previous_sha256 (null only for generation 1), written_at_us >= 0 and writer are required"
                .to_string(),
        );
    }
    let keys = manifest
        .series
        .iter()
        .map(|series| {
            Ok(series_order_key(
                series.symbol,
                LakeStream::parse(&series.stream)?,
            ))
        })
        .collect::<Result<Vec<_>, LakeError>>()
        .map_err(|e| e.to_string())?;
    if keys.windows(2).any(|pair| pair[0] >= pair[1]) {
        return Err("series are not unique in (symbol_rank, stream) order".to_string());
    }
    for series in &manifest.series {
        validate_series(manifest, series)
            .map_err(|reason| format!("series {}/{}: {reason}", series.symbol, series.stream))?;
    }
    if manifest.seal.algorithm != SEAL_TAG || !is_hex64(&manifest.seal.content_hash) {
        return Err(format!(
            "seal must be {SEAL_TAG} with a 64-hex content_hash"
        ));
    }
    Ok(())
}

fn validate_series(manifest: &LakeManifest, series: &SeriesEntry) -> Result<(), String> {
    let stream = LakeStream::parse(&series.stream).map_err(|e| e.to_string())?;
    let schema = load_lake_schema(stream).map_err(|e| e.to_string())?;
    if series.registry_stream != stream.registry_id() || series.lake_schema != stream.schema_id() {
        return Err("registry_stream/lake_schema do not match the stream".to_string());
    }
    if schema.empty_interval.get(&manifest.venue) != Some(&series.empty_interval_semantics) {
        return Err(format!(
            "venue {:?} / empty_interval_semantics {:?} are not allowed by {}",
            manifest.venue,
            series.empty_interval_semantics,
            stream.schema_id()
        ));
    }
    if !is_hex64(&series.lake_schema_sha256)
        || !is_hex64(&series.content_root)
        || series.publish_lag_us < 0
        || !has_text(&series.publish_lag_evidence)
    {
        return Err(
            "lake_schema_sha256/content_root (64 hex), publish_lag_us >= 0, publish_lag_evidence are required"
                .to_string(),
        );
    }
    for file in &series.files {
        validate_file(manifest, series, stream, file)
            .map_err(|reason| format!("file {:?}: {reason}", file.path))?;
    }
    if series
        .files
        .windows(2)
        .any(|pair| pair[0].path >= pair[1].path)
    {
        return Err("files are not unique in path order".to_string());
    }
    validate_series_totals(series)?;
    validate_sources_and_jobs(manifest, series)
}

fn validate_file(
    manifest: &LakeManifest,
    series: &SeriesEntry,
    stream: LakeStream,
    file: &FileEntry,
) -> Result<(), String> {
    let parsed = PartPath::parse(&file.path)?;
    if parsed.venue != manifest.venue
        || parsed.symbol != series.symbol
        || parsed.stream != stream
        || parsed.partition.text() != file.partition
        || parsed.generation != file.generation
    {
        return Err(
            "path does not name the manifest venue, series, partition and generation".to_string(),
        );
    }
    if !(1..=manifest.generation).contains(&file.generation) {
        return Err(format!(
            "generation {} is after the manifest generation",
            file.generation
        ));
    }
    if file.rows < 1 || file.bytes < 1 || !is_hex64(&file.sha256) || !is_hex64(&file.content_hash) {
        return Err(
            "rows >= 1, bytes >= 1 and 64-hex sha256/content_hash are required".to_string(),
        );
    }
    let partition = MonthPartition::parse(&file.partition).ok_or("partition shape")?;
    let (start, end) = (
        partition.start_us().map_err(|e| e.to_string())?,
        partition.end_us().map_err(|e| e.to_string())?,
    );
    let times_ok = start <= file.min_open_time_us
        && file.min_open_time_us <= file.max_open_time_us
        && file.max_open_time_us < end;
    let revisions_ok = 0 <= file.min_revision
        && file.min_revision <= file.max_revision
        && file.max_revision <= i64::from(i32::MAX);
    if !times_ok || !revisions_ok {
        return Err(
            "open_time range must lie in its month partition and revisions in 0..=i32::MAX"
                .to_string(),
        );
    }
    Ok(())
}

fn validate_series_totals(series: &SeriesEntry) -> Result<(), String> {
    let rows: i64 = series.files.iter().map(|f| f.rows).sum();
    let min = series.files.iter().map(|f| f.min_open_time_us).min();
    let max = series.files.iter().map(|f| f.max_open_time_us).max();
    if series.rows != rows || series.min_open_time_us != min || series.max_open_time_us != max {
        return Err(format!(
            "rows/min/max {}/{:?}/{:?} differ from the files {rows}/{min:?}/{max:?}",
            series.rows, series.min_open_time_us, series.max_open_time_us
        ));
    }
    if series.day_count < 0 || (series.files.is_empty() && series.day_count != 0) {
        return Err(format!("day_count {} is impossible", series.day_count));
    }
    Ok(())
}

fn validate_sources_and_jobs(manifest: &LakeManifest, series: &SeriesEntry) -> Result<(), String> {
    for (index, job) in series.jobs.iter().enumerate() {
        let duplicate = series.jobs[..index].iter().any(|j| j.job_id == job.job_id);
        let ordered = index == 0 || series.jobs[index - 1].generation <= job.generation;
        if duplicate
            || !ordered
            || !(1..=manifest.generation).contains(&job.generation)
            || job.rows_added < 0
            || job.rows_already_present < 0
            || job.window.t0_us >= job.window.t1_us
            || !is_hex64(&job.staged_digest)
        {
            return Err(format!(
                "job {:?} is duplicated, out of order or invalid",
                job.job_id
            ));
        }
    }
    for source in &series.sources {
        if !is_hex64(&source.sha256)
            || source.bytes < 0
            || source.retrieved_at_us < 0
            || !has_text(&source.uri)
            || !has_text(&source.source_revision)
            || series.find_job(&source.job_id).is_none()
        {
            return Err(format!(
                "source {:?} is invalid or names no job",
                source.uri
            ));
        }
    }
    let ordered = series.sources.windows(2).all(|pair| {
        (pair[0].uri.as_str(), pair[0].job_id.as_str())
            < (pair[1].uri.as_str(), pair[1].job_id.as_str())
    });
    if !ordered {
        return Err("sources are not unique in (uri, job_id) order".to_string());
    }
    Ok(())
}
