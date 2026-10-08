//! Bounded IPC frames. Compressed-buffer sizes are checked before Arrow allocation.
#[cfg(test)]
mod tests;
use std::io::{Cursor, Read, Seek, SeekFrom, Write};

use arrow::ipc::reader::StreamReader;
use arrow::ipc::writer::{IpcWriteOptions, StreamWriter};
use arrow::ipc::{BodyCompressionMethod, CompressionType, MessageHeader, Type, root_as_message};
use arrow::record_batch::RecordBatch;

use super::columns::{self, Columns};
use super::token::{Token, TokenKind, TokenSink, TokenSource};
use super::{CheckpointError, CheckpointLimits, Result};

pub(super) const MAGIC: &[u8; 8] = b"CV3CP001";

fn invalid(reason: &str) -> CheckpointError {
    CheckpointError::Format(reason.into())
}
fn add(a: u64, b: u64) -> Result<u64> {
    a.checked_add(b)
        .ok_or(CheckpointError::Limit("counter overflow"))
}

pub(super) struct FrameSink<W> {
    output: W,
    limits: CheckpointLimits,
    columns: Columns,
    rows: usize,
    text: usize,
    total_text: u64,
    tokens: u64,
}
impl<W: Write> FrameSink<W> {
    pub(super) fn new(mut output: W, limits: CheckpointLimits) -> Result<Self> {
        output.write_all(MAGIC)?;
        Ok(Self {
            output,
            limits,
            columns: Columns::default(),
            rows: 0,
            text: 0,
            total_text: 0,
            tokens: 0,
        })
    }
    fn flush_frame(&mut self) -> Result<()> {
        if self.rows == 0 {
            return Ok(());
        }
        let batch = self.columns.finish()?;
        let bytes = encode_batch(&batch, self.limits)?;
        self.output.write_all(&(bytes.len() as u64).to_le_bytes())?;
        self.output.write_all(&bytes)?;
        self.rows = 0;
        self.text = 0;
        Ok(())
    }
    pub(super) fn finish(mut self) -> Result<W> {
        self.flush_frame()?;
        self.output.write_all(&0u64.to_le_bytes())?;
        self.output.flush()?;
        Ok(self.output)
    }
}
impl<W: Write> TokenSink for FrameSink<W> {
    fn push(&mut self, token: Token<'_>) -> Result<()> {
        let size = match &token {
            Token::Text(v) => v.len(),
            Token::Bytes(v) => v.len(),
            Token::I128(_) | Token::U128(_) => 16,
            _ => 0,
        };
        if size > self.limits.max_scalar_bytes {
            return Err(CheckpointError::Limit("scalar bytes"));
        }
        if size > self.limits.frame_text_bytes {
            return Err(CheckpointError::Limit("frame text bytes"));
        }
        if self.rows == self.limits.frame_rows
            || self
                .text
                .checked_add(size)
                .is_none_or(|n| n > self.limits.frame_text_bytes)
        {
            self.flush_frame()?;
        }
        self.tokens = add(self.tokens, 1)?;
        self.total_text = add(self.total_text, size as u64)?;
        if self.tokens > self.limits.max_tokens {
            return Err(CheckpointError::Limit("tokens"));
        }
        if self.total_text > self.limits.max_text_bytes {
            return Err(CheckpointError::Limit("text bytes"));
        }
        // Fixed primitive buffers + validity + two variable offsets, rounded to IPC alignment.
        let rows = self
            .rows
            .checked_add(1)
            .ok_or(CheckpointError::Limit("frame rows"))?;
        let text = self
            .text
            .checked_add(size)
            .ok_or(CheckpointError::Limit("frame text bytes"))?;
        let estimated = add(
            add(
                (rows as u64)
                    .checked_mul(32)
                    .ok_or(CheckpointError::Limit("frame uncompressed bytes"))?,
                text as u64,
            )?,
            512,
        )?;
        if estimated > self.limits.max_frame_uncompressed_bytes {
            return Err(CheckpointError::Limit("frame uncompressed bytes"));
        }
        self.columns.push(token);
        self.rows = rows;
        self.text = text;
        Ok(())
    }
}

