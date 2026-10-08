//! Storage-only reuse of exact typed token spans in one authenticated standalone artifact.
//! References never chain. Domain owners, state schemas and decision hashes are unchanged.
mod basis;
mod chunks;
mod measurement;
mod source;
mod writer;

pub use basis::CheckpointBasis;
pub(super) use basis::bounded_push;
pub use measurement::CheckpointReuseMeasurement;
pub(super) use source::Source;
pub(super) use writer::Sink;

use std::io::{Read, Write};
use std::path::Path;

use crypto_domain::ids::Digest32;

use super::artifact::{authenticate, open_authenticated_controlled};
use super::{CheckpointError, CheckpointLimits, CheckpointReadControl, Result};
use crate::ledger::CheckpointFile;

const MAGIC: &[u8; 8] = b"CV3CP002";
const END: u8 = 0;
const INLINE: u8 = 1;
const REFERENCE: u8 = 2;

fn invalid(reason: &str) -> CheckpointError {
    CheckpointError::Format(reason.into())
}

pub(super) fn read_u64(input: &mut impl Read) -> Result<u64> {
    let mut bytes = [0u8; 8];
    input.read_exact(&mut bytes)?;
    Ok(u64::from_le_bytes(bytes))
}

pub(super) fn write_pointer(
    output: &mut impl Write,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
) -> Result<()> {
    let size = pointer.path.len();
    if size == 0 || size > limits.max_scalar_bytes || size as u64 > limits.max_text_bytes {
        return Err(CheckpointError::Limit("basis path bytes"));
    }
    let size = u32::try_from(size).map_err(|_| CheckpointError::Limit("basis path bytes"))?;
    output.write_all(&pointer.sha256.0)?;
    output.write_all(&pointer.bytes.to_le_bytes())?;
    output.write_all(&size.to_le_bytes())?;
    output.write_all(pointer.path.as_bytes())?;
    Ok(())
}

pub(super) fn read_pointer(
    input: &mut impl Read,
    limits: CheckpointLimits,
) -> Result<CheckpointFile> {
    let mut hash = [0u8; 32];
    input.read_exact(&mut hash)?;
    let bytes = read_u64(input)?;
    let mut size = [0u8; 4];
    input.read_exact(&mut size)?;
    let size = u32::from_le_bytes(size) as usize;
    if size == 0 || size > limits.max_scalar_bytes || size as u64 > limits.max_text_bytes {
        return Err(CheckpointError::Limit("basis path bytes"));
    }
    let mut path = vec![0u8; size];
    input.read_exact(&mut path)?;
    Ok(CheckpointFile {
        sha256: Digest32(hash),
        bytes,
        path: String::from_utf8(path).map_err(|_| invalid("basis path is not UTF-8"))?,
    })
}

/// Authenticated direct dependency closure for retention/replica owners. No recursive references.
/// An empty result means standalone; it does not claim the typed state itself has been restored.
pub fn checkpoint_dependencies(
    root: &Path,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
) -> Result<Vec<CheckpointFile>> {
    checkpoint_dependencies_controlled(root, pointer, limits, &CheckpointReadControl::default())
}

pub fn checkpoint_dependencies_controlled(
    root: &Path,
    pointer: &CheckpointFile,
    limits: CheckpointLimits,
    control: &CheckpointReadControl,
) -> Result<Vec<CheckpointFile>> {
    let mut file = open_authenticated_controlled(root, pointer, limits, control)?;
    let mut magic = [0u8; 8];
    file.read_exact(&mut magic)?;
    let result = if &magic == super::framing::MAGIC {
        Vec::new()
    } else if &magic == MAGIC {
        let basis = read_pointer(&mut file, limits)?;
        let mut source = open_authenticated_controlled(root, &basis, limits, control)?;
        source.read_exact(&mut magic)?;
        if &magic != super::framing::MAGIC {
            return Err(invalid(
                "checkpoint basis must be standalone; chained references forbidden",
            ));
        }
        vec![basis]
    } else {
        return Err(invalid("artifact magic/version differs"));
    };
    authenticate(&mut file, pointer, limits)?;
    Ok(result)
}
