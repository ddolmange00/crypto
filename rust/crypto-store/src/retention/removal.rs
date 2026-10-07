//! Step ⑥ of the archive pipeline (ARCHITECTURE.md §3-5 · §3-6): when the originals of an
//! archived job may be unlinked, the unlink itself, and cleanup of abandoned staging
//! directories. Unlinking touches only the job's recorded (= requested) source files; staging
//! cleanup is confined to `archive_root/_staging/`.
use std::fs::Metadata;
use std::io;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

use super::archive::{
    CopyExpectation, STAGING_DIR, STAGING_MARKER, VerifyReport, resolve_archive_path,
    validate_archive_copy,
};
use super::durable::{compute_file_sha256, remove_dir_inside, sync_parent_dir};
use super::error::RetentionError;
use super::manifest::{ArchiveJobEntry, JobState};
use super::policy::{SourceRemovalRule, SourceRole};

/// Native physical seq1/certificate/lease lineage cannot be retired by generic AfterGrace.
/// A future native retirement API must own protection spans, grace and authenticated COLD proof.
pub const NATIVE_TAPE_RETIREMENT_PROOF_REQUIRED: &str = "NATIVE_TAPE_RETIREMENT_PROOF_REQUIRED";

pub(crate) fn require_generic_removal_authority(
    store: &str,
    entry: &ArchiveJobEntry,
) -> Result<(), RetentionError> {
    // Production store h is policy-owned Tape. Native schema also protects explicitly named
    // legacy composition namespaces. Neither a renamed class nor elapsed grace grants authority.
    if entry.source_role == SourceRole::Original
        && (store == "h" || entry.schema_version == "crypto.v3.tape.v1")
    {
        return Err(RetentionError::InvalidRequest(format!(
            "{NATIVE_TAPE_RETIREMENT_PROOF_REQUIRED}: store {store} job {} keeps original Tape; native protection/grace/COLD retirement proof is absent",
            entry.job_id
        )));
    }
    Ok(())
}
const DAY_MS: i64 = 24 * 60 * 60 * 1000;
/// Reader-protection grace between verification and source removal (§3-6 ⑥).
/// Source: https://hudi.apache.org/docs/cleaning — outlast the longest reader (one writer here);
/// Delta VACUUM's 7 d (https://docs.delta.io/latest/delta-utility.html) serves concurrent writers,
/// and 7 d of duplicated Tape would take 23% of Z2.
pub const DEFAULT_SOURCE_REMOVAL_GRACE_MS: i64 = DAY_MS;
/// Age after which a staging directory carrying this writer's marker is removed (§3-2 g): it is
/// only ever written under the writer lock, so an in-flight job cannot look abandoned. The same
/// age reports a `staged` job as stalled (`is_marked_staging_expired`).
/// Source: https://iceberg.apache.org/docs/latest/maintenance/ — the 3 d orphan default is for
/// lock-free concurrent writers.
pub const ORPHAN_STAGING_TTL_MS: i64 = DAY_MS;
/// Quiet time after which a staging directory without the marker (a crash before the marker, or a
/// writer outside the lock) is removed: Iceberg's orphan-file default, same source as above.
pub const UNMARKED_STAGING_TTL_MS: i64 = 3 * DAY_MS;

/// Where the originals of a job stand.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SourceDisposition {
    /// Copy not verified (`staged`/`failed`): originals untouched.
    NotVerified,
    GracePending {
        remaining_ms: i64,
    },
    RemovalDue,
    Removed,
    /// SOR_PERMANENT · ROLLUP_PERMANENT · EVENT_SLICE originals: kept until a COLD copy verifies
    /// (B7).
    ColdCopyRequired,
    /// EVALUATION_WINDOW: kept until demoted to RAW_ROLLING.
    RetainedUntilDemoted,
    /// BUILD_ARTIFACT: never archived, so never removed here.
    NotArchivable,
}

/// Result of step 6.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) enum SourceRemoval {
    Removed {
        unlinked: Vec<PathBuf>,
    },
    /// The archive copy no longer matches: nothing was unlinked.
    CopyMismatch(VerifyReport),
}

