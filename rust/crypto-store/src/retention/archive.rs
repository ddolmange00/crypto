//! Archive steps ②~⑥ of the automatic compression pipeline (ARCHITECTURE.md §3-6).
//! [`super::job::execute_archive_job`] composes them in this order under the single-writer lock;
//! the steps that write are crate-private, so no public path writes without that lock:
//!
//! 1. [`compute_seal`] — source files (Arrow IPC streams `.arrows` in sort-key order, §3-9 LG3:
//!    Python writes staging IPC only), each ending with its end-of-stream marker exactly at the
//!    end of the file → per-file bytes/sha256, row count, logical hash, `input_gen`.
//! 2. [`build_job_entry`] + StorageBudget preflight + `update_manifest_job` — write-ahead
//!    reservation (`staged`) of `part_gen` and `dst_path` in the manifest.
//! 3. `create_staged_copy` — Parquet + ZSTD(level 9) in `archive_root/_staging/<job_id>/`,
//!    file key-value metadata (schema_version, logical_hash, retention_class, policy_id,
//!    row_count, sources, job_id, row_encoding), sha256 hashed while writing. Crypto-store is the
//!    only Parquet writer.
//! 4. `apply_promotion` — atomic rename to `archive_root/<CLASS>/<store>/<partition>/part-<gen>.parquet`.
//! 5. [`validate_archive_copy`] — re-read the copy: rows, logical hash (values and schema) and file
//!    sha256 equal to the seal and to the hash taken while writing.
//! 6. `execute_source_removal` — unlink the requested sources only, after the 3-way match, the
//!    reader grace and a rule that allows it ([`SourceRemovalRule`] of the class, or
//!    [`SourceRole::StagingExport`]).
//!
//! Deletion is confined to `archive_root` (own and orphan staging directories, the manifest temp
//! file, a copy that failed verification, staging exports) plus the request's own source files in
//! step 6.
use std::ffi::OsStr;
use std::fs::File;
use std::io::{BufReader, BufWriter, Read, Write};
use std::path::{Component, Path, PathBuf};
use std::sync::Arc;

use arrow::datatypes::SchemaRef;
use arrow::ipc::reader::StreamReader;
use crypto_domain::canonical::{
    ARCHIVE_ROW_ENCODING_VERSION, encode_canonical, encode_hex, tagged_hash,
};
use parquet::arrow::ArrowWriter;
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use parquet::basic::{Compression, ZstdLevel};
use parquet::file::metadata::KeyValue;
use parquet::file::properties::WriterProperties;
use serde::{Deserialize, Serialize};
use serde_json::json;

use super::durable::{
    HashingReader, HashingWriter, compute_file_sha256, create_dir_all, remove_dir_inside,
    sync_parent_dir, write_file_atomic,
};
use super::error::RetentionError;
use super::manifest::{ArchiveJobEntry, ArchiveManifest, JobState, MANIFEST_DIR, SourceRecord};
use super::policy::{Preflight, RetentionClass, SourceRemovalRule, SourceRole};
use super::rows::LogicalHasher;

/// Archive-tier ZSTD level (ARCHITECTURE.md §3-6 ③).
/// Source: https://github.com/facebook/zstd/blob/dev/README.md — decompression speed holds at every
/// level; a copy is written once, read many times (pyarrow 25, 10M rows: 3 → 9 = −0.13% size).
/// Internal bridge to the original worker's pressure, cancellation and actual I/O accounting.
/// Public generic APIs delegate with no bridge and retain their existing behavior.
pub(crate) trait ArchiveControl: Sync {
    fn checkpoint(&self, stage: ArchiveStage) -> Result<(), RetentionError>;
    /// Called under the existing archive-root writer lock, before any mutation.
    fn reserve(&self) -> Result<(), RetentionError> {
        Ok(())
    }
    fn read(&self, bytes: u64, source: bool) -> std::io::Result<()>;
    fn write(&self, bytes: u64) -> std::io::Result<()>;
    /// Only a native owner with a previously published immutable-source certificate may
    /// authenticate EOF without EOS. Generic staging/export callers retain strict EOS.
    fn authenticates_closed_source(&self, _path: &Path, _bytes: u64, _sha256: &str) -> bool {
        false
    }
}
#[derive(Clone, Copy)]
pub(crate) enum ArchiveStage {
    InspectOrigin,
    CopyBatch,
    VerifyBatch,
    Publish,
}
struct ArchiveRead<'a, R> {
    inner: R,
    control: Option<&'a dyn ArchiveControl>,
    source: bool,
    stage: ArchiveStage,
}
impl<R: Read> Read for ArchiveRead<'_, R> {
    fn read(&mut self, bytes: &mut [u8]) -> std::io::Result<usize> {
        if let Some(control) = self.control {
            control
                .checkpoint(self.stage)
                .map_err(std::io::Error::other)?;
        }
        let n = self.inner.read(bytes)?;
        if let Some(control) = self.control {
            control.read(n as u64, self.source)?;
        }
        Ok(n)
    }
}
pub const ARCHIVE_ZSTD_LEVEL: i32 = 9;
pub const JOB_ID_TAG: &str = "crypto.v3.archive.job.v1";
/// The existing archive job identity is the first 32 hexadecimal characters of its digest.
pub const JOB_ID_HEX_LEN: usize = 32;
pub const INPUT_GEN_TAG: &str = "crypto.v3.archive.input_gen.v1";
pub const STAGING_DIR: &str = "_staging";
const JOB_KIND_ARCHIVE: &str = "archive";
pub(crate) const STAGING_MARKER: &str = ".archive_job.json";
const STAGED_FILE: &str = "part.parquet";

