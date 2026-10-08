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
use std::collections::BTreeMap;
use std::fs::File;
use std::io::BufReader;
use std::path::{Path, PathBuf};

use arrow::ipc::reader::StreamReader;

use super::error::TapeError;
use super::record::{StoredTapeRecord, TAPE_SCHEMA, decode_batch};
use super::sealed::{HourSeal, SealedCursor, SealedTapeLimits};
use super::segment::{SegmentId, list_segments};
use crate::checkpoint::{CheckpointReadControl, ControlledReader};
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

type SegmentInput = EndOfStreamProbe<ControlledReader<BufReader<File>>>;

/// Batch-at-a-time reader of one segment.
struct SegmentCursor {
    path: PathBuf,
    reader: Option<StreamReader<SegmentInput>>,
    complete_bytes: u64,
    end: Option<SegmentEnd>,
    sealed: Option<SealedCursor>,
    control: CheckpointReadControl,
}

impl SegmentCursor {
    fn open(
        path: &Path,
        certificate: Option<&HourSeal>,
        limits: Option<&SealedTapeLimits>,
        control: &CheckpointReadControl,
    ) -> Result<SegmentCursor, TapeError> {
        control.check().map_err(TapeError::io(path))?;
        if let Some(certificate) = certificate {
            let limits =
                limits.ok_or_else(|| TapeError::Policy("sealed reader has no bounds".into()))?;
            return Ok(SegmentCursor {
                path: path.to_path_buf(),
                reader: None,
                complete_bytes: 0,
                end: None,
                sealed: Some(SealedCursor::open_controlled(
                    path,
                    certificate,
                    limits,
                    control,
                )?),
                control: control.clone(),
            });
        }
        let file = File::open(path).map_err(TapeError::io(path))?;
        let input =
            EndOfStreamProbe::new(ControlledReader::new(BufReader::new(file), control.clone()));
        let decoded = StreamReader::try_new(input, None);
        // A caller stop is not a torn IPC schema and cannot authorize a shorter reopened Tape.
        control.check().map_err(TapeError::io(path))?;
        match decoded {
            Ok(mut reader) => {
                if reader.schema().fields() != TAPE_SCHEMA.fields() {
                    return Err(TapeError::corrupt(
                        path,
                        "schema differs from the Tape schema",
                    ));
                }
                let complete_bytes = reader.get_mut().bytes_read();
                Ok(SegmentCursor {
                    path: path.to_path_buf(),
                    reader: Some(reader),
                    complete_bytes,
                    end: None,
                    sealed: None,
                    control: control.clone(),
                })
            }
            // A crash right after the segment was created: no complete schema message.
            Err(error) => Ok(SegmentCursor {
                path: path.to_path_buf(),
                reader: None,
                complete_bytes: 0,
                end: Some(SegmentEnd::TornTail {
                    detail: error.to_string(),
                }),
                sealed: None,
                control: control.clone(),
            }),
        }
    }

