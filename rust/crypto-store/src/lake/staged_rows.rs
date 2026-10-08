//! Rows of a staged job: [`StagedFileReader`] streams one Arrow IPC stream file (sha256 hashed while
//! read, end-of-stream marker required exactly at the end of the file, schema = the lake schema)
//! and [`StagedRowCheck`] applies the row rules shared by every stream across the whole job (the
//! value rules are `LakeRow::validate_values`).
use std::fs::File;
use std::io::{self, BufReader, Read};
use std::marker::PhantomData;
use std::path::{Path, PathBuf};

use arrow::ipc::reader::StreamReader;
use crypto_domain::canonical::encode_hex;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::time::{
    EpochUnit, MARKET_DATA_EPOCH_WINDOW, Tf, check_bar_available_at, historical_available_at,
    parse_epoch,
};

use super::arrow_types::validate_lake_arrow_schema;
use super::error::{LakeError, RowRule};
use super::rows::LakeRow;
use super::schema::LakeSchema;
use super::staging::{AvailableAtRule, StagingJob, StagingWindow};
use crate::checkpoint::{CheckpointReadControl, ControlledReader};
use crate::retention::durable::HashingReader;

/// Read adapter recording whether the IPC stream reader ran into the end of the file: arrow-ipc
/// stops right after an end-of-stream marker without another read, but also takes end of file
/// where it expects the next message length as a clean end (a truncated stream). Only the second
/// case reaches the end of this adapter's input.
pub(crate) struct EndOfStreamProbe<R> {
    pub(crate) inner: R,
    pub(crate) reached_end_of_file: bool,
    bytes_read: u64,
}

impl<R> EndOfStreamProbe<R> {
    pub(crate) fn new(inner: R) -> Self {
        Self {
            inner,
            reached_end_of_file: false,
            bytes_read: 0,
        }
    }

    /// Bytes delivered to the decoder, excluding any inner reader's read-ahead.
    pub(crate) fn bytes_read(&self) -> u64 {
        self.bytes_read
    }
}

impl<R: Read> Read for EndOfStreamProbe<R> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let read = self.inner.read(buf)?;
        self.bytes_read = self
            .bytes_read
            .checked_add(read as u64)
            .ok_or_else(|| io::Error::other("IPC read byte counter overflow"))?;
        if read == 0 && !buf.is_empty() {
            self.reached_end_of_file = true;
        }
        Ok(read)
    }
}

type StagedInput = EndOfStreamProbe<HashingReader<BufReader<ControlledReader<File>>>>;

/// Streams the rows of one staged Arrow IPC stream file.
pub struct StagedFileReader<R> {
    path: PathBuf,
    reader: StreamReader<StagedInput>,
    rows: u64,
    control: CheckpointReadControl,
    _row: PhantomData<R>,
}

impl<R: LakeRow> StagedFileReader<R> {
    /// Opens `path` and checks its IPC schema against the lake schema.
    pub fn open(path: &Path, schema: &LakeSchema) -> Result<Self, LakeError> {
        Self::open_controlled(path, schema, &Default::default())
    }

    pub(crate) fn open_controlled(
        path: &Path,
        schema: &LakeSchema,
        control: &CheckpointReadControl,
    ) -> Result<Self, LakeError> {
        control.check().map_err(LakeError::io(path))?;
        let file = File::open(path).map_err(LakeError::io(path))?;
        let input = EndOfStreamProbe::new(HashingReader::new(BufReader::new(
            ControlledReader::new(file, control.clone()),
        )));
        let reader = StreamReader::try_new(input, None).map_err(LakeError::arrow(path))?;
        validate_lake_arrow_schema(schema, &reader.schema(), path)?;
        Ok(Self {
            path: path.to_path_buf(),
            reader,
            rows: 0,
            control: control.clone(),
            _row: PhantomData,
        })
    }

    /// Rows of the next record batch and the file row index of its first row; `None` at the end.
    pub fn read_next(&mut self) -> Result<Option<(u64, Vec<R>)>, LakeError> {
        self.control.check().map_err(LakeError::io(&self.path))?;
        let Some(batch) = self.reader.next() else {
            return Ok(None);
        };
        let batch = batch.map_err(LakeError::arrow(&self.path))?;
        let first = self.rows;
        let rows =
            R::decode_batch(&batch).map_err(|failure| match (failure.rule, failure.row) {
                (Some(rule), row) => LakeError::RowRule {
                    path: self.path.clone(),
                    row: first + row.map_or(0, |r| r as u64),
                    rule,
                    detail: failure.detail,
                },
                (None, _) => LakeError::SchemaMismatch {
                    path: self.path.clone(),
                    schema: R::STREAM.schema_id().to_string(),
                    reason: failure.to_string(),
                },
            })?;
        self.rows += rows.len() as u64;
        self.control.check().map_err(LakeError::io(&self.path))?;
        Ok(Some((first, rows)))
    }