/// Explicit finite bounds for one copy and its owner manifest. They never authorize
/// source removal or shorten a native evidence prefix.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ArchiveBounds {
    pub max_manifest_bytes: u64,
    pub max_jobs: usize,
    pub max_sources: usize,
    pub max_source_bytes: u64,
    pub max_rows: u64,
    pub max_copy_bytes: u64,
    pub read_batch_rows: usize,
}

impl ArchiveBounds {
    pub fn validate(&self) -> Result<(), RetentionError> {
        if self.max_manifest_bytes == 0
            || self.max_manifest_bytes == u64::MAX
            || self.max_jobs == 0
            || self.max_sources == 0
            || self.read_batch_rows == 0
            || self.max_source_bytes == 0
            || self.max_source_bytes > i64::MAX as u64
            || self.max_rows == 0
            || self.max_rows > i64::MAX as u64
            || self.max_copy_bytes == 0
            || self.max_copy_bytes > i64::MAX as u64
        {
            return Err(RetentionError::InvalidRequest(
                "archive owner bounds must be positive and finite".into(),
            ));
        }
        Ok(())
    }
}

/// One archive job request.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ArchiveRequest {
    /// Absolute archive root (`data/archive` in production).
    pub archive_root: PathBuf,
    /// Store name, `[A-Za-z0-9_-]+` (`source_availability`, `tape` …).
    pub store: String,
    /// Relative `/`-separated partition, segments `[A-Za-z0-9_=.-]+` not ending in `.`
    /// (`year=2026/month=09`). Partitions are compared ASCII case-insensitively
    /// ([`is_same_partition`]).
    pub partition: String,
    /// Class of the archive copy (its `<CLASS>` directory); decides when an original is unlinked.
    pub class: RetentionClass,
    /// [`SourceRole::StagingExport`] = the sources are re-exportable copies inside the archive
    /// root: unlinked after the 3-way match and the grace whatever the class.
    pub source_role: SourceRole,
    /// Policy row identifier recorded in manifest, Parquet metadata and `RetentionApplied`.
    pub policy_id: String,
    pub schema_version: String,
    /// Absolute paths of Arrow IPC stream files. Contract: the caller lists them in sort-key
    /// order; the partition content is their concatenation in exactly this order (the store
    /// never reorders them, and the order is part of the logical hash). A path listed twice is
    /// rejected.
    pub sources: Vec<PathBuf>,
    /// Reader-protection grace between verification and source removal, > 0
    /// ([`super::removal::DEFAULT_SOURCE_REMOVAL_GRACE_MS`] in production).
    pub source_removal_grace_ms: i64,
    /// StorageBudget preflight values of the storage policy (`[preflight]`).
    pub preflight: Preflight,
}

/// Output of step 1.
#[derive(Debug, Clone)]
pub struct SealRecord {
    pub sources: Vec<SourceRecord>,
    pub schema: SchemaRef,
    pub row_count: u64,
    pub logical_hash: String,
    /// Hex `tagged_hash(INPUT_GEN_TAG, sha256(source_1) ‖ … ‖ sha256(source_n))` (raw digests).
    pub input_gen: String,
}

/// Output of step 3.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StagedCopy {
    pub path: PathBuf,
    pub bytes: u64,
    pub sha256: String,
}

/// What a verified copy must reproduce.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CopyExpectation {
    pub row_count: u64,
    pub logical_hash: String,
    pub sha256: String,
}

/// Result of step 5. `read_error` is set when the copy could not be read at all.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct VerifyReport {
    pub rows_equal: bool,
    pub logical_hash_equal: bool,
    pub sha256_equal: bool,
    pub read_error: Option<String>,
}

impl VerifyReport {
    pub fn is_match(&self) -> bool {
        self.rows_equal && self.logical_hash_equal && self.sha256_equal
    }
}

