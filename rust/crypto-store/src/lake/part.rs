//! Parquet part files of the lake: written only by this module (crypto-store is the only Parquet
//! writer, ARCHITECTURE.md §3-8), ZSTD at the schema's level (explicit: parquet-rs defaults to no
//! compression), `row_group_rows` rows per row group at most, key-value metadata `lake_schema`,
//! `lake_schema_sha256`, `content_hash`, `content_hash_algorithm`, `retention_class`. The sha256 of
//! a file is hashed from the bytes as they are written, so a later re-read is compared with an
//! independent record.
pub(crate) mod publication;
use std::fmt;
use std::fs::{self, File};
use std::io::BufWriter;
use std::path::Path;
use std::sync::Arc;

use crypto_domain::canonical::encode_hex;
use parquet::arrow::ArrowWriter;
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use parquet::basic::{Compression, ZstdLevel};
use parquet::file::metadata::KeyValue;
use parquet::file::properties::WriterProperties;

use super::arrow_types::validate_lake_arrow_schema;
use super::error::LakeError;
use super::manifest::FileEntry;
use super::paths::{MonthPartition, resolve_lake_path};
use super::rows::LakeRow;
use super::schema::LakeSchema;
use super::seal::compute_rows_hash;
use crate::retention::LOGICAL_ROWS_HASH_TAG;
use crate::retention::durable::{HashingWriter, compute_file_sha256, create_dir_all};

/// Rows per record batch handed to the Parquet writer.
const WRITE_BATCH_ROWS: usize = 65_536;

/// What writing a part file produced.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct WrittenPart {
    pub bytes: u64,
    pub sha256: String,
    pub content_hash: String,
}

/// Writes `rows` (sorted by key) to a new file at `path` with ZSTD `zstd_level` and fsyncs it.
pub(crate) fn write_part_file<R: LakeRow>(
    path: &Path,
    rows: &[R],
    schema: &LakeSchema,
    zstd_level: i32,
) -> Result<WrittenPart, LakeError> {
    let content_hash = compute_rows_hash(rows, schema)?;
    if let Some(parent) = path.parent() {
        create_dir_all(parent)?;
    }
    let metadata = [
        ("lake_schema", schema.schema_id().to_string()),
        ("lake_schema_sha256", schema.sha256.clone()),
        ("content_hash", content_hash.clone()),
        ("content_hash_algorithm", LOGICAL_ROWS_HASH_TAG.to_string()),
        (
            "retention_class",
            schema.retention_class.as_str().to_string(),
        ),
    ]
    .into_iter()
    .map(|(key, value)| KeyValue::new(key.to_string(), value))
    .collect();
    let level = ZstdLevel::try_new(zstd_level).map_err(LakeError::parquet(path))?;
    let properties = WriterProperties::builder()
        .set_compression(Compression::ZSTD(level))
        .set_max_row_group_row_count(Some(schema.row_group_rows))
        .set_key_value_metadata(Some(metadata))
        .build();
    let file = File::create(path).map_err(LakeError::io(path))?;
    let mut writer = ArrowWriter::try_new(
        BufWriter::new(HashingWriter::new(file)),
        Arc::clone(&schema.arrow_schema),
        Some(properties),
    )
    .map_err(LakeError::parquet(path))?;
    for chunk in rows.chunks(WRITE_BATCH_ROWS) {
        let batch = R::build_batch(chunk, &schema.arrow_schema).map_err(LakeError::arrow(path))?;
        writer.write(&batch).map_err(LakeError::parquet(path))?;
    }
    let (file, digest, bytes) = writer
        .into_inner()
        .map_err(LakeError::parquet(path))?
        .into_inner()
        .map_err(|e| LakeError::io(path)(e.into_error()))?
        .finish();
    file.sync_all().map_err(LakeError::io(path))?;
    Ok(WrittenPart {
        bytes,
        sha256: encode_hex(&digest),
        content_hash,
    })
}

/// Rows of part file `path` in file order, after the lake schema check of its Arrow schema (an
/// Int64 time column or a zone other than "UTC"/"+00:00" is refused; "+00:00" is normalized).
pub(crate) fn read_part_rows<R: LakeRow>(
    path: &Path,
    schema: &LakeSchema,
) -> Result<Vec<R>, LakeError> {
    let file = File::open(path).map_err(LakeError::io(path))?;
    let builder =
        ParquetRecordBatchReaderBuilder::try_new(file).map_err(LakeError::parquet(path))?;
    validate_lake_arrow_schema(schema, builder.schema(), path)?;
    let reader = builder.build().map_err(LakeError::parquet(path))?;
    let mut rows = Vec::new();
    for batch in reader {
        let batch = batch.map_err(LakeError::arrow(path))?;
        rows.extend(
            R::decode_batch(&batch).map_err(|failure| LakeError::IntegrityMismatch {
                path: path.to_path_buf(),
                reason: failure.to_string(),
            })?,
        );
    }
    Ok(rows)
}

