//! Single writer of the archive root (ARCHITECTURE.md §3-0 DP-1: one writer per path, lockfile).
//!
//! `archive_root/.writer.lock` is held with an exclusive OS file lock ([`File::try_lock`]) for a
//! whole archive run. A lock held by anyone else = [`RetentionError::WriterBusy`] at once, never
//! a wait. The OS releases the lock when the handle closes, also when the process exits or
//! crashes, so the lock file left behind never blocks the next run; the file stays empty and is
//! never deleted.
use std::fs::{File, OpenOptions, TryLockError};
use std::path::Path;

use super::durable::create_dir_all;
use super::error::RetentionError;

pub const WRITER_LOCK_FILE: &str = ".writer.lock";

/// The held lock; dropping it closes the handle and releases the lock.
pub(crate) struct WriterLock {
    _file: File,
}

/// Creates `archive_root` if needed and takes the exclusive writer lock without waiting.
pub(crate) fn create_writer_lock(archive_root: &Path) -> Result<WriterLock, RetentionError> {
    create_dir_all(archive_root)?;
    let path = archive_root.join(WRITER_LOCK_FILE);
    let file = OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(false)
        .open(&path)
        .map_err(RetentionError::io(&path))?;
    match file.try_lock() {
        Ok(()) => Ok(WriterLock { _file: file }),
        Err(TryLockError::WouldBlock) => Err(RetentionError::WriterBusy { path }),
        Err(TryLockError::Error(source)) => Err(RetentionError::Io { path, source }),
    }
}
