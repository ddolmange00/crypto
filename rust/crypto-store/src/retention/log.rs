//! `RetentionApplied` log `archive_root/retention_log.jsonl` (ARCHITECTURE.md §3-6 ⑦, PLAN I20-f
//! step 7: file log for 10%~80%, moved into the ledger once the ledger writer exists).
//!
//! Append-only (the file is opened in append mode, under the archive writer lock), one canonical
//! JSON object per line, fsync per append. `prev_sha256` = plain SHA-256 of the previous line's
//! bytes (without its `\n`), 64 zeros for the first line. `(job_id, action)` is recorded at most
//! once. Byte accounting of the local disk effect: `archived` = before `src_bytes`, after
//! `src_bytes + dst_bytes`; `source_removed` = before `src_bytes + dst_bytes`, after `dst_bytes`.
//! `source_role` explains a `source_removed` line of a class that keeps its originals: only a
//! `staging_export` job (a re-exportable copy) reaches it.
//!
//! Crash mid-append: an append writes `line + \n` and returns only after fsync, so bytes after
//! the last `\n` (a torn tail) were never committed. [`validate_retention_log`] (read-only)
//! reports such a tail; the archive writer, under its lock, removes it once every complete line
//! before it verifies ([`super::job::ArchiveOutcome::removed_log_tail_bytes`]) and the manifest
//! re-derives the lost record, which is appended again. A complete line that is edited,
//! non-canonical or duplicated stays [`RetentionError::LogInvalid`].
//!
//! Limit: the chain is anchored only inside this file. An edited or re-chained last line, or a
//! truncation at a line boundary, still validates; detecting those needs an external anchor of
//! the last `prev_sha256`, which the ledger `RetentionApplied` event provides from 80% on.
use std::collections::BTreeSet;
use std::fs::OpenOptions;
use std::io::Write;
use std::path::{Path, PathBuf};

use crypto_domain::canonical::{encode_canonical, encode_hex};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use super::durable::sync_parent_dir;
use super::error::RetentionError;
use super::manifest::{ArchiveJobEntry, JobState};
use super::policy::{RetentionClass, SourceRole};

pub const RETENTION_LOG_FILE: &str = "retention_log.jsonl";
/// Local archive tier; COLD (B7, OWN-G) is not designated yet.
pub const ARCHIVE_TIER_WARM: &str = "WARM";
const GENESIS_PREV_SHA256: &str =
    "0000000000000000000000000000000000000000000000000000000000000000";

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RetentionAction {
    Archived,
    SourceRemoved,
    CheckpointRetirementPrepared,
    CheckpointRetirementCancelled,
}

impl RetentionAction {
    /// Name used in the log lines (`"archived"`, `"source_removed"`).
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Archived => "archived",
            Self::SourceRemoved => "source_removed",
            Self::CheckpointRetirementPrepared => "checkpoint_retirement_prepared",
            Self::CheckpointRetirementCancelled => "checkpoint_retirement_cancelled",
        }
    }
}

/// One `RetentionApplied` line.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RetentionAppliedRecord {
    pub action: RetentionAction,
    pub policy_id: String,
    pub class: RetentionClass,
    pub source_role: SourceRole,
    pub job_id: String,
    pub src_paths: Vec<String>,
    pub src_bytes: i64,
    pub logical_hash: String,
    pub dst_path: String,
    pub dst_sha256: String,
    pub bytes_before: i64,
    pub bytes_after: i64,
    pub tier: String,
    pub prev_sha256: String,
    pub at_ms: i64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub checkpoint_retirement: Option<Box<super::CheckpointRetirementProof>>,
}

/// Result of a full chain check.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RetentionLogSummary {
    pub lines: usize,
    pub bytes: u64,
    /// SHA-256 of the last line (64 zeros when empty) = `prev_sha256` of the next line.
    pub last_sha256: String,
    pub recorded: BTreeSet<(String, RetentionAction)>,
}