pub(super) struct FrameSource<R> {
    input: R,
    limits: CheckpointLimits,
    batch: Option<RecordBatch>,
    row: usize,
    ended: bool,
    tokens: u64,
    text: u64,
    frame_offset: u64,
    next_frame_offset: u64,
}
impl<R: Read> FrameSource<R> {
    pub(super) fn new(mut input: R, limits: CheckpointLimits) -> Result<Self> {
        let mut magic = [0u8; 8];
        input.read_exact(&mut magic)?;
        if &magic != MAGIC {
            return Err(invalid("artifact magic/version differs"));
        }
        Ok(Self::at_frame(input, limits, MAGIC.len() as u64))
    }
    /// Private range reads begin at an already authenticated/indexed legacy frame header.
    pub(super) fn at_frame(input: R, limits: CheckpointLimits, offset: u64) -> Self {
        Self {
            input,
            limits,
            batch: None,
            row: 0,
            ended: false,
            tokens: 0,
            text: 0,
            frame_offset: offset,
            next_frame_offset: offset,
        }
    }
    pub(super) fn frame_location(&self) -> Option<(u64, u64, usize)> {
        self.batch.as_ref().map(|batch| {
            (
                self.frame_offset,
                self.tokens - batch.num_rows() as u64,
                batch.num_rows(),
            )
        })
    }
    fn load(&mut self) -> Result<bool> {
        if self.batch.as_ref().is_some_and(|b| self.row < b.num_rows()) {
            return Ok(true);
        }
        if self.ended {
            return Ok(false);
        }
        self.batch = None;
        let mut length = [0u8; 8];
        self.input.read_exact(&mut length)?;
        let length = u64::from_le_bytes(length);
        self.frame_offset = self.next_frame_offset;
        self.next_frame_offset = add(add(self.next_frame_offset, 8)?, length)?;
        if length == 0 {
            let mut extra = [0u8; 1];
            if self.input.read(&mut extra)? != 0 {
                return Err(invalid("trailing artifact bytes"));
            }
            self.ended = true;
            return Ok(false);
        }
        if length > self.limits.max_frame_bytes {
            return Err(CheckpointError::Limit("frame bytes"));
        }
        let length = usize::try_from(length).map_err(|_| CheckpointError::Limit("frame bytes"))?;
        let mut bytes = vec![0; length];
        self.input.read_exact(&mut bytes)?;
        let (batch, frame_text) = decode_batch(bytes, self.limits)?;
        self.tokens = add(self.tokens, batch.num_rows() as u64)?;
        if self.tokens > self.limits.max_tokens {
            return Err(CheckpointError::Limit("tokens"));
        }
        self.text = add(self.text, frame_text as u64)?;
        if self.text > self.limits.max_text_bytes {
            return Err(CheckpointError::Limit("text bytes"));
        }
        self.batch = Some(batch);
        self.row = 0;
        Ok(true)
    }
    pub(super) fn finish(mut self) -> Result<R> {
        if self.load()? {
            return Err(invalid("unconsumed trailing tokens"));
        }
        Ok(self.input)
    }
    pub(super) fn into_inner(self) -> R {
        self.input
    }
}

impl<R: Read + Seek> FrameSource<R> {
    /// Reuse may revisit a frame. Keep only the last decoded batch, never a history-sized cache.
    /// The caller authenticates the immutable basis and bounds the expanded reference stream.
    pub(super) fn seek_frame(&mut self, offset: u64, skip: usize) -> Result<()> {
        if self.frame_offset != offset || self.batch.is_none() {
            self.input.seek(SeekFrom::Start(offset))?;
            self.batch = None;
            self.row = 0;
            self.ended = false;
            self.tokens = 0;
            self.text = 0;
            self.next_frame_offset = offset;
            if !self.load()? {
                return Err(invalid("reference begins at the end of the basis"));
            }
        }
        if self
            .batch
            .as_ref()
            .is_none_or(|batch| skip >= batch.num_rows())
        {
            return Err(invalid("reference row is outside its basis frame"));
        }
        self.row = skip;
        // Subsequent cross-frame reads are bounded by the reference reader, not past requests.
        self.tokens = self
            .batch
            .as_ref()
            .map_or(0, |batch| batch.num_rows() as u64);
        self.text = 0;
        Ok(())
    }
}

pub(super) fn encode_batch(batch: &RecordBatch, limits: CheckpointLimits) -> Result<Vec<u8>> {
    let options = IpcWriteOptions::default().try_with_compression(Some(CompressionType::ZSTD))?;
    let mut writer = StreamWriter::try_new_with_options(Vec::new(), &columns::SCHEMA, options)?;
    writer.write(batch)?;
    let bytes = writer.into_inner()?;
    if bytes.len() as u64 > limits.max_frame_bytes {
        return Err(CheckpointError::Limit("frame bytes"));
    }
    preflight(&bytes, limits)?;
    Ok(bytes)
}

