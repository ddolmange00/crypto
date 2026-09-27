//! Tape reader for replay and the seal job: segments in order, records in `tape_seq` order,
//! `tape_seq` continuity across segments checked.
//!
//! A segment ends in one of three ways ([`SegmentEnd`]): its end-of-stream marker (closed by the
//! writer), a clean end without the marker (the writer stopped between appends, or is still
//! writing it), or a torn last message (crash inside an append — that append never returned, so
//! nothing acknowledged is lost). The next segment of a later writer continues at the last
//! complete `tape_seq` + 1, so a hole anywhere is detected as a continuity break
//! ([`TapeError::Corrupt`]). The first record must be `sealed_through + 1`: 1 for a Tape whose
//! segments are all present ([`TapeReader::open`]), or the seq after the last record the seal job
//! archived and removed ([`TapeReader::open_after`]), so a missing first segment is detected too.
//! Limitation: damage inside the newest segment reads as a torn tail.
use std::fs::File;
use std::io::BufReader;
use std::path::{Path, PathBuf};

use arrow::ipc::reader::StreamReader;

use super::error::TapeError;
use super::record::{StoredTapeRecord, TAPE_SCHEMA, decode_batch};
use super::segment::{SegmentId, list_segments};
use crate::lake::staged_rows::EndOfStreamProbe;

/// How a segment ended (module docs).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SegmentEnd {
    Terminated,
    Unterminated,
    TornTail { detail: String },
}

/// Summary of one segment.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SegmentSummary {
    pub id: SegmentId,
    pub path: PathBuf,
    pub records: u64,
    /// `(first, last)` tape_seq, `None` for a segment without a complete record.
    pub seqs: Option<(u64, u64)>,
    pub end: SegmentEnd,
}

type SegmentInput = EndOfStreamProbe<BufReader<File>>;

/// Batch-at-a-time reader of one segment.
struct SegmentCursor {
    path: PathBuf,
    reader: Option<StreamReader<SegmentInput>>,
    end: Option<SegmentEnd>,
}

impl SegmentCursor {
    fn open(path: &Path) -> Result<SegmentCursor, TapeError> {
        let file = File::open(path).map_err(TapeError::io(path))?;
        let input = EndOfStreamProbe::new(BufReader::new(file));
        match StreamReader::try_new(input, None) {
            Ok(reader) => {
                if reader.schema().fields() != TAPE_SCHEMA.fields() {
                    return Err(TapeError::corrupt(
                        path,
                        "schema differs from the Tape schema",
                    ));
                }
                Ok(SegmentCursor {
                    path: path.to_path_buf(),
                    reader: Some(reader),
                    end: None,
                })
            }
            // A crash right after the segment was created: no complete schema message.
            Err(error) => Ok(SegmentCursor {
                path: path.to_path_buf(),
                reader: None,
                end: Some(SegmentEnd::TornTail {
                    detail: error.to_string(),
                }),
            }),
        }
    }

    fn read_next(&mut self) -> Result<Option<Vec<StoredTapeRecord>>, TapeError> {
        let Some(reader) = self.reader.as_mut() else {
            return Ok(None);
        };
        match reader.next() {
            None => {
                let unterminated = reader.get_mut().reached_end_of_file;
                self.end = Some(if unterminated {
                    SegmentEnd::Unterminated
                } else {
                    SegmentEnd::Terminated
                });
                self.reader = None;
                Ok(None)
            }
            Some(Err(error)) => {
                self.end = Some(SegmentEnd::TornTail {
                    detail: error.to_string(),
                });
                self.reader = None;
                Ok(None)
            }
            Some(Ok(batch)) => decode_batch(&batch)
                .map(Some)
                .map_err(|reason| TapeError::corrupt(&self.path, reason)),
        }
    }
}

/// Read access to a Tape root.
pub struct TapeReader {
    segments: Vec<(SegmentId, PathBuf)>,
    sealed_through: u64,
}

