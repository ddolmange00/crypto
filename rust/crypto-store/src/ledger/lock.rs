//! Single-writer lockfile of a ledger (ARCHITECTURE.md §6-2 "lockfile pid·boot_id").
//!
//! `<ledger file>.lock` is held with an exclusive OS file lock ([`File::try_lock`]) for the whole
//! life of the writer; a lock held by anyone else = [`LedgerError::WriterBusy`] at once, never a
//! wait. After taking the lock the file content is rewritten to the canonical JSON
//! `{"boot_id":…,"pid":…}` of the holder (diagnosis only; the OS lock is the authority; on Windows
//! the lock is mandatory, so another process reads the content only after release). The OS
//! releases the lock when the handle closes, also on crash, so a stale file never blocks.
use std::fs::{File, OpenOptions, TryLockError};
use std::io::Write;
use std::path::{Path, PathBuf};

use crypto_domain::canonical::encode_canonical;
use serde_json::json;

use super::error::LedgerError;

/// Holder identity written into the lockfile.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LockOwner {
    pub pid: u32,
    /// Runtime boot identifier (non-blank).
    pub boot_id: String,
}

impl LockOwner {
    /// This process with the given boot id.
    pub fn current(boot_id: impl Into<String>) -> LockOwner {
        LockOwner {
            pid: std::process::id(),
            boot_id: boot_id.into(),
        }
    }
}

/// The held lock; dropping it closes the handle and releases the lock.
pub(crate) struct LedgerLock {
    _file: File,
}

/// `<ledger file name>.lock` next to the ledger.
pub fn lock_path_of(ledger_path: &Path) -> PathBuf {
    let mut name = ledger_path.as_os_str().to_os_string();
    name.push(".lock");
    PathBuf::from(name)
}

pub(crate) fn create_ledger_lock(
    ledger_path: &Path,
    owner: &LockOwner,
) -> Result<LedgerLock, LedgerError> {
    if owner.boot_id.trim().is_empty() {
        return Err(LedgerError::Policy(
            "lock owner boot_id is blank".to_string(),
        ));
    }
    let path = lock_path_of(ledger_path);
    let mut file = OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(false)
        .open(&path)
        .map_err(LedgerError::io(&path))?;
    match file.try_lock() {
        Ok(()) => {}
        Err(TryLockError::WouldBlock) => return Err(LedgerError::WriterBusy { path }),
        Err(TryLockError::Error(source)) => return Err(LedgerError::Io { path, source }),
    }
    let mut content = encode_canonical(&json!({"boot_id": owner.boot_id, "pid": owner.pid}))
        .map_err(|error| LedgerError::Policy(error.to_string()))?;
    content.push(b'\n');
    file.set_len(0).map_err(LedgerError::io(&path))?;
    file.write_all(&content).map_err(LedgerError::io(&path))?;
    file.sync_data().map_err(LedgerError::io(&path))?;
    Ok(LedgerLock { _file: file })
}