/// One difference between a lake file (or series, or seal) and its manifest record.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct VerifyFailure {
    pub subject: String,
    pub check: &'static str,
    pub expected: String,
    pub actual: String,
}

impl fmt::Display for VerifyFailure {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{}: {} expected {}, found {}",
            self.subject, self.check, self.expected, self.actual
        )
    }
}

/// Re-reads part file `entry` under `lake_root` and compares it with its record: regular file,
/// bytes, sha256, schema, rows, strict key order, open_time range inside the partition, min/max
/// open_time and revision, content_hash. Returns the differences and, when the file could be
/// decoded, its rows (for the series day leaves).
pub(crate) fn verify_part_file<R: LakeRow>(
    lake_root: &Path,
    schema: &LakeSchema,
    entry: &FileEntry,
) -> (Vec<VerifyFailure>, Option<Vec<R>>) {
    let path = resolve_lake_path(lake_root, &entry.path);
    let mut failures = Vec::new();
    let mut fail = |check: &'static str, expected: String, actual: String| {
        failures.push(VerifyFailure {
            subject: entry.path.clone(),
            check,
            expected,
            actual,
        });
    };
    match fs::symlink_metadata(&path) {
        Ok(metadata) if metadata.file_type().is_file() => {}
        Ok(_) => fail(
            "regular file",
            "file".to_string(),
            "not a regular file".to_string(),
        ),
        Err(e) => fail("readable", "file".to_string(), e.to_string()),
    }
    match compute_file_sha256(&path) {
        Ok((sha256, bytes)) => {
            if sha256 != entry.sha256 {
                fail("sha256", entry.sha256.clone(), sha256);
            }
            if i64::try_from(bytes).ok() != Some(entry.bytes) {
                fail("bytes", entry.bytes.to_string(), bytes.to_string());
            }
        }
        Err(e) => fail("sha256", entry.sha256.clone(), e.to_string()),
    }
    let rows = match read_part_rows::<R>(&path, schema) {
        Ok(rows) => rows,
        Err(e) => {
            fail("decode", "lake schema rows".to_string(), e.to_string());
            return (failures, None);
        }
    };
    for failure in compare_part_rows(entry, &rows, schema) {
        failures.push(failure);
    }
    (failures, Some(rows))
}

fn compare_part_rows<R: LakeRow>(
    entry: &FileEntry,
    rows: &[R],
    schema: &LakeSchema,
) -> Vec<VerifyFailure> {
    let mut checks = describe_part_rows(entry, rows);
    let content_hash = match compute_rows_hash(rows, schema) {
        Ok(hash) => hash,
        Err(e) => e.to_string(),
    };
    checks.push(("content_hash", entry.content_hash.clone(), content_hash));
    checks
        .into_iter()
        .filter(|(_, expected, actual)| expected != actual)
        .map(|(check, expected, actual)| VerifyFailure {
            subject: entry.path.clone(),
            check,
            expected,
            actual,
        })
        .collect()
}

/// `(check, recorded, as read)` of the row count, key order, open_time and revision ranges and the
/// month partition of a part file.
fn describe_part_rows<R: LakeRow>(
    entry: &FileEntry,
    rows: &[R],
) -> Vec<(&'static str, String, String)> {
    let strictly_increasing = "strictly increasing";
    let key_order = if rows.windows(2).all(|pair| pair[0].key() < pair[1].key()) {
        strictly_increasing
    } else {
        "not sorted or duplicate"
    };
    let inside_partition = MonthPartition::parse(&entry.partition).is_some_and(|partition| {
        rows.iter()
            .all(|row| MonthPartition::of(row.open_time_us()).ok() == Some(partition))
    });
    vec![
        ("rows", entry.rows.to_string(), rows.len().to_string()),
        (
            "key order",
            strictly_increasing.to_string(),
            key_order.to_string(),
        ),
        (
            "open_time range",
            format!("{}..={}", entry.min_open_time_us, entry.max_open_time_us),
            describe_range(rows.iter().map(LakeRow::open_time_us)),
        ),
        (
            "revision range",
            format!("{}..={}", entry.min_revision, entry.max_revision),
            describe_range(rows.iter().map(|row| i64::from(row.revision()))),
        ),
        (
            "partition",
            entry.partition.clone(),
            if inside_partition {
                entry.partition.clone()
            } else {
                "rows outside the month".to_string()
            },
        ),
    ]
}

/// `min..=max` of `values`, `empty` when there is none.
fn describe_range(values: impl Iterator<Item = i64> + Clone) -> String {
    match (values.clone().min(), values.max()) {
        (Some(min), Some(max)) => format!("{min}..={max}"),
        _ => "empty".to_string(),
    }
}