pub(super) fn decode_batch(
    bytes: Vec<u8>,
    limits: CheckpointLimits,
) -> Result<(RecordBatch, usize)> {
    if bytes.len() as u64 > limits.max_frame_bytes {
        return Err(CheckpointError::Limit("frame bytes"));
    }
    preflight(&bytes, limits)?;
    let mut reader = StreamReader::try_new(Cursor::new(bytes), None)?;
    if reader.schema().as_ref() != columns::SCHEMA.as_ref() {
        return Err(invalid("token schema differs"));
    }
    let batch = reader
        .next()
        .ok_or_else(|| invalid("missing token batch"))??;
    if reader.next().is_some() || batch.num_rows() == 0 {
        return Err(invalid("empty or extra token batch"));
    }
    let mut text = 0usize;
    for row in 0..batch.num_rows() {
        let size = match columns::token(&batch, row)? {
            Token::Text(v) => v.len(),
            Token::Bytes(v) => v.len(),
            Token::I128(_) | Token::U128(_) => 16,
            _ => 0,
        };
        if size > limits.max_scalar_bytes {
            return Err(CheckpointError::Limit("scalar bytes"));
        }
        text = text
            .checked_add(size)
            .ok_or(CheckpointError::Limit("frame text bytes"))?;
    }
    if text > limits.frame_text_bytes {
        return Err(CheckpointError::Limit("frame text bytes"));
    }
    Ok((batch, text))
}
impl<R: Read> TokenSource for FrameSource<R> {
    fn peek(&mut self) -> Result<Option<TokenKind>> {
        if !self.load()? {
            return Ok(None);
        }
        Ok(Some(columns::kind(
            self.batch
                .as_ref()
                .ok_or_else(|| invalid("missing batch"))?,
            self.row,
        )?))
    }
    fn take(&mut self) -> Result<Token<'_>> {
        if !self.load()? {
            return Err(invalid("unexpected end of tokens"));
        }
        let row = self.row;
        self.row += 1;
        columns::token(
            self.batch
                .as_ref()
                .ok_or_else(|| invalid("missing batch"))?,
            row,
        )
    }
}

