//! Error type of the Tape. Any append error means the batch is not durable: the runtime records
//! `CapabilityDegraded(TAPE)` and takes no new risk (ARCHITECTURE.md §5-5 · §3-2 row h on_cap).
use std::io;
use std::path::{Path, PathBuf};

#[derive(Debug, thiserror::Error)]
pub enum TapeError {
    #[error("tape io at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: io::Error,
    },
    /// ENOSPC (W5): the runtime releases the ballast; the batch is not on the Tape.
    #[error("tape write at {path} failed: disk full (W5)")]
    DiskFull { path: PathBuf },
    #[error("tape arrow at {path}: {source}")]
    Arrow {
        path: PathBuf,
        #[source]
        source: arrow::error::ArrowError,
    },
    #[error("tape writer lock {path} is held by another writer")]
    WriterBusy { path: PathBuf },
    #[error(
        "storage zone {zone} caps the Tape at {cap_bytes} bytes: {tape_bytes} bytes held + a {segment_bytes}-byte segment exceed it"
    )]
    ZoneFull {
        zone: String,
        cap_bytes: u64,
        tape_bytes: u64,
        segment_bytes: u64,
    },
    #[error("tape record refused: {reason}")]
    InvalidRecord { reason: String },
    /// A stored segment breaks a Tape rule (name, schema, tape_seq continuity, record encoding).
    #[error("tape segment {path}: {reason}")]
    Corrupt { path: PathBuf, reason: String },
    #[error("tape policy: {0}")]
    Policy(String),
}

impl TapeError {
    pub(crate) fn io(path: &Path) -> impl FnOnce(io::Error) -> TapeError + '_ {
        move |source| {
            if source.kind() == io::ErrorKind::StorageFull {
                TapeError::DiskFull {
                    path: path.to_path_buf(),
                }
            } else {
                TapeError::Io {
                    path: path.to_path_buf(),
                    source,
                }
            }
        }
    }

    pub(crate) fn arrow(path: &Path) -> impl FnOnce(arrow::error::ArrowError) -> TapeError + '_ {
        move |source| match source {
            arrow::error::ArrowError::IoError(_, inner) => TapeError::io(path)(inner),
            source => TapeError::Arrow {
                path: path.to_path_buf(),
                source,
            },
        }
    }

    pub(crate) fn corrupt(path: &Path, reason: impl Into<String>) -> TapeError {
        TapeError::Corrupt {
            path: path.to_path_buf(),
            reason: reason.into(),
        }
    }
}
