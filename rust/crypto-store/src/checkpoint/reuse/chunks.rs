//! Content boundaries on exact typed tokens, independent of their original IPC frame offsets.
//! The weak rolling value chooses boundaries only; references use domain-separated SHA-256.
use crypto_domain::canonical::TaggedHasher;
use crypto_domain::ids::Digest32;

use super::super::token::Token;
use super::super::{CheckpointError, CheckpointLimits, Result};

pub(super) const CHUNK_TAG: &str = "crypto.v3.CheckpointTokenChunk.v1";
// # unverified initial: storage chunking, never a trading or admission threshold.
const MIN_ROWS: usize = 256;
const BOUNDARY_MASK: u64 = 1023;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) struct Span {
    pub start: u64,
    pub rows: usize,
}

pub(super) struct Chunks {
    hash: TaggedHasher,
    rolling: u64,
    rows: usize,
    text: usize,
    total_rows: u64,
    total_text: u64,
    limits: CheckpointLimits,
}

pub(super) fn variable_bytes(token: Token<'_>) -> usize {
    match token {
        Token::Text(value) => value.len(),
        Token::Bytes(value) => value.len(),
        Token::I128(_) | Token::U128(_) => 16,
        _ => 0,
    }
}

impl Chunks {
    pub(super) fn new(limits: CheckpointLimits) -> Self {
        Self {
            hash: TaggedHasher::new(CHUNK_TAG),
            rolling: 0,
            rows: 0,
            text: 0,
            total_rows: 0,
            total_text: 0,
            limits,
        }
    }

    /// Flush before accepting a token that cannot fit the current bounded columnar batch.
    pub(super) fn must_flush_before(&self, token: Token<'_>) -> bool {
        self.rows > 0
            && (self.rows == self.limits.frame_rows
                || self
                    .text
                    .checked_add(variable_bytes(token))
                    .is_none_or(|bytes| bytes > self.limits.frame_text_bytes))
    }

    /// All caller limits apply to the expanded stream, including tokens later stored as references.
    pub(super) fn push(&mut self, token: Token<'_>) -> Result<bool> {
        let size = variable_bytes(token);
        if size > self.limits.max_scalar_bytes || size > self.limits.frame_text_bytes {
            return Err(CheckpointError::Limit("scalar bytes"));
        }
        let rows = self
            .rows
            .checked_add(1)
            .ok_or(CheckpointError::Limit("frame rows"))?;
        let text = self
            .text
            .checked_add(size)
            .ok_or(CheckpointError::Limit("frame text bytes"))?;
        if rows > self.limits.frame_rows || text > self.limits.frame_text_bytes {
            return Err(CheckpointError::Limit(
                "chunk not flushed at frame boundary",
            ));
        }
        let estimate = (rows as u64)
            .checked_mul(32)
            .and_then(|bytes| bytes.checked_add(text as u64))
            .and_then(|bytes| bytes.checked_add(512));
        if estimate.is_none_or(|bytes| bytes > self.limits.max_frame_uncompressed_bytes) {
            return Err(CheckpointError::Limit("frame uncompressed bytes"));
        }
        self.total_rows = self
            .total_rows
            .checked_add(1)
            .ok_or(CheckpointError::Limit("tokens"))?;
        self.total_text = self
            .total_text
            .checked_add(size as u64)
            .ok_or(CheckpointError::Limit("text bytes"))?;
        if self.total_rows > self.limits.max_tokens || self.total_text > self.limits.max_text_bytes
        {
            return Err(CheckpointError::Limit("expanded token/text budget"));
        }
        let fingerprint = hash_token(&mut self.hash, token);
        self.rolling = self.rolling.wrapping_shl(1).wrapping_add(fingerprint);
        self.rows = rows;
        self.text = text;
        let minimum = MIN_ROWS.min(self.limits.frame_rows.div_ceil(4));
        Ok(
            rows == self.limits.frame_rows
                || (rows >= minimum && self.rolling & BOUNDARY_MASK == 0),
        )
    }

    pub(super) fn finish_chunk(&mut self) -> Option<(Digest32, Span)> {
        if self.rows == 0 {
            return None;
        }
        let span = Span {
            start: self.total_rows - self.rows as u64,
            rows: self.rows,
        };
        let hash = std::mem::replace(&mut self.hash, TaggedHasher::new(CHUNK_TAG));
        self.rows = 0;
        self.text = 0;
        self.rolling = 0;
        Some((Digest32(hash.finalize()), span))
    }
}

fn mix(value: u64) -> u64 {
    let value = (value ^ (value >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
    let value = (value ^ (value >> 27)).wrapping_mul(0x94d049bb133111eb);
    value ^ (value >> 31)
}

pub(super) fn hash_token(hash: &mut TaggedHasher, token: Token<'_>) -> u64 {
    let opcode = token.kind() as u8;
    hash.update(&[opcode]);
    let bits = match token {
        Token::Bool(value) => {
            hash.update(&[u8::from(value)]);
            u64::from(value)
        }
        Token::I64(value) => {
            hash.update(&value.to_le_bytes());
            value as u64
        }
        Token::U64(value) | Token::F64(value) => {
            hash.update(&value.to_le_bytes());
            value
        }
        Token::F32(value) => {
            hash.update(&value.to_le_bytes());
            u64::from(value)
        }
        Token::I128(value) => {
            hash.update(&value.to_le_bytes());
            value as u64 ^ ((value >> 64) as u64)
        }
        Token::U128(value) => {
            hash.update(&value.to_le_bytes());
            value as u64 ^ ((value >> 64) as u64)
        }
        Token::SeqStart(value) | Token::MapStart(value) => {
            hash.update(&[u8::from(value.is_some())]);
            if let Some(value) = value {
                hash.update(&value.to_le_bytes());
            }
            value.unwrap_or(0) ^ u64::from(value.is_some())
        }
        Token::Text(value) => hash_bytes(hash, value.as_bytes()),
        Token::Bytes(value) => hash_bytes(hash, value),
        _ => 0,
    };
    mix(bits ^ (u64::from(opcode).wrapping_mul(0x9e3779b97f4a7c15)))
}

fn hash_bytes(hash: &mut TaggedHasher, value: &[u8]) -> u64 {
    hash.update(&(value.len() as u64).to_le_bytes());
    hash.update(value);
    // This value only selects boundaries. SHA-256 above binds every byte and its length.
    value.iter().fold(value.len() as u64, |state, byte| {
        state.rotate_left(5).wrapping_add(u64::from(*byte))
    })
}
