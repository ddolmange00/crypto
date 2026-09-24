//! Moving in-flight part files into the lake tree (ingest and compaction).
//!
//! Part files not listed in the manifest ("orphans") are not lake data: readers never open them,
//! `lake verify` reports them, and nothing here deletes one. The single exception is convergence:
//! a write of generation G renames its file onto `part-<G>-<seq>` even if a file is already there,
//! but only when that file's bytes are identical to the new file (the leftover of a crashed run of
//! the same write — the manifest is still at G − 1, so no listed file can have generation G). A
//! different file at the destination refuses the write before anything is renamed
//! ([`LakeError::UnlistedDestination`]). Every renamed file is re-verified (sha256, bytes, rows,
//! key order, content_hash) before the caller swaps the manifest, so an unverified file is never
//! published.
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use super::error::LakeError;
use super::manifest::FileEntry;
use super::part::verify_part_file;
use super::paths::resolve_lake_path;
use super::rows::LakeRow;
use super::schema::LakeSchema;
use crate::retention::durable::{
    compute_file_sha256, create_dir_all, remove_dir_inside, sync_parent_dir,
};

/// A part file written in the in-flight directory, not yet in the lake tree.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct NewPart {
    pub entry: FileEntry,
    pub inflight: PathBuf,
}

/// Renames `parts` into the lake tree and re-verifies them against their entries.
pub(crate) fn publish_new_parts<R: LakeRow>(
    lake_root: &Path,
    schema: &LakeSchema,
    parts: &[NewPart],
) -> Result<(), LakeError> {
    for part in parts {
        validate_destination(lake_root, part)?;
    }
    for part in parts {
        let destination = resolve_lake_path(lake_root, &part.entry.path);
        if let Some(parent) = destination.parent() {
            create_dir_all(parent)?;
        }
        fs::rename(&part.inflight, &destination).map_err(LakeError::io(&destination))?;
        sync_parent_dir(&destination)?;
    }
    let reasons: Vec<String> = parts
        .iter()
        .flat_map(|part| verify_part_file::<R>(lake_root, schema, &part.entry).0)
        .map(|failure| failure.to_string())
        .collect();
    if reasons.is_empty() {
        Ok(())
    } else {
        Err(LakeError::IngestVerifyFailed { reasons })
    }
}

fn validate_destination(lake_root: &Path, part: &NewPart) -> Result<(), LakeError> {
    let destination = resolve_lake_path(lake_root, &part.entry.path);
    match fs::symlink_metadata(&destination) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(LakeError::io(&destination)(e)),
        Ok(_) => {
            let (sha256, _) = compute_file_sha256(&destination)?;
            if sha256 == part.entry.sha256 {
                Ok(())
            } else {
                Err(LakeError::UnlistedDestination {
                    path: destination,
                    expected: part.entry.sha256.clone(),
                    actual: sha256,
                })
            }
        }
    }
}

/// Removes this write's in-flight directory after `error` and returns `error` (or both, when the
/// removal fails too).
pub(crate) fn discard_inflight(lake_root: &Path, inflight: &Path, error: LakeError) -> LakeError {
    match remove_dir_inside(lake_root, inflight) {
        Ok(()) => error,
        Err(cleanup) => LakeError::InflightCleanup {
            error: Box::new(error),
            path: inflight.to_path_buf(),
            cleanup: cleanup.to_string(),
        },
    }
}