/// Parse only verified FlatBuffer metadata and declared buffer lengths; never decompress here.
fn preflight(bytes: &[u8], limits: CheckpointLimits) -> Result<()> {
    let mut offset = 0usize;
    let mut stage = 0;
    loop {
        let prefix = bytes
            .get(
                offset
                    ..offset
                        .checked_add(8)
                        .ok_or_else(|| invalid("IPC offset overflow"))?,
            )
            .ok_or_else(|| invalid("truncated IPC prefix"))?;
        if prefix[..4] != [255; 4] {
            return Err(invalid("IPC continuation marker differs"));
        }
        let metadata_len =
            u32::from_le_bytes(prefix[4..].try_into().map_err(|_| invalid("IPC prefix"))?) as usize;
        offset += 8;
        if metadata_len == 0 {
            if stage != 2 || offset != bytes.len() {
                return Err(invalid("IPC end marker/order/trailing bytes"));
            }
            return Ok(());
        }
        let end = offset
            .checked_add(metadata_len)
            .ok_or_else(|| invalid("IPC metadata overflow"))?;
        let metadata = bytes
            .get(offset..end)
            .ok_or_else(|| invalid("truncated IPC metadata"))?;
        let message = root_as_message(metadata)
            .map_err(|e| invalid(&format!("invalid IPC metadata: {e}")))?;
        if message.custom_metadata().is_some_and(|v| !v.is_empty()) {
            return Err(invalid("unexpected IPC message metadata"));
        }
        let body_len =
            usize::try_from(message.bodyLength()).map_err(|_| invalid("IPC body length"))?;
        offset = end;
        let body_end = offset
            .checked_add(body_len)
            .ok_or_else(|| invalid("IPC body overflow"))?;
        let body = bytes
            .get(offset..body_end)
            .ok_or_else(|| invalid("truncated IPC body"))?;
        match (stage, message.header_type()) {
            (0, MessageHeader::Schema) => {
                if body_len != 0 {
                    return Err(invalid("schema has a body"));
                }
                let schema = message
                    .header_as_schema()
                    .ok_or_else(|| invalid("missing schema"))?;
                if schema.custom_metadata().is_some_and(|v| !v.is_empty()) {
                    return Err(invalid("unexpected token schema metadata"));
                }
                let fields = schema
                    .fields()
                    .ok_or_else(|| invalid("missing schema fields"))?;
                if fields.len() != 5 {
                    return Err(invalid("token schema field count"));
                }
                for (i, field) in fields.iter().enumerate() {
                    if field.custom_metadata().is_some_and(|v| !v.is_empty()) {
                        return Err(invalid("unexpected token field metadata"));
                    }
                    if field.dictionary().is_some()
                        || field.children().is_some_and(|c| !c.is_empty())
                    {
                        return Err(invalid("nested/dictionary token schema"));
                    }
                    let names = ["opcode", "i64", "u64", "text", "bytes"];
                    if field.name() != Some(names[i]) || field.nullable() != (i != 0) {
                        return Err(invalid("token schema name/nullability"));
                    }
                    if i < 3 {
                        let int = field
                            .type_as_int()
                            .ok_or_else(|| invalid("token integer schema"))?;
                        if int.bitWidth() != if i == 0 { 8 } else { 64 }
                            || int.is_signed() != (i == 1)
                        {
                            return Err(invalid("token integer width/sign"));
                        }
                    } else if field.type_type() != if i == 3 { Type::Utf8 } else { Type::Binary } {
                        return Err(invalid("token variable schema"));
                    }
                }
            }
            (1, MessageHeader::RecordBatch) => {
                let batch = message
                    .header_as_record_batch()
                    .ok_or_else(|| invalid("missing batch metadata"))?;
                let rows =
                    u64::try_from(batch.length()).map_err(|_| invalid("negative row count"))?;
                if rows == 0 || rows > limits.frame_rows as u64 || rows > limits.max_tokens {
                    return Err(CheckpointError::Limit("frame rows"));
                }
                if batch.variadicBufferCounts().is_some_and(|v| !v.is_empty()) {
                    return Err(invalid("variadic token buffers"));
                }
                let nodes = batch
                    .nodes()
                    .ok_or_else(|| invalid("missing field nodes"))?;
                if nodes.len() != 5
                    || nodes.iter().any(|n| {
                        n.length() != batch.length()
                            || n.null_count() < 0
                            || n.null_count() > n.length()
                    })
                {
                    return Err(invalid("token field nodes"));
                }
                let compression = batch
                    .compression()
                    .ok_or_else(|| invalid("uncompressed token batch"))?;
                if compression.codec() != CompressionType::ZSTD
                    || compression.method() != BodyCompressionMethod::BUFFER
                {
                    return Err(invalid("token compression differs"));
                }
                let buffers = batch
                    .buffers()
                    .ok_or_else(|| invalid("missing token buffers"))?;
                if buffers.len() != 12 {
                    return Err(invalid("token buffer count"));
                }
                let mut expanded = 0u64;
                let mut last_end = 0usize;
                for buffer in buffers.iter() {
                    let start = usize::try_from(buffer.offset())
                        .map_err(|_| invalid("negative buffer offset"))?;
                    let len = usize::try_from(buffer.length())
                        .map_err(|_| invalid("negative buffer length"))?;
                    let end = start
                        .checked_add(len)
                        .ok_or_else(|| invalid("buffer overflow"))?;
                    if start < last_end {
                        return Err(invalid("overlapping IPC buffers"));
                    }
                    let data = body
                        .get(start..end)
                        .ok_or_else(|| invalid("buffer outside IPC body"))?;
                    last_end = end;
                    let size = if len == 0 {
                        0
                    } else {
                        let prefix = data
                            .get(..8)
                            .ok_or_else(|| invalid("short compression prefix"))?;
                        let declared = i64::from_le_bytes(
                            prefix
                                .try_into()
                                .map_err(|_| invalid("compression prefix"))?,
                        );
                        if declared == -1 {
                            (len - 8) as u64
                        } else {
                            u64::try_from(declared)
                                .map_err(|_| invalid("negative decompressed size"))?
                        }
                    };
                    expanded = add(expanded, size)?;
                    if expanded > limits.max_frame_uncompressed_bytes {
                        return Err(CheckpointError::Limit("frame uncompressed bytes"));
                    }
                }
            }
            _ => return Err(invalid("unexpected IPC message/order")),
        }
        stage += 1;
        offset = body_end;
    }
}
