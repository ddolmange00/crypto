//! Sealed files have no torn-tail fallback: any mismatch is a hard recovery refusal.
use std::fs::File;
use std::path::{Path, PathBuf};

use arrow::array::StringArray;
use parquet::arrow::arrow_reader::{ParquetRecordBatchReader, ParquetRecordBatchReaderBuilder};

use super::io::{IoMeter, ReadKind, hash_file};
use super::{HourSeal, SealedTapeLimits};
use crate::checkpoint::CheckpointReadControl;
use crate::retention::durable::compute_file_sha256_controlled;
use crate::retention::rows::LogicalHasher;
use crate::tape::record::decode_batch;
use crate::tape::{StoredTapeRecord, TAPE_SCHEMA, TapeError, TapePrefix, physical_row_bytes};
use std::sync::Arc;

pub(crate) struct SealedCursor {
    path: PathBuf,
    reader: ParquetRecordBatchReader,
    certificate: HourSeal,
    limits: SealedTapeLimits,
    logical: Option<LogicalHasher>,
    prefix: TapePrefix,
    rows: u64,
    finished: bool,
    control: CheckpointReadControl,
}

impl SealedCursor {
    pub(crate) fn open_controlled(
        path: &Path,
        certificate: &HourSeal,
        limits: &SealedTapeLimits,
        control: &CheckpointReadControl,
    ) -> Result<Self, TapeError> {
        Self::open_composed(path, certificate, limits, None, control)
    }

    pub(super) fn open_metered(
        path: &Path,
        certificate: &HourSeal,
        limits: &SealedTapeLimits,
        meter: Option<Arc<IoMeter>>,
    ) -> Result<Self, TapeError> {
        Self::open_composed(path, certificate, limits, meter, &Default::default())
    }

    fn open_composed(
        path: &Path,
        certificate: &HourSeal,
        limits: &SealedTapeLimits,
        meter: Option<Arc<IoMeter>>,
        control: &CheckpointReadControl,
    ) -> Result<Self, TapeError> {
        control.check().map_err(TapeError::io(path))?;
        let corrupt = |error: String| TapeError::corrupt(path, error);
        let length = std::fs::metadata(path).map_err(TapeError::io(path))?.len();
        if length != certificate.parquet_bytes || length > limits.max_parquet_bytes_per_hour {
            return Err(corrupt(
                "sealed Parquet file exceeds or differs from its byte bound".into(),
            ));
        }
        let (sha, bytes) = if meter.is_some() {
            hash_file(path, meter, ReadKind::ParquetSha, certificate.parquet_bytes)?
        } else {
            compute_file_sha256_controlled(path, control).map_err(|e| corrupt(e.to_string()))?
        };
        if sha != certificate.parquet_sha256 || bytes != certificate.parquet_bytes {
            return Err(corrupt("sealed Parquet file SHA/bytes differ".into()));
        }
        let file = File::open(path).map_err(TapeError::io(path))?;
        let builder =
            ParquetRecordBatchReaderBuilder::try_new(file).map_err(|e| corrupt(e.to_string()))?;
        if builder.schema().fields() != TAPE_SCHEMA.fields()
            || u64::try_from(builder.metadata().file_metadata().num_rows()).ok()
                != Some(certificate.rows)
        {
            return Err(corrupt(
                "sealed Parquet schema or declared rows differ".into(),
            ));
        }
        let logical =
            LogicalHasher::try_new(builder.schema()).map_err(|e| corrupt(e.to_string()))?;
        let reader = builder
            .with_batch_size(limits.read_batch_rows)
            .build()
            .map_err(|e| corrupt(e.to_string()))?;
        control.check().map_err(TapeError::io(path))?;
        Ok(Self {
            path: path.to_path_buf(),
            reader,
            certificate: certificate.clone(),
            limits: limits.clone(),
            logical: Some(logical),
            prefix: certificate.prefix_before,
            rows: 0,
            finished: false,
            control: control.clone(),
        })
    }

    pub(crate) fn read_next(&mut self) -> Result<Option<Vec<StoredTapeRecord>>, TapeError> {
        self.control.check().map_err(TapeError::io(&self.path))?;
        if self.finished {
            return Ok(None);
        }
        let Some(batch) = self.reader.next() else {
            self.control.check().map_err(TapeError::io(&self.path))?;
            self.finished = true;
            let logical = self
                .logical
                .take()
                .ok_or_else(|| TapeError::corrupt(&self.path, "missing sealed hash state"))?;
            let (rows, hash) = logical.finalize();
            if rows != self.certificate.rows
                || self.rows != rows
                || hash != self.certificate.logical_hash
                || self.prefix != self.certificate.prefix_after
            {
                return Err(TapeError::corrupt(
                    &self.path,
                    "sealed rows/logical hash/physical prefix differ",
                ));
            }
            return Ok(None);
        };
        let batch = batch.map_err(|e| TapeError::corrupt(&self.path, e.to_string()))?;
        self.control.check().map_err(TapeError::io(&self.path))?;
        let records = batch
            .column(8)
            .as_any()
            .downcast_ref::<StringArray>()
            .ok_or_else(|| TapeError::corrupt(&self.path, "sealed record column is not Utf8"))?;
        if records
            .iter()
            .flatten()
            .any(|record| record.len() > self.limits.max_record_bytes)
        {
            return Err(TapeError::corrupt(
                &self.path,
                "sealed record exceeds its byte bound",
            ));
        }
        let decoded = decode_batch(&batch).map_err(|e| TapeError::corrupt(&self.path, e))?;
        for row in &decoded {
            self.control.check().map_err(TapeError::io(&self.path))?;
            let expected = self.certificate.first_seq.checked_add(self.rows);
            if Some(row.tape_seq) != expected || row.tape_seq > self.certificate.last_seq {
                return Err(TapeError::corrupt(
                    &self.path,
                    "sealed physical sequence differs",
                ));
            }
            self.prefix
                .append_canonical(&physical_row_bytes(row.tape_seq, &row.record)?);
            self.rows += 1;
        }
        if self.rows > self.certificate.rows || self.rows > self.limits.max_rows_per_hour {
            return Err(TapeError::corrupt(
                &self.path,
                "sealed rows exceed their bound",
            ));
        }
        self.logical
            .as_mut()
            .ok_or_else(|| TapeError::corrupt(&self.path, "missing sealed logical hash"))?
            .update_batch(&batch)
            .map_err(|e| TapeError::corrupt(&self.path, e.to_string()))?;
        Ok(Some(decoded))
    }
}
