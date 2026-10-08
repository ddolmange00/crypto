//! Authenticate one held Parquet part while retaining only a bounded publication window.
use std::fs::{self, File};
use std::io::{Read, Seek, SeekFrom};
use std::path::Path;

use crypto_domain::canonical::encode_hex;
use crypto_domain::num::Ts;
use crypto_domain::time::{
    EpochUnit, MARKET_DATA_EPOCH_WINDOW, Tf, check_bar_available_at, parse_epoch,
};
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;

use super::{
    FileEntry, LakeError, LakeRow, LakeSchema, WRITE_BATCH_ROWS, validate_lake_arrow_schema,
};
use crate::checkpoint::{CheckpointReadControl, ControlledReader};
use crate::lake::error::RowRule;
use crate::lake::paths::{PartPath, resolve_lake_path};
use crate::retention::LOGICAL_ROWS_HASH_TAG;
use crate::retention::durable::HashingReader;
use crate::retention::rows::LogicalHasher;

fn refuse(path: &Path, reason: impl Into<String>) -> LakeError {
    LakeError::IntegrityMismatch {
        path: path.to_path_buf(),
        reason: reason.into(),
    }
}

/// The caller bounds manifest file counts/bytes before opening parts. Authentication covers
/// every physical byte and every logical row, even outside `[t0_us, t1_us)`.
pub(crate) fn read_publication_rows<R: LakeRow>(
    lake_root: &Path,
    schema: &LakeSchema,
    entry: &FileEntry,
    t0_us: i64,
    t1_us: i64,
    max_rows: usize,
    control: &CheckpointReadControl,
) -> Result<Vec<R>, LakeError> {
    control.check().map_err(LakeError::io(lake_root))?;
    let part = PartPath::parse(&entry.path).map_err(|reason| refuse(lake_root, reason))?;
    let path = resolve_lake_path(lake_root, &entry.path);
    if t0_us >= t1_us
        || R::STREAM != schema.stream
        || schema.interval_us <= 0
        || part.stream != schema.stream
        || !schema.venues.contains(&part.venue)
        || part.partition.text() != entry.partition
        || part.generation != entry.generation
        || entry.generation < 1
        || entry.rows < 1
        || entry.bytes < 1
        || entry.min_open_time_us > entry.max_open_time_us
        || entry.min_revision < 0
        || entry.min_revision > entry.max_revision
        || entry.max_revision > i64::from(i32::MAX)
    {
        return Err(refuse(
            &path,
            "publication window, row type or manifest part identity differs",
        ));
    }
    let partition = (part.partition.start_us()?, part.partition.end_us()?);
    let metadata = fs::symlink_metadata(&path).map_err(LakeError::io(&path))?;
    if !metadata.file_type().is_file() {
        return Err(refuse(&path, "publication part is not a regular file"));
    }
    let canonical_root = fs::canonicalize(lake_root).map_err(LakeError::io(lake_root))?;
    let canonical_path = fs::canonicalize(&path).map_err(LakeError::io(&path))?;
    if canonical_path == canonical_root || !canonical_path.starts_with(&canonical_root) {
        return Err(refuse(
            &path,
            "publication part escapes the canonical lake root",
        ));
    }
    if !fs::symlink_metadata(&canonical_path)
        .map_err(LakeError::io(&path))?
        .file_type()
        .is_file()
    {
        return Err(refuse(
            &path,
            "canonical publication part is not a regular file",
        ));
    }
    // Both byte verification and Parquet decoding use this inode/handle, never a path reopen.
    let mut file = File::open(&canonical_path).map_err(LakeError::io(&path))?;
    let held = file.metadata().map_err(LakeError::io(&path))?;
    if !held.is_file() || i64::try_from(held.len()).ok() != Some(entry.bytes) {
        return Err(refuse(
            &path,
            "publication part type or byte length differs",
        ));
    }
    // A concurrently enlarged file cannot make authentication exceed the admitted bytes.
    let admitted_bytes = entry.bytes as u64;
    let (digest, bytes) = HashingReader::new(ControlledReader::new(
        (&mut file).take(admitted_bytes + 1),
        control.clone(),
    ))
    .finish()
    .map_err(LakeError::io(&path))?;
    if i64::try_from(bytes).ok() != Some(entry.bytes) || encode_hex(&digest) != entry.sha256 {
        return Err(refuse(&path, "publication part bytes or sha256 differ"));
    }
    file.seek(SeekFrom::Start(0))
        .map_err(LakeError::io(&path))?;
    control.check().map_err(LakeError::io(&path))?;
    let builder =
        ParquetRecordBatchReaderBuilder::try_new(file.try_clone().map_err(LakeError::io(&path))?)
            .map_err(LakeError::parquet(&path))?;
    validate_lake_arrow_schema(schema, builder.schema(), &path)?;
    let metadata = builder.metadata().file_metadata();
    if metadata.num_rows() != entry.rows {
        return Err(refuse(&path, "Parquet metadata row count differs"));
    }
    let recorded = metadata
        .key_value_metadata()
        .ok_or_else(|| refuse(&path, "lake Parquet metadata missing"))?;
    for (key, expected) in [
        ("lake_schema", schema.schema_id()),
        ("lake_schema_sha256", schema.sha256.as_str()),
        ("content_hash", entry.content_hash.as_str()),
        ("content_hash_algorithm", LOGICAL_ROWS_HASH_TAG),
        ("retention_class", schema.retention_class.as_str()),
    ] {
        let mut matches = recorded.iter().filter(|item| item.key == key);
        if matches.next().and_then(|item| item.value.as_deref()) != Some(expected)
            || matches.next().is_some()
        {
            return Err(refuse(
                &path,
                format!("lake Parquet metadata {key} differs or is duplicated"),
            ));
        }
    }
    let mut reader = builder
        .with_batch_size(WRITE_BATCH_ROWS)
        .build()
        .map_err(LakeError::parquet(&path))?;
    let mut logical = LogicalHasher::try_new(&schema.arrow_schema)?;
    let mut bounds = RowBounds::default();
    let mut selected = Vec::new();
    loop {
        control.check().map_err(LakeError::io(&path))?;
        let Some(batch) = reader.next() else { break };
        let batch = batch.map_err(LakeError::arrow(&path))?;
        validate_lake_arrow_schema(schema, batch.schema().as_ref(), &path)?;
        let rows = R::decode_batch(&batch).map_err(|failure| refuse(&path, failure.to_string()))?;
        for row in &rows {
            control.check().map_err(LakeError::io(&path))?;
            bounds.validate(row, schema, partition, &path)?;
            if bounds.rows > entry.rows {
                return Err(refuse(
                    &path,
                    "actual publication row count exceeds manifest",
                ));
            }
        }
        // Exactly the seal::compute_rows_hash wire, including canonical UTC schema and rows.
        // Decoding/rebuilding also normalizes the accepted +00:00 timestamp annotation.
        logical.update_batch(
            &R::build_batch(&rows, &schema.arrow_schema).map_err(LakeError::arrow(&path))?,
        )?;
        for row in rows {
            if t0_us <= row.open_time_us() && row.open_time_us() < t1_us {
                if selected.len() >= max_rows {
                    return Err(refuse(&path, "publication window exceeds row budget"));
                }
                selected.push(row);
            }
        }
    }
    control.check().map_err(LakeError::io(&path))?;
    let (hashed_rows, content_hash) = logical.finalize();
    if bounds.rows != entry.rows
        || i64::try_from(hashed_rows).ok() != Some(entry.rows)
        || bounds.open != Some((entry.min_open_time_us, entry.max_open_time_us))
        || bounds.revision != Some((entry.min_revision, entry.max_revision))
        || content_hash != entry.content_hash
        || i64::try_from(file.metadata().map_err(LakeError::io(&path))?.len()).ok()
            != Some(entry.bytes)
    {
        return Err(refuse(
            &path,
            "publication logical hash, row count, ranges or byte length differ",
        ));
    }
    control.check().map_err(LakeError::io(&path))?;
    Ok(selected)
}

