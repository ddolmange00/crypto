//! Abandoned lake staging (ARCHITECTURE.md §3-2 row g · §3-6, T113): the entries under
//! `<lake>/_staging/` that `crypto-runtime maintain --once` removes. A job directory an ingest
//! applies is removed by that ingest (row g "job 소유"); this collects what no run finishes. The
//! TTLs and age rules are the archive's (`crate::retention::removal`); the lake has no staging
//! marker, so every unit follows the marker-less rule (row g "마커 없는 staging … 3일"):
//!
//! - a directory directly under `_staging/` other than `_download/` — a Python staging job
//!   `<job_id>/` (`job.json` + `part-NNNNNN.arrows`), a Python `.partial-<job_id>-<nonce>/`, a
//!   compaction's `.compact/` — is one unit, due once nothing in it changed for
//!   [`UNMARKED_STAGING_TTL_MS`](crate::retention::UNMARKED_STAGING_TTL_MS) (3 days; newest
//!   modification time of the directory and everything below it, links not followed);
//! - `<job_id>/.inflight/` (an ingest's in-flight parts) is not a marker and not a unit of its
//!   own: it is content of its job directory and goes with it. Its files count in the job's quiet
//!   time, so a recent crashed ingest keeps its job. The job directory is Python's input, written
//!   outside the Rust lock; the 24 h rule of a crypto-store job
//!   ([`ORPHAN_STAGING_TTL_MS`](crate::retention::ORPHAN_STAGING_TTL_MS)) would let one crashed
//!   ingest shorten its life, and `.inflight/` never grows on its own — written only under the
//!   writer lock and removed first by the next ingest of the job;
//! - every regular file below `_download/` (Python's downloads, one tree per venue) is its own
//!   unit, due once its own modification time is 3 days old: a per-directory rule would let one
//!   download in progress keep every stale file of its venue. Directories there are never removed
//!   (they hold no bytes, and a downloader may be about to write into one);
//! - plain files and links directly under `_staging/`, and links anywhere below it, are never
//!   listed or followed (a link inside a removed directory is removed as a link).
//!
//! [`find_lake_orphan_staging`] only reads. [`execute_lake_staging_cleanup`] looks first (nothing
//! due = no lock, no byte written, a missing lake root stays missing), then takes the lake writer
//! lock `<lake>/.writer.lock` of `lake ingest` and compaction without waiting (held =
//! [`LakeStagingCleanup::WriterBusy`], nothing removed), lists again under the lock and removes
//! every due entry; an entry whose removal fails is reported and the others still go.
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use super::error::LakeError;
use super::paths::{DOWNLOAD_STAGING, STAGING_DIR};
use crate::retention::durable::{remove_dir_inside, remove_file_inside};
use crate::retention::error::RetentionError;
use crate::retention::removal::{
    compute_newest_modified_ms, is_unmarked_staging_expired, read_metadata_if_present,
    read_modified_ms,
};
use crate::retention::writer_lock::create_writer_lock;

/// What [`execute_lake_staging_cleanup`] did.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LakeStagingCleanup {
    /// Under the writer lock (or nothing due, no lock): the entries removed, sorted, and the
    /// entries whose removal failed with the error — the next run retries them.
    Removed {
        removed: Vec<PathBuf>,
        failed: Vec<(PathBuf, String)>,
    },
    /// The writer lock is held (an ingest or a compaction runs): nothing removed; `due` = the
    /// entries due as listed without the lock.
    WriterBusy { lock: PathBuf, due: Vec<PathBuf> },
}

/// The due entries under `<lake_root>/_staging/` at `now_ms` (see the module docs), sorted.
/// Read-only, takes no lock; a missing staging directory = none.
pub fn find_lake_orphan_staging(lake_root: &Path, now_ms: i64) -> Result<Vec<PathBuf>, LakeError> {
    let staging_root = lake_root.join(STAGING_DIR);
    let entries = match fs::read_dir(&staging_root) {
        Ok(entries) => entries,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(LakeError::io(&staging_root)(e)),
    };
    let mut due = Vec::new();
    for entry in entries {
        let entry = entry.map_err(LakeError::io(&staging_root))?;
        let path = entry.path();
        if !entry.file_type().map_err(LakeError::io(&path))?.is_dir() {
            continue;
        }
        if entry.file_name() == DOWNLOAD_STAGING {
            find_due_downloads(&path, now_ms, &mut due)?;
        } else if compute_newest_modified_ms(&path)?
            .is_some_and(|modified_ms| is_unmarked_staging_expired(modified_ms, now_ms))
        {
            due.push(path);
        }
    }
    due.sort();
    Ok(due)
}

/// Appends the regular files below `download_root` whose own modification time is due at
/// `now_ms`; links are not followed, entries that vanish during the walk are skipped.
fn find_due_downloads(
    download_root: &Path,
    now_ms: i64,
    due: &mut Vec<PathBuf>,
) -> Result<(), LakeError> {
    let mut pending = vec![download_root.to_path_buf()];
    while let Some(dir) = pending.pop() {
        let entries = match fs::read_dir(&dir) {
            Ok(entries) => entries,
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Err(e) => return Err(LakeError::io(&dir)(e)),
        };
        for entry in entries {
            let path = entry.map_err(LakeError::io(&dir))?.path();
            let Some(metadata) = read_metadata_if_present(&path)? else {
                continue;
            };
            if metadata.is_dir() {
                pending.push(path);
            } else if metadata.is_file()
                && is_unmarked_staging_expired(read_modified_ms(&metadata, &path)?, now_ms)
            {
                due.push(path);
            }
        }
    }
    Ok(())
}

/// One cleanup run at `now_ms` (see the module docs). Errors: the staging directory cannot be
/// listed, or the lock file cannot be opened for another reason than a held lock.
pub fn execute_lake_staging_cleanup(
    lake_root: &Path,
    now_ms: i64,
) -> Result<LakeStagingCleanup, LakeError> {
    let due = find_lake_orphan_staging(lake_root, now_ms)?;
    if due.is_empty() {
        return Ok(LakeStagingCleanup::Removed {
            removed: Vec::new(),
            failed: Vec::new(),
        });
    }
    let _writer_lock = match create_writer_lock(lake_root) {
        Ok(lock) => lock,
        Err(RetentionError::WriterBusy { path }) => {
            return Ok(LakeStagingCleanup::WriterBusy { lock: path, due });
        }
        Err(error) => return Err(error.into()),
    };
    let staging_root = lake_root.join(STAGING_DIR);
    let (mut removed, mut failed) = (Vec::new(), Vec::new());
    for entry in find_lake_orphan_staging(lake_root, now_ms)? {
        match remove_staging_entry(&staging_root, &entry) {
            Ok(()) => removed.push(entry),
            Err(error) => failed.push((entry, error.to_string())),
        }
    }
    Ok(LakeStagingCleanup::Removed { removed, failed })
}

/// Removes a due directory tree or file, confined to `staging_root`; gone already = done.
fn remove_staging_entry(staging_root: &Path, entry: &Path) -> Result<(), RetentionError> {
    match read_metadata_if_present(entry)? {
        Some(metadata) if metadata.is_dir() => remove_dir_inside(staging_root, entry),
        Some(_) => remove_file_inside(staging_root, entry),
        None => Ok(()),
    }
}
