//! One bounded verification catalog for physical checkpoint copies. This is a publication
//! receipt, never deletion authority. The native caller holds the original ledger writer lease.
use super::super::artifact::{authenticate, confined};
use super::super::{CheckpointLimits, Result};
use super::reader::PackedFile;
use super::{PackedCheckpoint, invalid, packed_checkpoint_path};
use crate::ledger::CheckpointFile;
use crate::retention::durable::sync_parent_dir;
use serde::{Deserialize, Serialize};
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

pub const PACKED_CATALOG_FILE: &str = "packed_catalog.v1.json";
const SCHEMA: &str = "crypto.v3.checkpoint_packed_catalog.v1";
static STAGING_ID: AtomicU64 = AtomicU64::new(0);

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PackedCheckpointReceipt {
    pub original: CheckpointFile,
    pub physical: CheckpointFile,
    pub basis: CheckpointFile,
    /// First successful byte-exact re-verification followed by durable catalog publication.
    pub verified_at_ms: i64,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Catalog {
    schema: String,
    receipts: Vec<PackedCheckpointReceipt>,
}

fn validate_receipt(
    row: &PackedCheckpointReceipt,
    directory: &str,
    limits: CheckpointLimits,
) -> Result<()> {
    for pointer in [&row.original, &row.physical, &row.basis] {
        if pointer.bytes == 0 || pointer.bytes > limits.max_file_bytes {
            return Err(invalid("catalog pointer byte ceiling"));
        }
        if pointer.path.rsplit_once('/').map(|(parent, _)| parent) != Some(directory) {
            return Err(invalid("catalog pointer outside checkpoint owner"));
        }
    }
    if row.verified_at_ms < 0
        || row.original == row.basis
        || row.physical.path != packed_checkpoint_path(&row.original)
        || [&row.original, &row.basis]
            .iter()
            .any(|pointer| pointer.path != format!("{directory}/{}.cpipc", pointer.sha256.to_hex()))
    {
        return Err(invalid("catalog identity or verification time differs"));
    }
    Ok(())
}

/// Bounded metadata only. A receipt's presence does not substitute for physical re-verification.
pub fn read_packed_checkpoint_receipts(
    root: &Path,
    directory: &str,
    limits: CheckpointLimits,
    max_catalog_bytes: usize,
) -> Result<Vec<PackedCheckpointReceipt>> {
    limits.validate()?;
    if max_catalog_bytes == 0 {
        return Err(invalid("catalog byte ceiling is zero"));
    }
    let path = confined(root, directory)?.join(PACKED_CATALOG_FILE);
    match fs::symlink_metadata(&path) {
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Ok(metadata) if metadata.is_file() && !metadata.file_type().is_symlink() => {}
        _ => return Err(invalid("catalog is not a regular original file")),
    }
    let mut raw = Vec::new();
    File::open(path)?
        .take((max_catalog_bytes as u64).saturating_add(1))
        .read_to_end(&mut raw)?;
    if raw.len() > max_catalog_bytes {
        return Err(invalid("catalog byte ceiling"));
    }
    let catalog: Catalog = serde_json::from_slice(&raw).map_err(|e| invalid(&e.to_string()))?;
    if catalog.schema != SCHEMA
        || !catalog
            .receipts
            .windows(2)
            .all(|rows| rows[0].original.path < rows[1].original.path)
    {
        return Err(invalid("catalog schema/order/duplicate identity"));
    }
    for row in &catalog.receipts {
        validate_receipt(row, directory, limits)?;
    }
    Ok(catalog.receipts)
}

struct Staging(PathBuf);
impl Drop for Staging {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}
struct LimitedBytes {
    bytes: Vec<u8>,
    maximum: usize,
}
impl Write for LimitedBytes {
    fn write(&mut self, value: &[u8]) -> std::io::Result<usize> {
        if self
            .bytes
            .len()
            .checked_add(value.len())
            .is_none_or(|size| size > self.maximum)
        {
            return Err(std::io::Error::other("packed catalog byte ceiling"));
        }
        self.bytes.extend_from_slice(value);
        Ok(value.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

/// The caller reserves catalog staging + publication in its physical zone budget and holds the
/// native writer lease throughout. Repeated verification preserves the FIRST timestamp. No raw
/// checkpoint is removed, no command/authority/economic record is fabricated.
pub fn record_packed_checkpoint_verification(
    root: &Path,
    directory: &str,
    packed: &PackedCheckpoint,
    limits: CheckpointLimits,
    max_catalog_bytes: usize,
    now_ms: i64,
) -> Result<PackedCheckpointReceipt> {
    let receipt = PackedCheckpointReceipt {
        original: packed.original.clone(),
        physical: packed.physical.clone(),
        basis: packed.basis.clone(),
        verified_at_ms: now_ms,
    };
    validate_receipt(&receipt, directory, limits)?;
    let mut receipts = read_packed_checkpoint_receipts(root, directory, limits, max_catalog_bytes)?;
    verify_packed_checkpoint_receipt(root, directory, &receipt, limits)?;
    let slot = match receipts.binary_search_by(|row| row.original.path.cmp(&receipt.original.path))
    {
        Ok(index) => {
            let original = &receipts[index];
            if original.original != receipt.original
                || original.physical != receipt.physical
                || original.basis != receipt.basis
                || now_ms < original.verified_at_ms
            {
                return Err(invalid(
                    "catalog existing receipt conflict or backward time",
                ));
            }
            return Ok(original.clone());
        }
        Err(index) => index,
    };
    receipts.insert(slot, receipt.clone());
    let mut encoded = LimitedBytes {
        bytes: Vec::new(),
        maximum: max_catalog_bytes,
    };
    serde_json::to_writer(
        &mut encoded,
        &Catalog {
            schema: SCHEMA.into(),
            receipts,
        },
    )
    .map_err(|error| invalid(&error.to_string()))?;
    let parent = confined(root, directory)?;
    let id = STAGING_ID.fetch_add(1, Ordering::Relaxed);
    let partial = parent.join(format!(
        ".packed-catalog-{}-{id}.partial",
        std::process::id()
    ));
    let mut output = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(&partial)?;
    let staging = Staging(partial);
    output.write_all(&encoded.bytes)?;
    output.sync_all()?;
    drop(output);
    let destination = parent.join(PACKED_CATALOG_FILE);
    fs::rename(&staging.0, &destination)?;
    sync_parent_dir(&destination).map_err(|error| invalid(&error.to_string()))?;
    Ok(receipt)
}

/// Independently authenticate the physical copy even while its original is still present.
/// No timestamp update, file publication or original removal occurs.
pub fn verify_packed_checkpoint_receipt(
    root: &Path,
    directory: &str,
    receipt: &PackedCheckpointReceipt,
    limits: CheckpointLimits,
) -> Result<()> {
    limits.validate()?;
    validate_receipt(receipt, directory, limits)?;
    let mut file = PackedFile::open(root, &receipt.original, limits)?;
    authenticate(&mut file, &receipt.original, limits)?;
    file.verify_physical(limits)?;
    if file.physical_pointer() != &receipt.physical || file.basis_pointer() != &receipt.basis {
        return Err(invalid("catalog publication physical identity changed"));
    }
    Ok(())
}
