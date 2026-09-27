//! Error type of the decision ledger.
use std::io;
use std::path::{Path, PathBuf};

use crypto_domain::fingerprint::RunKey;
use crypto_domain::transition::DurableTransitionKind;

use super::lane::{LedgerLane, Watermark};
use crate::retention::RetentionError;

#[derive(Debug, thiserror::Error)]
pub enum LedgerError {
    #[error("ledger io at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: io::Error,
    },
    #[error("ledger sqlite at {path}: {source}")]
    Sqlite {
        path: PathBuf,
        #[source]
        source: rusqlite::Error,
    },
    /// SQLITE_FULL / ENOSPC: nothing of the batch is durable. The runtime releases the ballast and
    /// retries its P0 commit (ARCHITECTURE.md §3-7 W5, T120).
    #[error("ledger write at {path} failed: disk full (W5)")]
    DiskFull { path: PathBuf },
    /// Another writer holds the ledger lockfile (single writer, ARCHITECTURE.md §6-2).
    #[error("ledger writer lock {path} is held by another writer")]
    WriterBusy { path: PathBuf },
    #[error("{path} is not a v3 decision ledger: {reason}")]
    NotALedger { path: PathBuf, reason: String },
    #[error("ledger {path} was created for genesis RunKey {stored:?}, not {requested:?}")]
    GenesisMismatch {
        path: PathBuf,
        stored: RunKey,
        requested: RunKey,
    },
    /// A stored row breaks a ledger invariant (seq gap, chain mismatch, non-canonical payload,
    /// unknown kind). The ledger is refused, never repaired.
    #[error("ledger {path} row seq {seq}: {reason}")]
    Corrupt {
        path: PathBuf,
        seq: u64,
        reason: String,
    },
    /// Row payload above the 16 KiB row limit (ARCHITECTURE.md §6-2, T116): refused, never
    /// truncated; `LedgerWriter::externalize` is the digest path.
    #[error(
        "{kind:?} payload is {bytes} bytes, above the {limit}-byte row limit (T116): use the digest path"
    )]
    PayloadTooLarge {
        kind: DurableTransitionKind,
        bytes: usize,
        limit: usize,
    },
    #[error("{kind:?} record refused: {reason}")]
    InvalidRecord {
        kind: DurableTransitionKind,
        reason: String,
    },
    #[error(
        "batch of {rows} rows / {bytes} bytes exceeds the commit bound of {max_rows} rows / {max_bytes} bytes"
    )]
    BatchTooLarge {
        rows: usize,
        bytes: u64,
        max_rows: usize,
        max_bytes: u64,
    },
    /// The watermark stops this lane (ARCHITECTURE.md §3-7 W4/W5: ledger P0/P1 only).
    #[error("{kind:?} (lane {lane:?}) is not written at watermark {watermark:?}")]
    LaneShed {
        kind: DurableTransitionKind,
        lane: LedgerLane,
        watermark: Watermark,
    },
    /// StorageBudget preflight refusal (`RetentionError::InsufficientSpace`) or its probe error.
    #[error("ledger storage budget: {0}")]
    Budget(#[from] RetentionError),
    #[error("external payload {path}: {reason}")]
    ExternalPayload { path: PathBuf, reason: String },
    #[error("ledger policy: {0}")]
    Policy(String),
}

impl LedgerError {
    pub(crate) fn io(path: &Path) -> impl FnOnce(io::Error) -> LedgerError + '_ {
        move |source| {
            if source.kind() == io::ErrorKind::StorageFull {
                LedgerError::DiskFull {
                    path: path.to_path_buf(),
                }
            } else {
                LedgerError::Io {
                    path: path.to_path_buf(),
                    source,
                }
            }
        }
    }

    pub(crate) fn sqlite(path: &Path) -> impl FnOnce(rusqlite::Error) -> LedgerError + '_ {
        move |source| {
            if source.sqlite_error_code() == Some(rusqlite::ErrorCode::DiskFull) {
                LedgerError::DiskFull {
                    path: path.to_path_buf(),
                }
            } else {
                LedgerError::Sqlite {
                    path: path.to_path_buf(),
                    source,
                }
            }
        }
    }

    pub(crate) fn corrupt(path: &Path, seq: u64, reason: impl Into<String>) -> LedgerError {
        LedgerError::Corrupt {
            path: path.to_path_buf(),
            seq,
            reason: reason.into(),
        }
    }
}
