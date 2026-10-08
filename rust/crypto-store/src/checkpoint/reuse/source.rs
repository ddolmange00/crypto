use super::super::packed::ArtifactFile;
use std::io::Read;
use std::path::Path;

use arrow::record_batch::RecordBatch;
use crypto_domain::canonical::TaggedHasher;
use crypto_domain::ids::Digest32;

use super::super::artifact::{authenticate, open_authenticated_controlled};
use super::super::columns;
use super::super::framing::{FrameSource, decode_batch};
use super::super::token::{Token, TokenKind, TokenSource};
use super::super::{CheckpointError, CheckpointLimits, CheckpointReadControl, Result};
use super::chunks::{CHUNK_TAG, hash_token, variable_bytes};
use super::{END, INLINE, MAGIC, REFERENCE, invalid, read_pointer, read_u64};
use crate::ledger::CheckpointFile;

pub(in crate::checkpoint) enum Source<R> {
    Standalone(FrameSource<R>),
    Reused(Box<ReuseSource<R>>),
}
impl<R: Read> Source<R> {
    pub(in crate::checkpoint) fn new(
        root: &Path,
        input: R,
        limits: CheckpointLimits,
    ) -> Result<Self> {
        Self::new_controlled(root, input, limits, &CheckpointReadControl::default())
    }
    pub(in crate::checkpoint) fn new_controlled(
        root: &Path,
        mut input: R,
        limits: CheckpointLimits,
        control: &CheckpointReadControl,
    ) -> Result<Self> {
        let mut magic = [0u8; 8];
        input.read_exact(&mut magic)?;
        if &magic == super::super::framing::MAGIC {
            Ok(Self::Standalone(FrameSource::at_frame(input, limits, 8)))
        } else if &magic == MAGIC {
            Ok(Self::Reused(Box::new(ReuseSource::new(
                root, input, limits, control,
            )?)))
        } else {
            Err(invalid("artifact magic/version differs"))
        }
    }
    pub(in crate::checkpoint) fn finish(self) -> Result<R> {
        match self {
            Self::Standalone(source) => source.finish(),
            Self::Reused(source) => source.finish(),
        }
    }
}
impl<R: Read> TokenSource for Source<R> {
    fn peek(&mut self) -> Result<Option<TokenKind>> {
        match self {
            Self::Standalone(source) => source.peek(),
            Self::Reused(source) => source.peek(),
        }
    }
    fn take(&mut self) -> Result<Token<'_>> {
        match self {
            Self::Standalone(source) => source.take(),
            Self::Reused(source) => source.take(),
        }
    }
}

struct Reference {
    remaining: u64,
    text: u64,
    expected: Digest32,
    hash: TaggedHasher,
}

pub(in crate::checkpoint) struct ReuseSource<R> {
    input: R,
    limits: CheckpointLimits,
    pointer: CheckpointFile,
    basis: FrameSource<ArtifactFile>,
    batch: Option<RecordBatch>,
    row: usize,
    reference: Option<Reference>,
    ended: bool,
    tokens: u64,
    text: u64,
}

impl<R: Read> ReuseSource<R> {
    fn new(
        root: &Path,
        mut input: R,
        limits: CheckpointLimits,
        control: &CheckpointReadControl,
    ) -> Result<Self> {
        let pointer = read_pointer(&mut input, limits)?;
        let file = open_authenticated_controlled(root, &pointer, limits, control)?;
        // FrameSource accepts only CV3CP001. A malicious self/cyclic/deep dependency is rejected.
        let basis = FrameSource::new(file, limits)?;
        Ok(Self {
            input,
            limits,
            pointer,
            basis,
            batch: None,
            row: 0,
            reference: None,
            ended: false,
            tokens: 0,
            text: 0,
        })
    }

