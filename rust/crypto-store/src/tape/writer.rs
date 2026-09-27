//! The single Tape writer (ARCHITECTURE.md §3-2 row h "커널 스레드(write-ahead)" · §5-5 "라이브
//! 소비 기록: … 적용 전에 Tape에 기록").
//!
//! Every [`TapeWriter::append`] writes one record batch, flushes it and `sync_data`s the segment
//! before returning — the caller applies the inputs only after that (write-ahead). An append that
//! fails leaves the segment as it is (possibly torn) and is never retried into it: the next append
//! opens a new segment at the same `tape_seq`. The Tape keeps writing at W4 (§3-7 "원장 P0/P1·
//! 보호·Tape만 쓰기"); ENOSPC is [`TapeError::DiskFull`] (W5). A new segment is opened only if the
//! bytes under the Tape root plus one full segment fit the zone cap (row h, Z2).
use std::fs::{File, OpenOptions};
use std::io::BufWriter;
use std::path::{Path, PathBuf};

use arrow::ipc::writer::StreamWriter;

use super::error::TapeError;
use super::policy::TapePolicy;
use super::reader::TapeReader;
use super::record::{EncodedRecord, TAPE_SCHEMA, TapeRecord, build_batch, encode_record};
use super::segment::{MAX_SEGMENT_INDEX, SegmentId, TAPE_WRITER_LOCK};
use crate::lake::ZoneCap;
use crate::lake::live_staging::compute_tree_bytes;
use crate::ledger::LedgerError;
use crate::ledger::lock::{LedgerLock, LockOwner, create_ledger_lock};
use crate::retention::durable::sync_parent_dir;

pub struct TapeOptions {
    pub owner: LockOwner,
    pub policy: TapePolicy,
    /// Zone the Tape counts against (storage policy row h `cap.zone`, Z2).
    pub zone: ZoneCap,
    /// Last tape_seq the seal job archived and removed (0 = every segment is present);
    /// [`TapeReader::open_after`].
    pub sealed_through: u64,
}

/// Result of a durable append.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TapeReceipt {
    /// `(first, last)` tape_seq written; `None` for an empty append.
    pub seqs: Option<(u64, u64)>,
    pub segment: Option<SegmentId>,
}

struct OpenSegment {
    id: SegmentId,
    path: PathBuf,
    writer: StreamWriter<BufWriter<File>>,
    bytes: u64,
}

pub struct TapeWriter {
    root: PathBuf,
    policy: TapePolicy,
    zone: ZoneCap,
    next_seq: u64,
    /// Newest segment on disk (open or not): new segments always come after it.
    last_segment: Option<SegmentId>,
    current: Option<OpenSegment>,
    _lock: LedgerLock,
}

impl TapeWriter {
    /// Takes `<root>/.writer.lock`, scans the existing segments (continuity checked) and
    /// continues after the last complete record. No segment is opened until the first append.
    pub fn open(root: &Path, options: TapeOptions) -> Result<TapeWriter, TapeError> {
        options.policy.validate()?;
        std::fs::create_dir_all(root).map_err(TapeError::io(root))?;
        let lock_stem = root.join(TAPE_WRITER_LOCK.trim_end_matches(".lock"));
        let lock = create_ledger_lock(&lock_stem, &options.owner).map_err(|error| match error {
            LedgerError::WriterBusy { path } => TapeError::WriterBusy { path },
            other => TapeError::Policy(other.to_string()),
        })?;
        let scan = TapeReader::open_after(root, options.sealed_through)?.scan()?;
        let last_seq = scan
            .iter()
            .filter_map(|s| s.seqs.map(|(_, last)| last))
            .max()
            .unwrap_or(options.sealed_through);
        Ok(TapeWriter {
            root: root.to_path_buf(),
            policy: options.policy,
            zone: options.zone,
            next_seq: last_seq + 1,
            last_segment: scan.last().map(|s| s.id),
            current: None,
            _lock: lock,
        })
    }

    /// `tape_seq` the next record gets.
    pub fn next_seq(&self) -> u64 {
        self.next_seq
    }

    /// Writes `records` as one batch, durable before return (module docs).
    pub fn append(&mut self, records: &[TapeRecord]) -> Result<TapeReceipt, TapeError> {
        if records.is_empty() {
            return Ok(TapeReceipt {
                seqs: None,
                segment: self.current.as_ref().map(|s| s.id),
            });
        }
        if records.len() > self.policy.max_records_per_append {
            return Err(TapeError::InvalidRecord {
                reason: format!(
                    "{} records exceed max_records_per_append {}",
                    records.len(),
                    self.policy.max_records_per_append
                ),
            });
        }
        let encoded = records
            .iter()
            .map(|record| encode_record(record, self.policy.max_record_bytes))
            .collect::<Result<Vec<_>, _>>()?;
        let batch = build_batch(self.next_seq, &encoded)?;
        let first = self.next_seq;
        let segment = self.prepare_segment(&encoded)?;
        let result = write_durable(segment, &batch).map(|()| segment.id);
        match result {
            Ok(id) => {
                self.next_seq += records.len() as u64;
                Ok(TapeReceipt {
                    seqs: Some((first, self.next_seq - 1)),
                    segment: Some(id),
                })
            }
            Err(error) => {
                // The segment may now end in a torn message: never append to it again.
                self.current = None;
                Err(error)
            }
        }
    }