/// Structural checks of a request: names cannot escape the archive root, sources are UTF-8 paths
/// without duplicates (order is kept as given) that pass `validate_source_path` (absolute, never
/// in the archive layout, staging exports in their shape) — the rule every manifest entry is
/// loaded with, so a valid request never records an entry the loader refuses — the class is
/// archivable, the reader grace is positive.
pub fn validate_archive_request(request: &ArchiveRequest) -> Result<(), RetentionError> {
    let invalid = |reason: String| Err(RetentionError::InvalidRequest(reason));
    if !request.archive_root.is_absolute() {
        return invalid(format!(
            "archive root {} is not absolute",
            request.archive_root.display()
        ));
    }
    if !is_name(&request.store, false) {
        return invalid(format!("store {:?} is not [A-Za-z0-9_-]+", request.store));
    }
    if !is_partition(&request.partition) {
        return invalid(format!(
            "partition {:?} has an invalid segment",
            request.partition
        ));
    }
    if request.policy_id.trim().is_empty() || request.schema_version.trim().is_empty() {
        return invalid("policy_id and schema_version are required".to_string());
    }
    if request.class.source_removal_rule() == SourceRemovalRule::NotArchivable {
        return invalid(format!(
            "{} is not an archive target",
            request.class.as_str()
        ));
    }
    if request.source_removal_grace_ms <= 0 {
        return invalid(format!(
            "source_removal_grace_ms {} must be positive",
            request.source_removal_grace_ms
        ));
    }
    if request.sources.is_empty() {
        return invalid("no source files".to_string());
    }
    for (index, source) in request.sources.iter().enumerate() {
        let text = path_text(source)?;
        validate_source_path(&request.archive_root, request.source_role, source)
            .map_err(RetentionError::InvalidRequest)?;
        // Path equality compares components, so `C:\x\a` and `C:/x/a` are the same source.
        if request.sources[..index]
            .iter()
            .any(|earlier| earlier == source)
        {
            return invalid(format!("source {text} is listed twice"));
        }
    }
    Ok(())
}

/// Where a job source may lie, for every request and every manifest entry (checked at load and
/// again before an unlink): an absolute path; with `.` and `..` resolved lexically, never the
/// archive root itself or inside its layout ([`is_in_archive_layout`]); for
/// [`SourceRole::StagingExport`] a staging export ([`is_staging_export_path`]). Lexical: links
/// and other spellings of a path (`\\?\`, UNC shares, short names) are not resolved — that a
/// source belongs to its policy row's locations is the caller's allow-list (crypto-runtime
/// `validate_source_locations`, before a seal and for every due removal).
pub(crate) fn validate_source_path(
    archive_root: &Path,
    role: SourceRole,
    path: &Path,
) -> Result<(), String> {
    if !path.is_absolute() {
        return Err(format!("source {} is not absolute", path.display()));
    }
    if role == SourceRole::StagingExport && !is_staging_export_path(archive_root, path) {
        return Err(format!(
            "staging export {} is not inside archive root {} outside its layout",
            path.display(),
            archive_root.display()
        ));
    }
    if is_in_archive_layout(archive_root, path) {
        return Err(format!(
            "source {} lies in the layout of archive root {} (the root, a file directly in it, {STAGING_DIR}/, {MANIFEST_DIR}/ or a class directory)",
            path.display(),
            archive_root.display()
        ));
    }
    Ok(())
}

/// `path` is `archive_root` or lies in the archive's own layout: a file directly in the root (the
/// retention log, the writer lock) or anything under `_staging/`, `_manifest/` or a `<CLASS>/`
/// directory. `.` and `..` are resolved lexically first (as Windows resolves a path before the
/// file system sees it), and components compare ASCII case-insensitively (Windows and default
/// macOS volumes resolve `Archive\_Manifest` to `archive\_manifest`).
fn is_in_archive_layout(archive_root: &Path, path: &Path) -> bool {
    let root = build_lexical_components(archive_root);
    let target = build_lexical_components(path);
    let Some(below_root) = target.get(root.len()..) else {
        return false;
    };
    let inside = root
        .iter()
        .zip(&target)
        .all(|(a, b)| a.as_os_str().eq_ignore_ascii_case(b.as_os_str()));
    inside
        && match below_root {
            [] | [_] => true,
            [first, ..] => is_reserved_layout_name(first.as_os_str()),
        }
}

/// Components of `path` with `.` dropped and each `..` removing the normal component before it
/// (never a root or prefix).
fn build_lexical_components(path: &Path) -> Vec<Component<'_>> {
    let mut components = Vec::new();
    for component in path.components() {
        match component {
            Component::CurDir => {}
            Component::ParentDir => {
                if matches!(components.last(), Some(Component::Normal(_))) {
                    components.pop();
                }
            }
            other => components.push(other),
        }
    }
    components
}

/// A top-level name of the archive layout: `_staging`, `_manifest` or a class directory (ASCII
/// case-insensitive).
fn is_reserved_layout_name(name: &OsStr) -> bool {
    [STAGING_DIR, MANIFEST_DIR]
        .into_iter()
        .chain(RetentionClass::ALL.iter().map(|class| class.as_str()))
        .any(|reserved| name.eq_ignore_ascii_case(reserved))
}

/// A partition: `/`-separated [`is_name`] segments with the partition characters.
pub(crate) fn is_partition(text: &str) -> bool {
    text.split('/').all(|segment| is_name(segment, true))
}

/// The only `dst_path` of a job: `<CLASS>/<store>/<partition>/part-<part_gen>.parquet`, relative
/// to the archive root, `/`-separated.
pub(crate) fn build_dst_path(
    class: RetentionClass,
    store: &str,
    partition: &str,
    part_gen: i64,
) -> String {
    format!(
        "{}/{store}/{partition}/part-{part_gen}.parquet",
        class.as_str()
    )
}

