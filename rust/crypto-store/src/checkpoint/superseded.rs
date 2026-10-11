//! Automatic retirement of superseded resident checkpoints (대표님 2026-10-11: recovery reads only
//! the latest full checkpoint; older ones are not evidence — the ledger and Tape are). The caller
//! names the files it keeps (the latest committed ones and their standalone basis); every other
//! `<sha256>.cpipc` directly inside the scanned directories is recorded in an append-only journal
//! and then unlinked. Other names, other directories and subdirectories are never touched.
use super::{CheckpointError, Result};
use crate::ledger::CheckpointFile;
use std::collections::BTreeSet;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

/// Journal of retired checkpoint files, inside the checkpoint directory (store row b).
pub const RETIRED_CHECKPOINT_JOURNAL: &str = "retired.jsonl";
/// Journal bound; when reached no further file is retired (files stay, the caller reports it).
pub const MAX_RETIRED_JOURNAL_BYTES: u64 = 16 << 20;
const CHECKPOINT_EXTENSION: &str = "cpipc";

#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RetiredCheckpoint {
    /// Path relative to the checkpoint root, as ledger pointers spell it.
    pub path: String,
    pub bytes: u64,
    pub retired_at_ms: i64,
    pub reason: String,
}

#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct SupersededRetirement {
    pub retired: Vec<RetiredCheckpoint>,
    pub retired_bytes: u64,
}

/// Records then unlinks every `<64 hex>.cpipc` directly inside `directories` (relative to `root`)
/// whose root-relative path is not in `keep`. The journal line is flushed before the unlink, so a
/// crash leaves either a present file or a journaled one, never an unexplained absence.
pub fn retire_superseded_checkpoints(
    root: &Path,
    directories: &[&str],
    journal_directory: &str,
    keep: &[CheckpointFile],
    now_ms: i64,
) -> Result<SupersededRetirement> {
    let keep: BTreeSet<&str> = keep.iter().map(|file| file.path.as_str()).collect();
    if keep.is_empty() {
        return Err(CheckpointError::Format(
            "superseded retirement requires a kept checkpoint".into(),
        ));
    }
    let journal = root.join(journal_directory).join(RETIRED_CHECKPOINT_JOURNAL);
    let mut outcome = SupersededRetirement::default();
    for directory in directories {
        for (relative, path, bytes) in list_checkpoint_files(root, directory)? {
            if keep.contains(relative.as_str()) {
                continue;
            }
            let record = RetiredCheckpoint {
                path: relative,
                bytes,
                retired_at_ms: now_ms,
                reason: "SUPERSEDED".into(),
            };
            append_journal(&journal, &record)?;
            fs::remove_file(&path)?;
            outcome.retired_bytes = outcome.retired_bytes.saturating_add(bytes);
            outcome.retired.push(record);
        }
    }
    Ok(outcome)
}

/// Root-relative paths recorded as retired (bounded by [`MAX_RETIRED_JOURNAL_BYTES`]).
pub fn read_retired_checkpoints(root: &Path, journal_directory: &str) -> Result<BTreeSet<String>> {
    let journal = root.join(journal_directory).join(RETIRED_CHECKPOINT_JOURNAL);
    let text = match fs::metadata(&journal) {
        Ok(meta) if meta.len() > MAX_RETIRED_JOURNAL_BYTES => {
            return Err(CheckpointError::Limit("retired checkpoint journal bytes"));
        }
        Ok(_) => fs::read_to_string(&journal)?,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(BTreeSet::new()),
        Err(error) => return Err(error.into()),
    };
    text.lines()
        .filter(|line| !line.trim().is_empty())
        .map(|line| {
            serde_json::from_str::<RetiredCheckpoint>(line)
                .map(|record| record.path)
                .map_err(|error| CheckpointError::Format(format!("retired journal: {error}")))
        })
        .collect()
}

