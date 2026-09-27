//! Staging job `crypto.v3.lake.staging_job.v1` (`rust/crypto-domain/schemas/lake/staging_job.v1.json`):
//! `data/lake/_staging/<job_id>/job.json` next to the Arrow IPC stream files it lists. Python writes
//! nothing else there; this writer adds only its in-flight directory `.inflight/`.
//!
//! [`load_staging_job`] validates every field of `job.json` and the directory listing without
//! reading the data files; `super::staged_rows::StagedFileReader` then streams one file (sha256 hashed while read,
//! end-of-stream marker required exactly at the end of the file, schema = the lake schema), and
//! `super::staged_rows::StagedRowCheck` applies the row rules shared by every stream (the value rules are
//! `LakeRow::validate_values`).
//!
//! **Live capture jobs** (`available_at_rule = RECEIVED_AT`, written by
//! [`super::live_staging::write_live_staging_job`]): rows carry `available_at = received_at`
//! (ARCHITECTURE.md §5-3 live) instead of the publish-lag formula, `publish_lag_us` is 0 with the
//! fixed evidence [`LIVE_CAPTURE_EVIDENCE`], and the only source is the capture itself:
//! `uri = capture:<venue>/<stream>`, `sha256` = the job's `staged_digest` (raw live frames are not
//! persisted, §3-4 N7 · R9 raw = event slices only). A job without the field is a historical job
//! (`PUBLISH_LAG`), exactly as before.
//!
//! **Live `available_at` rule (exact):** the producer sets `available_at` = the receipt instant of
//! the input that completed the row (the frame that closed the minute, or the official row), or
//! the evaluation instant that released it at close + grace — never earlier than the input that
//! completed it; if the local receipt clock reads before the close, the close is used (later =
//! conservative). The ingest enforces `open_time + interval_us <= available_at <= created_at_us`
//! for every row (a row cannot claim availability after the job was written) and, for the sample
//! streams, `sample_time <= available_at`. The receipt instant itself is not re-derivable from the
//! job (raw frames are not stored), so the lower bound beyond the close rests on the producer
//! (`crypto_runtime::live::rollup` · `live::recorder::samples`); a per-row copy of it would be the
//! same producer's value, so none is carried.
use std::fs;
use std::path::{Path, PathBuf};

use crypto_domain::canonical::encode_hex;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::{EpochUnit, LabelSemantics};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use super::error::LakeError;
use super::manifest::{has_text, is_hex64};
use super::paths::{INFLIGHT_DIR, JOB_FILE};
use super::schema::{EmptyIntervalSemantics, LakeSchema, LakeStream, load_lake_schema, venue_name};

pub const STAGING_JOB_SCHEMA: &str = "crypto.v3.lake.staging_job.v1";
/// `publish_lag_evidence` of every live capture job.
pub const LIVE_CAPTURE_EVIDENCE: &str =
    "live capture: available_at = received_at (ARCHITECTURE.md §5-3), no publish lag";
/// `sources[].uri` prefix of a live capture job's single source (`capture:<venue>/<stream>`).
pub const CAPTURE_URI_PREFIX: &str = "capture:";

/// How `available_at` of a job's rows is defined (staging_job.v1.json `available_at_rule`).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AvailableAtRule {
    /// Historical archive: `open_time + interval_us + publish_lag_us` for every row.
    #[default]
    PublishLag,
    /// Live capture: the receipt instant; only `available_at >= open_time + interval_us` holds.
    ReceivedAt,
}