/// A store name or partition segment: `[A-Za-z0-9_-]` (plus `=` and `.` in partitions), never `.`
/// or `..`, never ending in `.` (Windows strips a trailing dot: `day=01.` is `day=01`).
pub(crate) fn is_name(text: &str, allow_partition_chars: bool) -> bool {
    !text.is_empty()
        && text != "."
        && text != ".."
        && !text.ends_with('.')
        && text.chars().all(|c| {
            c.is_ascii_alphanumeric()
                || c == '_'
                || c == '-'
                || (allow_partition_chars && (c == '=' || c == '.'))
        })
}

/// Partitions compare ASCII case-insensitively: Windows (and default macOS) volumes resolve
/// `Day=01` and `day=01` to one directory, and the decision must not depend on the host.
pub fn is_same_partition(a: &str, b: &str) -> bool {
    a.eq_ignore_ascii_case(b)
}

/// A staging export (ARCHITECTURE.md §3-2 rows x·y) lies strictly inside `archive_root`, at least
/// one directory deep, and outside the archive's own layout: not under `_staging/`, `_manifest/`
/// or a `<CLASS>/` directory (names compared ASCII case-insensitively), no `..`. Only such files
/// are unlinked whatever the class. Lexical check: links are not resolved.
pub fn is_staging_export_path(archive_root: &Path, path: &Path) -> bool {
    let Ok(relative) = path.strip_prefix(archive_root) else {
        return false;
    };
    let mut components = relative.components();
    let Some(Component::Normal(first)) = components.next() else {
        return false;
    };
    let rest: Vec<Component<'_>> = components.collect();
    !is_reserved_layout_name(first)
        && !rest.is_empty()
        && rest
            .iter()
            .all(|component| matches!(component, Component::Normal(_)))
}

pub(crate) fn path_text(path: &Path) -> Result<String, RetentionError> {
    path.to_str().map(str::to_string).ok_or_else(|| {
        RetentionError::InvalidRequest(format!("path {} is not UTF-8", path.display()))
    })
}

/// Step 1: one read pass per source (Arrow IPC stream) → sha256, bytes, rows, logical hash.
/// Every source must carry exactly the first source's schema, and the stream must end with its
/// end-of-stream marker (`0xFFFFFFFF 0x00000000`, or the legacy `0x00000000`) exactly at the end
/// of the file. Bytes after the marker (a second stream appended to the same file, a stray tail)
/// are [`RetentionError::TrailingBytesAfterStream`]; a stream that runs into the end of the file
/// instead — cut before the marker, or followed by 1~3 stray bytes, which arrow-ipc reads as a
/// clean end — is [`RetentionError::MissingEndOfStream`]. Neither is ever silently hashed.
pub fn compute_seal(sources: &[PathBuf]) -> Result<SealRecord, RetentionError> {
    compute_seal_checked(sources, None, None)
}

pub fn compute_seal_bounded(
    sources: &[PathBuf],
    bounds: &ArchiveBounds,
) -> Result<SealRecord, RetentionError> {
    compute_seal_controlled(sources, bounds, None)
}
pub(crate) fn compute_seal_controlled(
    sources: &[PathBuf],
    bounds: &ArchiveBounds,
    control: Option<&dyn ArchiveControl>,
) -> Result<SealRecord, RetentionError> {
    bounds.validate()?;
    if sources.is_empty() || sources.len() > bounds.max_sources {
        return Err(RetentionError::InvalidRequest(
            "archive source count exceeds its bound".into(),
        ));
    }
    let bytes = sources.iter().try_fold(0_u64, |n, p| {
        let b = std::fs::metadata(p).map_err(RetentionError::io(p))?.len();
        n.checked_add(b)
            .ok_or_else(|| RetentionError::InvalidRequest("archive source bytes overflow".into()))
    })?;
    if bytes > bounds.max_source_bytes {
        return Err(RetentionError::InvalidRequest(
            "archive source bytes exceed their bound".into(),
        ));
    }
    compute_seal_checked(sources, Some(bounds), control)
}

