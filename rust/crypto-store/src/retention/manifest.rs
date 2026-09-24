//! Per-store archive manifest `archive_root/_manifest/<store>.json` — the truth of every archive
//! job (ARCHITECTURE.md §3-6 ④ · 멱등). Canonical JSON, replaced with temp + fsync + rename.
//!
//! `generation` is the reader snapshot number: it increases only when the set of published
//! archive files changes (a job enters or leaves `verified`/`source_removed`), so replaying a
//! crashed job converges to the same functional state as an uninterrupted run (same jobs, states,
//! paths, hashes and generation; only the `*_at_ms` fields carry the rerun's clock).
use std::path::{Path, PathBuf};

use crypto_domain::canonical::encode_canonical;
use serde::{Deserialize, Serialize};

use super::archive::{StagedCopy, VerifyReport, is_staging_export_path};
use super::durable::{create_dir_all, write_file_atomic};
use super::error::RetentionError;
use super::policy::{RetentionClass, SourceRemovalRule, SourceRole};

pub const MANIFEST_FORMAT: &str = "crypto.v3.archive.manifest.v1";
pub const MANIFEST_DIR: &str = "_manifest";

/// Job state. `staged` = write-ahead reservation of `part_gen`/`dst_path` before the copy is
/// promoted; `verified` = copy published and 3-way verified; `source_removed` = originals
/// unlinked; `failed` = verification mismatch, originals kept, next run retries.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum JobState {
    Staged,
    Verified,
    SourceRemoved,
    Failed,
}

impl JobState {
    /// The archive copy is visible to readers.
    pub fn is_published(self) -> bool {
        matches!(self, Self::Verified | Self::SourceRemoved)
    }
}

/// One source file as sealed: absolute path as requested, byte length, hex sha256.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SourceRecord {
    pub path: String,
    pub bytes: i64,
    pub sha256: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArchiveJobEntry {
    pub job_id: String,
    /// Store-wide part generation, `part-<part_gen>.parquet`.
    pub part_gen: i64,
    pub state: JobState,
    pub partition: String,
    /// Class of the archive copy.
    pub class: RetentionClass,
    /// Role of the sources; decides with the class when they are unlinked
    /// ([`ArchiveJobEntry::source_removal_rule`]).
    pub source_role: SourceRole,
    pub policy_id: String,
    pub schema_version: String,
    pub sources: Vec<SourceRecord>,
    pub input_gen: String,
    pub row_count: i64,
    pub logical_hash: String,
    /// Relative to the archive root, `/`-separated: `<CLASS>/<store>/<partition>/part-<gen>.parquet`.
    pub dst_path: String,
    pub dst_bytes: Option<i64>,
    pub dst_sha256: Option<String>,
    pub staged_at_ms: i64,
    pub verified_at_ms: Option<i64>,
    pub source_removed_at_ms: Option<i64>,
    pub verify: Option<VerifyReport>,
    pub failure: Option<String>,
}

impl ArchiveJobEntry {
    /// Publishes `staged` (already promoted to `dst_path`) as the verified copy.
    pub fn transition_to_verified(
        &mut self,
        staged: &StagedCopy,
        report: VerifyReport,
        now_ms: i64,
    ) -> Result<(), RetentionError> {
        let bytes = i64::try_from(staged.bytes).map_err(|_| {
            RetentionError::InvalidRequest(format!("{} bytes exceed i64", staged.bytes))
        })?;
        self.state = JobState::Verified;
        self.dst_bytes = Some(bytes);
        self.dst_sha256 = Some(staged.sha256.clone());
        self.verify = Some(report);
        self.verified_at_ms = Some(now_ms);
        self.failure = None;
        Ok(())
    }

    pub fn transition_to_failed(&mut self, report: VerifyReport, reason: &str) {
        self.state = JobState::Failed;
        self.verify = Some(report);
        self.verified_at_ms = None;
        self.failure = Some(reason.to_string());
    }

    pub fn transition_to_source_removed(&mut self, now_ms: i64) {
        self.state = JobState::SourceRemoved;
        self.source_removed_at_ms = Some(now_ms);
    }

    /// Total bytes of the sealed sources.
    pub fn source_bytes(&self) -> i64 {
        self.sources.iter().map(|s| s.bytes).sum()
    }

    /// When the sources may be unlinked: a staging export after the grace whatever the class
    /// (it can be exported again from its original), an original as its class allows.
    pub fn source_removal_rule(&self) -> SourceRemovalRule {
        match self.source_role {
            SourceRole::StagingExport => SourceRemovalRule::AfterGrace,
            SourceRole::Original => self.class.source_removal_rule(),
        }
    }