    fn read_next(&mut self) -> Result<Option<Vec<StoredTapeRecord>>, TapeError> {
        self.control.check().map_err(TapeError::io(&self.path))?;
        if let Some(sealed) = self.sealed.as_mut() {
            let batch = sealed.read_next()?;
            if batch.is_none() {
                self.end = Some(SegmentEnd::Terminated);
            }
            return Ok(batch);
        }
        let Some(reader) = self.reader.as_mut() else {
            return Ok(None);
        };
        let decoded = reader.next();
        self.control.check().map_err(TapeError::io(&self.path))?;
        match decoded {
            None => {
                let input = reader.get_mut();
                let consumed = input.bytes_read();
                self.end = Some(if !input.reached_end_of_file {
                    SegmentEnd::Terminated
                } else if consumed == self.complete_bytes {
                    SegmentEnd::Unterminated
                } else {
                    SegmentEnd::TornTail {
                        detail: format!(
                            "IPC EOF inside next message: completed byte {}, read byte {consumed}",
                            self.complete_bytes
                        ),
                    }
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
            Some(Ok(batch)) => {
                let records = decode_batch(&batch)
                    .map_err(|reason| TapeError::corrupt(&self.path, reason))?;
                self.complete_bytes = reader.get_mut().bytes_read();
                Ok(Some(records))
            }
        }
    }
}

/// Read access to a Tape root.
pub struct TapeReader {
    segments: Vec<(SegmentId, PathBuf)>,
    sealed_through: u64,
    certificates: BTreeMap<PathBuf, HourSeal>,
    limits: Option<SealedTapeLimits>,
    last_complete_hour: Option<SegmentId>,
    control: CheckpointReadControl,
}

impl TapeReader {
    /// Bind a caller-owned probe to this read-only view, never to the future live writer.
    /// A refusal is sticky so Arrow's torn-tail recovery cannot swallow an IO interruption.
    pub fn with_read_control(mut self, control: &CheckpointReadControl) -> Self {
        self.control = control.latch_refusal();
        self
    }
    /// A Tape with every segment present: its first record is tape_seq 1.
    pub fn open(root: &Path) -> Result<TapeReader, TapeError> {
        TapeReader::open_after(root, 0)
    }

    /// A Tape whose records up to `sealed_through` were sealed and removed (the seq the seal
    /// record names): its first record is `sealed_through + 1`.
    pub fn open_after(root: &Path, sealed_through: u64) -> Result<TapeReader, TapeError> {
        Ok(Self::from_active_segments(
            list_segments(root)?,
            sealed_through,
        ))
    }

    pub(super) fn from_active_segments(
        segments: Vec<(SegmentId, PathBuf)>,
        sealed_through: u64,
    ) -> TapeReader {
        TapeReader {
            segments,
            sealed_through,
            certificates: BTreeMap::new(),
            limits: None,
            last_complete_hour: None,
            control: Default::default(),
        }
    }

    /// Full seq 1→EOF recovery across certified hourly Parquet and active IPC. Only exact
    /// certified originals are deduplicated; neither holes nor arbitrary overlap are accepted.
    /// This explicit composition leaves the active-only constructors unchanged.
    pub fn open_with_sealed(
        active_root: &Path,
        sealed_root: &Path,
        limits: &SealedTapeLimits,
    ) -> Result<TapeReader, TapeError> {
        let (segments, certificates, last_complete_hour) =
            super::sealed::read_layout(active_root, sealed_root, limits)?;
        let mut reader = Self::from_layout(segments, certificates, limits);
        reader.last_complete_hour = last_complete_hour;
        Ok(reader)
    }

    /// Explicit archive owner, composed into the same seq1→EOF reader and decoder.
    pub fn open_with_archive(
        active_root: &Path,
        sealed_root: &Path,
        limits: &SealedTapeLimits,
        owner: &super::sealed::TapeArchiveOwner,
    ) -> Result<TapeReader, TapeError> {
        let (segments, certificates, last_complete_hour) =
            super::sealed::archive::read_layout(active_root, sealed_root, limits, owner)?;
        let mut reader = Self::from_layout(segments, certificates, limits);
        reader.last_complete_hour = last_complete_hour;
        Ok(reader)
    }

    /// Same seq1→EOF decoder over a checked Tape replica. This does not restore a native
    /// checkpoint/ledger bundle, grant retirement, or consult inaccessible original files.
    pub fn open_with_cold_replica(
        active_origin: &Path,
        sealed_origin: &Path,
        limits: &SealedTapeLimits,
        owner: &super::sealed::TapeArchiveOwner,
        replica: &crate::retention::CheckedColdReplica,
    ) -> Result<TapeReader, TapeError> {
        let (segments, certificates, last_complete_hour) =
            super::sealed::archive::read_cold_layout(
                active_origin,
                sealed_origin,
                limits,
                owner,
                replica,
            )?;
        let mut reader = Self::from_layout(segments, certificates, limits);
        reader.last_complete_hour = last_complete_hour;
        Ok(reader)
    }

    pub(super) fn from_layout(
        segments: Vec<(SegmentId, PathBuf)>,
        certificates: BTreeMap<PathBuf, HourSeal>,
        limits: &SealedTapeLimits,
    ) -> TapeReader {
        let last_complete_hour = certificates.values().map(HourSeal::id).max();
        TapeReader {
            segments,
            sealed_through: 0,
            certificates,
            limits: Some(limits.clone()),
            last_complete_hour,
            control: Default::default(),
        }
    }

    pub(super) fn last_sealed_hour(&self) -> Option<SegmentId> {
        self.last_complete_hour
    }

    pub(super) fn last_certified_seq(&self) -> u64 {
        self.certificates
            .values()
            .map(|c| c.last_seq)
            .max()
            .unwrap_or(0)
    }
    pub(super) fn last_certified_hour(&self) -> Option<SegmentId> {
        self.certificates.values().map(HourSeal::id).max()
    }

    pub fn segments(&self) -> &[(SegmentId, PathBuf)] {
        &self.segments
    }

    /// Every record in `tape_seq` order (streamed batch by batch).
    pub fn records(&self) -> TapeRecords<'_> {
        TapeRecords {
            tape: self,
            index: 0,
            cursor: None,
            pending: Vec::new().into_iter(),
            last_seq: self.sealed_through,
            done: false,
        }
    }

    /// One pass over every segment: per-segment summary and continuity (the writer's open scan).
    pub fn scan(&self) -> Result<Vec<SegmentSummary>, TapeError> {
        self.scan_with_prefix(None)
    }

    /// Scan the original physical sequence and prefix in one bounded native pass. Callers
    /// inspecting a closed source must hold its writer lease and require terminated segments.
    pub fn scan_with_prefix(
        &self,
        prefix: Option<&mut super::TapePrefix>,
    ) -> Result<Vec<SegmentSummary>, TapeError> {
        self.scan_observed(prefix, |_| Ok(()))
    }

    pub(super) fn scan_observed(
        &self,
        prefix: Option<&mut super::TapePrefix>,
        observe: impl FnMut(&StoredTapeRecord) -> Result<(), TapeError>,
    ) -> Result<Vec<SegmentSummary>, TapeError> {
        self.scan_observed_segments(prefix, observe, |_, _, _| Ok(()))
    }

    pub(super) fn scan_closed_sources(
        &self,
        prefix: &mut super::TapePrefix,
        observe: impl FnMut(&StoredTapeRecord) -> Result<(), TapeError>,
    ) -> Result<
        (
            Vec<SegmentSummary>,
            Vec<super::writer::closed_sources::ClosedSourceProof>,
        ),
        TapeError,
    > {
        let mut proofs = Vec::new();
        let scan =
            self.scan_observed_segments(Some(prefix), observe, |summary, before, after| {
                if !self.certificates.contains_key(&summary.path)
                    && matches!(
                        summary.end,
                        SegmentEnd::Terminated | SegmentEnd::Unterminated
                    )
                    && let Some((first_seq, last_seq)) = summary.seqs
                {
                    let (sha256, bytes) =
                        crate::retention::durable::compute_file_sha256_controlled(
                            &summary.path,
                            &self.control,
                        )
                        .map_err(|e| TapeError::corrupt(&summary.path, e.to_string()))?;
                    proofs.push(super::writer::closed_sources::ClosedSourceProof {
                        id: summary.id,
                        bytes,
                        sha256,
                        first_seq,
                        last_seq,
                        rows: summary.records,
                        terminated: summary.end == SegmentEnd::Terminated,
                        prefix_before: before.ok_or_else(|| {
                            TapeError::Policy("closed source prefix missing".into())
                        })?,
                        prefix_after: after.ok_or_else(|| {
                            TapeError::Policy("closed source prefix missing".into())
                        })?,
                    });
                }
                Ok(())
            })?;
        Ok((scan, proofs))
    }

    fn scan_observed_segments(
        &self,
        mut prefix: Option<&mut super::TapePrefix>,
        mut observe: impl FnMut(&StoredTapeRecord) -> Result<(), TapeError>,
        mut segment: impl FnMut(
            &SegmentSummary,
            Option<super::TapePrefix>,
            Option<super::TapePrefix>,
        ) -> Result<(), TapeError>,
    ) -> Result<Vec<SegmentSummary>, TapeError> {
        let mut out = Vec::new();
        let mut last_seq = self.sealed_through;
        self.control
            .check()
            .map_err(|e| TapeError::Policy(e.to_string()))?;
        for (id, path) in &self.segments {
            let before = prefix.as_deref().copied();
            let mut cursor = SegmentCursor::open(
                path,
                self.certificates.get(path),
                self.limits.as_ref(),
                &self.control,
            )?;
            let mut summary = SegmentSummary {
                id: *id,
                path: path.clone(),
                records: 0,
                seqs: None,
                end: SegmentEnd::Unterminated,
            };
            while let Some(batch) = cursor.read_next()? {
                for record in batch {
                    self.control.check().map_err(TapeError::io(path))?;
                    validate_continuity(path, last_seq, record.tape_seq)?;
                    observe(&record)?;
                    if let Some(prefix) = prefix.as_deref_mut() {
                        // Historical rows obey their original writer policy. The reopen
                        // policy bounds future appends, not already decoded physical rows.
                        prefix.append_canonical(&super::physical_row_bytes(
                            record.tape_seq,
                            &record.record,
                        )?);
                    }
                    last_seq = record.tape_seq;
                    summary.records += 1;
                    let first = summary.seqs.map_or(record.tape_seq, |(first, _)| first);
                    summary.seqs = Some((first, record.tape_seq));
                }
            }
            summary.end = cursor.end.unwrap_or(SegmentEnd::Unterminated);
            segment(&summary, before, prefix.as_deref().copied())?;
            out.push(summary);
        }
        self.control
            .check()
            .map_err(|e| TapeError::Policy(e.to_string()))?;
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
    tape: &'a TapeReader,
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
                let Some((_, path)) = self.tape.segments.get(self.index) else {
                    return Ok(false);
                };
                self.index += 1;
                self.cursor = Some(SegmentCursor::open(
                    path,
                    self.tape.certificates.get(path),
                    self.tape.limits.as_ref(),
                    &self.tape.control,
                )?);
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
        if let Err(error) = self.tape.control.check() {
            self.done = true;
            return Some(Err(TapeError::Policy(error.to_string())));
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