fn compute_seal_checked(
    sources: &[PathBuf],
    bounds: Option<&ArchiveBounds>,
    control: Option<&dyn ArchiveControl>,
) -> Result<SealRecord, RetentionError> {
    let mut records = Vec::with_capacity(sources.len());
    let mut schema: Option<SchemaRef> = None;
    let mut hasher: Option<LogicalHasher> = None;
    let mut digests = Vec::with_capacity(sources.len() * 32);
    let mut decoded_rows = 0_u64;
    for source in sources {
        let file = File::open(source).map_err(RetentionError::io(source))?;
        let expected_bytes = file.metadata().map_err(RetentionError::io(source))?.len();
        let read_limit = if bounds.is_some() {
            expected_bytes.checked_add(1).ok_or_else(|| {
                RetentionError::InvalidRequest("archive source byte bound overflows".into())
            })?
        } else {
            u64::MAX
        };
        let input = EndOfFileProbe::new(HashingReader::new(BufReader::new(ArchiveRead {
            inner: file.take(read_limit),
            control,
            source: true,
            stage: ArchiveStage::InspectOrigin,
        })));
        let mut reader = StreamReader::try_new(input, None)?;
        let source_schema = reader.schema();
        match &schema {
            Some(first) if *first != source_schema => {
                return Err(RetentionError::SchemaMismatch {
                    path: source.clone(),
                });
            }
            Some(_) => {}
            None => {
                hasher = Some(LogicalHasher::try_new(&source_schema)?);
                schema = Some(source_schema);
            }
        }
        let Some(rows) = hasher.as_mut() else {
            return Err(RetentionError::InvalidRequest("no schema".to_string()));
        };
        let mut complete_bytes = reader.get_ref().inner.bytes_read();
        while let Some(batch) = reader.next() {
            let batch = batch?;
            decoded_rows = decoded_rows
                .checked_add(batch.num_rows() as u64)
                .ok_or_else(|| {
                    RetentionError::InvalidRequest("archive row count overflows".into())
                })?;
            if bounds.is_some_and(|b| decoded_rows > b.max_rows) {
                return Err(RetentionError::InvalidRequest(
                    "archive source rows exceed their bound".into(),
                ));
            }
            rows.update_batch(&batch)?;
            complete_bytes = reader.get_ref().inner.bytes_read();
        }
        let input = reader.get_mut();
        let stream_bytes = input.inner.bytes_read();
        let ended_at_end_of_file = input.reached_end_of_file;
        let (digest, bytes) = input.inner.finish().map_err(RetentionError::io(source))?;
        if bounds.is_some() && bytes != expected_bytes {
            return Err(RetentionError::InvalidRequest(
                "archive source changed its bounded physical size".into(),
            ));
        }
        if bytes != stream_bytes {
            return Err(RetentionError::TrailingBytesAfterStream {
                path: source.clone(),
                stream_bytes,
                file_bytes: bytes,
            });
        }
        if ended_at_end_of_file
            && (stream_bytes != complete_bytes
                || !control.is_some_and(|c| {
                    c.authenticates_closed_source(source, bytes, &encode_hex(&digest))
                }))
        {
            return Err(RetentionError::MissingEndOfStream {
                path: source.clone(),
            });
        }
        digests.extend_from_slice(&digest);
        records.push(SourceRecord {
            path: path_text(source)?,
            bytes: to_i64(bytes)?,
            sha256: encode_hex(&digest),
        });
    }
    let (Some(schema), Some(rows)) = (schema, hasher) else {
        return Err(RetentionError::InvalidRequest(
            "no source files".to_string(),
        ));
    };
    let (row_count, logical_hash) = rows.finalize();
    if bounds.is_some_and(|b| row_count == 0 || row_count > b.max_rows) {
        return Err(RetentionError::InvalidRequest(
            "archive source rows exceed their bound".into(),
        ));
    }
    Ok(SealRecord {
        sources: records,
        schema,
        row_count,
        logical_hash,
        input_gen: encode_hex(&tagged_hash(INPUT_GEN_TAG, &digests)),
    })
}

/// Read adapter between the Arrow IPC stream reader and the hashed source file: records whether
/// the stream reader ran into the end of the file. arrow-ipc stops right after an end-of-stream
/// marker without another read, but also accepts end of file where it expects the next message
/// length as a clean end; only that second case reaches the end of this adapter's input.
struct EndOfFileProbe<R> {
    inner: R,
    reached_end_of_file: bool,
}

impl<R> EndOfFileProbe<R> {
    fn new(inner: R) -> Self {
        Self {
            inner,
            reached_end_of_file: false,
        }
    }
}

impl<R: Read> Read for EndOfFileProbe<R> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let read = self.inner.read(buf)?;
        if read == 0 && !buf.is_empty() {
            self.reached_end_of_file = true;
        }
        Ok(read)
    }
}

/// `job_id` = first 32 hex of `tagged_hash(JOB_ID_TAG, canonical {input_gen, kind, partition, store})`.
pub fn compute_job_id(
    store: &str,
    partition: &str,
    input_gen: &str,
) -> Result<String, RetentionError> {
    let identity = json!({
        "kind": JOB_KIND_ARCHIVE,
        "store": store,
        "partition": partition,
        "input_gen": input_gen,
    });
    let hash = encode_hex(&tagged_hash(JOB_ID_TAG, &encode_canonical(&identity)?));
    Ok(hash[..JOB_ID_HEX_LEN].to_string())
}

