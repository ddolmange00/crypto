use std::io::Write;

use super::super::columns::Columns;
use super::super::framing::{FrameSink, encode_batch};
use super::super::token::{Token, TokenSink};
use super::super::{CheckpointLimits, Result};
use super::chunks::Chunks;
use super::{CheckpointBasis, END, INLINE, MAGIC, REFERENCE, write_pointer};

pub(in crate::checkpoint) enum Sink<'a, W> {
    Standalone(FrameSink<W>),
    Reused(ReuseSink<'a, W>),
}

impl<'a, W: Write> Sink<'a, W> {
    pub(in crate::checkpoint) fn new(
        output: W,
        limits: CheckpointLimits,
        basis: Option<&'a CheckpointBasis>,
    ) -> Result<Self> {
        Ok(match basis {
            Some(basis) => Self::Reused(ReuseSink::new(output, limits, basis)?),
            None => Self::Standalone(FrameSink::new(output, limits)?),
        })
    }
    pub(in crate::checkpoint) fn finish(self) -> Result<W> {
        match self {
            Self::Standalone(sink) => sink.finish(),
            Self::Reused(sink) => sink.finish(),
        }
    }
}
impl<W: Write> TokenSink for Sink<'_, W> {
    fn push(&mut self, token: Token<'_>) -> Result<()> {
        match self {
            Self::Standalone(sink) => sink.push(token),
            Self::Reused(sink) => sink.push(token),
        }
    }
}

pub(in crate::checkpoint) struct ReuseSink<'a, W> {
    output: W,
    limits: CheckpointLimits,
    basis: &'a CheckpointBasis,
    chunks: Chunks,
    columns: Columns,
}

impl<'a, W: Write> ReuseSink<'a, W> {
    fn new(mut output: W, limits: CheckpointLimits, basis: &'a CheckpointBasis) -> Result<Self> {
        output.write_all(MAGIC)?;
        write_pointer(&mut output, basis.pointer(), limits)?;
        Ok(Self {
            output,
            limits,
            basis,
            chunks: Chunks::new(limits),
            columns: Columns::default(),
        })
    }
    fn flush_chunk(&mut self) -> Result<()> {
        let Some((hash, span)) = self.chunks.finish_chunk() else {
            return Ok(());
        };
        let batch = self.columns.finish()?;
        if let Some(reference) = self.basis.lookup(hash, span.rows) {
            self.output.write_all(&[REFERENCE])?;
            self.output.write_all(&reference.offset.to_le_bytes())?;
            self.output.write_all(&reference.skip.to_le_bytes())?;
            self.output.write_all(&reference.rows.to_le_bytes())?;
            self.output.write_all(&hash.0)?;
        } else {
            let bytes = encode_batch(&batch, self.limits)?;
            self.output.write_all(&[INLINE])?;
            self.output.write_all(&(bytes.len() as u64).to_le_bytes())?;
            self.output.write_all(&bytes)?;
        }
        Ok(())
    }
    fn finish(mut self) -> Result<W> {
        self.flush_chunk()?;
        self.output.write_all(&[END])?;
        self.output.flush()?;
        Ok(self.output)
    }
}
impl<W: Write> TokenSink for ReuseSink<'_, W> {
    fn push(&mut self, token: Token<'_>) -> Result<()> {
        if self.chunks.must_flush_before(token) {
            self.flush_chunk()?;
        }
        let boundary = self.chunks.push(token)?;
        self.columns.push(token);
        if boundary {
            self.flush_chunk()?;
        }
        Ok(())
    }
}
