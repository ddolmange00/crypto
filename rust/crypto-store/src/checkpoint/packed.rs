//! Lossless physical compaction of old standalone checkpoints. The ledger's original byte
//! length and tagged SHA remain the authority; decoding reconstructs those exact bytes.
//! One direct standalone basis only. Publication never removes the original or its basis.
mod catalog;
mod chunks;
mod reader;
mod writer;

pub use catalog::{
    PACKED_CATALOG_FILE, PackedCheckpointReceipt, read_packed_checkpoint_receipts,
    record_packed_checkpoint_verification, verify_packed_checkpoint_receipt,
};
pub(super) use reader::ArtifactFile;
pub use writer::{PackedCheckpoint, pack_checkpoint};

use super::{CheckpointError, CheckpointLimits, Result};
use crate::ledger::CheckpointFile;
use std::io::{Read, Write};
use std::path::Path;

const MAGIC: &[u8; 8] = b"CV3BP001";
const END: u8 = 0;
const INLINE: u8 = 1;
const REFERENCE: u8 = 2;
// Wire-format resource bound, independent of trading policies. A range occupies 32 bytes.
const MAX_RANGES: usize = 131_072;

fn invalid(reason: &str) -> CheckpointError {
    CheckpointError::Format(format!("packed checkpoint: {reason}"))
}

pub fn packed_checkpoint_path(pointer: &CheckpointFile) -> String {
    format!("{}.packed", pointer.path)
}

/// Physical closure for this checkpoint, including token-reuse and packed-original bases. Each
/// returned pointer authenticates actual on-disk bytes (same artifact tag), not virtual bytes.
pub fn checkpoint_physical_files(
    root: &Path,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
) -> Result<Vec<CheckpointFile>> {
    let mut file = super::artifact::open_authenticated(root, pointer, limits)?;
    let mut files = file.physical_files(pointer)?;
    for basis in super::reuse::checkpoint_dependencies(root, pointer, limits)? {
        files.extend(
            super::artifact::open_authenticated(root, &basis, limits)?.physical_files(&basis)?,
        );
    }
    files.sort_unstable_by(|a, b| a.path.cmp(&b.path));
    if files
        .windows(2)
        .any(|pair| pair[0].path == pair[1].path && pair[0] != pair[1])
    {
        return Err(invalid("conflicting physical dependency identities"));
    }
    files.dedup();
    Ok(files)
}

fn read_header(
    input: &mut impl Read,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
) -> Result<CheckpointFile> {
    let mut magic = [0u8; 8];
    input.read_exact(&mut magic)?;
    if &magic != MAGIC {
        return Err(invalid("magic/version differs"));
    }
    let mut hash = [0u8; 32];
    input.read_exact(&mut hash)?;
    let size = super::reuse::read_u64(input)?;
    if hash != pointer.sha256.0 || size != pointer.bytes {
        return Err(invalid("original identity differs"));
    }
    let basis = super::reuse::read_pointer(input, limits)?;
    if basis.path == pointer.path || basis.sha256 == pointer.sha256 {
        return Err(invalid("self reference"));
    }
    Ok(basis)
}

fn write_header(
    output: &mut impl Write,
    pointer: &CheckpointFile,
    basis: &CheckpointFile,
    limits: CheckpointLimits,
) -> Result<()> {
    output.write_all(MAGIC)?;
    output.write_all(&pointer.sha256.0)?;
    output.write_all(&pointer.bytes.to_le_bytes())?;
    super::reuse::write_pointer(output, basis, limits)
}
