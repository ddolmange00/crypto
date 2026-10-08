use super::super::{CheckpointError, Result};
use crypto_domain::ids::Digest32;
use sha2::{Digest, Sha256};
use std::io::Read;

// Stable codec boundaries. Rolling values select boundaries only; SHA-256 selects exact spans.
const MIN: usize = 1024;
const MAX: usize = 32768;
const MASK: u64 = 4095;
fn gear(mut value: u64) -> u64 {
    value = value.wrapping_add(0x9e3779b97f4a7c15);
    value = (value ^ (value >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
    value = (value ^ (value >> 27)).wrapping_mul(0x94d049bb133111eb);
    value ^ (value >> 31)
}

pub(super) fn visit_chunks(
    input: &mut impl Read,
    maximum: u64,
    mut visit: impl FnMut(u64, &[u8], Digest32) -> Result<()>,
) -> Result<()> {
    let mut buffer = [0u8; 65536];
    let mut chunk = Vec::with_capacity(MAX);
    let mut start = 0u64;
    let mut hash = 0u64;
    loop {
        let count = input.read(&mut buffer)?;
        if count == 0 {
            break;
        }
        for byte in &buffer[..count] {
            chunk.push(*byte);
            if start
                .checked_add(chunk.len() as u64)
                .is_none_or(|n| n > maximum)
            {
                return Err(CheckpointError::Limit("packed original bytes"));
            }
            hash = hash.wrapping_shl(1).wrapping_add(gear(u64::from(*byte)));
            if chunk.len() == MAX || chunk.len() >= MIN && hash & MASK == 0 {
                visit(start, &chunk, Digest32(Sha256::digest(&chunk).into()))?;
                start += chunk.len() as u64;
                chunk.clear();
                hash = 0;
            }
        }
    }
    if !chunk.is_empty() {
        visit(start, &chunk, Digest32(Sha256::digest(&chunk).into()))?;
    }
    Ok(())
}

#[derive(Clone, Copy)]
pub(super) struct Chunk {
    pub hash: Digest32,
    pub offset: u64,
    pub bytes: usize,
}

pub(super) fn build_index(
    input: &mut impl Read,
    maximum: u64,
    budget: usize,
) -> Result<Vec<Chunk>> {
    let mut index = Vec::new();
    visit_chunks(input, maximum, |offset, bytes, hash| {
        super::super::reuse::bounded_push(
            &mut index,
            Chunk {
                hash,
                offset,
                bytes: bytes.len(),
            },
            0,
            budget,
        )
    })?;
    index.sort_unstable_by_key(|row| (row.hash, row.offset));
    index.dedup_by_key(|row| row.hash);
    Ok(index)
}
