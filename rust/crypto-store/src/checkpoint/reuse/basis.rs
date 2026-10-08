use super::super::packed::ArtifactFile;
use std::cell::Cell;
use std::path::{Path, PathBuf};

use crypto_domain::ids::Digest32;

use super::super::artifact::{
    HashReader, authenticate, open_authenticated, open_authenticated_controlled,
};
use super::super::framing::FrameSource;
use super::super::token::TokenSource;
use super::super::{CheckpointError, CheckpointLimits, CheckpointReadControl, Result};
use super::chunks::{Chunks, Span};
use super::invalid;
use crate::ledger::CheckpointFile;

#[derive(Clone, Copy)]
struct Frame {
    offset: u64,
    start: u64,
}

#[derive(Clone, Copy)]
pub(super) struct Reference {
    pub offset: u64,
    pub skip: u64,
    pub rows: u64,
}

/// Session-owned immutable basis index. Only SHA-256 and bounded offsets are retained in RAM.
/// Preparing it cannot mutate the basis, publish state, or grant a native recovery authority.
pub struct CheckpointBasis {
    root: PathBuf,
    pointer: CheckpointFile,
    limits: CheckpointLimits,
    chunks: Vec<(Digest32, Span)>,
    frames: Vec<Frame>,
}

impl CheckpointBasis {
    /// `max_index_bytes` bounds the combined allocated capacities of the two fixed-width indices.
    /// It is caller policy; artifact lengths cannot allocate an unbounded index.
    pub fn prepare(
        root: &Path,
        pointer: &CheckpointFile,
        limits: CheckpointLimits,
        max_index_bytes: usize,
    ) -> Result<Self> {
        Self::prepare_controlled(
            root,
            pointer,
            limits,
            max_index_bytes,
            &CheckpointReadControl::default(),
        )
    }

    /// Cancellation applies only to assembly; the resulting basis never inhibits final writes.
    pub fn prepare_controlled(
        root: &Path,
        pointer: &CheckpointFile,
        limits: CheckpointLimits,
        max_index_bytes: usize,
        control: &CheckpointReadControl,
    ) -> Result<Self> {
        let mut file = open_authenticated_controlled(root, pointer, limits, control)?;
        let exceeded = Cell::new(false);
        let mut source = FrameSource::new(HashReader::new(&mut file, limits, &exceeded), limits)?;
        let mut chunks = Chunks::new(limits);
        let mut index = Vec::new();
        let mut frames: Vec<Frame> = Vec::new();
        while source.peek()?.is_some() {
            let (offset, start, _) = source
                .frame_location()
                .ok_or_else(|| invalid("missing basis frame"))?;
            if frames.last().is_none_or(|frame| frame.offset != offset) {
                bounded_push(
                    &mut frames,
                    Frame { offset, start },
                    allocated(&index),
                    max_index_bytes,
                )?;
            }
            let token = source.take()?;
            if chunks.must_flush_before(token)
                && let Some(chunk) = chunks.finish_chunk()
            {
                bounded_push(&mut index, chunk, allocated(&frames), max_index_bytes)?;
            }
            if chunks.push(token)?
                && let Some(chunk) = chunks.finish_chunk()
            {
                bounded_push(&mut index, chunk, allocated(&frames), max_index_bytes)?;
            }
        }
        if let Some(chunk) = chunks.finish_chunk() {
            bounded_push(&mut index, chunk, allocated(&frames), max_index_bytes)?;
        }
        source.finish()?.verify(pointer)?;
        authenticate(&mut file, pointer, limits)?;
        // Exact duplicates choose the earliest span deterministically, independent of allocation.
        index.sort_unstable_by_key(|(hash, span)| (*hash, span.start));
        index.dedup_by_key(|(hash, _)| *hash);
        control.check()?;
        Ok(Self {
            root: root.canonicalize()?,
            pointer: pointer.clone(),
            limits,
            chunks: index,
            frames,
        })
    }

    pub fn pointer(&self) -> &CheckpointFile {
        &self.pointer
    }

    pub fn index_bytes(&self) -> usize {
        allocated(&self.chunks) + allocated(&self.frames)
    }

    pub(in crate::checkpoint) fn authenticate(&self, root: &Path) -> Result<ArtifactFile> {
        if root.canonicalize()? != self.root {
            return Err(invalid("checkpoint basis belongs to a different root"));
        }
        open_authenticated(root, &self.pointer, self.limits)
    }

    pub(in crate::checkpoint) fn authenticate_handle(&self, file: &mut ArtifactFile) -> Result<()> {
        authenticate(file, &self.pointer, self.limits)?;
        file.verify_storage(self.limits)
    }

    pub(super) fn lookup(&self, hash: Digest32, rows: usize) -> Option<Reference> {
        let index = self
            .chunks
            .binary_search_by_key(&hash, |(hash, _)| *hash)
            .ok()?;
        let span = self.chunks[index].1;
        if span.rows != rows {
            return None;
        }
        let index = self
            .frames
            .partition_point(|frame| frame.start <= span.start)
            .checked_sub(1)?;
        let frame = self.frames[index];
        Some(Reference {
            offset: frame.offset,
            skip: span.start - frame.start,
            rows: rows as u64,
        })
    }
}

fn allocated<T>(values: &Vec<T>) -> usize {
    values.capacity() * std::mem::size_of::<T>()
}

pub(in crate::checkpoint) fn bounded_push<T>(
    values: &mut Vec<T>,
    value: T,
    other_bytes: usize,
    max: usize,
) -> Result<()> {
    let remaining = max
        .checked_sub(other_bytes)
        .ok_or(CheckpointError::Limit("basis index bytes"))?;
    let slots = remaining / std::mem::size_of::<T>();
    if values.len() >= slots {
        return Err(CheckpointError::Limit("basis index bytes"));
    }
    if values.len() == values.capacity() {
        let capacity = values.capacity().saturating_mul(2).max(16).min(slots);
        values
            .try_reserve_exact(capacity - values.len())
            .map_err(|_| CheckpointError::Limit("basis index allocation"))?;
    }
    values.push(value);
    Ok(())
}