pub fn retention_log_path(archive_root: &Path) -> PathBuf {
    archive_root.join(RETENTION_LOG_FILE)
}

/// Verifies the whole log: complete lines, canonical bytes, known schema, `prev_sha256` chain,
/// unique `(job_id, action)`. A missing file is an empty log.
pub fn validate_retention_log(archive_root: &Path) -> Result<RetentionLogSummary, RetentionError> {
    let path = retention_log_path(archive_root);
    let bytes = read_log_bytes(&path)?;
    validate_log_bytes(&path, &bytes)
}

/// Writer step before the log is verified (caller holds the archive writer lock): removes a torn
/// tail — the bytes after the last `\n`, left by an append that crashed before its fsync
/// returned — and returns its length. Nothing is written when the log is missing or ends at a
/// line boundary (0). The complete lines before the tail must verify first; otherwise the log
/// is left as it is and the error is returned.
pub(crate) fn remove_torn_log_tail(archive_root: &Path) -> Result<u64, RetentionError> {
    let path = retention_log_path(archive_root);
    let bytes = read_log_bytes(&path)?;
    if bytes.is_empty() || bytes.ends_with(b"\n") {
        return Ok(0);
    }
    let kept = bytes.iter().rposition(|b| *b == b'\n').map_or(0, |i| i + 1);
    validate_log_bytes(&path, &bytes[..kept])?;
    let file = OpenOptions::new()
        .write(true)
        .open(&path)
        .map_err(RetentionError::io(&path))?;
    file.set_len(kept as u64)
        .map_err(RetentionError::io(&path))?;
    file.sync_all().map_err(RetentionError::io(&path))?;
    Ok((bytes.len() - kept) as u64)
}

fn read_log_bytes(path: &Path) -> Result<Vec<u8>, RetentionError> {
    match std::fs::read(path) {
        Ok(bytes) => Ok(bytes),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Vec::new()),
        Err(e) => Err(RetentionError::io(path)(e)),
    }
}

pub(crate) fn validate_log_bytes(
    path: &Path,
    bytes: &[u8],
) -> Result<RetentionLogSummary, RetentionError> {
    let mut summary = RetentionLogSummary {
        lines: 0,
        bytes: bytes.len() as u64,
        last_sha256: GENESIS_PREV_SHA256.to_string(),
        recorded: BTreeSet::new(),
    };
    if bytes.is_empty() {
        return Ok(summary);
    }
    let invalid = |line: usize, reason: String| RetentionError::LogInvalid {
        path: path.to_path_buf(),
        line,
        reason,
    };
    let Some(body) = bytes.strip_suffix(b"\n") else {
        return Err(invalid(
            bytes.split(|b| *b == b'\n').count(),
            "last line has no trailing newline (torn append, never committed: the next archive run removes it)"
                .to_string(),
        ));
    };
    for (index, line) in body.split(|b| *b == b'\n').enumerate() {
        let number = index + 1;
        let record: RetentionAppliedRecord =
            serde_json::from_slice(line).map_err(|e| invalid(number, e.to_string()))?;
        if encode_canonical(&serde_json::to_value(&record)?)? != line {
            return Err(invalid(number, "line is not canonical JSON".to_string()));
        }
        if record.prev_sha256 != summary.last_sha256 {
            return Err(invalid(
                number,
                format!(
                    "prev_sha256 {} does not match the previous line {}",
                    record.prev_sha256, summary.last_sha256
                ),
            ));
        }
        if !summary
            .recorded
            .insert((record.job_id.clone(), record.action))
        {
            return Err(invalid(
                number,
                format!("duplicate ({}, {:?})", record.job_id, record.action),
            ));
        }
        summary.last_sha256 = encode_hex(&Sha256::digest(line));
        summary.lines = number;
    }
    Ok(summary)
}