impl TapeReader {
    /// A Tape with every segment present: its first record is tape_seq 1.
    pub fn open(root: &Path) -> Result<TapeReader, TapeError> {
        TapeReader::open_after(root, 0)
    }

    /// A Tape whose records up to `sealed_through` were sealed and removed (the seq the seal
    /// record names): its first record is `sealed_through + 1`.
    pub fn open_after(root: &Path, sealed_through: u64) -> Result<TapeReader, TapeError> {
        Ok(TapeReader {
            segments: list_segments(root)?,
            sealed_through,
        })
    }

    pub fn segments(&self) -> &[(SegmentId, PathBuf)] {
        &self.segments
    }

    /// Every record in `tape_seq` order (streamed batch by batch).
    pub fn records(&self) -> TapeRecords<'_> {
        TapeRecords {
            segments: &self.segments,
            index: 0,
            cursor: None,
            pending: Vec::new().into_iter(),
            last_seq: self.sealed_through,
            done: false,
        }
    }

    /// One pass over every segment: per-segment summary and continuity (the writer's open scan).
    pub fn scan(&self) -> Result<Vec<SegmentSummary>, TapeError> {
        let mut out = Vec::new();
        let mut last_seq = self.sealed_through;
        for (id, path) in &self.segments {
            let mut cursor = SegmentCursor::open(path)?;
            let mut summary = SegmentSummary {
                id: *id,
                path: path.clone(),
                records: 0,
                seqs: None,
                end: SegmentEnd::Unterminated,
            };
            while let Some(batch) = cursor.read_next()? {
                for record in batch {
                    validate_continuity(path, last_seq, record.tape_seq)?;
                    last_seq = record.tape_seq;
                    summary.records += 1;
                    let first = summary.seqs.map_or(record.tape_seq, |(first, _)| first);
                    summary.seqs = Some((first, record.tape_seq));
                }
            }
            summary.end = cursor.end.unwrap_or(SegmentEnd::Unterminated);
            out.push(summary);
        }
        Ok(out)
    }
}

fn validate_continuity(path: &Path, last: u64, seq: u64) -> Result<(), TapeError> {
    if Some(seq) != last.checked_add(1) {
        return Err(TapeError::corrupt(
            path,
            format!("tape_seq {seq} does not continue {last:?}"),
        ));
    }
    Ok(())
}

/// Iterator of [`TapeReader::records`]; stops after the first error.
pub struct TapeRecords<'a> {
    segments: &'a [(SegmentId, PathBuf)],
    index: usize,
    cursor: Option<SegmentCursor>,
    pending: std::vec::IntoIter<StoredTapeRecord>,
    last_seq: u64,
    done: bool,
}

impl TapeRecords<'_> {
    fn fill(&mut self) -> Result<bool, TapeError> {
        loop {
            if self.cursor.is_none() {
                let Some((_, path)) = self.segments.get(self.index) else {
                    return Ok(false);
                };
                self.index += 1;
                self.cursor = Some(SegmentCursor::open(path)?);
            }
            if let Some(cursor) = self.cursor.as_mut() {
                match cursor.read_next()? {
                    Some(batch) => {
                        self.pending = batch.into_iter();
                        return Ok(true);
                    }
                    None => self.cursor = None,
                }
            }
        }
    }
}

impl Iterator for TapeRecords<'_> {
    type Item = Result<StoredTapeRecord, TapeError>;

    fn next(&mut self) -> Option<Self::Item> {
        if self.done {
            return None;
        }
        loop {
            if let Some(record) = self.pending.next() {
                let path = self
                    .cursor
                    .as_ref()
                    .map_or_else(PathBuf::new, |c| c.path.clone());
                if let Err(error) = validate_continuity(&path, self.last_seq, record.tape_seq) {
                    self.done = true;
                    return Some(Err(error));
                }
                self.last_seq = record.tape_seq;
                return Some(Ok(record));
            }
            match self.fill() {
                Ok(true) => {}
                Ok(false) => {
                    self.done = true;
                    return None;
                }
                Err(error) => {
                    self.done = true;
                    return Some(Err(error));
                }
            }
        }
    }
}