/// Step 2 (plan): the `staged` entry of this job. A `staged`/`failed` entry keeps its reserved
/// `part_gen`/`dst_path` (retry); a new job takes the next store-wide `part_gen` and must not
/// find a file at its destination (a lost manifest is an error, never an overwrite). A source
/// already archived by another published job of the same partition is
/// [`RetentionError::PartitionOverlap`] (the same rows would be published twice).
pub fn build_job_entry(
    request: &ArchiveRequest,
    manifest: &ArchiveManifest,
    seal: &SealRecord,
    job_id: &str,
    now_ms: i64,
) -> Result<ArchiveJobEntry, RetentionError> {
    validate_no_partition_overlap(manifest, request, job_id, &seal.sources)?;
    let (part_gen, dst_path) = match manifest.find_job(job_id) {
        Some(existing) => {
            validate_same_job(existing, request, &seal.sources)?;
            if existing.state.is_published() {
                return Err(RetentionError::InvalidRequest(format!(
                    "job {job_id} is already {:?}",
                    existing.state
                )));
            }
            (existing.part_gen, existing.dst_path.clone())
        }
        None => {
            let part_gen = manifest.next_part_gen();
            let dst_path =
                build_dst_path(request.class, &request.store, &request.partition, part_gen);
            let dst = resolve_archive_path(&request.archive_root, &dst_path);
            if dst.try_exists().map_err(RetentionError::io(&dst))? {
                return Err(RetentionError::UnreservedDestination { path: dst });
            }
            (part_gen, dst_path)
        }
    };
    Ok(ArchiveJobEntry {
        job_id: job_id.to_string(),
        part_gen,
        state: JobState::Staged,
        partition: request.partition.clone(),
        class: request.class,
        source_role: request.source_role,
        policy_id: request.policy_id.clone(),
        schema_version: request.schema_version.clone(),
        sources: seal.sources.clone(),
        input_gen: seal.input_gen.clone(),
        row_count: to_i64(seal.row_count)?,
        logical_hash: seal.logical_hash.clone(),
        dst_path,
        dst_bytes: None,
        dst_sha256: None,
        staged_at_ms: now_ms,
        verified_at_ms: None,
        source_removed_at_ms: None,
        verify: None,
        failure: None,
    })
}

fn validate_no_partition_overlap(
    manifest: &ArchiveManifest,
    request: &ArchiveRequest,
    job_id: &str,
    sources: &[SourceRecord],
) -> Result<(), RetentionError> {
    let published = manifest.jobs.iter().filter(|job| {
        job.job_id != job_id
            && is_same_partition(&job.partition, &request.partition)
            && job.state.is_published()
    });
    for job in published {
        let overlap = sources.iter().find(|source| {
            job.sources
                .iter()
                .any(|archived| Path::new(&archived.path) == Path::new(&source.path))
        });
        if let Some(source) = overlap {
            return Err(RetentionError::PartitionOverlap {
                partition: request.partition.clone(),
                job_id: job.job_id.clone(),
                path: PathBuf::from(&source.path),
            });
        }
    }
    Ok(())
}

/// A located job must describe the same sources, class, source role and partition as the
/// request: removal only ever touches the request's files, and a class or role change is an
/// operator decision.
pub(crate) fn validate_same_job(
    entry: &ArchiveJobEntry,
    request: &ArchiveRequest,
    sources: &[SourceRecord],
) -> Result<(), RetentionError> {
    let same_paths = entry.sources.len() == sources.len()
        && entry
            .sources
            .iter()
            .zip(sources)
            .all(|(a, b)| a.path == b.path);
    if !same_paths
        || entry.class != request.class
        || entry.source_role != request.source_role
        || !is_same_partition(&entry.partition, &request.partition)
    {
        return Err(RetentionError::InvalidRequest(format!(
            "job {} was recorded for other sources/class/role/partition ({} {} {})",
            entry.job_id,
            entry.class.as_str(),
            entry.source_role.as_str(),
            entry.partition
        )));
    }
    Ok(())
}

/// Step 3: writes the Parquet copy into `archive_root/_staging/<job_id>/part.parquet`
/// (leftovers of an earlier attempt of the same job are removed first) and fsyncs it. The
/// returned sha256/bytes are hashed from the bytes as they are written, so step 5's re-read of
/// the promoted file is compared against an independent record, not against itself.
pub(crate) fn create_staged_copy(
    request: &ArchiveRequest,
    entry: &ArchiveJobEntry,
    seal: &SealRecord,
) -> Result<StagedCopy, RetentionError> {
    create_staged_copy_checked(request, entry, seal, None, None)
}

pub(crate) fn create_staged_copy_checked(
    request: &ArchiveRequest,
    entry: &ArchiveJobEntry,
    seal: &SealRecord,
    bounds: Option<&ArchiveBounds>,
    control: Option<&dyn ArchiveControl>,
) -> Result<StagedCopy, RetentionError> {
    let root = request.archive_root.as_path();
    let staging = staging_dir(root, &entry.job_id);
    remove_dir_inside(root, &staging)?;
    create_dir_all(&staging)?;
    let marker = json!({"job_id": entry.job_id, "created_at_ms": entry.staged_at_ms});
    write_file_atomic(&staging.join(STAGING_MARKER), &encode_canonical(&marker)?)?;

    let path = staging.join(STAGED_FILE);
    let file = File::create(&path).map_err(RetentionError::io(&path))?;
    let mut writer = ArrowWriter::try_new(
        BufWriter::new(HashingWriter::new(ArchiveOutput {
            file,
            remaining: bounds.map(|b| b.max_copy_bytes),
            control,
        })),
        Arc::clone(&seal.schema),
        Some(build_writer_properties(entry)?),
    )?;
    for source in &entry.sources {
        let source_path = PathBuf::from(&source.path);
        let file = File::open(&source_path).map_err(RetentionError::io(&source_path))?;
        let read_limit = if bounds.is_some() {
            u64::try_from(source.bytes)
                .ok()
                .and_then(|n| n.checked_add(1))
                .ok_or_else(|| {
                    RetentionError::InvalidRequest("archive source byte bound overflows".into())
                })?
        } else {
            u64::MAX
        };
        let reader = StreamReader::try_new(
            BufReader::new(ArchiveRead {
                inner: file.take(read_limit),
                control,
                source: true,
                stage: ArchiveStage::CopyBatch,
            }),
            None,
        )?;
        if reader.schema() != seal.schema {
            return Err(RetentionError::SchemaMismatch { path: source_path });
        }
        for batch in reader {
            writer.write(&batch?)?;
        }
    }
    let (file, digest, bytes) = writer
        .into_inner()?
        .into_inner()
        .map_err(|e| RetentionError::io(&path)(e.into_error()))?
        .finish();
    file.file.sync_all().map_err(RetentionError::io(&path))?;
    drop(file);
    Ok(StagedCopy {
        path,
        bytes,
        sha256: encode_hex(&digest),
    })
}