    /// After the last batch: the stream ended with its end-of-stream marker exactly at the end
    /// of the file. Returns (sha256, bytes) of the whole file.
    pub fn finish(mut self) -> Result<(String, u64), LakeError> {
        self.control.check().map_err(LakeError::io(&self.path))?;
        let input = self.reader.get_mut();
        let stream_bytes = input.inner.bytes_read();
        let ended_at_end_of_file = input.reached_end_of_file;
        let (digest, bytes) = input.inner.finish().map_err(LakeError::io(&self.path))?;
        if bytes != stream_bytes || ended_at_end_of_file {
            return Err(LakeError::StagedFileMismatch {
                path: self.path,
                field: "end-of-stream marker".to_string(),
                expected: format!("marker at byte {bytes} (end of file)"),
                actual: if ended_at_end_of_file {
                    "stream runs into end of file without its marker (truncated)".to_string()
                } else {
                    format!("{} bytes follow the marker", bytes - stream_bytes)
                },
            });
        }
        self.control.check().map_err(LakeError::io(&self.path))?;
        Ok((encode_hex(&digest), bytes))
    }
}

/// Row rules shared by every lake stream, applied across the whole job in file order.
pub struct StagedRowCheck {
    interval_us: i64,
    window: StagingWindow,
    publish_lag: Dur,
    rule: AvailableAtRule,
    created_at_us: i64,
    unit: EpochUnit,
    previous_key: Option<(i64, i32)>,
}

impl StagedRowCheck {
    pub fn new(job: &StagingJob, schema: &LakeSchema) -> Self {
        Self {
            interval_us: schema.interval_us,
            window: job.window,
            publish_lag: Dur(job.publish_lag_us),
            rule: job.available_at_rule,
            created_at_us: job.created_at_us,
            unit: job.source_time_unit,
            previous_key: None,
        }
    }

    /// Checks `row` (row `index` of `path`): shared rules, then the stream's value rules.
    pub fn validate<R: LakeRow>(
        &mut self,
        path: &Path,
        index: u64,
        row: &R,
    ) -> Result<(), LakeError> {
        let broken = |(rule, detail): (RowRule, String)| LakeError::RowRule {
            path: path.to_path_buf(),
            row: index,
            rule,
            detail,
        };
        self.validate_time(row).map_err(broken)?;
        let key = row.key();
        if self.previous_key.is_some_and(|previous| previous >= key) {
            return Err(broken((
                RowRule::KeyOrder,
                format!("open_time_us {}, column open_time/revision", key.0),
            )));
        }
        self.previous_key = Some(key);
        row.validate_values().map_err(broken)
    }

    /// Time and revision rules; the detail names open_time and the column only, never a value.
    fn validate_time<R: LakeRow>(&self, row: &R) -> Result<(), (RowRule, String)> {
        let (open, available) = (row.open_time_us(), row.available_at_us());
        let at = |column: &str| format!("open_time_us {open}, column {column}");
        if row.revision() < 0 {
            return Err((RowRule::RevisionNonNegative, at("revision")));
        }
        if row.revision() != 0 {
            return Err((RowRule::RevisionZero, at("revision")));
        }
        if open.rem_euclid(self.interval_us) != 0 {
            return Err((RowRule::MinuteAligned, at("open_time")));
        }
        validate_time_unit(open, self.unit).map_err(|d| (RowRule::SourceTimeUnit, d))?;
        if open < self.window.t0_us || open >= self.window.t1_us {
            return Err((
                RowRule::InsideWindow,
                format!(
                    "open_time_us {open} outside [{}, {})",
                    self.window.t0_us, self.window.t1_us
                ),
            ));
        }
        if check_bar_available_at(Ts(open), Tf::M1, Ts(available)).is_err() {
            return Err((RowRule::AvailableAfterClose, at("available_at")));
        }
        if self.rule == AvailableAtRule::ReceivedAt {
            // Live capture: close <= available_at <= created_at_us (staging module docs). The
            // receipt instant itself is the producer's fact and cannot be re-derived here.
            if available > self.created_at_us {
                return Err((RowRule::AvailableBeforeStaging, at("available_at")));
            }
            return Ok(());
        }
        let expected = historical_available_at(Ts(open), Tf::M1, self.publish_lag)
            .map_err(|_| (RowRule::PublishLag, at("available_at")))?;
        if expected.0 != available {
            return Err((RowRule::PublishLag, at("available_at")));
        }
        Ok(())
    }
}

/// `open_time_us` read back in the declared source unit is a whole value inside the market-data
/// plausibility window (`parse_epoch`, T01: seconds taken for milliseconds land in 1970).
fn validate_time_unit(open_time_us: i64, unit: EpochUnit) -> Result<(), String> {
    let factor = match unit {
        EpochUnit::Seconds => Dur::SECOND.0,
        EpochUnit::Millis => Dur::MILLISECOND.0,
        EpochUnit::Micros => Dur::MICROSECOND.0,
    };
    if open_time_us.rem_euclid(factor) != 0 {
        return Err(format!("{open_time_us} µs is not a whole {unit:?} value"));
    }
    let parsed = parse_epoch(open_time_us / factor, unit, MARKET_DATA_EPOCH_WINDOW)
        .map_err(|e| e.to_string())?;
    if parsed.0 != open_time_us {
        return Err(format!(
            "{open_time_us} does not round-trip through {unit:?}"
        ));
    }
    Ok(())
}