impl AvailableAtRule {
    pub fn is_publish_lag(&self) -> bool {
        *self == AvailableAtRule::PublishLag
    }
}
/// `sources[].uri` of a remote object: a public archive object of data.binance.vision only
/// (staging_job.v1.json `sources.uri`); never an account, order or signed endpoint.
pub const PUBLIC_ARCHIVE_URL_PREFIX: &str = "https://data.binance.vision/";
/// Hex digits of the source digest in `job_id` (staging_job.v1.json `job_id`).
const JOB_ID_DIGEST_HEX: usize = 16;
/// Staged file name `part-NNNNNN.arrows` (staging_job.v1.json `files.path`).
const STAGED_FILE_PREFIX: &str = "part-";
const STAGED_FILE_SUFFIX: &str = ".arrows";
const STAGED_FILE_DIGITS: usize = 6;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StagingJob {
    pub schema: String,
    pub job_id: String,
    pub created_at_us: i64,
    pub producer: String,
    pub venue: Venue,
    pub symbol: Symbol,
    pub stream: String,
    pub lake_schema: String,
    pub lake_schema_sha256: String,
    pub source_time_unit: EpochUnit,
    pub label_semantics: LabelSemantics,
    pub empty_interval_semantics: EmptyIntervalSemantics,
    pub publish_lag_us: i64,
    pub publish_lag_evidence: String,
    /// Absent = [`AvailableAtRule::PublishLag`] (every Python job).
    #[serde(default, skip_serializing_if = "AvailableAtRule::is_publish_lag")]
    pub available_at_rule: AvailableAtRule,
    pub window: StagingWindow,
    pub sources: Vec<StagingSource>,
    pub files: Vec<StagingFile>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StagingWindow {
    pub t0_us: i64,
    pub t1_us: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StagingSource {
    pub uri: String,
    pub sha256: String,
    pub bytes: i64,
    pub source_revision: String,
    pub retrieved_at_us: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StagingFile {
    pub path: String,
    pub rows: i64,
    pub bytes: i64,
    pub sha256: String,
    pub min_open_time_us: i64,
    pub max_open_time_us: i64,
}

/// A staging job whose `job.json` and directory listing passed validation.
#[derive(Debug, Clone)]
pub struct StagedJob {
    pub dir: PathBuf,
    pub job: StagingJob,
    pub stream: LakeStream,
    pub schema: LakeSchema,
}

impl StagedJob {
    /// Absolute path of listed file `file`.
    pub fn file_path(&self, file: &StagingFile) -> PathBuf {
        self.dir.join(&file.path)
    }

    /// StorageBudget planned write: the staged bytes (the Parquet parts are not larger).
    pub fn planned_write_bytes(&self) -> u64 {
        self.job
            .files
            .iter()
            .map(|file| u64::try_from(file.bytes).unwrap_or(u64::MAX))
            .fold(0, u64::saturating_add)
    }
}

/// `<venue>-<symbol>-<stream>-<first 16 hex of SHA-256 over the sorted source sha256 values joined
/// by "\n">` (staging_job.v1.json `job_id`).
pub fn compute_staging_job_id(
    venue: Venue,
    symbol: Symbol,
    stream: LakeStream,
    source_sha256: &[&str],
) -> String {
    let mut sorted = source_sha256.to_vec();
    sorted.sort();
    let digest = encode_hex(&Sha256::digest(sorted.join("\n").as_bytes()));
    format!(
        "{}-{}-{}-{}",
        venue_name(venue),
        symbol.code(),
        stream.name(),
        &digest[..JOB_ID_DIGEST_HEX]
    )
}

/// `staged_digest` of a job (manifest.v1.json `jobs[].staged_digest`): hex SHA-256 over the
/// `files[].sha256` values in listed order joined by "\n" — what the job's staging directory held
/// when it was applied.
pub fn compute_staged_digest(files: &[StagingFile]) -> String {
    let listed: Vec<&str> = files.iter().map(|file| file.sha256.as_str()).collect();
    encode_hex(&Sha256::digest(listed.join("\n").as_bytes()))
}

/// Reads and validates `job_dir/job.json` and the directory listing.
pub fn load_staging_job(job_dir: &Path) -> Result<StagedJob, LakeError> {
    let path = job_dir.join(JOB_FILE);
    let bytes = fs::read(&path).map_err(LakeError::io(&path))?;
    let job: StagingJob = serde_json::from_slice(&bytes).map_err(|e| LakeError::JobInvalid {
        path: path.clone(),
        field: "job.json".to_string(),
        reason: e.to_string(),
    })?;
    let stream = LakeStream::parse(&job.stream)?;
    let schema = load_lake_schema(stream)?;
    let invalid = |(field, reason): (&str, String)| LakeError::JobInvalid {
        path: path.clone(),
        field: field.to_string(),
        reason,
    };
    validate_job_identity(job_dir, &job, &schema, stream).map_err(invalid)?;
    match job.available_at_rule {
        AvailableAtRule::PublishLag => validate_job_sources(&job).map_err(invalid)?,
        AvailableAtRule::ReceivedAt => validate_capture_job(&job, stream).map_err(invalid)?,
    }
    validate_job_files(&job).map_err(invalid)?;
    validate_job_directory(job_dir, &job).map_err(invalid)?;
    Ok(StagedJob {
        dir: job_dir.to_path_buf(),
        job,
        stream,
        schema,
    })
}

type FieldResult = Result<(), (&'static str, String)>;

fn validate_job_identity(
    job_dir: &Path,
    job: &StagingJob,
    schema: &LakeSchema,
    stream: LakeStream,
) -> FieldResult {
    let refuse = |field: &'static str, reason: String| Err((field, reason));
    if job.schema != STAGING_JOB_SCHEMA {
        return refuse("schema", format!("is not {STAGING_JOB_SCHEMA}"));
    }
    let sources: Vec<&str> = job.sources.iter().map(|s| s.sha256.as_str()).collect();
    let expected_id = compute_staging_job_id(job.venue, job.symbol, stream, &sources);
    if job.job_id != expected_id {
        return refuse("job_id", format!("{:?} is not {expected_id:?}", job.job_id));
    }
    if job_dir.file_name().and_then(|name| name.to_str()) != Some(job.job_id.as_str()) {
        return refuse(
            "job_id",
            format!("differs from the directory name of {}", job_dir.display()),
        );
    }
    if job.lake_schema != stream.schema_id() || job.lake_schema_sha256 != schema.sha256 {
        return refuse(
            "lake_schema_sha256",
            format!(
                "{}/{} differ from the lake schema {}/{} this writer validates against",
                job.lake_schema,
                job.lake_schema_sha256,
                stream.schema_id(),
                schema.sha256
            ),
        );
    }
    if schema.empty_interval.get(&job.venue) != Some(&job.empty_interval_semantics) {
        return refuse(
            "empty_interval_semantics",
            format!(
                "{:?} for venue {} differs from the lake schema ({:?})",
                job.empty_interval_semantics,
                venue_name(job.venue),
                schema.empty_interval.get(&job.venue)
            ),
        );
    }
    validate_job_scalars(job)
}

fn validate_job_scalars(job: &StagingJob) -> FieldResult {
    if job.label_semantics != LabelSemantics::Start {
        return Err(("label_semantics", "must be START".to_string()));
    }
    if job.created_at_us < 0 || !has_text(&job.producer) {
        return Err((
            "producer",
            "created_at_us >= 0 and a producer are required".to_string(),
        ));
    }
    if job.publish_lag_us < 0 || !has_text(&job.publish_lag_evidence) {
        return Err((
            "publish_lag_us",
            "publish_lag_us >= 0 and publish_lag_evidence are required".to_string(),
        ));
    }
    if job.window.t0_us >= job.window.t1_us {
        return Err((
            "window",
            format!("[{}, {}) is empty", job.window.t0_us, job.window.t1_us),
        ));
    }
    Ok(())
}

/// Live capture job: publish lag 0 with [`LIVE_CAPTURE_EVIDENCE`], exactly one source
/// `capture:<venue>/<stream>` whose sha256 is the job's `staged_digest`.
fn validate_capture_job(job: &StagingJob, stream: LakeStream) -> FieldResult {
    if job.publish_lag_us != 0 || job.publish_lag_evidence != LIVE_CAPTURE_EVIDENCE {
        return Err((
            "publish_lag_us",
            format!(
                "a RECEIVED_AT job has publish_lag_us 0 and evidence {LIVE_CAPTURE_EVIDENCE:?}"
            ),
        ));
    }
    let uri = format!(
        "{CAPTURE_URI_PREFIX}{}/{}",
        venue_name(job.venue),
        stream.name()
    );
    let digest = compute_staged_digest(&job.files);
    match job.sources.as_slice() {
        [source]
            if source.uri == uri
                && source.sha256 == digest
                && source.bytes >= 0
                && source.retrieved_at_us >= 0
                && has_text(&source.source_revision) =>
        {
            Ok(())
        }
        _ => Err((
            "sources",
            format!(
                "a RECEIVED_AT job has exactly one source {uri:?} with sha256 = staged_digest {digest}, bytes >= 0, retrieved_at_us >= 0 and a source_revision"
            ),
        )),
    }
}

fn validate_job_sources(job: &StagingJob) -> FieldResult {
    if job.sources.is_empty() {
        return Err(("sources", "at least one source is required".to_string()));
    }
    for (index, source) in job.sources.iter().enumerate() {
        validate_source_uri(&source.uri).map_err(|reason| ("sources.uri", reason))?;
        if job.sources[..index].iter().any(|s| s.uri == source.uri) {
            return Err(("sources.uri", format!("{:?} is listed twice", source.uri)));
        }
        if !is_hex64(&source.sha256)
            || source.bytes < 0
            || source.retrieved_at_us < 0
            || !has_text(&source.source_revision)
        {
            return Err((
                "sources",
                format!(
                    "{:?}: sha256 (64 hex), bytes >= 0, retrieved_at_us >= 0 and source_revision are required",
                    source.uri
                ),
            ));
        }
    }
    Ok(())
}

/// A public archive URL (`https://data.binance.vision/…`, no query or fragment) or a
/// repository-relative path, optionally `<zip>!<member>`: no absolute or drive path, no `..`, no
/// backslash.
pub fn validate_source_uri(uri: &str) -> Result<(), String> {
    if uri.contains("://") {
        let is_public_object = uri
            .strip_prefix(PUBLIC_ARCHIVE_URL_PREFIX)
            .is_some_and(|object| !object.is_empty())
            && !uri.contains(['?', '#'])
            && !uri.chars().any(char::is_whitespace);
        if !is_public_object {
            return Err(format!(
                "{uri:?} is not a public archive object under {PUBLIC_ARCHIVE_URL_PREFIX}"
            ));
        }
        return Ok(());
    }
    let (path, member) = match uri.split_once('!') {
        Some((path, member)) => (path, Some(member)),
        None => (uri, None),
    };
    let is_relative = |text: &str| {
        !text.is_empty()
            && !text.contains(['\\', ':'])
            && text
                .split('/')
                .all(|segment| !segment.is_empty() && segment != "." && segment != "..")
    };
    if !is_relative(path) || member.is_some_and(|m| !is_relative(m)) {
        return Err(format!(
            "{uri:?} is neither a public archive URL nor a repository-relative path"
        ));
    }
    Ok(())
}

fn validate_job_files(job: &StagingJob) -> FieldResult {
    if job.files.is_empty() {
        return Err(("files", "at least one file is required".to_string()));
    }
    for (index, file) in job.files.iter().enumerate() {
        if !is_staged_file_name(&file.path) {
            return Err((
                "files.path",
                format!("{:?} is not part-NNNNNN.arrows", file.path),
            ));
        }
        let valid = file.rows >= 1
            && file.bytes >= 1
            && is_hex64(&file.sha256)
            && file.min_open_time_us <= file.max_open_time_us;
        if !valid {
            return Err((
                "files",
                format!(
                    "{}: rows >= 1, bytes >= 1, sha256 (64 hex), min <= max are required",
                    file.path
                ),
            ));
        }
        if let Some(previous) = index.checked_sub(1).and_then(|i| job.files.get(i))
            && previous.max_open_time_us >= file.min_open_time_us
        {
            return Err((
                "files",
                format!(
                    "{} overlaps or precedes {} in open_time (files must be in sort-key order)",
                    file.path, previous.path
                ),
            ));
        }
        if job.files[..index].iter().any(|f| f.path == file.path) {
            return Err(("files.path", format!("{} is listed twice", file.path)));
        }
    }
    Ok(())
}

fn is_staged_file_name(name: &str) -> bool {
    name.strip_prefix(STAGED_FILE_PREFIX)
        .and_then(|rest| rest.strip_suffix(STAGED_FILE_SUFFIX))
        .is_some_and(|digits| {
            digits.len() == STAGED_FILE_DIGITS && digits.bytes().all(|b| b.is_ascii_digit())
        })
}

/// The directory holds exactly `job.json`, the listed files (regular files) and optionally this
/// writer's `.inflight/` directory; anything else refuses the job (an unlisted staged file would be
/// silently dropped rows).
fn validate_job_directory(job_dir: &Path, job: &StagingJob) -> FieldResult {
    let entries = fs::read_dir(job_dir).map_err(|e| ("directory", e.to_string()))?;
    let mut seen = Vec::new();
    for entry in entries {
        let entry = entry.map_err(|e| ("directory", e.to_string()))?;
        let name = entry.file_name().to_string_lossy().into_owned();
        let kind = entry
            .file_type()
            .map_err(|e| ("directory", e.to_string()))?;
        let allowed = (name == JOB_FILE && kind.is_file())
            || (name == INFLIGHT_DIR && kind.is_dir())
            || (kind.is_file() && job.files.iter().any(|f| f.path == name));
        if !allowed {
            return Err((
                "directory",
                format!("unexpected entry {name:?} in the job directory"),
            ));
        }
        seen.push(name);
    }
    match job.files.iter().find(|f| !seen.contains(&f.path)) {
        Some(missing) => Err(("files", format!("{} is missing", missing.path))),
        None => Ok(()),
    }
}
