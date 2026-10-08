use super::super::artifact::{authenticate, confined};
use super::super::{CheckpointLimits, Result};
use super::chunks::{build_index, visit_chunks};
use super::reader::PackedFile;
use super::{END, INLINE, MAX_RANGES, REFERENCE, invalid, packed_checkpoint_path, write_header};
use crate::ledger::CheckpointFile;
use crate::retention::durable::sync_parent_dir;
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

static SEQUENCE: AtomicU64 = AtomicU64::new(0);
#[derive(Debug, serde::Serialize)]
pub struct PackedCheckpoint {
    pub original: CheckpointFile,
    pub physical: CheckpointFile,
    pub basis: CheckpointFile,
    pub index_bytes: usize,
    pub ranges: usize,
}
struct Staging(PathBuf);
impl Drop for Staging {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}
struct BoundedWriter<'a> {
    file: &'a mut File,
    bytes: u64,
    max: u64,
}
impl Write for BoundedWriter<'_> {
    fn write(&mut self, data: &[u8]) -> std::io::Result<usize> {
        if self
            .bytes
            .checked_add(data.len() as u64)
            .is_none_or(|n| n > self.max)
        {
            return Err(std::io::Error::other(
                "packed checkpoint publication byte limit",
            ));
        }
        let count = self.file.write(data)?;
        self.bytes += count as u64;
        Ok(count)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.file.flush()
    }
}

/// Verify both original files, create a bounded packed copy, reconstruct the original byte hash,
/// and only then publish write-once. Source and basis removal belong to a separately authorized
/// retention owner. `max_packed_bytes` is the caller's current physical zone allowance.
pub fn pack_checkpoint(
    root: &Path,
    original: &CheckpointFile,
    basis: &CheckpointFile,
    limits: CheckpointLimits,
    max_packed_bytes: u64,
    max_index_bytes: usize,
) -> Result<PackedCheckpoint> {
    limits.validate()?;
    for pointer in [original, basis] {
        if Path::new(&pointer.path)
            .file_name()
            .and_then(|value| value.to_str())
            != Some(&format!("{}.cpipc", pointer.sha256.to_hex()))
        {
            return Err(invalid("original filename differs from digest"));
        }
    }
    if original.path == basis.path
        || original.sha256 == basis.sha256
        || max_packed_bytes == 0
        || max_packed_bytes > limits.max_file_bytes
    {
        return Err(invalid("invalid publication identity/budget"));
    }
    let source_path = confined(root, &original.path)?;
    let mut source = File::open(&source_path)?;
    let mut reference = File::open(confined(root, &basis.path)?)?;
    authenticate(&mut source, original, limits)?;
    authenticate(&mut reference, basis, limits)?;
    for file in [&mut source, &mut reference] {
        let mut magic = [0u8; 8];
        file.read_exact(&mut magic)?;
        if &magic != super::super::framing::MAGIC {
            return Err(invalid("packing requires direct standalone originals"));
        }
        file.seek(SeekFrom::Start(0))?;
    }
    let index = build_index(&mut reference, basis.bytes, max_index_bytes)?;
    let index_bytes = index.capacity() * std::mem::size_of::<super::chunks::Chunk>();
    let parent = source_path
        .parent()
        .ok_or_else(|| invalid("missing source parent"))?;
    let temp = parent.join(format!(
        ".checkpoint-packed-{}-{}.partial",
        std::process::id(),
        SEQUENCE.fetch_add(1, Ordering::Relaxed)
    ));
    let mut staging_file = OpenOptions::new()
        .read(true)
        .write(true)
        .create_new(true)
        .open(&temp)?;
    let staging = Staging(temp);
    let mut output = BoundedWriter {
        file: &mut staging_file,
        bytes: 0,
        max: max_packed_bytes,
    };
    write_header(&mut output, original, basis, limits)?;
    let mut ranges = 0;
    visit_chunks(&mut source, original.bytes, |_, bytes, hash| {
        ranges += 1;
        if ranges > MAX_RANGES {
            return Err(invalid("range count limit"));
        }
        let matched = index
            .binary_search_by_key(&hash, |row| row.hash)
            .ok()
            .map(|slot| index[slot])
            .filter(|row| row.bytes == bytes.len());
        if let Some(span) = matched {
            output.write_all(&[REFERENCE])?;
            output.write_all(&span.offset.to_le_bytes())?;
            output.write_all(&(span.bytes as u64).to_le_bytes())?;
        } else {
            output.write_all(&[INLINE])?;
            output.write_all(&(bytes.len() as u64).to_le_bytes())?;
            output.write_all(bytes)?;
        }
        Ok(())
    })?;
    output.write_all(&[END])?;
    output.flush()?;
    staging_file.sync_all()?;
    staging_file.seek(SeekFrom::Start(0))?;
    let relative = packed_checkpoint_path(original);
    let mut packed = PackedFile::from_file(root, original, limits, relative.clone(), staging_file)?;
    authenticate(&mut packed, original, limits)?;
    authenticate(&mut source, original, limits)?;
    authenticate(&mut reference, basis, limits)?;
    let physical = packed.physical_pointer().clone();
    drop(packed);
    let final_path = parent
        .join(
            source_path
                .file_name()
                .ok_or_else(|| invalid("source filename"))?,
        )
        .with_extension("cpipc.packed");
    // The API only accepts native content-addressed .cpipc paths, so alias naming is unambiguous.
    if root.join(&relative).canonicalize().is_ok() {
        let mut existing = PackedFile::open(root, original, limits)?;
        authenticate(&mut existing, original, limits)?;
        if existing.physical_pointer() != &physical {
            return Err(invalid("existing packed representation differs"));
        }
    } else {
        if source_path.extension().and_then(|value| value.to_str()) != Some("cpipc") {
            return Err(invalid("original filename extension differs"));
        }
        fs::hard_link(&staging.0, &final_path)?;
        sync_parent_dir(&final_path).map_err(|error| invalid(&error.to_string()))?;
    }
    Ok(PackedCheckpoint {
        original: original.clone(),
        physical,
        basis: basis.clone(),
        index_bytes,
        ranges,
    })
}
