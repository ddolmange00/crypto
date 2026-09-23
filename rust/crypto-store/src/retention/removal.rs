//! Step ⑥ of the archive pipeline (ARCHITECTURE.md §3-5 · §3-6): when the originals of an
//! archived job may be unlinked, the unlink itself, and cleanup of abandoned staging
//! directories. Unlinking touches only the job's recorded (= requested) source files; staging
//! cleanup is confined to `archive_root/_staging/`.
use std::path::{Path, PathBuf};

use super::archive::{
    CopyExpectation, STAGING_DIR, STAGING_MARKER, VerifyReport, resolve_archive_path,
    validate_archive_copy,
};
use super::durable::{compute_file_sha256, remove_dir_inside, sync_parent_dir};
use super::error::RetentionError;
use super::manifest::{ArchiveJobEntry, JobState};
use super::policy::SourceRemovalRule;

/// Reader-protection grace between verification and source removal (§3-6 ⑥). // unverified initial
pub const DEFAULT_SOURCE_REMOVAL_GRACE_MS: i64 = 24 * 60 * 60 * 1000;
/// Age after which another job's abandoned staging directory is removed (§3-2 g). // unverified initial
pub const ORPHAN_STAGING_TTL_MS: i64 = 24 * 60 * 60 * 1000;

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
    /// SOR_PERMANENT · ROLLUP_PERMANENT · EVENT_SLICE: kept until a COLD copy verifies (B7).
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

/// Removal state of a job's originals at `now_ms`. The class rule is read before the
/// `source_removed` state, so a class that keeps its originals never reports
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
    match entry.class.source_removal_rule() {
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
/// job is already `source_removed` and files remain after an interrupted removal). The copy is
/// re-verified first; every remaining source must still hash to its sealed sha256 before any
/// file is unlinked.
pub(crate) fn execute_source_removal(
    archive_root: &Path,
    entry: &ArchiveJobEntry,
    grace_ms: i64,
    now_ms: i64,
) -> Result<SourceRemoval, RetentionError> {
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

/// Removes other jobs' staging directories older than [`ORPHAN_STAGING_TTL_MS`]. Only
/// directories carrying this writer's marker are touched (Python staging inputs have none).
pub(crate) fn remove_orphan_staging(
    archive_root: &Path,
    now_ms: i64,
) -> Result<(), RetentionError> {
    let staging_root = archive_root.join(STAGING_DIR);
    let entries = match std::fs::read_dir(&staging_root) {
        Ok(entries) => entries,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(e) => return Err(RetentionError::io(&staging_root)(e)),
    };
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
        let marker = dir.join(STAGING_MARKER);
        let bytes = match std::fs::read(&marker) {
            Ok(bytes) => bytes,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(RetentionError::io(&marker)(e)),
        };
        let created_at_ms = serde_json::from_slice::<serde_json::Value>(&bytes)?
            .get("created_at_ms")
            .and_then(serde_json::Value::as_i64)
            .ok_or_else(|| RetentionError::ManifestInvalid {
                path: marker.clone(),
                reason: "staging marker without created_at_ms".to_string(),
            })?;
        if created_at_ms.saturating_add(ORPHAN_STAGING_TTL_MS) <= now_ms {
            remove_dir_inside(archive_root, &dir)?;
        }
    }
    Ok(())
}