    fn load(&mut self) -> Result<bool> {
        if let Some(reference) = &self.reference {
            if reference.remaining != 0 {
                return Ok(true);
            }
            let reference = self
                .reference
                .take()
                .ok_or_else(|| invalid("missing reference"))?;
            if Digest32(reference.hash.finalize()) != reference.expected {
                return Err(invalid("basis token span digest differs"));
            }
        }
        if self
            .batch
            .as_ref()
            .is_some_and(|batch| self.row < batch.num_rows())
        {
            return Ok(true);
        }
        if self.ended {
            return Ok(false);
        }
        self.batch = None;
        let mut kind = [0u8; 1];
        self.input.read_exact(&mut kind)?;
        match kind[0] {
            END => {
                if self.input.read(&mut kind)? != 0 {
                    return Err(invalid("trailing artifact bytes"));
                }
                self.ended = true;
                Ok(false)
            }
            INLINE => {
                let length = read_u64(&mut self.input)?;
                if length > self.limits.max_frame_bytes {
                    return Err(CheckpointError::Limit("frame bytes"));
                }
                let length =
                    usize::try_from(length).map_err(|_| CheckpointError::Limit("frame bytes"))?;
                let mut bytes = vec![0u8; length];
                self.input.read_exact(&mut bytes)?;
                let (batch, _) = decode_batch(bytes, self.limits)?;
                self.batch = Some(batch);
                self.row = 0;
                Ok(true)
            }
            REFERENCE => {
                self.load_reference()?;
                Ok(true)
            }
            _ => Err(invalid("unknown checkpoint reuse record")),
        }
    }

    fn load_reference(&mut self) -> Result<()> {
        let offset = read_u64(&mut self.input)?;
        let skip = read_u64(&mut self.input)?;
        let rows = read_u64(&mut self.input)?;
        let mut hash = [0u8; 32];
        self.input.read_exact(&mut hash)?;
        if offset < 8
            || offset
                .checked_add(8)
                .is_none_or(|end| end >= self.pointer.bytes)
            || skip >= self.limits.frame_rows as u64
            || rows == 0
            || rows > self.limits.frame_rows as u64
        {
            return Err(invalid("basis reference offset/row range"));
        }
        if self
            .tokens
            .checked_add(rows)
            .is_none_or(|total| total > self.limits.max_tokens)
        {
            return Err(CheckpointError::Limit("expanded tokens"));
        }
        self.basis.seek_frame(offset, skip as usize)?;
        self.reference = Some(Reference {
            remaining: rows,
            text: 0,
            expected: Digest32(hash),
            hash: TaggedHasher::new(CHUNK_TAG),
        });
        Ok(())
    }

    fn finish(mut self) -> Result<R> {
        if self.load()? {
            return Err(invalid("unconsumed trailing tokens"));
        }
        let mut file = self.basis.into_inner();
        authenticate(&mut file, &self.pointer, self.limits)?;
        file.verify_storage(self.limits)?;
        Ok(self.input)
    }
}

impl<R: Read> TokenSource for ReuseSource<R> {
    fn peek(&mut self) -> Result<Option<TokenKind>> {
        if !self.load()? {
            return Ok(None);
        }
        if self.reference.is_some() {
            self.basis
                .peek()?
                .map(Some)
                .ok_or_else(|| invalid("basis reference exceeds available tokens"))
        } else {
            Ok(Some(columns::kind(
                self.batch
                    .as_ref()
                    .ok_or_else(|| invalid("missing batch"))?,
                self.row,
            )?))
        }
    }

    fn take(&mut self) -> Result<Token<'_>> {
        if !self.load()? {
            return Err(invalid("unexpected end of tokens"));
        }
        let token = if let Some(reference) = &mut self.reference {
            let token = self.basis.take()?;
            hash_token(&mut reference.hash, token);
            reference.remaining -= 1;
            reference.text = reference
                .text
                .checked_add(variable_bytes(token) as u64)
                .ok_or(CheckpointError::Limit("reference text bytes"))?;
            if reference.text > self.limits.frame_text_bytes as u64 {
                return Err(CheckpointError::Limit("reference text bytes"));
            }
            token
        } else {
            let row = self.row;
            self.row += 1;
            columns::token(
                self.batch
                    .as_ref()
                    .ok_or_else(|| invalid("missing batch"))?,
                row,
            )?
        };
        self.tokens = self
            .tokens
            .checked_add(1)
            .ok_or(CheckpointError::Limit("expanded tokens"))?;
        self.text = self
            .text
            .checked_add(variable_bytes(token) as u64)
            .ok_or(CheckpointError::Limit("expanded text bytes"))?;
        if self.tokens > self.limits.max_tokens || self.text > self.limits.max_text_bytes {
            return Err(CheckpointError::Limit("expanded token/text budget"));
        }
        Ok(token)
    }
}