    fn validate_consistency(&self, archive_root: &Path) -> Result<(), String> {
        if self.state.is_published()
            && (self.verified_at_ms.is_none()
                || self.dst_sha256.is_none()
                || self.dst_bytes.is_none())
        {
            return Err(format!(
                "job {} is {:?} without verified_at_ms/dst_sha256/dst_bytes",
                self.job_id, self.state
            ));
        }
        if self.state == JobState::SourceRemoved && self.source_removed_at_ms.is_none() {
            return Err(format!(
                "job {} is source_removed without source_removed_at_ms",
                self.job_id
            ));
        }
        if self.source_role == SourceRole::StagingExport {
            let outside = self
                .sources
                .iter()
                .find(|source| !is_staging_export_path(archive_root, Path::new(&source.path)));
            if let Some(source) = outside {
                return Err(format!(
                    "job {} is a staging export but source {} is not inside the archive root outside its layout",
                    self.job_id, source.path
                ));
            }
        }
        let rule = self.source_removal_rule();
        if self.state == JobState::SourceRemoved && rule != SourceRemovalRule::AfterGrace {
            return Err(format!(
                "job {} is source_removed but class {} keeps its originals ({rule:?})",
                self.job_id,
                self.class.as_str()
            ));
        }
        Ok(())
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArchiveManifest {
    pub format: String,
    pub store: String,
    pub generation: i64,
    /// Ordered by `part_gen`.
    pub jobs: Vec<ArchiveJobEntry>,
}

impl ArchiveManifest {
    pub fn new(store: &str) -> Self {
        Self {
            format: MANIFEST_FORMAT.to_string(),
            store: store.to_string(),
            generation: 0,
            jobs: Vec::new(),
        }
    }

    pub fn find_job(&self, job_id: &str) -> Option<&ArchiveJobEntry> {
        self.jobs.iter().find(|job| job.job_id == job_id)
    }

    /// Next unused store-wide part generation (first = 1).
    pub fn next_part_gen(&self) -> i64 {
        self.jobs.iter().map(|job| job.part_gen).max().unwrap_or(0) + 1
    }
}

pub fn manifest_path(archive_root: &Path, store: &str) -> PathBuf {
    archive_root
        .join(MANIFEST_DIR)
        .join(format!("{store}.json"))
}

/// Loads the store manifest; a missing file is an empty manifest. Rejects non-canonical bytes,
/// a foreign format/store and internally inconsistent entries (missing verification fields, a
/// staging-export job whose sources are not staging exports of this archive root, or a
/// `source_removed` job whose rule keeps its originals — only
/// [`SourceRemovalRule::AfterGrace`] jobs ever reach that state).
pub fn load_manifest(archive_root: &Path, store: &str) -> Result<ArchiveManifest, RetentionError> {
    let path = manifest_path(archive_root, store);
    let bytes = match std::fs::read(&path) {
        Ok(bytes) => bytes,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            return Ok(ArchiveManifest::new(store));
        }
        Err(e) => return Err(RetentionError::io(&path)(e)),
    };
    let invalid = |reason: String| RetentionError::ManifestInvalid {
        path: path.clone(),
        reason,
    };
    let manifest: ArchiveManifest =
        serde_json::from_slice(&bytes).map_err(|e| invalid(e.to_string()))?;
    if encode_manifest(&manifest)? != bytes {
        return Err(invalid("bytes are not canonical JSON".to_string()));
    }
    if manifest.format != MANIFEST_FORMAT || manifest.store != store {
        return Err(invalid(format!(
            "format/store {:?}/{:?} do not match {MANIFEST_FORMAT:?}/{store:?}",
            manifest.format, manifest.store
        )));
    }
    for job in &manifest.jobs {
        job.validate_consistency(archive_root).map_err(invalid)?;
    }
    Ok(manifest)
}

/// Upserts `entry` and durably replaces the manifest file. Returns `false` (nothing written)
/// when the stored entry is already identical.
pub(crate) fn update_manifest_job(
    archive_root: &Path,
    manifest: &mut ArchiveManifest,
    entry: &ArchiveJobEntry,
) -> Result<bool, RetentionError> {
    let mut next = manifest.clone();
    let was_published = match next.jobs.iter_mut().find(|job| job.job_id == entry.job_id) {
        Some(job) if job == entry => return Ok(false),
        Some(job) => {
            let was_published = job.state.is_published();
            *job = entry.clone();
            was_published
        }
        None => {
            next.jobs.push(entry.clone());
            next.jobs.sort_by_key(|job| job.part_gen);
            false
        }
    };
    if was_published != entry.state.is_published() {
        next.generation += 1;
    }
    let path = manifest_path(archive_root, &manifest.store);
    if let Some(parent) = path.parent() {
        create_dir_all(parent)?;
    }
    write_file_atomic(&path, &encode_manifest(&next)?)?;
    *manifest = next;
    Ok(true)
}

fn encode_manifest(manifest: &ArchiveManifest) -> Result<Vec<u8>, RetentionError> {
    Ok(encode_canonical(&serde_json::to_value(manifest)?)?)
}