#[derive(Default)]
struct RowBounds {
    rows: i64,
    previous: Option<(i64, i32)>,
    open: Option<(i64, i64)>,
    revision: Option<(i64, i64)>,
}

impl RowBounds {
    fn validate<R: LakeRow>(
        &mut self,
        row: &R,
        schema: &LakeSchema,
        partition: (i64, i64),
        path: &Path,
    ) -> Result<(), LakeError> {
        let broken = |rule, detail: String| LakeError::RowRule {
            path: path.to_path_buf(),
            row: self.rows as u64,
            rule,
            detail,
        };
        let open = row.open_time_us();
        let detail = |column| format!("open_time_us {open}, column {column}");
        if row.revision() < 0 {
            return Err(broken(RowRule::RevisionNonNegative, detail("revision")));
        }
        if open.rem_euclid(schema.interval_us) != 0 {
            return Err(broken(RowRule::MinuteAligned, detail("open_time")));
        }
        if parse_epoch(open, EpochUnit::Micros, MARKET_DATA_EPOCH_WINDOW).is_err() {
            return Err(broken(RowRule::SourceTimeUnit, detail("open_time")));
        }
        if open < partition.0 || open >= partition.1 {
            return Err(broken(RowRule::InsideWindow, detail("partition")));
        }
        if check_bar_available_at(Ts(open), Tf::M1, Ts(row.available_at_us())).is_err() {
            return Err(broken(RowRule::AvailableAfterClose, detail("available_at")));
        }
        if self.previous.is_some_and(|previous| previous >= row.key()) {
            return Err(broken(RowRule::KeyOrder, detail("open_time/revision")));
        }
        row.validate_values()
            .map_err(|(rule, detail)| broken(rule, detail))?;
        self.rows = self
            .rows
            .checked_add(1)
            .ok_or_else(|| refuse(path, "publication row count overflow"))?;
        self.previous = Some(row.key());
        self.open = Some(
            self.open
                .map_or((open, open), |(min, max)| (min.min(open), max.max(open))),
        );
        let revision = i64::from(row.revision());
        self.revision = Some(self.revision.map_or((revision, revision), |(min, max)| {
            (min.min(revision), max.max(revision))
        }));
        Ok(())
    }
}
