//! Error type of the retention module.
use std::io;
use std::path::{Path, PathBuf};

use crypto_domain::canonical::CanonicalError;

use super::archive::VerifyReport;

#[derive(Debug, thiserror::Error)]
pub enum RetentionError {
    #[error("io at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: io::Error,
    },
    #[error("arrow: {0}")]
    Arrow(#[from] arrow::error::ArrowError),
    #[error("parquet: {0}")]
    Parquet(#[from] parquet::errors::ParquetError),
    #[error("json: {0}")]
    Json(#[from] serde_json::Error),
    #[error("toml: {0}")]
    Toml(#[from] toml::de::Error),
    #[error("canonical encoding: {0}")]
    Canonical(#[from] CanonicalError),
    #[error("storage policy: {0}")]
    Policy(String),
    #[error("invalid archive request: {0}")]
    InvalidRequest(String),
    #[error(
        "column `{column}` has Arrow type {data_type}, outside the archive allow-list (ARCHITECTURE.md §10-5)"
    )]
    UnsupportedArrowType { column: String, data_type: String },
    #[error("source {path} has a schema different from the first source")]
    SchemaMismatch { path: PathBuf },
    #[error("manifest {path}: {reason}")]
    ManifestInvalid { path: PathBuf, reason: String },
    #[error("retention log {path} line {line}: {reason}")]
    LogInvalid {
        path: PathBuf,
        line: usize,
        reason: String,
    },
    #[error("archive copy of job {job_id} failed verification: {report:?}")]
    VerifyMismatch {
        job_id: String,
        report: VerifyReport,
    },
    #[error("source {path} is missing and no verified archive job records it")]
    SourceMissing { path: PathBuf },
    #[error("source {path} changed since it was sealed (sha256 {expected} -> {actual})")]
    SourceChanged {
        path: PathBuf,
        expected: String,
        actual: String,
    },
    #[error("archive destination {path} exists but no manifest entry reserves it")]
    UnreservedDestination { path: PathBuf },
    #[error(
        "source {path} has {file_bytes} bytes but its Arrow IPC stream ends after {stream_bytes}: bytes follow the end-of-stream marker"
    )]
    TrailingBytesAfterStream {
        path: PathBuf,
        stream_bytes: u64,
        file_bytes: u64,
    },
    #[error(
        "source {path}: the Arrow IPC stream ends at end of file without its end-of-stream marker (truncated, or still being written)"
    )]
    MissingEndOfStream { path: PathBuf },
    #[error("archive writer lock {path} is held by another writer (ARCHITECTURE.md §3-0 DP-1)")]
    WriterBusy { path: PathBuf },
    #[error("partition {partition}: source {path} is already archived by published job {job_id}")]
    PartitionOverlap {
        partition: String,
        job_id: String,
        path: PathBuf,
    },
    #[error(
        "StorageBudget preflight at {path}: {available} bytes free, {required} required (ARCHITECTURE.md §3-6 ③)"
    )]
    InsufficientSpace {
        path: PathBuf,
        available: u64,
        required: u64,
    },
}

impl RetentionError {
    pub(crate) fn io(path: &Path) -> impl FnOnce(io::Error) -> RetentionError + '_ {
        move |source| RetentionError::Io {
            path: path.to_path_buf(),
            source,
        }
    }
}
