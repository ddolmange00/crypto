use super::super::artifact::{authenticate, confined};
use super::super::read_control::{CheckpointReadControl, ControlledReader};
use super::super::{CheckpointLimits, Result, SNAPSHOT_TAG};
use super::{END, INLINE, MAX_RANGES, REFERENCE, invalid, packed_checkpoint_path, read_header};
use crate::ledger::CheckpointFile;
use crypto_domain::canonical::TaggedHasher;
use crypto_domain::ids::Digest32;
use std::fs::File;
use std::io::{self, Read, Seek, SeekFrom};
use std::path::Path;

pub(in crate::checkpoint) enum ArtifactFile {
    Direct(ControlledReader<File>),
    Packed(PackedFile),
}
impl ArtifactFile {
    pub(in crate::checkpoint) fn verify_storage(&mut self, limits: CheckpointLimits) -> Result<()> {
        if let Self::Packed(packed) = self {
            packed.verify_physical(limits)?;
        }
        Ok(())
    }
    pub(in crate::checkpoint) fn open(
        root: &Path,
        pointer: &CheckpointFile,
        limits: CheckpointLimits,
        control: &CheckpointReadControl,
    ) -> Result<Self> {
        match std::fs::symlink_metadata(root.join(&pointer.path)) {
            Ok(_) => Ok(Self::Direct(ControlledReader::new(
                File::open(confined(root, &pointer.path)?)?,
                control.clone(),
            ))),
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(Self::Packed(
                PackedFile::open_controlled(root, pointer, limits, control)?,
            )),
            Err(error) => Err(error.into()),
        }
    }
    pub(in crate::checkpoint) fn physical_files(
        &mut self,
        pointer: &CheckpointFile,
    ) -> Result<Vec<CheckpointFile>> {
        Ok(match self {
            Self::Direct(_) => vec![pointer.clone()],
            Self::Packed(file) => vec![file.physical.clone(), file.basis_pointer.clone()],
        })
    }
}
impl Read for ArtifactFile {
    fn read(&mut self, bytes: &mut [u8]) -> io::Result<usize> {
        match self {
            Self::Direct(file) => file.read(bytes),
            Self::Packed(file) => file.read(bytes),
        }
    }
}
impl Seek for ArtifactFile {
    fn seek(&mut self, position: SeekFrom) -> io::Result<u64> {
        match self {
            Self::Direct(file) => file.seek(position),
            Self::Packed(file) => file.seek(position),
        }
    }
}