fn list_checkpoint_files(root: &Path, directory: &str) -> Result<Vec<(String, PathBuf, u64)>> {
    if directory.is_empty()
        || directory.contains("..")
        || directory.contains('\\')
        || Path::new(directory).is_absolute()
    {
        return Err(CheckpointError::Format(format!(
            "invalid checkpoint directory {directory:?}"
        )));
    }
    let dir = root.join(directory);
    let entries = match fs::read_dir(&dir) {
        Ok(entries) => entries,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(error) => return Err(error.into()),
    };
    let mut files = Vec::new();
    for entry in entries {
        let entry = entry?;
        let meta = fs::symlink_metadata(entry.path())?;
        if !meta.is_file() {
            continue;
        }
        let name = entry.file_name();
        let Some(name) = name.to_str() else {
            continue;
        };
        let Some(stem) = name.strip_suffix(&format!(".{CHECKPOINT_EXTENSION}")) else {
            continue;
        };
        if stem.len() != 64 || !stem.bytes().all(|b| b.is_ascii_hexdigit()) {
            continue;
        }
        files.push((format!("{directory}/{name}"), entry.path(), meta.len()));
    }
    files.sort();
    Ok(files)
}

fn append_journal(journal: &Path, record: &RetiredCheckpoint) -> Result<()> {
    let line = serde_json::to_string(record)
        .map_err(|error| CheckpointError::Format(format!("retired journal: {error}")))?;
    let current = match fs::metadata(journal) {
        Ok(meta) => meta.len(),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => 0,
        Err(error) => return Err(error.into()),
    };
    if current.saturating_add(line.len() as u64 + 1) > MAX_RETIRED_JOURNAL_BYTES {
        return Err(CheckpointError::Limit("retired checkpoint journal bytes"));
    }
    let mut file = OpenOptions::new().create(true).append(true).open(journal)?;
    file.write_all(line.as_bytes())?;
    file.write_all(b"\n")?;
    file.sync_all()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::ids::Digest32;

    fn put(root: &Path, relative: &str, bytes: usize) -> std::io::Result<CheckpointFile> {
        let path = root.join(relative);
        fs::create_dir_all(path.parent().ok_or_else(|| std::io::Error::other("parent"))?)?;
        fs::write(&path, vec![7u8; bytes])?;
        Ok(CheckpointFile {
            sha256: Digest32([1; 32]),
            path: relative.to_string(),
            bytes: bytes as u64,
        })
    }

    #[test]
    fn only_superseded_checkpoint_files_are_journaled_then_removed() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let root = dir.path();
        let hex = |c: char| c.to_string().repeat(64);
        let basis = put(root, &format!("cp/{}.cpipc", hex('a')), 10)?;
        let old = put(root, &format!("cp/{}.cpipc", hex('b')), 20)?;
        let old_handoff = put(root, &format!("cp/position-analysis/{}.cpipc", hex('c')), 30)?;
        let previous = put(root, &format!("cp/{}.cpipc", hex('d')), 40)?;
        let latest = put(root, &format!("cp/position-analysis/{}.cpipc", hex('e')), 50)?;
        let original = put(root, &format!("cp/original/{}.cpipc", hex('f')), 60)?;
        let other = put(root, "cp/resident_genesis.json", 5)?;
        let short = put(root, "cp/abc.cpipc", 5)?;
        let keep = [latest.clone(), previous.clone(), basis.clone()];
        let outcome = retire_superseded_checkpoints(
            root,
            &["cp", "cp/position-analysis"],
            "cp",
            &keep,
            1_000,
        )?;
        let retired: Vec<_> = outcome.retired.iter().map(|r| r.path.as_str()).collect();
        assert_eq!(retired, vec![old.path.as_str(), old_handoff.path.as_str()]);
        assert_eq!(outcome.retired_bytes, 50);
        for kept in [&basis, &previous, &latest, &original, &other, &short] {
            assert!(root.join(&kept.path).exists(), "{} removed", kept.path);
        }
        assert!(!root.join(&old.path).exists() && !root.join(&old_handoff.path).exists());
        let journal = read_retired_checkpoints(root, "cp")?;
        assert_eq!(
            journal,
            [old.path.clone(), old_handoff.path.clone()].into_iter().collect()
        );
        // A second pass with the same keep set retires nothing more.
        let again =
            retire_superseded_checkpoints(root, &["cp", "cp/position-analysis"], "cp", &keep, 2_000)?;
        assert!(again.retired.is_empty());
        assert!(
            retire_superseded_checkpoints(root, &["cp"], "cp", &[], 3_000).is_err(),
            "an empty keep set never retires everything"
        );
        assert!(retire_superseded_checkpoints(root, &["../cp"], "cp", &keep, 3_000).is_err());
        Ok(())
    }
}
