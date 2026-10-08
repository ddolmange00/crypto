//! Bounded, readonly handoff from the archive writer's log to native Tape/ledger.
//! The cursor acknowledges an original line, never authorizes a filesystem effect.
use std::fs::{File, TryLockError};
use std::io::{BufRead, BufReader, Read, Seek, SeekFrom};
use std::path::Path;

use crypto_domain::canonical::encode_canonical;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use super::{RetentionAction, RetentionAppliedRecord, RetentionError, retention_log_path};

/// # unverified initial allocation limits; refuse an oversized record, never truncate evidence.
pub const AUDIT_LINE_MAX_BYTES: usize = 65_536;
pub const AUDIT_BATCH_MAX_LINES: usize = 8;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RetentionAuditCursor {
    pub line: u64,
    pub start: u64,
    /// First byte after the acknowledged line's newline.
    pub end: u64,
    pub sha256: Digest32,
}

impl Default for RetentionAuditCursor {
    fn default() -> Self {
        Self {
            line: 0,
            start: 0,
            end: 0,
            sha256: Digest32([0; 32]),
        }
    }
}

impl RetentionAuditCursor {
    pub fn is_origin(&self) -> bool {
        *self == Self::default()
    }

    pub fn validate(&self) -> Result<(), &'static str> {
        if self.is_origin()
            || (self.line > 0
                && self.line <= self.end
                && self.start < self.end
                && self.end <= i64::MAX as u64
                && (self.line != 1 || self.start == 0)
                && self.end - self.start <= AUDIT_LINE_MAX_BYTES as u64
                && self.sha256 != Digest32([0; 32]))
        {
            Ok(())
        } else {
            Err("invalid retention audit cursor")
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RetentionAuditFact {
    pub previous: RetentionAuditCursor,
    pub record: RetentionAppliedRecord,
}

impl RetentionAuditFact {
    pub fn text_bytes(&self) -> Result<usize, &'static str> {
        let r = &self.record;
        if r.src_paths.len() > AUDIT_LINE_MAX_BYTES {
            return Err("retention source path count exceeds allocation bound");
        }
        [
            &r.policy_id,
            &r.job_id,
            &r.logical_hash,
            &r.dst_path,
            &r.dst_sha256,
            &r.tier,
            &r.prev_sha256,
        ]
        .into_iter()
        .map(String::as_str)
        .chain(r.src_paths.iter().map(String::as_str))
        .chain(
            r.checkpoint_retirement
                .iter()
                .flat_map(|proof| proof.text_fields()),
        )
        .try_fold(0usize, |n, text| {
            n.checked_add(text.len())
                .filter(|total| *total <= AUDIT_LINE_MAX_BYTES)
                .ok_or("retention audit text exceeds allocation bound")
        })
    }

    pub fn source_time(&self) -> Result<Ts, &'static str> {
        self.record
            .at_ms
            .checked_mul(1_000)
            .filter(|v| *v >= 0)
            .map(Ts)
            .ok_or("invalid retention source time")
    }

    /// Same canonical line hash as the archive writer, with checked arithmetic and PIT bounds.
    pub fn next_cursor(&self, receipt: Ts) -> Result<RetentionAuditCursor, &'static str> {
        self.previous.validate()?;
        self.text_bytes()?;
        let r = &self.record;
        if self.source_time()? > receipt
            || r.prev_sha256 != self.previous.sha256.to_hex()
            || r.policy_id.is_empty()
            || r.job_id.is_empty()
            || r.src_paths.is_empty()
            || r.src_paths.iter().any(String::is_empty)
            || r.dst_path.is_empty()
            || r.tier.is_empty()
            || r.src_bytes < 0
            || r.bytes_before < 0
            || r.bytes_after < 0
            || !is_sha256(&r.logical_hash)
            || !is_sha256(&r.dst_sha256)
            || match r.action {
                RetentionAction::Archived => {
                    r.bytes_before != r.src_bytes || r.bytes_after < r.bytes_before
                }
                RetentionAction::SourceRemoved => {
                    r.bytes_before.checked_sub(r.bytes_after) != Some(r.src_bytes)
                }
                RetentionAction::CheckpointRetirementPrepared => {
                    r.checkpoint_retirement.is_none() || r.bytes_before != r.bytes_after
                }
                RetentionAction::CheckpointRetirementCancelled => {
                    r.checkpoint_retirement.is_none()
                        || r.src_bytes != 0
                        || r.bytes_before != 0
                        || r.bytes_after != 0
                }
            }
        {
            return Err("retention audit source, time or identity differs");
        }
        if let Some(proof) = &r.checkpoint_retirement {
            proof.validate_record(r)?;
        } else if r.policy_id == super::CHECKPOINT_REPLACEMENT_POLICY {
            return Err("checkpoint replacement audit is missing its approval proof");
        }
        let value = serde_json::to_value(r).map_err(|_| "invalid retention record")?;
        let bytes = encode_canonical(&value).map_err(|_| "noncanonical retention record")?;
        let len = bytes
            .len()
            .checked_add(1)
            .ok_or("retention line overflow")?;
        if len > AUDIT_LINE_MAX_BYTES {
            return Err("retention audit line exceeds allocation bound");
        }
        let next = RetentionAuditCursor {
            line: self
                .previous
                .line
                .checked_add(1)
                .ok_or("retention line exhausted")?,
            start: self.previous.end,
            end: self
                .previous
                .end
                .checked_add(len as u64)
                .ok_or("retention offset exhausted")?,
            sha256: Digest32(Sha256::digest(&bytes).into()),
        };
        next.validate()?;
        Ok(next)
    }
}