struct Range {
    start: u64,
    offset: u64,
    bytes: u64,
    basis: bool,
}
pub(in crate::checkpoint) struct PackedFile {
    file: ControlledReader<File>,
    basis: ControlledReader<File>,
    basis_pointer: CheckpointFile,
    physical: CheckpointFile,
    ranges: Vec<Range>,
    bytes: u64,
    position: u64,
}
impl PackedFile {
    pub(super) fn basis_pointer(&self) -> &CheckpointFile {
        &self.basis_pointer
    }
    pub(super) fn verify_physical(&mut self, limits: CheckpointLimits) -> Result<()> {
        authenticate(&mut self.file, &self.physical, limits)?;
        authenticate(&mut self.basis, &self.basis_pointer, limits)?;
        Ok(())
    }
    pub(super) fn physical_pointer(&self) -> &CheckpointFile {
        &self.physical
    }
    pub(super) fn open(
        root: &Path,
        pointer: &CheckpointFile,
        limits: CheckpointLimits,
    ) -> Result<Self> {
        Self::open_controlled(root, pointer, limits, &CheckpointReadControl::default())
    }
    fn open_controlled(
        root: &Path,
        pointer: &CheckpointFile,
        limits: CheckpointLimits,
        control: &CheckpointReadControl,
    ) -> Result<Self> {
        control.check()?;
        let relative = packed_checkpoint_path(pointer);
        let file = File::open(confined(root, &relative)?)?;
        Self::from_file_controlled(root, pointer, limits, relative, file, control)
    }
    pub(super) fn from_file(
        root: &Path,
        pointer: &CheckpointFile,
        limits: CheckpointLimits,
        relative: String,
        file: File,
    ) -> Result<Self> {
        Self::from_file_controlled(
            root,
            pointer,
            limits,
            relative,
            file,
            &CheckpointReadControl::default(),
        )
    }
    fn from_file_controlled(
        root: &Path,
        pointer: &CheckpointFile,
        limits: CheckpointLimits,
        relative: String,
        file: File,
        control: &CheckpointReadControl,
    ) -> Result<Self> {
        let mut file = ControlledReader::new(file, control.clone());
        let physical = physical_pointer(&mut file, relative, limits)?;
        let basis_pointer = read_header(&mut file, pointer, limits)?;
        // Deliberately direct: no archive chain and no path-error fallback to another source.
        let mut basis = ControlledReader::new(
            File::open(confined(root, &basis_pointer.path)?)?,
            control.clone(),
        );
        authenticate(&mut basis, &basis_pointer, limits)?;
        let mut magic = [0u8; 8];
        basis.read_exact(&mut magic)?;
        if &magic != super::super::framing::MAGIC {
            return Err(invalid("basis must be a direct standalone checkpoint"));
        }
        let mut ranges = Vec::new();
        let mut bytes = 0u64;
        loop {
            let mut tag = [0u8; 1];
            file.read_exact(&mut tag)?;
            if tag[0] == END {
                if file.stream_position()? != physical.bytes || bytes != pointer.bytes {
                    return Err(invalid("end, trailing bytes, or original length differs"));
                }
                break;
            }
            if ranges.len() >= MAX_RANGES {
                return Err(invalid("range count limit"));
            }
            let (basis, offset, length) = match tag[0] {
                INLINE => {
                    let length = super::super::reuse::read_u64(&mut file)?;
                    (false, file.stream_position()?, length)
                }
                REFERENCE => {
                    let offset = super::super::reuse::read_u64(&mut file)?;
                    let length = super::super::reuse::read_u64(&mut file)?;
                    (true, offset, length)
                }
                _ => return Err(invalid("unknown range tag")),
            };
            let end = bytes
                .checked_add(length)
                .filter(|n| *n <= pointer.bytes)
                .ok_or_else(|| invalid("expanded length limit"))?;
            let source_end = offset
                .checked_add(length)
                .filter(|n| {
                    *n <= if basis {
                        basis_pointer.bytes
                    } else {
                        physical.bytes
                    }
                })
                .ok_or_else(|| invalid("range outside source"))?;
            if length == 0 {
                return Err(invalid("empty range"));
            }
            if ranges.len() == ranges.capacity() {
                ranges
                    .try_reserve_exact((MAX_RANGES - ranges.len()).min(1024))
                    .map_err(|_| invalid("range index allocation"))?;
            }
            ranges.push(Range {
                start: bytes,
                offset,
                bytes: length,
                basis,
            });
            bytes = end;
            if !basis {
                file.seek(SeekFrom::Start(source_end))?;
            }
        }
        // The original must be standalone too: physical packing and token reuse have separate
        // owners and dependency edges; old V1 bytes are the only archival input to this format.
        let mut packed = Self {
            file,
            basis,
            basis_pointer,
            physical,
            ranges,
            bytes,
            position: 0,
        };
        packed.read_exact(&mut magic)?;
        if &magic != super::super::framing::MAGIC {
            return Err(invalid("original must be standalone"));
        }
        packed.seek(SeekFrom::Start(0))?;
        Ok(packed)
    }
}
impl Read for PackedFile {
    fn read(&mut self, output: &mut [u8]) -> io::Result<usize> {
        if output.is_empty() || self.position >= self.bytes {
            return Ok(0);
        }
        let index = self
            .ranges
            .partition_point(|range| range.start <= self.position)
            - 1;
        let range = &self.ranges[index];
        let within = self.position - range.start;
        let count = output.len().min((range.bytes - within) as usize);
        let input = if range.basis {
            &mut self.basis
        } else {
            &mut self.file
        };
        input.seek(SeekFrom::Start(range.offset + within))?;
        input.read_exact(&mut output[..count])?;
        self.position += count as u64;
        Ok(count)
    }
}
impl Seek for PackedFile {
    fn seek(&mut self, position: SeekFrom) -> io::Result<u64> {
        let next = match position {
            SeekFrom::Start(value) => i128::from(value),
            SeekFrom::End(value) => i128::from(self.bytes) + i128::from(value),
            SeekFrom::Current(value) => i128::from(self.position) + i128::from(value),
        };
        self.position = u64::try_from(next)
            .map_err(|_| io::Error::new(io::ErrorKind::InvalidInput, "packed seek outside u64"))?;
        Ok(self.position)
    }
}

fn physical_pointer(
    file: &mut ControlledReader<File>,
    path: String,
    limits: CheckpointLimits,
) -> Result<CheckpointFile> {
    if file.inner.metadata()?.len() > limits.max_file_bytes {
        return Err(invalid("physical file limit"));
    }
    let mut hash = TaggedHasher::new(SNAPSHOT_TAG);
    let mut bytes = 0u64;
    let mut buffer = [0u8; 65536];
    loop {
        let count = file.read(&mut buffer)?;
        if count == 0 {
            break;
        }
        bytes += count as u64;
        if bytes > limits.max_file_bytes {
            return Err(invalid("physical file grew past limit"));
        }
        hash.update(&buffer[..count]);
    }
    file.seek(SeekFrom::Start(0))?;
    Ok(CheckpointFile {
        path,
        bytes,
        sha256: Digest32(hash.finalize()),
    })
}