/// The same physical output writer is used by both APIs. The checked path rejects a write
/// before disk when it exceeds the owner limit, including the Parquet footer.
struct ArchiveOutput<'a> {
    file: File,
    remaining: Option<u64>,
    control: Option<&'a dyn ArchiveControl>,
}
impl Write for ArchiveOutput<'_> {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        // BufWriter may flush while a failed worker unwinds. Calling its control again
        // could panic twice and abort the resident before the supervisor can reap it.
        if std::thread::panicking() {
            return Err(std::io::Error::other(
                "archive output refused during unwinding",
            ));
        }
        if self.remaining.is_some_and(|n| bytes.len() as u64 > n) {
            return Err(std::io::Error::other("archive copy exceeds its byte bound"));
        }
        if let Some(control) = self.control {
            control
                .checkpoint(ArchiveStage::CopyBatch)
                .map_err(std::io::Error::other)?;
        }
        let written = self.file.write(bytes)?;
        if let Some(control) = self.control {
            control.write(written as u64)?;
        }
        if let Some(n) = &mut self.remaining {
            *n -= written as u64;
        }
        Ok(written)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.file.flush()
    }
}

fn build_writer_properties(entry: &ArchiveJobEntry) -> Result<WriterProperties, RetentionError> {
    let sources: Vec<&str> = entry.sources.iter().map(|s| s.path.as_str()).collect();
    let sources_json = String::from_utf8(encode_canonical(&json!(sources))?)
        .map_err(|e| RetentionError::InvalidRequest(e.to_string()))?;
    let metadata = [
        ("schema_version", entry.schema_version.clone()),
        ("logical_hash", entry.logical_hash.clone()),
        ("retention_class", entry.class.as_str().to_string()),
        ("policy_id", entry.policy_id.clone()),
        ("row_count", entry.row_count.to_string()),
        ("sources", sources_json),
        ("job_id", entry.job_id.clone()),
        ("row_encoding", ARCHIVE_ROW_ENCODING_VERSION.to_string()),
    ]
    .into_iter()
    .map(|(key, value)| KeyValue::new(key.to_string(), value))
    .collect();
    Ok(WriterProperties::builder()
        .set_compression(Compression::ZSTD(ZstdLevel::try_new(ARCHIVE_ZSTD_LEVEL)?))
        .set_key_value_metadata(Some(metadata))
        .build())
}

/// Step 4: atomic rename of the staged copy onto the reserved destination (replacing a copy
/// left by an interrupted attempt of the same job), then removal of the job's staging directory.
/// The entry's layout in `store` is checked again before the rename
/// ([`ArchiveJobEntry::validate_layout`]).
pub(crate) fn apply_promotion(
    archive_root: &Path,
    store: &str,
    entry: &ArchiveJobEntry,
    staged: &StagedCopy,
) -> Result<PathBuf, RetentionError> {
    entry.validate_layout(archive_root, store)?;
    let staging = staging_dir(archive_root, &entry.job_id);
    if !staged.path.starts_with(&staging) {
        return Err(RetentionError::InvalidRequest(format!(
            "staged copy {} is not in {}",
            staged.path.display(),
            staging.display()
        )));
    }
    let dst = resolve_archive_path(archive_root, &entry.dst_path);
    if let Some(parent) = dst.parent() {
        create_dir_all(parent)?;
    }
    std::fs::rename(&staged.path, &dst).map_err(RetentionError::io(&dst))?;
    sync_parent_dir(&dst)?;
    remove_dir_inside(archive_root, &staging)?;
    Ok(dst)
}

/// Step 5: re-reads the copy. Unreadable = mismatch with `read_error`, never a pass.
pub fn validate_archive_copy(path: &Path, expected: &CopyExpectation) -> VerifyReport {
    validate_archive_copy_checked(path, expected, None, None)
}

pub fn validate_archive_copy_bounded(
    path: &Path,
    expected: &CopyExpectation,
    bounds: &ArchiveBounds,
) -> VerifyReport {
    validate_archive_copy_checked(path, expected, Some(bounds), None)
}

