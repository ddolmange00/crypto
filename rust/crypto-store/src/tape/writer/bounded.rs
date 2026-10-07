//! Size admission uses the native IPC encoder, including the schema and EOS. No row rewrite.
use std::io::{self, Write};

use arrow::ipc::writer::StreamWriter;
use arrow::record_batch::RecordBatch;

use crate::tape::{TAPE_SCHEMA, TapeError};

#[derive(Default)]
struct CountBytes(u64);

impl Write for CountBytes {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        self.0 = self
            .0
            .checked_add(bytes.len() as u64)
            .ok_or_else(|| io::Error::other("IPC byte count overflow"))?;
        Ok(bytes.len())
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

fn encoder() -> Result<StreamWriter<CountBytes>, TapeError> {
    StreamWriter::try_new(CountBytes::default(), &TAPE_SCHEMA)
        .map_err(TapeError::arrow(std::path::Path::new("")))
}

pub(in crate::tape) fn stream_overhead() -> Result<(u64, u64), TapeError> {
    let mut writer = encoder()?;
    let header = writer.get_ref().0;
    writer
        .finish()
        .map_err(TapeError::arrow(std::path::Path::new("")))?;
    Ok((header, writer.get_ref().0 - header))
}

pub(in crate::tape) fn validate_segment_bound(bound: u64) -> Result<(), TapeError> {
    let (header, end) = stream_overhead()?;
    if bound <= header + end {
        return Err(TapeError::Policy(
            "max_segment_bytes must fit the native IPC schema, a row and EOS".into(),
        ));
    }
    Ok(())
}

pub(super) fn batch_bytes(batch: &RecordBatch) -> Result<u64, TapeError> {
    // The fixed Tape schema has no dictionaries: each native batch frame is independent.
    let mut writer = encoder()?;
    let header = writer.get_ref().0;
    writer
        .write(batch)
        .map_err(TapeError::arrow(std::path::Path::new("")))?;
    writer
        .flush()
        .map_err(TapeError::arrow(std::path::Path::new("")))?;
    Ok(writer.get_ref().0 - header)
}

pub(super) struct Fragment {
    pub(super) offset: usize,
    pub(super) rows: usize,
    pub(super) rotate: bool,
    pub(super) bytes: u64,
}

/// Check the entire append before its first filesystem effect. Every fragment leaves EOS room.
pub(super) fn plan(
    batch: &RecordBatch,
    bound: u64,
    current_bytes: Option<u64>,
    row_bound: u64,
    current_rows: u64,
) -> Result<Vec<Fragment>, TapeError> {
    let (header, end) = stream_overhead()?;
    let fresh = bound
        .checked_sub(header + end)
        .ok_or_else(|| TapeError::Policy("IPC segment bound too small".into()))?;
    let available =
        current_bytes.and_then(|n| n.checked_add(end).and_then(|n| bound.checked_sub(n)));
    let mut remaining = available.unwrap_or(fresh);
    let mut rotate = available.is_none();
    let mut remaining_rows = if !rotate {
        row_bound.saturating_sub(current_rows)
    } else {
        row_bound
    };
    let mut offset = 0;
    let mut fragments = Vec::new();
    while offset < batch.num_rows() {
        if remaining_rows == 0 {
            remaining = fresh;
            remaining_rows = row_bound;
            rotate = true;
        }
        let count =
            (batch.num_rows() - offset).min(usize::try_from(remaining_rows).unwrap_or(usize::MAX));
        let all_bytes = batch_bytes(&batch.slice(offset, count))?;
        let (rows, bytes) = if all_bytes <= remaining {
            (count, all_bytes)
        } else {
            let one = batch_bytes(&batch.slice(offset, 1))?;
            if one > fresh {
                return Err(TapeError::InvalidRecord {
                    reason: "one native Tape row cannot fit max_segment_bytes with schema/EOS"
                        .into(),
                });
            }
            if one > remaining {
                remaining = fresh;
                rotate = true;
                continue;
            }
            let mut low = 1;
            let mut high = count;
            let mut bytes = one;
            while low + 1 < high {
                let middle = low + (high - low) / 2;
                let measured = batch_bytes(&batch.slice(offset, middle))?;
                if measured <= remaining {
                    low = middle;
                    bytes = measured;
                } else {
                    high = middle;
                }
            }
            (low, bytes)
        };
        fragments.push(Fragment {
            offset,
            rows,
            rotate,
            bytes,
        });
        offset += rows;
        remaining = fresh;
        remaining_rows = row_bound;
        rotate = true;
    }
    Ok(fragments)
}