    /// Writes the end-of-stream marker of the open segment and syncs it.
    pub fn close(mut self) -> Result<(), TapeError> {
        if let Some(mut segment) = self.current.take() {
            segment
                .writer
                .finish()
                .map_err(TapeError::arrow(&segment.path))?;
            segment
                .writer
                .get_ref()
                .get_ref()
                .sync_data()
                .map_err(TapeError::io(&segment.path))?;
        }
        Ok(())
    }

    /// The segment this append goes to: the open one, or a new one when the hour of the batch
    /// (never earlier than the newest segment's hour) changed or the open one is full.
    fn prepare_segment(
        &mut self,
        encoded: &[EncodedRecord],
    ) -> Result<&mut OpenSegment, TapeError> {
        let newest = encoded
            .iter()
            .map(|record| record.key.available_at)
            .max()
            .map(SegmentId::hour_of);
        let mut target = match (newest, self.last_segment) {
            (Some(hour), Some(last)) if hour < last => last,
            (Some(hour), _) => hour,
            (None, Some(last)) => last,
            (None, None) => return Err(TapeError::Policy("empty append".to_string())),
        };
        let keep = self.current.as_ref().is_some_and(|open| {
            open.id.is_same_hour(&target) && open.bytes < self.policy.max_segment_bytes
        });
        if !keep {
            if let Some(open) = self.current.take() {
                close_segment(open)?;
            }
            if let Some(last) = self.last_segment.filter(|last| last.is_same_hour(&target)) {
                target.seg = last
                    .seg
                    .checked_add(1)
                    .filter(|seg| *seg <= MAX_SEGMENT_INDEX)
                    .ok_or_else(|| {
                        TapeError::Policy(format!(
                            "more than {} segments in one hour (4-digit segment names)",
                            u32::from(MAX_SEGMENT_INDEX) + 1
                        ))
                    })?;
            }
            let opened = self.open_segment(target)?;
            self.last_segment = Some(target);
            self.current = Some(opened);
        }
        self.current
            .as_mut()
            .ok_or_else(|| TapeError::Policy("no open segment".to_string()))
    }

    fn open_segment(&self, id: SegmentId) -> Result<OpenSegment, TapeError> {
        let tape_bytes =
            compute_tree_bytes(&self.root).map_err(|error| TapeError::Policy(error.to_string()))?;
        if tape_bytes.saturating_add(self.policy.max_segment_bytes) > self.zone.cap_bytes {
            return Err(TapeError::ZoneFull {
                zone: self.zone.zone.clone(),
                cap_bytes: self.zone.cap_bytes,
                tape_bytes,
                segment_bytes: self.policy.max_segment_bytes,
            });
        }
        let path = id.path(&self.root)?;
        if let Some(dir) = path.parent() {
            std::fs::create_dir_all(dir).map_err(TapeError::io(dir))?;
        }
        let file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)
            .map_err(TapeError::io(&path))?;
        let mut writer =
            StreamWriter::try_new_buffered(file, &TAPE_SCHEMA).map_err(TapeError::arrow(&path))?;
        writer.flush().map_err(TapeError::arrow(&path))?;
        writer
            .get_ref()
            .get_ref()
            .sync_data()
            .map_err(TapeError::io(&path))?;
        sync_parent_dir(&path).map_err(|error| TapeError::Policy(error.to_string()))?;
        let bytes = file_len(&writer, &path)?;
        Ok(OpenSegment {
            id,
            path,
            writer,
            bytes,
        })
    }
}

fn file_len(writer: &StreamWriter<BufWriter<File>>, path: &Path) -> Result<u64, TapeError> {
    Ok(writer
        .get_ref()
        .get_ref()
        .metadata()
        .map_err(TapeError::io(path))?
        .len())
}

fn write_durable(
    segment: &mut OpenSegment,
    batch: &arrow::record_batch::RecordBatch,
) -> Result<(), TapeError> {
    let path = segment.path.clone();
    segment
        .writer
        .write(batch)
        .map_err(TapeError::arrow(&path))?;
    segment.writer.flush().map_err(TapeError::arrow(&path))?;
    segment
        .writer
        .get_ref()
        .get_ref()
        .sync_data()
        .map_err(TapeError::io(&path))?;
    segment.bytes = file_len(&segment.writer, &path)?;
    Ok(())
}

fn close_segment(mut segment: OpenSegment) -> Result<(), TapeError> {
    segment
        .writer
        .finish()
        .map_err(TapeError::arrow(&segment.path))?;
    segment
        .writer
        .get_ref()
        .get_ref()
        .sync_data()
        .map_err(TapeError::io(&segment.path))
}