pub(crate) fn validate_archive_copy_controlled(
    path: &Path,
    expected: &CopyExpectation,
    bounds: &ArchiveBounds,
    control: Option<&dyn ArchiveControl>,
) -> VerifyReport {
    validate_archive_copy_checked(path, expected, Some(bounds), control)
}
fn validate_archive_copy_checked(
    path: &Path,
    expected: &CopyExpectation,
    bounds: Option<&ArchiveBounds>,
    control: Option<&dyn ArchiveControl>,
) -> VerifyReport {
    let mut report = VerifyReport {
        rows_equal: false,
        logical_hash_equal: false,
        sha256_equal: false,
        read_error: None,
    };
    if let Some(bounds) = bounds {
        let admissible = bounds.validate().and_then(|_| {
            let bytes = std::fs::metadata(path)
                .map_err(RetentionError::io(path))?
                .len();
            if bytes == 0 || bytes > bounds.max_copy_bytes || expected.row_count > bounds.max_rows {
                return Err(RetentionError::InvalidRequest(
                    "archive copy exceeds its read bounds".into(),
                ));
            }
            Ok(())
        });
        if let Err(error) = admissible {
            report.read_error = Some(error.to_string());
            return report;
        }
    }
    let physical = if let Some(bounds) = bounds {
        compute_bounded_file_sha256(path, bounds.max_copy_bytes, control)
    } else {
        compute_file_sha256(path)
    };
    match physical {
        Ok((sha256, _)) => report.sha256_equal = sha256 == expected.sha256,
        Err(e) => report.read_error = Some(e.to_string()),
    }
    match compute_parquet_logical_hash(path, bounds, control) {
        Ok((rows, hash)) => {
            report.rows_equal = rows == expected.row_count;
            report.logical_hash_equal = hash == expected.logical_hash;
        }
        Err(e) => {
            report.read_error.get_or_insert(e.to_string());
        }
    }
    report
}

fn compute_parquet_logical_hash(
    path: &Path,
    bounds: Option<&ArchiveBounds>,
    control: Option<&dyn ArchiveControl>,
) -> Result<(u64, String), RetentionError> {
    let file = File::open(path).map_err(RetentionError::io(path))?;
    let mut builder = ParquetRecordBatchReaderBuilder::try_new(file)?;
    if let Some(bounds) = bounds {
        if u64::try_from(builder.metadata().file_metadata().num_rows())
            .ok()
            .is_none_or(|n| n > bounds.max_rows)
        {
            return Err(RetentionError::InvalidRequest(
                "archive Parquet declared rows exceed their bound".into(),
            ));
        }
        builder = builder.with_batch_size(bounds.read_batch_rows);
    }
    let mut hasher = LogicalHasher::try_new(builder.schema())?;
    let mut rows = 0_u64;
    for batch in builder.build()? {
        if let Some(control) = control {
            control.checkpoint(ArchiveStage::VerifyBatch)?;
        }
        let batch = batch?;
        rows = rows
            .checked_add(batch.num_rows() as u64)
            .ok_or_else(|| RetentionError::InvalidRequest("archive row count overflow".into()))?;
        if bounds.is_some_and(|b| rows > b.max_rows) {
            return Err(RetentionError::InvalidRequest(
                "archive Parquet rows exceed their bound".into(),
            ));
        }
        hasher.update_batch(&batch)?;
    }
    Ok(hasher.finalize())
}

pub fn staging_dir(archive_root: &Path, job_id: &str) -> PathBuf {
    archive_root.join(STAGING_DIR).join(job_id)
}

/// `archive_root` joined with a `/`-separated relative path.
pub fn resolve_archive_path(archive_root: &Path, relative: &str) -> PathBuf {
    relative
        .split('/')
        .fold(archive_root.to_path_buf(), |path, segment| {
            path.join(segment)
        })
}

fn to_i64(value: u64) -> Result<i64, RetentionError> {
    i64::try_from(value)
        .map_err(|_| RetentionError::InvalidRequest(format!("{value} exceeds the i64 range")))
}

fn compute_bounded_file_sha256(
    path: &Path,
    bound: u64,
    control: Option<&dyn ArchiveControl>,
) -> Result<(String, u64), RetentionError> {
    let file = File::open(path).map_err(RetentionError::io(path))?;
    let read_limit = bound
        .checked_add(1)
        .ok_or_else(|| RetentionError::InvalidRequest("archive SHA read bound overflows".into()))?;
    let mut input = HashingReader::new(BufReader::new(ArchiveRead {
        inner: file.take(read_limit),
        control,
        source: false,
        stage: ArchiveStage::VerifyBatch,
    }));
    let (digest, bytes) = input.finish().map_err(RetentionError::io(path))?;
    if bytes > bound {
        return Err(RetentionError::InvalidRequest(
            "archive SHA read exceeds owner bound".into(),
        ));
    }
    Ok((encode_hex(&digest), bytes))
}

pub(crate) fn publish_copy_controlled(
    request: &ArchiveRequest,
    bounds: &ArchiveBounds,
    free_space: &dyn super::budget::FreeSpaceProbe,
    now_ms: i64,
    control: &dyn ArchiveControl,
) -> Result<super::job::PublishedArchiveCopy, RetentionError> {
    super::job::publish_verified_copy_controlled(request, bounds, free_space, now_ms, Some(control))
}
