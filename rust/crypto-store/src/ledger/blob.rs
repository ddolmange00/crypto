//! Digest path of oversized payloads (ARCHITECTURE.md §6-2 "초과 = content-addressed 파일 + digest
//! 행", T116): the canonical payload bytes go to `<ledger file name>.blobs/<sha256>.json` (plain
//! SHA-256 of the bytes, like checkpoint files), written outside the ledger transaction with
//! temp + fsync + rename, and the ledger row carries only [`ExternalPayloadRef`]. Writing the
//! same content twice is a no-op after verifying the existing file; a file with the right name
//! but other content is refused, never overwritten.
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use crypto_domain::ids::Digest32;
use sha2::{Digest, Sha256};

use super::error::LedgerError;
use super::record::ExternalPayloadRef;
use crate::retention::durable::{create_dir_all, write_file_atomic};

/// `<ledger file name>.blobs` next to the ledger.
pub fn blob_dir_of(ledger_path: &Path) -> PathBuf {
    let mut name = ledger_path.as_os_str().to_os_string();
    name.push(".blobs");
    PathBuf::from(name)
}

pub fn blob_path(blob_dir: &Path, reference: &ExternalPayloadRef) -> PathBuf {
    blob_dir.join(format!("{}.json", reference.sha256.to_hex()))
}

pub(crate) fn reference_of(bytes: &[u8]) -> ExternalPayloadRef {
    ExternalPayloadRef {
        sha256: Digest32(Sha256::digest(bytes).into()),
        bytes: bytes.len() as u64,
    }
}

/// Stores `bytes` durably under its content address and returns the reference.
pub(crate) fn write_blob(blob_dir: &Path, bytes: &[u8]) -> Result<ExternalPayloadRef, LedgerError> {
    let reference = reference_of(bytes);
    let path = blob_path(blob_dir, &reference);
    match read_blob(blob_dir, &reference) {
        Ok(_) => return Ok(reference),
        Err(LedgerError::Io { source, .. }) if source.kind() == io::ErrorKind::NotFound => {}
        Err(error) => return Err(error),
    }
    create_dir_all(blob_dir).map_err(|error| LedgerError::ExternalPayload {
        path: blob_dir.to_path_buf(),
        reason: error.to_string(),
    })?;
    write_file_atomic(&path, bytes).map_err(|error| match error {
        crate::retention::RetentionError::Io { path, source } => LedgerError::io(&path)(source),
        other => LedgerError::ExternalPayload {
            path: path.clone(),
            reason: other.to_string(),
        },
    })?;
    Ok(reference)
}

/// Reads a stored payload and verifies its length and SHA-256 against the reference.
pub(crate) fn read_blob(
    blob_dir: &Path,
    reference: &ExternalPayloadRef,
) -> Result<Vec<u8>, LedgerError> {
    let path = blob_path(blob_dir, reference);
    let bytes = fs::read(&path).map_err(LedgerError::io(&path))?;
    if reference_of(&bytes) != *reference {
        return Err(LedgerError::ExternalPayload {
            path,
            reason: format!(
                "content does not match sha256 {} / {} bytes",
                reference.sha256.to_hex(),
                reference.bytes
            ),
        });
    }
    Ok(bytes)
}
