//! Durable file primitives of the archive writer: fsync'd atomic replace, streaming sha256 on
//! read and on write, and deletion that is structurally confined to the archive root.
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufReader, Read, Write};
use std::path::{Path, PathBuf};

use crypto_domain::canonical::encode_hex;
use sha2::{Digest, Sha256};

use super::error::RetentionError;

const READ_BUFFER_BYTES: usize = 1 << 20;

/// Plain SHA-256 (hex) and byte length of the exact whole file, read as a stream.
pub fn compute_file_sha256(path: &Path) -> Result<(String, u64), RetentionError> {
    compute_file_sha256_controlled(path, &Default::default())
}

pub(crate) fn compute_file_sha256_controlled(
    path: &Path,
    control: &crate::checkpoint::CheckpointReadControl,
) -> Result<(String, u64), RetentionError> {
    use crate::checkpoint::ControlledReader;
    control.check().map_err(RetentionError::io(path))?;
    let file = File::open(path).map_err(RetentionError::io(path))?;
    let mut reader = HashingReader::new(ControlledReader::new(
        BufReader::with_capacity(READ_BUFFER_BYTES, file),
        control.clone(),
    ));
    let (digest, bytes) = reader.finish().map_err(RetentionError::io(path))?;
    Ok((encode_hex(&digest), bytes))
}

/// Read adapter that hashes and counts every byte handed to its consumer.
pub struct HashingReader<R> {
    inner: R,
    hasher: Sha256,
    bytes: u64,
}

impl<R: Read> HashingReader<R> {
    pub fn new(inner: R) -> Self {
        Self {
            inner,
            hasher: Sha256::new(),
            bytes: 0,
        }
    }

    /// Bytes handed to the consumer so far.
    pub(crate) fn bytes_read(&self) -> u64 {
        self.bytes
    }

    /// Consumes the unread tail so the digest covers the whole input, then returns
    /// (sha256, total bytes).
    pub fn finish(&mut self) -> io::Result<([u8; 32], u64)> {
        let mut buffer = vec![0u8; 64 * 1024];
        while self.read(&mut buffer)? > 0 {}
        let digest: [u8; 32] = std::mem::take(&mut self.hasher).finalize().into();
        Ok((digest, self.bytes))
    }
}

impl<R: Read> Read for HashingReader<R> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let read = self.inner.read(buf)?;
        self.hasher.update(&buf[..read]);
        self.bytes += read as u64;
        Ok(read)
    }
}

/// Write adapter that hashes and counts every byte accepted by the inner writer, so the sha256
/// of a file is known from the write itself, independent of any later re-read.
pub(crate) struct HashingWriter<W> {
    inner: W,
    hasher: Sha256,
    bytes: u64,
}

impl<W: Write> HashingWriter<W> {
    pub(crate) fn new(inner: W) -> Self {
        Self {
            inner,
            hasher: Sha256::new(),
            bytes: 0,
        }
    }

    /// (inner writer, sha256, total bytes written).
    pub(crate) fn finish(self) -> (W, [u8; 32], u64) {
        (self.inner, self.hasher.finalize().into(), self.bytes)
    }
}

impl<W: Write> Write for HashingWriter<W> {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        let written = self.inner.write(buf)?;
        self.hasher.update(&buf[..written]);
        self.bytes += written as u64;
        Ok(written)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.inner.flush()
    }
}

/// Writes `bytes` to `<path>.tmp`, fsyncs it and renames it over `path` (atomic replace).
pub(crate) fn write_file_atomic(path: &Path, bytes: &[u8]) -> Result<(), RetentionError> {
    let temp = temp_path_of(path);
    let mut file = OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(true)
        .open(&temp)
        .map_err(RetentionError::io(&temp))?;
    file.write_all(bytes).map_err(RetentionError::io(&temp))?;
    file.sync_all().map_err(RetentionError::io(&temp))?;
    drop(file);
    fs::rename(&temp, path).map_err(RetentionError::io(path))?;
    sync_parent_dir(path)
}

/// `<path>.tmp`, the only temporary name [`write_file_atomic`] uses.
pub(crate) fn temp_path_of(path: &Path) -> PathBuf {
    let mut name = path.as_os_str().to_os_string();
    name.push(".tmp");
    PathBuf::from(name)
}

/// Makes a completed rename durable. Unix: fsync the parent directory. Windows: not called — a
/// directory handle needs `FILE_FLAG_BACKUP_SEMANTICS` (`OpenOptionsExt::custom_flags`), and NTFS
/// journals the rename metadata itself; the unlink that depends on it runs a grace period later.
pub(crate) fn sync_parent_dir(path: &Path) -> Result<(), RetentionError> {
    #[cfg(unix)]
    {
        if let Some(parent) = path.parent() {
            File::open(parent)
                .and_then(|dir| dir.sync_all())
                .map_err(RetentionError::io(parent))?;
        }
    }
    #[cfg(not(unix))]
    let _ = path;
    Ok(())
}

pub(crate) fn create_dir_all(path: &Path) -> Result<(), RetentionError> {
    fs::create_dir_all(path).map_err(RetentionError::io(path))
}

/// Removes a directory tree strictly inside `archive_root` (never the root itself or anything
/// outside it). Missing directory = nothing to do.
pub(crate) fn remove_dir_inside(archive_root: &Path, dir: &Path) -> Result<(), RetentionError> {
    confine_to_root(archive_root, dir)?;
    match fs::remove_dir_all(dir) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(RetentionError::io(dir)(e)),
    }
}

/// Removes a file strictly inside `archive_root`. Missing file = nothing to do.
pub(crate) fn remove_file_inside(archive_root: &Path, file: &Path) -> Result<(), RetentionError> {
    confine_to_root(archive_root, file)?;
    match fs::remove_file(file) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(RetentionError::io(file)(e)),
    }
}

fn confine_to_root(archive_root: &Path, target: &Path) -> Result<(), RetentionError> {
    let escapes = target
        .components()
        .any(|c| matches!(c, std::path::Component::ParentDir));
    if escapes || target == archive_root || !target.starts_with(archive_root) {
        return Err(RetentionError::InvalidRequest(format!(
            "refusing to delete {} outside archive root {}",
            target.display(),
            archive_root.display()
        )));
    }
    Ok(())
}