/// Appends the `RetentionApplied` line of `action` for `entry` unless `(job_id, action)` is
/// already recorded. Returns whether a line was appended. The existing chain is verified first;
/// a broken or torn log is an error and nothing is appended.
pub(crate) fn record_retention_applied(
    archive_root: &Path,
    entry: &ArchiveJobEntry,
    action: RetentionAction,
    now_ms: i64,
) -> Result<bool, RetentionError> {
    let allowed = match action {
        RetentionAction::Archived => entry.state.is_published(),
        RetentionAction::SourceRemoved => entry.state == JobState::SourceRemoved,
        RetentionAction::CheckpointRetirementPrepared
        | RetentionAction::CheckpointRetirementCancelled => false,
    };
    let (Some(dst_sha256), Some(dst_bytes), true) =
        (entry.dst_sha256.as_ref(), entry.dst_bytes, allowed)
    else {
        return Err(RetentionError::InvalidRequest(format!(
            "job {} in state {:?} cannot record {action:?}",
            entry.job_id, entry.state
        )));
    };
    let mut summary = validate_retention_log(archive_root)?;
    if summary.recorded.contains(&(entry.job_id.clone(), action)) {
        return Ok(false);
    }
    let src_bytes = entry.source_bytes();
    let (bytes_before, bytes_after) = match action {
        RetentionAction::Archived => (src_bytes, src_bytes + dst_bytes),
        RetentionAction::SourceRemoved => (src_bytes + dst_bytes, dst_bytes),
        RetentionAction::CheckpointRetirementPrepared
        | RetentionAction::CheckpointRetirementCancelled => unreachable!("refused above"),
    };
    let record = RetentionAppliedRecord {
        action,
        policy_id: entry.policy_id.clone(),
        class: entry.class,
        source_role: entry.source_role,
        job_id: entry.job_id.clone(),
        src_paths: entry.sources.iter().map(|s| s.path.clone()).collect(),
        src_bytes,
        logical_hash: entry.logical_hash.clone(),
        dst_path: entry.dst_path.clone(),
        dst_sha256: dst_sha256.clone(),
        bytes_before,
        bytes_after,
        tier: ARCHIVE_TIER_WARM.to_string(),
        prev_sha256: summary.last_sha256.clone(),
        at_ms: now_ms,
        checkpoint_retirement: None,
    };
    append_retention_record(archive_root, &record, &mut summary)
}

/// Caller owns the archive writer lease and a freshly validated summary. No source mutation.
pub(crate) fn append_retention_record(
    archive_root: &Path,
    record: &RetentionAppliedRecord,
    summary: &mut RetentionLogSummary,
) -> Result<bool, RetentionError> {
    if record.prev_sha256 != summary.last_sha256 {
        return Err(RetentionError::InvalidRequest(
            "retention append cursor differs".into(),
        ));
    }
    if summary
        .recorded
        .contains(&(record.job_id.clone(), record.action))
    {
        return Ok(false);
    }
    let mut line = encode_canonical(&serde_json::to_value(record)?)?;
    let hash = encode_hex(&Sha256::digest(&line));
    line.push(b'\n');
    let path = retention_log_path(archive_root);
    let mut file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&path)
        .map_err(RetentionError::io(&path))?;
    let end = file.metadata().map_err(RetentionError::io(&path))?.len();
    if end != summary.bytes {
        return Err(RetentionError::LogInvalid {
            path,
            line: summary.lines,
            reason: format!(
                "log changed during append ({} bytes verified, {end} on disk)",
                summary.bytes
            ),
        });
    }
    file.write_all(&line).map_err(RetentionError::io(&path))?;
    file.sync_all().map_err(RetentionError::io(&path))?;
    if summary.bytes == 0 {
        sync_parent_dir(&path)?;
    }
    summary.bytes += line.len() as u64;
    summary.lines += 1;
    summary.last_sha256 = hash;
    summary
        .recorded
        .insert((record.job_id.clone(), record.action));
    Ok(true)
}