fn is_sha256(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn invalid(path: &Path, line: u64, reason: impl ToString) -> RetentionError {
    RetentionError::LogInvalid {
        path: path.to_path_buf(),
        line: usize::try_from(line).unwrap_or(usize::MAX),
        reason: reason.to_string(),
    }
}

/// Reads only the previous anchor and at most eight new lines. A missing unconsumed log is empty;
/// a missing/truncated acknowledged log, changed anchor, torn tail or future source is refused.
/// Earlier complete history remains authenticated by its original Tape and ledger facts.
pub fn read_retention_audit_batch(
    archive_root: &Path,
    acknowledged: RetentionAuditCursor,
    receipt: Ts,
) -> Result<Vec<RetentionAuditFact>, RetentionError> {
    let path = retention_log_path(archive_root);
    let refuse = |reason: &str| invalid(&path, acknowledged.line, reason);
    acknowledged.validate().map_err(refuse)?;
    let mut file = match File::open(&path) {
        Ok(file) => file,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound && acknowledged.is_origin() => {
            return Ok(Vec::new());
        }
        Err(error) => return Err(RetentionError::io(&path)(error)),
    };
    // A visible newline may precede the writer's fsync. Its existing lock is the commit fence;
    // read-only, nonblocking shared ownership never creates or repairs the lock/log.
    let lock_path = archive_root.join(super::WRITER_LOCK_FILE);
    let lease = File::open(&lock_path).map_err(RetentionError::io(&lock_path))?;
    match lease.try_lock_shared() {
        Ok(()) => {}
        Err(TryLockError::WouldBlock) => {
            return Err(RetentionError::WriterBusy { path: lock_path });
        }
        Err(TryLockError::Error(source)) => {
            return Err(RetentionError::Io {
                path: lock_path,
                source,
            });
        }
    }
    if file.metadata().map_err(RetentionError::io(&path))?.len() < acknowledged.end {
        return Err(refuse("acknowledged retention log was truncated"));
    }
    if !acknowledged.is_origin() {
        file.seek(SeekFrom::Start(acknowledged.start))
            .map_err(RetentionError::io(&path))?;
        let mut anchor = vec![0; (acknowledged.end - acknowledged.start) as usize];
        file.read_exact(&mut anchor)
            .map_err(RetentionError::io(&path))?;
        let Some(line) = anchor.strip_suffix(b"\n") else {
            return Err(refuse("acknowledged retention anchor lost its newline"));
        };
        if Digest32(Sha256::digest(line).into()) != acknowledged.sha256 {
            return Err(refuse("acknowledged retention anchor hash differs"));
        }
    }
    let mut reader = BufReader::new(file);
    let mut cursor = acknowledged;
    let mut output = Vec::new();
    for _ in 0..AUDIT_BATCH_MAX_LINES {
        let mut bytes = Vec::new();
        // `take` bounds allocation even when the writer left a huge unterminated line.
        (&mut reader)
            .take(AUDIT_LINE_MAX_BYTES as u64 + 1)
            .read_until(b'\n', &mut bytes)
            .map_err(RetentionError::io(&path))?;
        if bytes.is_empty() {
            break;
        }
        if bytes.len() > AUDIT_LINE_MAX_BYTES {
            return Err(invalid(
                &path,
                cursor.line + 1,
                "retention audit line exceeds allocation bound",
            ));
        }
        let line = bytes.strip_suffix(b"\n").ok_or_else(|| {
            invalid(
                &path,
                cursor.line + 1,
                "retention log has an uncommitted torn tail",
            )
        })?;
        let record: RetentionAppliedRecord =
            serde_json::from_slice(line).map_err(|error| invalid(&path, cursor.line + 1, error))?;
        if encode_canonical(&serde_json::to_value(&record)?)? != line {
            return Err(invalid(
                &path,
                cursor.line + 1,
                "retention line is not canonical JSON",
            ));
        }
        let fact = RetentionAuditFact {
            previous: cursor,
            record,
        };
        cursor = fact
            .next_cursor(receipt)
            .map_err(|error| invalid(&path, cursor.line + 1, error))?;
        output.push(fact);
    }
    Ok(output)
}