/// Removal state of a job's sources at `now_ms`. The job's rule
/// ([`ArchiveJobEntry::source_removal_rule`]: the class, or after the grace for a staging export)
/// is read before the `source_removed` state, so a rule that keeps the originals never reports
/// [`SourceDisposition::Removed`] (which would let an interrupted-removal rerun unlink them);
/// such a manifest entry is refused at load (`load_manifest`).
pub fn evaluate_source_disposition(
    entry: &ArchiveJobEntry,
    grace_ms: i64,
    now_ms: i64,
) -> SourceDisposition {
    if matches!(entry.state, JobState::Staged | JobState::Failed) {
        return SourceDisposition::NotVerified;
    }
    match entry.source_removal_rule() {
        SourceRemovalRule::RequiresColdCopy => SourceDisposition::ColdCopyRequired,
        SourceRemovalRule::RetainedUntilDemoted => SourceDisposition::RetainedUntilDemoted,
        SourceRemovalRule::NotArchivable => SourceDisposition::NotArchivable,
        SourceRemovalRule::AfterGrace if entry.state == JobState::SourceRemoved => {
            SourceDisposition::Removed
        }
        SourceRemovalRule::AfterGrace => {
            let Some(verified_at_ms) = entry.verified_at_ms else {
                return SourceDisposition::NotVerified;
            };
            let due_at_ms = verified_at_ms.saturating_add(grace_ms);
            if now_ms >= due_at_ms {
                SourceDisposition::RemovalDue
            } else {
                SourceDisposition::GracePending {
                    remaining_ms: due_at_ms - now_ms,
                }
            }
        }
    }
}

/// Step 6: unlinks the job's recorded sources. Allowed only when the removal is due (or the
/// job is already `source_removed` and files remain after an interrupted removal). The entry's
/// paths are checked against the layout of `store` again before any file is read
/// ([`ArchiveJobEntry::validate_layout`]), the copy is re-verified, and every remaining source
/// must still hash to its sealed sha256 before any file is unlinked.
pub(crate) fn execute_source_removal(
    archive_root: &Path,
    store: &str,
    entry: &ArchiveJobEntry,
    grace_ms: i64,
    now_ms: i64,
) -> Result<SourceRemoval, RetentionError> {
    entry.validate_layout(archive_root, store)?;
    require_generic_removal_authority(store, entry)?;
    let disposition = evaluate_source_disposition(entry, grace_ms, now_ms);
    if !matches!(
        disposition,
        SourceDisposition::RemovalDue | SourceDisposition::Removed
    ) {
        return Err(RetentionError::InvalidRequest(format!(
            "source removal of job {} is not allowed: {disposition:?}",
            entry.job_id
        )));
    }
    let (Some(dst_sha256), Ok(row_count)) = (&entry.dst_sha256, u64::try_from(entry.row_count))
    else {
        return Err(RetentionError::InvalidRequest(format!(
            "job {} has no verified copy",
            entry.job_id
        )));
    };
    let expected = CopyExpectation {
        row_count,
        logical_hash: entry.logical_hash.clone(),
        sha256: dst_sha256.clone(),
    };
    let report = validate_archive_copy(
        &resolve_archive_path(archive_root, &entry.dst_path),
        &expected,
    );
    if !report.is_match() {
        return Ok(SourceRemoval::CopyMismatch(report));
    }
    let mut remaining = Vec::new();
    for source in &entry.sources {
        let path = PathBuf::from(&source.path);
        if !path.try_exists().map_err(RetentionError::io(&path))? {
            continue;
        }
        let (actual, _) = compute_file_sha256(&path)?;
        if actual != source.sha256 {
            return Err(RetentionError::SourceChanged {
                path,
                expected: source.sha256.clone(),
                actual,
            });
        }
        remaining.push(path);
    }
    for path in &remaining {
        std::fs::remove_file(path).map_err(RetentionError::io(path))?;
        sync_parent_dir(path)?;
    }
    Ok(SourceRemoval::Removed {
        unlinked: remaining,
    })
}

/// Abandoned staging directories under `archive_root/_staging/` that are due at `now_ms`, sorted:
/// with this writer's marker once [`ORPHAN_STAGING_TTL_MS`] passed since its `created_at_ms`;
/// without it once nothing in the directory changed for [`UNMARKED_STAGING_TTL_MS`] (newest
/// modification time of the directory and everything below it, links not followed). Plain files
/// directly under `_staging/` and links are never listed. Read-only.
pub fn find_orphan_staging(
    archive_root: &Path,
    now_ms: i64,
) -> Result<Vec<PathBuf>, RetentionError> {
    let staging_root = archive_root.join(STAGING_DIR);
    let entries = match std::fs::read_dir(&staging_root) {
        Ok(entries) => entries,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(RetentionError::io(&staging_root)(e)),
    };
    let mut due = Vec::new();
    for dir_entry in entries {
        let dir_entry = dir_entry.map_err(RetentionError::io(&staging_root))?;
        let dir = dir_entry.path();
        if !dir_entry
            .file_type()
            .map_err(RetentionError::io(&dir))?
            .is_dir()
        {
            continue;
        }
        let is_due = match read_marker_created_at_ms(&dir)? {
            Some(created_at_ms) => is_marked_staging_expired(created_at_ms, now_ms),
            None => match compute_newest_modified_ms(&dir)? {
                Some(modified_ms) => is_unmarked_staging_expired(modified_ms, now_ms),
                None => continue,
            },
        };
        if is_due {
            due.push(dir);
        }
    }
    due.sort();
    Ok(due)
}

