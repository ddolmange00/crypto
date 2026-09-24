//! Errors of the storage commands (`maintain --plan|--once`, `archive seal|verify`,
//! `lake ingest|verify`).
use std::io;
use std::path::{Path, PathBuf};

use crypto_store::lake::LakeError;
use crypto_store::retention::{JobState, PolicyDefect, RetentionError};

use crate::maintain::arch_table::ArchMismatch;

#[derive(Debug, thiserror::Error)]
pub enum StorageCommandError {
    #[error(transparent)]
    Retention(#[from] RetentionError),
    #[error(transparent)]
    Lake(#[from] LakeError),
    #[error(
        "lake schema of {stream} has retention class {schema_class}, storage policy row f has {policy_class}"
    )]
    LakeClassMismatch {
        stream: String,
        schema_class: String,
        policy_class: String,
    },
    #[error(
        "storage policy row {store} names no zone cap (`cap.zone` of a declared zone): new lake ingests cannot be bounded"
    )]
    LakeZoneMissing { store: String },
    #[error("io at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: io::Error,
    },
    #[error("{path}: storage contract table (ARCHITECTURE.md §3-2) unreadable: {reason}")]
    ArchTable { path: PathBuf, reason: String },
    #[error("store {0:?} is not a row of the storage policy")]
    UnknownStore(String),
    #[error(
        "store {store} has no location inside the repository (absolute or tool-defined path): it accepts no archive source"
    )]
    StoreOutsideRepository { store: String },
    #[error("source {path} is not under a location of store {store} ({locations})")]
    SourceOutsideStore {
        store: String,
        path: PathBuf,
        locations: String,
    },
    #[error("store name {0:?} is not [A-Za-z0-9_-]+")]
    InvalidStoreName(String),
    #[error("storage policy has {} defect(s): {}", .0.len(), .0.iter().map(ToString::to_string).collect::<Vec<_>>().join("; "))]
    PolicyDefects(Vec<PolicyDefect>),
    #[error("store {store} disagrees with ARCHITECTURE.md §3-2 (see `maintain --plan`): {}", .mismatches.iter().map(ToString::to_string).collect::<Vec<_>>().join("; "))]
    ArchMismatch {
        store: String,
        mismatches: Vec<ArchMismatch>,
    },
    #[error("job {job_id} is not in the manifest of store {store}")]
    UnknownJob { store: String, job_id: String },
    #[error("job {job_id} is {state:?}: it has no published archive copy to verify")]
    JobNotPublished { job_id: String, state: JobState },
    #[error(
        "the storage policy declares {count} archive-tier locations (`<prefix>/<class>/<store>/…`); maintain --once needs exactly one"
    )]
    ArchiveRootNotDeclared { count: usize },
}

impl StorageCommandError {
    pub(crate) fn io(path: &Path) -> impl FnOnce(io::Error) -> StorageCommandError + '_ {
        move |source| StorageCommandError::Io {
            path: path.to_path_buf(),
            source,
        }
    }
}