/// A reservation of this writer made at `created_at_ms` (the staging marker time = the job's
/// `staged_at_ms`) is abandoned at `now_ms`: [`ORPHAN_STAGING_TTL_MS`] passed. Decides both when
/// its staging directory is an orphan and when a `staged` job is stalled.
pub(crate) fn is_marked_staging_expired(created_at_ms: i64, now_ms: i64) -> bool {
    created_at_ms.saturating_add(ORPHAN_STAGING_TTL_MS) <= now_ms
}

/// Staging without this writer's marker whose newest modification is `modified_ms` is abandoned at
/// `now_ms`: nothing changed for [`UNMARKED_STAGING_TTL_MS`]. Also the rule of the lake staging area
/// (`crate::lake::staging_gc`).
pub(crate) fn is_unmarked_staging_expired(modified_ms: i64, now_ms: i64) -> bool {
    modified_ms.saturating_add(UNMARKED_STAGING_TTL_MS) <= now_ms
}

/// Removes the directories [`find_orphan_staging`] lists (caller holds the writer lock) and
/// returns them.
pub(crate) fn remove_orphan_staging(
    archive_root: &Path,
    now_ms: i64,
) -> Result<Vec<PathBuf>, RetentionError> {
    let due = find_orphan_staging(archive_root, now_ms)?;
    for dir in &due {
        remove_dir_inside(archive_root, dir)?;
    }
    Ok(due)
}

/// `created_at_ms` of the staging marker; `None` = no marker. A marker without it is invalid.
fn read_marker_created_at_ms(dir: &Path) -> Result<Option<i64>, RetentionError> {
    let marker = dir.join(STAGING_MARKER);
    let bytes = match std::fs::read(&marker) {
        Ok(bytes) => bytes,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(RetentionError::io(&marker)(e)),
    };
    serde_json::from_slice::<serde_json::Value>(&bytes)?
        .get("created_at_ms")
        .and_then(serde_json::Value::as_i64)
        .map(Some)
        .ok_or_else(|| RetentionError::ManifestInvalid {
            path: marker.clone(),
            reason: "staging marker without created_at_ms".to_string(),
        })
}

/// Newest modification time (ms since the epoch) of `dir` and everything below it, links not
/// followed; `None` = the directory vanished. Entries that vanish during the walk are skipped.
pub(crate) fn compute_newest_modified_ms(dir: &Path) -> Result<Option<i64>, RetentionError> {
    let Some(metadata) = read_metadata_if_present(dir)? else {
        return Ok(None);
    };
    let mut newest = read_modified_ms(&metadata, dir)?;
    let mut pending = vec![dir.to_path_buf()];
    while let Some(current) = pending.pop() {
        let entries = match std::fs::read_dir(&current) {
            Ok(entries) => entries,
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Err(e) => return Err(RetentionError::io(&current)(e)),
        };
        for entry in entries {
            let path = entry.map_err(RetentionError::io(&current))?.path();
            let Some(metadata) = read_metadata_if_present(&path)? else {
                continue;
            };
            newest = newest.max(read_modified_ms(&metadata, &path)?);
            if metadata.is_dir() {
                pending.push(path);
            }
        }
    }
    Ok(Some(newest))
}

/// Metadata of `path` itself (a link is not followed); `None` = it vanished.
pub(crate) fn read_metadata_if_present(path: &Path) -> Result<Option<Metadata>, RetentionError> {
    match std::fs::symlink_metadata(path) {
        Ok(metadata) => Ok(Some(metadata)),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(RetentionError::io(path)(e)),
    }
}

/// Modification time in ms since the epoch; a time before the epoch reads as 0 (oldest).
pub(crate) fn read_modified_ms(metadata: &Metadata, path: &Path) -> Result<i64, RetentionError> {
    let modified = metadata.modified().map_err(RetentionError::io(path))?;
    Ok(modified.duration_since(UNIX_EPOCH).map_or(0, |elapsed| {
        i64::try_from(elapsed.as_millis()).unwrap_or(i64::MAX)
    }))
}
