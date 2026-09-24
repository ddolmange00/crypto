//! Retention tests (PLAN I20-f C10-17: T112c idempotence, T113c crash convergence, hash-mismatch
//! protection, single writer, StorageBudget preflight; C10-18 manifest-driven maintenance;
//! ARCHITECTURE.md §3-2 rows x·y staging exports; I20-b C10-05 policy loader). Every test works
//! inside its own temporary directory; no repository data is read or written.
use std::collections::BTreeMap;
use std::error::Error;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use arrow::array::{
    ArrayRef, BinaryArray, BooleanArray, Decimal128Array, FixedSizeBinaryArray, Float64Array,
    Int8Array, Int64Array, NullArray, StringArray, TimestampMicrosecondArray,
};
use arrow::datatypes::{DataType, Field, Schema, SchemaRef, TimeUnit};
use arrow::ipc::writer::StreamWriter;
use arrow::record_batch::RecordBatch;
use crypto_domain::canonical::{TaggedHasher, encode_canonical, encode_hex};
use crypto_store::retention::maintenance::{StallKind, StalledJob};
use crypto_store::retention::{
    ArchiveJobEntry, ArchiveOutcome, ArchiveRequest, ByteSize, CopyExpectation,
    DEFAULT_SOURCE_REMOVAL_GRACE_MS, DecimalMilli, DefectKind, DurationMs, FreeSpaceProbe,
    JobState, LOGICAL_ROWS_HASH_TAG, MaintenanceOutcome, ORPHAN_STAGING_TTL_MS, PendingJob,
    PendingWork, Preflight, RetentionAction, RetentionClass, RetentionError, SourceDisposition,
    SourceRemovalRule, SourceRole, StoragePolicy, SystemFreeSpaceProbe, UNMARKED_STAGING_TTL_MS,
    WRITER_LOCK_FILE, compute_job_id, compute_required_free_bytes, compute_seal,
    evaluate_source_disposition, execute_archive_job, execute_archive_maintenance,
    find_orphan_staging, is_same_partition, is_staging_export_path, load_manifest, manifest_path,
    parse_storage_policy, plan_archive_maintenance, retention_log_path, validate_archive_copy,
    validate_retention_log, validate_storage_policy,
};
use parquet::arrow::ArrowWriter;
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use parquet::basic::Compression;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tempfile::TempDir;

type TestResult = Result<(), Box<dyn Error>>;

const T0: i64 = 1_790_000_000_000;
const GRACE: i64 = DEFAULT_SOURCE_REMOVAL_GRACE_MS;
const T1: i64 = T0 + GRACE;
/// Reruns after a failure happen one second later than the uninterrupted run.
const RERUN_DELAY_MS: i64 = 1_000;

// ---------------------------------------------------------------- fixture data

struct Row {
    ts: Option<i64>,
    symbol: Option<&'static str>,
    px_e8: Option<i64>,
    qty_e8: Option<i128>,
    ratio_f64: Option<f64>,
    ok: Option<bool>,
    blob: Option<&'static [u8]>,
    digest: Option<[u8; 32]>,
    small: Option<i8>,
}

fn rows_a() -> Vec<Row> {
    vec![
        Row {
            ts: Some(1_700_000_000_000_000),
            symbol: Some("BTC"),
            px_e8: Some(6_512_345_678_900),
            qty_e8: Some(150_000_000),
            ratio_f64: Some(0.25),
            ok: Some(true),
            blob: Some(b"\x00\x01"),
            digest: Some([7; 32]),
            small: Some(-3),
        },
        Row {
            ts: Some(1_700_000_060_000_000),
            symbol: Some("ETH \"q\"\n\\"),
            px_e8: None,
            qty_e8: Some(-1),
            ratio_f64: Some(-0.0),
            ok: None,
            blob: None,
            digest: None,
            small: Some(127),
        },
        Row {
            ts: None,
            symbol: None,
            px_e8: Some(i64::MIN),
            qty_e8: Some(1_000_000_000_000_000_000_000_000_000_000),
            ratio_f64: Some(f64::NAN),
            ok: Some(false),
            blob: Some(b""),
            digest: Some([255; 32]),
            small: None,
        },
    ]
}

fn rows_b() -> Vec<Row> {
    vec![
        Row {
            ts: Some(1_700_000_120_000_000),
            symbol: Some("SOL \u{e9}"),
            px_e8: Some(1),
            qty_e8: Some(0),
            ratio_f64: Some(1e300),
            ok: Some(true),
            blob: Some(b"\xff"),
            digest: Some([0; 32]),
            small: Some(0),
        },
        Row {
            ts: Some(1_700_000_180_000_000),
            symbol: Some("XRP"),
            px_e8: Some(-1),
            qty_e8: None,
            ratio_f64: None,
            ok: Some(false),
            blob: Some(b"xyz"),
            digest: None,
            small: Some(-128),
        },
    ]
}

fn fixture_schema() -> SchemaRef {
    Arc::new(Schema::new(vec![
        Field::new(
            "ts",
            DataType::Timestamp(TimeUnit::Microsecond, Some("UTC".into())),
            true,
        ),
        Field::new("symbol", DataType::Utf8, true),
        Field::new("px_e8", DataType::Int64, true),
        Field::new("qty_e8", DataType::Decimal128(38, 8), true),
        Field::new("ratio_f64", DataType::Float64, true),
        Field::new("ok", DataType::Boolean, true),
        Field::new("blob", DataType::Binary, true),
        Field::new("digest", DataType::FixedSizeBinary(32), true),
        Field::new("small", DataType::Int8, true),
        Field::new("n", DataType::Null, true),
    ]))
}

fn build_batch(rows: &[Row]) -> Result<RecordBatch, Box<dyn Error>> {
    let columns: Vec<ArrayRef> = vec![
        Arc::new(
            TimestampMicrosecondArray::from(rows.iter().map(|r| r.ts).collect::<Vec<_>>())
                .with_timezone("UTC"),
        ),
        Arc::new(StringArray::from(
            rows.iter().map(|r| r.symbol).collect::<Vec<_>>(),
        )),
        Arc::new(Int64Array::from(
            rows.iter().map(|r| r.px_e8).collect::<Vec<_>>(),
        )),
        Arc::new(
            Decimal128Array::from(rows.iter().map(|r| r.qty_e8).collect::<Vec<_>>())
                .with_precision_and_scale(38, 8)?,
        ),
        Arc::new(Float64Array::from(
            rows.iter().map(|r| r.ratio_f64).collect::<Vec<_>>(),
        )),
        Arc::new(BooleanArray::from(
            rows.iter().map(|r| r.ok).collect::<Vec<_>>(),
        )),
        Arc::new(BinaryArray::from_opt_vec(
            rows.iter().map(|r| r.blob).collect::<Vec<_>>(),
        )),
        Arc::new(FixedSizeBinaryArray::try_from_sparse_iter_with_size(
            rows.iter().map(|r| r.digest),
            32,
        )?),
        Arc::new(Int8Array::from(
            rows.iter().map(|r| r.small).collect::<Vec<_>>(),
        )),
        Arc::new(NullArray::new(rows.len())),
    ];
    Ok(RecordBatch::try_new(fixture_schema(), columns)?)
}

/// Canonical row object as the archive row encoding `crypto.v3.archive.row.v1` defines it.
fn expected_row_json(row: &Row) -> Value {
    let hex = |bytes: &[u8]| json!({"hex": encode_hex(bytes)});
    json!({
        "ts": row.ts,
        "symbol": row.symbol,
        "px_e8": row.px_e8,
        "qty_e8": row.qty_e8.map(|v| json!({"i128": v.to_string()})),
        "ratio_f64": row.ratio_f64.map(|v| json!({"f64b": format!("{:016x}", v.to_bits())})),
        "ok": row.ok,
        "blob": row.blob.map(hex),
        "digest": row.digest.map(|d| hex(&d)),
        "small": row.small,
        "n": null,
    })
}

/// Schema descriptor of the fixture as the logical hash `crypto.v3.archive.rows.v2` defines it.
fn expected_schema_json() -> Value {
    let column = |data_type: &str| json!({"nullable": true, "type": data_type});
    json!({
        "ts": column("timestamp(us,UTC)"),
        "symbol": column("utf8"),
        "px_e8": column("int64"),
        "qty_e8": column("decimal128(38,8)"),
        "ratio_f64": column("float64"),
        "ok": column("bool"),
        "blob": column("binary"),
        "digest": column("fixed_size_binary(32)"),
        "small": column("int8"),
        "n": column("null"),
    })
}

fn write_stream(path: &Path, batches: &[RecordBatch]) -> TestResult {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let mut writer = StreamWriter::try_new(File::create(path)?, &fixture_schema())?;
    for batch in batches {
        writer.write(batch)?;
    }
    writer.finish()?;
    Ok(())
}

// ---------------------------------------------------------------- workspace helpers

/// Free-space probe answering a fixed figure.
struct FixedFreeSpace(u64);

impl FreeSpaceProbe for FixedFreeSpace {
    fn read_available_bytes(&self, _path: &Path) -> io::Result<u64> {
        Ok(self.0)
    }
}

const PLENTY: FixedFreeSpace = FixedFreeSpace(u64::MAX);

/// Policy-like preflight (`[preflight]` of the storage policy).
fn test_preflight() -> Preflight {
    Preflight {
        min_free: ByteSize(10 << 30),
        write_multiplier: DecimalMilli(1500),
    }
}

/// One archive run with ample free space.
fn run(request: &ArchiveRequest, now_ms: i64) -> Result<ArchiveOutcome, RetentionError> {
    execute_archive_job(request, &PLENTY, now_ms)
}

struct Workspace {
    _dir: TempDir,
    root: PathBuf,
}

impl Workspace {
    fn new() -> Result<Self, Box<dyn Error>> {
        let dir = TempDir::new()?;
        let root = dir.path().to_path_buf();
        Ok(Self { _dir: dir, root })
    }

    fn archive_root(&self) -> PathBuf {
        self.root.join("archive")
    }

    /// Writes the two fixture sources of `name` (identical bytes on every call).
    fn write_sources(&self, name: &str) -> Result<Vec<PathBuf>, Box<dyn Error>> {
        write_sources_in(&self.root.join("src").join(name))
    }

    fn request(
        &self,
        class: RetentionClass,
        partition: &str,
        sources: Vec<PathBuf>,
    ) -> ArchiveRequest {
        ArchiveRequest {
            archive_root: self.archive_root(),
            store: "source_availability".to_string(),
            partition: partition.to_string(),
            class,
            source_role: SourceRole::Original,
            policy_id: "storage-policy-test#s".to_string(),
            schema_version: "test.rows.v1".to_string(),
            sources,
            source_removal_grace_ms: GRACE,
            preflight: test_preflight(),
        }
    }

    /// Deletes everything this workspace created (inside its own temporary directory).
    fn reset(&self) -> TestResult {
        for dir in [self.archive_root(), self.root.join("src")] {
            if dir.exists() {
                fs::remove_dir_all(&dir)?;
            }
        }
        Ok(())
    }
}

/// Writes the two fixture sources `a.arrows` and `b.arrows` into `dir`.
fn write_sources_in(dir: &Path) -> Result<Vec<PathBuf>, Box<dyn Error>> {
    let a = dir.join("a.arrows");
    let b = dir.join("b.arrows");
    write_stream(
        &a,
        &[build_batch(&rows_a()[..2])?, build_batch(&rows_a()[2..])?],
    )?;
    write_stream(&b, &[build_batch(&rows_b())?])?;
    Ok(vec![a, b])
}

/// Wall clock in ms, for rules that read file modification times.
fn read_wall_clock_ms() -> Result<i64, Box<dyn Error>> {
    Ok(i64::try_from(
        SystemTime::now().duration_since(UNIX_EPOCH)?.as_millis(),
    )?)
}

type Snapshot = BTreeMap<String, (Option<Vec<u8>>, Option<SystemTime>)>;

/// Every file (bytes, mtime) and directory under `root`, keyed by relative `/` path.
fn snapshot(root: &Path) -> Result<Snapshot, Box<dyn Error>> {
    let mut out = BTreeMap::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        for entry in fs::read_dir(&dir)? {
            let path = entry?.path();
            let key = path
                .strip_prefix(root)?
                .components()
                .map(|c| c.as_os_str().to_string_lossy().into_owned())
                .collect::<Vec<_>>()
                .join("/");
            if path.is_dir() {
                out.insert(key, (None, None));
                stack.push(path);
            } else {
                out.insert(
                    key,
                    (
                        Some(fs::read(&path)?),
                        Some(fs::metadata(&path)?.modified()?),
                    ),
                );
            }
        }
    }
    Ok(out)
}

/// Functional state under `root`: every path with its bytes, except that the time fields of the
/// manifest (`*_at_ms`) and of the retention log (`at_ms` and the `prev_sha256` chain over them)
/// are masked. Two runs at different clocks that did the same work have the same functional state.
fn functional_state(root: &Path) -> Result<BTreeMap<String, Vec<u8>>, Box<dyn Error>> {
    let mut out = BTreeMap::new();
    for (key, (bytes, _)) in snapshot(root)? {
        let Some(bytes) = bytes else {
            out.insert(key, b"<dir>".to_vec());
            continue;
        };
        let masked = if key.ends_with("_manifest/source_availability.json") {
            let mut manifest: Value = serde_json::from_slice(&bytes)?;
            for job in manifest["jobs"].as_array_mut().ok_or("manifest jobs")? {
                for field in ["staged_at_ms", "verified_at_ms", "source_removed_at_ms"] {
                    job[field] = Value::Null;
                }
            }
            encode_canonical(&manifest)?
        } else if key.ends_with("retention_log.jsonl") {
            let mut lines = Vec::new();
            for line in bytes.split(|b| *b == b'\n').filter(|line| !line.is_empty()) {
                let mut record: Value = serde_json::from_slice(line)?;
                record["at_ms"] = Value::Null;
                record["prev_sha256"] = Value::Null;
                lines.extend(encode_canonical(&record)?);
                lines.push(b'\n');
            }
            lines
        } else {
            bytes
        };
        out.insert(key, masked);
    }
    Ok(out)
}

/// No in-flight leftovers: empty `_staging`, no manifest temp file.
fn assert_no_partial_state(archive_root: &Path) -> TestResult {
    let staging = archive_root.join("_staging");
    if staging.exists() {
        let leftovers: Vec<_> = fs::read_dir(&staging)?.collect::<Result<_, _>>()?;
        assert!(leftovers.is_empty(), "staging leftovers: {leftovers:?}");
    }
    for entry in fs::read_dir(archive_root.join("_manifest"))? {
        let name = entry?.file_name().to_string_lossy().into_owned();
        assert!(
            !name.ends_with(".tmp"),
            "manifest temp file {name} left behind"
        );
    }
    Ok(())
}

/// Names directly under `dir`, sorted.
fn list_names(dir: &Path) -> Result<Vec<String>, Box<dyn Error>> {
    let mut names = fs::read_dir(dir)?
        .map(|entry| entry.map(|e| e.file_name().to_string_lossy().into_owned()))
        .collect::<Result<Vec<_>, _>>()?;
    names.sort();
    Ok(names)
}

/// Archive part files under `archive_root`, as relative keys.
fn list_part_files(archive_root: &Path) -> Result<Vec<String>, Box<dyn Error>> {
    Ok(snapshot(archive_root)?
        .into_keys()
        .filter(|key| key.ends_with(".parquet"))
        .collect())
}

fn read_log_lines(archive_root: &Path) -> Result<Vec<Value>, Box<dyn Error>> {
    let text = fs::read_to_string(retention_log_path(archive_root))?;
    Ok(text
        .lines()
        .map(serde_json::from_str)
        .collect::<Result<Vec<Value>, _>>()?)
}

// ---------------------------------------------------------------- seal · encoding

#[test]
fn logical_hash_is_the_schema_then_the_canonical_rows_in_file_order() -> TestResult {
    let ws = Workspace::new()?;
    let sources = ws.write_sources("p")?;
    let seal = compute_seal(&sources)?;

    assert_eq!(LOGICAL_ROWS_HASH_TAG, "crypto.v3.archive.rows.v2");
    let mut hasher = TaggedHasher::new(LOGICAL_ROWS_HASH_TAG);
    let schema = encode_canonical(&expected_schema_json())?;
    hasher.update(&(schema.len() as u64).to_be_bytes());
    hasher.update(&schema);
    for row in rows_a().iter().chain(rows_b().iter()) {
        let bytes = encode_canonical(&expected_row_json(row))?;
        hasher.update(&(bytes.len() as u64).to_be_bytes());
        hasher.update(&bytes);
    }
    assert_eq!(seal.logical_hash, encode_hex(&hasher.finalize()));
    assert_eq!(seal.row_count, 5);
    for (record, path) in seal.sources.iter().zip(&sources) {
        let bytes = fs::read(path)?;
        assert_eq!(record.sha256, encode_hex(&Sha256::digest(&bytes)));
        assert_eq!(record.bytes, i64::try_from(bytes.len())?);
    }
    Ok(())
}

#[test]
fn logical_hash_binds_the_sealed_schema() -> TestResult {
    let ws = Workspace::new()?;
    let values = vec![Some(150_000_000_i128), Some(-1), Some(0)];
    let source_schema = Arc::new(Schema::new(vec![Field::new(
        "qty_e8",
        DataType::Decimal128(38, 8),
        true,
    )]));
    let source = ws.root.join("src").join("decimal.arrows");
    fs::create_dir_all(source.parent().ok_or("no parent")?)?;
    let batch = RecordBatch::try_new(
        source_schema.clone(),
        vec![Arc::new(
            Decimal128Array::from(values.clone()).with_precision_and_scale(38, 8)?,
        )],
    )?;
    let mut writer = StreamWriter::try_new(File::create(&source)?, &source_schema)?;
    writer.write(&batch)?;
    writer.finish()?;
    let seal = compute_seal(std::slice::from_ref(&source))?;

    // Same unscaled values, only the declared schema differs.
    for (index, (precision, scale, nullable, same)) in [
        (38, 8, true, true),
        (38, 2, true, false),
        (18, 8, true, false),
        (38, 8, false, false),
    ]
    .into_iter()
    .enumerate()
    {
        let copy_schema = Arc::new(Schema::new(vec![Field::new(
            "qty_e8",
            DataType::Decimal128(precision, scale),
            nullable,
        )]));
        let copy = ws.root.join(format!("copy-{index}.parquet"));
        let mut writer = ArrowWriter::try_new(File::create(&copy)?, copy_schema.clone(), None)?;
        writer.write(&RecordBatch::try_new(
            copy_schema,
            vec![Arc::new(
                Decimal128Array::from(values.clone()).with_precision_and_scale(precision, scale)?,
            )],
        )?)?;
        writer.close()?;
        let expected = CopyExpectation {
            row_count: seal.row_count,
            logical_hash: seal.logical_hash.clone(),
            sha256: encode_hex(&Sha256::digest(fs::read(&copy)?)),
        };
        let report = validate_archive_copy(&copy, &expected);
        assert!(report.rows_equal && report.sha256_equal, "{report:?}");
        assert_eq!(
            report.logical_hash_equal, same,
            "Decimal128({precision},{scale}) nullable={nullable}: {report:?}"
        );
    }
    Ok(())
}

#[test]
fn unsupported_arrow_type_is_rejected_at_seal() -> TestResult {
    let ws = Workspace::new()?;
    let path = ws.root.join("src").join("bad.arrows");
    fs::create_dir_all(path.parent().ok_or("no parent")?)?;
    let schema = Arc::new(Schema::new(vec![Field::new("t", DataType::Date32, true)]));
    let batch = RecordBatch::try_new(
        schema.clone(),
        vec![Arc::new(arrow::array::Date32Array::from(vec![Some(1)]))],
    )?;
    let mut writer = StreamWriter::try_new(File::create(&path)?, &schema)?;
    writer.write(&batch)?;
    writer.finish()?;
    let result = compute_seal(&[path]);
    assert!(
        matches!(result, Err(RetentionError::UnsupportedArrowType { .. })),
        "{result:?}"
    );
    Ok(())
}

#[test]
fn bytes_after_the_end_of_stream_marker_are_rejected_and_the_source_is_kept() -> TestResult {
    let ws = Workspace::new()?;
    let dir = ws.root.join("src").join("p");
    fs::create_dir_all(&dir)?;

    // Two StreamWriter sessions appended to one file.
    let two_sessions = dir.join("two_sessions.arrows");
    let mut file = File::create(&two_sessions)?;
    for rows in [rows_a(), rows_b()] {
        let mut writer = StreamWriter::try_new(&mut file, &fixture_schema())?;
        writer.write(&build_batch(&rows)?)?;
        writer.finish()?;
    }
    drop(file);

    // One session followed by a single stray byte (the next failure boundary).
    let one_byte = dir.join("one_byte.arrows");
    let mut file = File::create(&one_byte)?;
    let mut writer = StreamWriter::try_new(&mut file, &fixture_schema())?;
    writer.write(&build_batch(&rows_a())?)?;
    writer.finish()?;
    drop(writer);
    file.write_all(&[0])?;
    drop(file);

    for path in [&two_sessions, &one_byte] {
        let original = fs::read(path)?;
        let result = compute_seal(std::slice::from_ref(path));
        assert!(
            matches!(
                &result,
                Err(RetentionError::TrailingBytesAfterStream { file_bytes, stream_bytes, .. })
                    if *file_bytes == original.len() as u64 && stream_bytes < file_bytes
            ),
            "{result:?}"
        );
        let request = ws.request(RetentionClass::Ephemeral, "day=01", vec![path.clone()]);
        let result = run(&request, T1);
        assert!(
            matches!(result, Err(RetentionError::TrailingBytesAfterStream { .. })),
            "{result:?}"
        );
        assert_eq!(&fs::read(path)?, &original, "source changed");
        assert!(list_part_files(&ws.archive_root())?.is_empty());
        assert!(!ws.archive_root().join("_manifest").exists());
    }

    // Success boundary: the same stream without the stray byte seals.
    let clean = dir.join("clean.arrows");
    write_stream(&clean, &[build_batch(&rows_a())?])?;
    assert_eq!(compute_seal(&[clean])?.row_count, 3);
    Ok(())
}

#[test]
fn a_stream_without_its_end_of_stream_marker_is_rejected_and_the_source_is_kept() -> TestResult {
    let ws = Workspace::new()?;
    let dir = ws.root.join("src").join("p");
    let clean = dir.join("clean.arrows");
    write_stream(&clean, &[build_batch(&rows_a())?])?;
    let finished = fs::read(&clean)?;
    let (body, marker) = finished.split_at(finished.len() - 8);
    assert_eq!(
        marker,
        [0xff, 0xff, 0xff, 0xff, 0, 0, 0, 0],
        "finish() marker"
    );

    // Cut before the marker (a writer that crashed or is still writing), then 0~3 stray bytes:
    // arrow-ipc reads the short tail as a clean end of stream, the seal must not.
    let tails: [&[u8]; 6] = [&[], &[0], &[0, 0], &[0, 0, 0], &[0xff], &[0xff, 0xff, 0xff]];
    for (index, tail) in tails.into_iter().enumerate() {
        let path = dir.join(format!("cut_{index}.arrows"));
        fs::write(&path, [body, tail].concat())?;
        let original = fs::read(&path)?;
        let result = compute_seal(std::slice::from_ref(&path));
        assert!(
            matches!(&result, Err(RetentionError::MissingEndOfStream { path: p }) if *p == path),
            "tail {tail:?}: {result:?}"
        );
        let request = ws.request(RetentionClass::Ephemeral, "day=01", vec![path.clone()]);
        let result = run(&request, T1);
        assert!(
            matches!(result, Err(RetentionError::MissingEndOfStream { .. })),
            "tail {tail:?}: {result:?}"
        );
        assert_eq!(fs::read(&path)?, original, "tail {tail:?}: source changed");
        assert!(list_part_files(&ws.archive_root())?.is_empty());
        assert!(!ws.archive_root().join("_manifest").exists());
    }

    // Success boundary: the legacy end-of-stream marker (four zero bytes) and the full stream.
    let legacy = dir.join("legacy.arrows");
    fs::write(&legacy, [body, &[0u8; 4][..]].concat())?;
    assert_eq!(compute_seal(&[legacy])?.row_count, 3);
    assert_eq!(compute_seal(&[clean])?.row_count, 3);
    Ok(())
}

// ---------------------------------------------------------------- archive run

#[test]
fn first_run_publishes_a_verified_zstd_copy_and_logs_archived() -> TestResult {
    let ws = Workspace::new()?;
    let sources = ws.write_sources("p")?;
    let request = ws.request(
        RetentionClass::Ephemeral,
        "year=2026/month=09",
        sources.clone(),
    );
    let seal = compute_seal(&sources)?;

    let outcome = run(&request, T0)?;
    assert_eq!(outcome.state, JobState::Verified);
    assert_eq!(outcome.recorded, vec![RetentionAction::Archived]);
    assert_eq!(
        outcome.source_disposition,
        SourceDisposition::GracePending {
            remaining_ms: GRACE
        }
    );
    assert!(
        sources.iter().all(|p| p.exists()),
        "sources removed before grace"
    );
    let expected_dst = ws
        .archive_root()
        .join("EPHEMERAL")
        .join("source_availability")
        .join("year=2026")
        .join("month=09")
        .join("part-1.parquet");
    assert_eq!(outcome.dst_path, expected_dst);

    let builder = ParquetRecordBatchReaderBuilder::try_new(File::open(&expected_dst)?)?;
    let metadata = builder.metadata();
    let kv: BTreeMap<String, Option<String>> = metadata
        .file_metadata()
        .key_value_metadata()
        .ok_or("no key-value metadata")?
        .iter()
        .map(|kv| (kv.key.clone(), kv.value.clone()))
        .collect();
    assert_eq!(
        kv.get("logical_hash"),
        Some(&Some(seal.logical_hash.clone()))
    );
    assert_eq!(
        kv.get("retention_class"),
        Some(&Some("EPHEMERAL".to_string()))
    );
    assert_eq!(kv.get("row_count"), Some(&Some("5".to_string())));
    assert_eq!(
        kv.get("schema_version"),
        Some(&Some("test.rows.v1".to_string()))
    );
    assert_eq!(
        kv.get("row_encoding"),
        Some(&Some("crypto.v3.archive.row.v1".to_string()))
    );
    assert!(kv.contains_key("policy_id") && kv.contains_key("sources"));
    let compression = metadata.row_group(0).column(0).compression();
    assert!(
        matches!(compression, Compression::ZSTD(_)),
        "{compression:?}"
    );

    let manifest = load_manifest(&ws.archive_root(), "source_availability")?;
    assert_eq!(manifest.generation, 1);
    let job = manifest.jobs.first().ok_or("no job")?;
    assert_eq!(job.state, JobState::Verified);
    assert_eq!(job.logical_hash, seal.logical_hash);
    assert_eq!(
        job.dst_sha256.as_deref(),
        Some(encode_hex(&Sha256::digest(fs::read(&expected_dst)?)).as_str())
    );
    assert_eq!(
        job.dst_bytes,
        Some(i64::try_from(fs::metadata(&expected_dst)?.len())?)
    );

    let lines = read_log_lines(&ws.archive_root())?;
    assert_eq!(lines.len(), 1);
    assert_eq!(lines[0]["action"], "archived");
    assert_eq!(lines[0]["tier"], "WARM");
    assert_eq!(lines[0]["prev_sha256"], "0".repeat(64));
    assert_no_partial_state(&ws.archive_root())
}

#[test]
fn t112c_applying_the_same_policy_twice_changes_nothing() -> TestResult {
    let ws = Workspace::new()?;
    let sources = ws.write_sources("p")?;
    let request = ws.request(RetentionClass::Ephemeral, "day=2026-09-24", sources);
    run(&request, T0)?;
    let before = snapshot(&ws.root)?;
    for now in [T0, T0 + GRACE / 2, T1 - 1] {
        let outcome = run(&request, now)?;
        assert!(outcome.recorded.is_empty(), "{outcome:?}");
        assert_eq!(
            snapshot(&ws.root)?,
            before,
            "run at {now} changed bytes, files or mtimes"
        );
    }
    Ok(())
}

#[test]
fn source_removal_rule_table_is_fixed_for_all_eight_classes() {
    let table = [
        (
            RetentionClass::SorPermanent,
            SourceRemovalRule::RequiresColdCopy,
        ),
        (
            RetentionClass::RollupPermanent,
            SourceRemovalRule::RequiresColdCopy,
        ),
        (RetentionClass::RawRolling, SourceRemovalRule::AfterGrace),
        (
            RetentionClass::EventSlice,
            SourceRemovalRule::RequiresColdCopy,
        ),
        (
            RetentionClass::EvaluationWindow,
            SourceRemovalRule::RetainedUntilDemoted,
        ),
        (
            RetentionClass::DerivedRebuildable,
            SourceRemovalRule::AfterGrace,
        ),
        (RetentionClass::Ephemeral, SourceRemovalRule::AfterGrace),
        (
            RetentionClass::BuildArtifact,
            SourceRemovalRule::NotArchivable,
        ),
    ];
    for (class, rule) in table {
        assert_eq!(class.source_removal_rule(), rule, "{class:?}");
    }
}

#[test]
fn cold_copy_and_evaluation_window_classes_keep_sources_long_after_grace() -> TestResult {
    for (class, disposition) in [
        (
            RetentionClass::SorPermanent,
            SourceDisposition::ColdCopyRequired,
        ),
        (
            RetentionClass::RollupPermanent,
            SourceDisposition::ColdCopyRequired,
        ),
        (
            RetentionClass::EventSlice,
            SourceDisposition::ColdCopyRequired,
        ),
        (
            RetentionClass::EvaluationWindow,
            SourceDisposition::RetainedUntilDemoted,
        ),
    ] {
        let ws = Workspace::new()?;
        let sources = ws.write_sources("p")?;
        let request = ws.request(class, "month=2026-09", sources.clone());
        run(&request, T0)?;
        let before = snapshot(&ws.root)?;
        let outcome = run(&request, T0 + 10 * GRACE)?;
        assert_eq!(outcome.source_disposition, disposition, "{class:?}");
        assert_eq!(outcome.state, JobState::Verified);
        assert!(
            sources.iter().all(|p| p.exists()),
            "{class:?} source removed"
        );
        assert_eq!(snapshot(&ws.root)?, before);
    }
    Ok(())
}

#[test]
fn a_source_removed_state_on_a_class_that_keeps_originals_is_refused() -> TestResult {
    for (class, disposition) in [
        (
            RetentionClass::SorPermanent,
            SourceDisposition::ColdCopyRequired,
        ),
        (
            RetentionClass::EvaluationWindow,
            SourceDisposition::RetainedUntilDemoted,
        ),
    ] {
        let ws = Workspace::new()?;
        let sources = ws.write_sources("p")?;
        let request = ws.request(class, "month=2026-09", sources.clone());
        run(&request, T0)?;

        // Manifest edited (still canonical, still internally timed) to claim the unlink happened.
        let path = manifest_path(&ws.archive_root(), "source_availability");
        let mut manifest: Value = serde_json::from_slice(&fs::read(&path)?)?;
        let job = manifest["jobs"].get_mut(0).ok_or("no job")?;
        job["state"] = json!("source_removed");
        job["source_removed_at_ms"] = json!(T0);
        let entry: ArchiveJobEntry = serde_json::from_value(job.clone())?;
        fs::write(&path, encode_canonical(&manifest)?)?;
        let before = snapshot(&ws.root)?;

        let result = run(&request, T0 + 10 * GRACE);
        assert!(
            matches!(&result, Err(RetentionError::ManifestInvalid { reason, .. })
                if reason.contains(class.as_str())),
            "{class:?}: {result:?}"
        );
        assert!(
            sources.iter().all(|p| p.exists()),
            "{class:?}: an original was removed"
        );
        assert_eq!(
            snapshot(&ws.root)?,
            before,
            "{class:?}: the refused run wrote"
        );
        // The removal decision itself reads the class before the state.
        assert_eq!(
            evaluate_source_disposition(&entry, GRACE, T0 + 10 * GRACE),
            disposition,
            "{class:?}"
        );
    }
    Ok(())
}

#[test]
fn after_grace_classes_remove_sources_only_after_grace() -> TestResult {
    for class in [
        RetentionClass::Ephemeral,
        RetentionClass::RawRolling,
        RetentionClass::DerivedRebuildable,
    ] {
        let ws = Workspace::new()?;
        let sources = ws.write_sources("p")?;
        let bystander = ws.root.join("src").join("p").join("keep.arrows");
        fs::write(&bystander, b"not part of the request")?;
        let request = ws.request(class, "hour=00", sources.clone());

        run(&request, T0)?;
        let outcome = run(&request, T1 - 1)?;
        assert_eq!(
            outcome.source_disposition,
            SourceDisposition::GracePending { remaining_ms: 1 }
        );
        assert!(
            sources.iter().all(|p| p.exists()),
            "{class:?} removed before grace"
        );

        let outcome = run(&request, T1)?;
        assert_eq!(outcome.state, JobState::SourceRemoved);
        assert_eq!(outcome.recorded, vec![RetentionAction::SourceRemoved]);
        assert_eq!(outcome.source_disposition, SourceDisposition::Removed);
        assert!(
            sources.iter().all(|p| !p.exists()),
            "{class:?} sources kept after grace"
        );
        assert!(bystander.exists(), "a file outside the request was removed");
        assert!(outcome.dst_path.exists());

        let lines = read_log_lines(&ws.archive_root())?;
        assert_eq!(lines.len(), 2);
        assert_eq!(lines[1]["action"], "source_removed");
        let src_bytes = lines[1]["src_bytes"].as_i64().ok_or("src_bytes")?;
        assert_eq!(
            lines[1]["bytes_after"].as_i64(),
            Some(fs::metadata(&outcome.dst_path)?.len() as i64)
        );
        assert_eq!(
            lines[1]["bytes_before"].as_i64(),
            Some(src_bytes + fs::metadata(&outcome.dst_path)?.len() as i64)
        );

        let before = snapshot(&ws.root)?;
        let outcome = run(&request, T1 + GRACE)?;
        assert!(outcome.recorded.is_empty());
        assert_eq!(
            snapshot(&ws.root)?,
            before,
            "run after removal changed state"
        );
    }
    Ok(())
}

#[test]
fn build_artifact_is_not_an_archive_target() -> TestResult {
    let ws = Workspace::new()?;
    let sources = ws.write_sources("p")?;
    let request = ws.request(RetentionClass::BuildArtifact, "x", sources);
    let result = run(&request, T0);
    assert!(
        matches!(result, Err(RetentionError::InvalidRequest(_))),
        "{result:?}"
    );
    assert!(
        !ws.archive_root().exists(),
        "a rejected request wrote to the archive root"
    );
    Ok(())
}

#[test]
fn grace_must_be_positive_and_the_requested_source_order_is_kept() -> TestResult {
    let ws = Workspace::new()?;
    let sources = ws.write_sources("p")?;
    for grace in [0, -1] {
        let mut request = ws.request(RetentionClass::Ephemeral, "day=01", sources.clone());
        request.source_removal_grace_ms = grace;
        let result = run(&request, T0);
        assert!(
            matches!(result, Err(RetentionError::InvalidRequest(_))),
            "grace {grace}: {result:?}"
        );
    }
    let duplicated = vec![sources[0].clone(), sources[1].clone(), sources[0].clone()];
    let result = run(
        &ws.request(RetentionClass::Ephemeral, "day=01", duplicated),
        T0,
    );
    assert!(
        matches!(result, Err(RetentionError::InvalidRequest(_))),
        "{result:?}"
    );
    assert!(!ws.archive_root().exists(), "a rejected request wrote");

    // Success boundary: grace 1 ms; sources listed b before a stay in that order.
    let reversed = vec![sources[1].clone(), sources[0].clone()];
    let mut request = ws.request(RetentionClass::Ephemeral, "day=01", reversed.clone());
    request.source_removal_grace_ms = 1;
    let outcome = run(&request, T0)?;
    assert_eq!(
        outcome.source_disposition,
        SourceDisposition::GracePending { remaining_ms: 1 }
    );
    let manifest = load_manifest(&ws.archive_root(), "source_availability")?;
    let job = manifest.jobs.first().ok_or("no job")?;
    let recorded: Vec<PathBuf> = job.sources.iter().map(|s| PathBuf::from(&s.path)).collect();
    assert_eq!(recorded, reversed);
    assert_eq!(job.logical_hash, compute_seal(&reversed)?.logical_hash);
    assert_ne!(job.logical_hash, compute_seal(&sources)?.logical_hash);
    assert_eq!(run(&request, T0 + 1)?.state, JobState::SourceRemoved);
    Ok(())
}

#[test]
fn a_published_source_cannot_be_archived_again_in_the_same_partition() -> TestResult {
    let ws = Workspace::new()?;
    let sources = ws.write_sources("p")?;
    let (a, b) = (sources[0].clone(), sources[1].clone());
    run(
        &ws.request(RetentionClass::Ephemeral, "day=01", vec![a.clone()]),
        T0,
    )?;
    let before = snapshot(&ws.root)?;

    let result = run(
        &ws.request(
            RetentionClass::Ephemeral,
            "day=01",
            vec![a.clone(), b.clone()],
        ),
        T0,
    );
    assert!(
        matches!(&result, Err(RetentionError::PartitionOverlap { path, .. }) if *path == a),
        "{result:?}"
    );
    assert_eq!(snapshot(&ws.root)?, before, "a refused job wrote");
    assert_eq!(list_part_files(&ws.archive_root())?.len(), 1);

    // Success boundary: a disjoint source in the same partition is a new part.
    let outcome = run(
        &ws.request(RetentionClass::Ephemeral, "day=01", vec![b]),
        T0,
    )?;
    assert_eq!(outcome.state, JobState::Verified);
    assert_eq!(list_part_files(&ws.archive_root())?.len(), 2);
    Ok(())
}

#[test]
fn partitions_compare_case_insensitively_and_a_trailing_dot_is_refused() -> TestResult {
    let ws = Workspace::new()?;
    let sources = ws.write_sources("p")?;
    run(
        &ws.request(
            RetentionClass::Ephemeral,
            "day=01",
            vec![sources[0].clone()],
        ),
        T0,
    )?;
    let before = snapshot(&ws.root)?;
    assert!(is_same_partition("Day=01", "day=01"));

    // `Day=01` is the directory of `day=01` on Windows and default macOS volumes.
    let result = run(
        &ws.request(RetentionClass::Ephemeral, "Day=01", sources.clone()),
        T0,
    );
    assert!(
        matches!(&result, Err(RetentionError::PartitionOverlap { path, .. }) if *path == sources[0]),
        "{result:?}"
    );
    // Windows strips a trailing dot: `day=01.` would also be `day=01`.
    let result = run(
        &ws.request(
            RetentionClass::Ephemeral,
            "day=01.",
            vec![sources[1].clone()],
        ),
        T0,
    );
    assert!(
        matches!(result, Err(RetentionError::InvalidRequest(_))),
        "{result:?}"
    );
    assert_eq!(snapshot(&ws.root)?, before, "a refused job wrote");
    Ok(())
}

// ---------------------------------------------------------------- staging exports (rows x·y)

/// Staging-export request of store `x`: sources inside the archive root, class of the copy.
fn staging_export_request(
    ws: &Workspace,
    class: RetentionClass,
    sources: Vec<PathBuf>,
) -> ArchiveRequest {
    ArchiveRequest {
        store: "x".to_string(),
        source_role: SourceRole::StagingExport,
        ..ws.request(class, "source=runtime/table=fills", sources)
    }
}

#[test]
fn staging_export_sources_are_unlinked_after_grace_whatever_the_class() -> TestResult {
    let ws = Workspace::new()?;
    let export_dir = ws
        .archive_root()
        .join("_legacy_staging")
        .join("evidence")
        .join("job-1");
    let sources = write_sources_in(&export_dir)?;
    let request = staging_export_request(&ws, RetentionClass::SorPermanent, sources.clone());

    let outcome = run(&request, T0)?;
    assert_eq!(outcome.state, JobState::Verified);
    let expected_dst = ws
        .archive_root()
        .join("SOR_PERMANENT")
        .join("x")
        .join("source=runtime")
        .join("table=fills")
        .join("part-1.parquet");
    assert_eq!(outcome.dst_path, expected_dst);
    let outcome = run(&request, T1 - 1)?;
    assert_eq!(
        outcome.source_disposition,
        SourceDisposition::GracePending { remaining_ms: 1 }
    );
    assert!(sources.iter().all(|p| p.exists()), "removed before grace");

    // A role change for the same job is an operator decision, never a request.
    let original = ArchiveRequest {
        source_role: SourceRole::Original,
        ..request.clone()
    };
    let result = run(&original, T1);
    assert!(
        matches!(result, Err(RetentionError::InvalidRequest(_))),
        "{result:?}"
    );

    let outcome = run(&request, T1)?;
    assert_eq!(outcome.state, JobState::SourceRemoved);
    assert_eq!(outcome.source_disposition, SourceDisposition::Removed);
    assert!(sources.iter().all(|p| !p.exists()), "staging export kept");
    assert!(expected_dst.is_file(), "the SOR copy was touched");
    let manifest = load_manifest(&ws.archive_root(), "x")?;
    let job = manifest.jobs.first().ok_or("no job")?;
    assert_eq!(
        (job.class, job.source_role),
        (RetentionClass::SorPermanent, SourceRole::StagingExport)
    );
    let lines = read_log_lines(&ws.archive_root())?;
    assert_eq!(lines.len(), 2);
    assert_eq!(lines[1]["action"], "source_removed");
    assert_eq!(lines[1]["class"], "SOR_PERMANENT");
    assert_eq!(lines[1]["source_role"], "staging_export");
    Ok(())
}

#[test]
fn staging_export_sources_must_lie_inside_the_archive_root_outside_its_layout() -> TestResult {
    let ws = Workspace::new()?;
    let root = ws.archive_root();
    let outside = write_sources_in(&ws.root.join("src").join("p"))?;
    let refused_dirs = [
        root.join("_staging").join("job"),
        root.join("_manifest").join("job"),
        root.join("SOR_PERMANENT").join("x"),
        root.join("sor_permanent").join("x"),
    ];
    let mut cases = vec![outside.clone()];
    for dir in &refused_dirs {
        cases.push(write_sources_in(dir)?);
    }
    fs::copy(&outside[0], root.join("a.arrows"))?;
    cases.push(vec![root.join("a.arrows")]);
    for sources in cases {
        let request = staging_export_request(&ws, RetentionClass::SorPermanent, sources.clone());
        let result = run(&request, T1);
        assert!(
            matches!(&result, Err(RetentionError::InvalidRequest(reason)) if reason.contains("staging export")),
            "{sources:?}: {result:?}"
        );
        assert!(sources.iter().all(|p| p.exists()));
    }
    assert!(
        !root.join(WRITER_LOCK_FILE).exists(),
        "a refused request locked"
    );
    let climbing = root.join("_legacy_staging").join("..").join("a.arrows");
    assert!(!is_staging_export_path(&root, &climbing));
    assert!(is_staging_export_path(
        &root,
        &root.join("_legacy_staging").join("a.arrows")
    ));

    // A manifest edited to call an original a staging export is refused at load.
    let request = ws.request(
        RetentionClass::SorPermanent,
        "month=2026-09",
        outside.clone(),
    );
    run(&request, T0)?;
    let path = manifest_path(&root, "source_availability");
    let mut manifest: Value = serde_json::from_slice(&fs::read(&path)?)?;
    manifest["jobs"][0]["source_role"] = json!("staging_export");
    fs::write(&path, encode_canonical(&manifest)?)?;
    let result = run(&request, T0 + 10 * GRACE);
    assert!(
        matches!(&result, Err(RetentionError::ManifestInvalid { reason, .. }) if reason.contains("staging export")),
        "{result:?}"
    );
    assert!(
        outside.iter().all(|p| p.exists()),
        "an original was removed"
    );
    Ok(())
}

// ---------------------------------------------------------------- manifest layout (tampering)

/// Rewrites job `index` of `store`'s manifest through `edit`, keeping the bytes canonical.
fn edit_manifest_job(
    root: &Path,
    store: &str,
    index: usize,
    edit: impl FnOnce(&mut Value),
) -> TestResult {
    let path = manifest_path(root, store);
    let mut manifest: Value = serde_json::from_slice(&fs::read(&path)?)?;
    edit(manifest["jobs"].get_mut(index).ok_or("no such job")?);
    fs::write(&path, encode_canonical(&manifest)?)?;
    Ok(())
}

/// Paths whose bytes or modification time differ between two snapshots, or that exist in one only.
fn list_changed_paths(before: &Snapshot, after: &Snapshot) -> Vec<String> {
    let mut keys: Vec<&String> = before.keys().chain(after.keys()).collect();
    keys.sort();
    keys.dedup();
    keys.into_iter()
        .filter(|key| before.get(*key) != after.get(*key))
        .cloned()
        .collect()
}

/// A tampered `source_availability` manifest: a maintenance run once everything is due, the
/// archive job, the plan and the loader all refuse it naming `needle`, and no file changes.
fn assert_tampered_manifest_refused(
    ws: &Workspace,
    request: &ArchiveRequest,
    case: &str,
    needle: &str,
) -> TestResult {
    let root = ws.archive_root();
    let before = snapshot(&ws.root)?;
    let at = T1 + GRACE;
    let maintenance = execute_archive_maintenance(&root, &STORES, &allow_all, GRACE, at);
    let results = [
        ("maintenance", maintenance.map(|_| ())),
        ("archive job", run(request, at).map(|_| ())),
        (
            "plan",
            plan_archive_maintenance(&root, &STORES, GRACE, at).map(|_| ()),
        ),
        (
            "load",
            load_manifest(&root, "source_availability").map(|_| ()),
        ),
    ];
    let changed = list_changed_paths(&before, &snapshot(&ws.root)?);
    assert!(changed.is_empty(), "{case}: files changed {changed:?}");
    for (what, result) in results {
        assert!(
            matches!(&result, Err(RetentionError::ManifestInvalid { reason, .. }) if reason.contains(needle)),
            "{case} {what}: {result:?}"
        );
    }
    Ok(())
}

#[test]
fn a_manifest_dst_path_outside_its_job_layout_is_refused_and_nothing_is_touched() -> TestResult {
    let ws = Workspace::new()?;
    let root = ws.archive_root();
    let sources = ws.write_sources("p")?;
    let request = ws.request(RetentionClass::Ephemeral, "day=01", sources.clone());
    run(&request, T0)?;
    let path = manifest_path(&root, "source_availability");
    let untampered = fs::read(&path)?;
    let manifest = load_manifest(&root, "source_availability")?;
    assert_eq!(
        manifest.jobs.first().ok_or("no job")?.dst_path,
        "EPHEMERAL/source_availability/day=01/part-1.parquet"
    );
    // Files a tampered path could name: another store's manifest, a file outside the root.
    let other = root.join("_manifest").join("other.json");
    fs::write(&other, b"{}")?;
    let victim = ws.root.join("victim.txt");
    fs::write(&victim, b"victim")?;
    for tampered in [
        "_manifest/other.json",
        "retention_log.jsonl",
        "../victim.txt",
        "EPHEMERAL/source_availability/day=01/../../../_manifest/other.json",
        "EPHEMERAL/source_availability//day=01/part-1.parquet",
        "EPHEMERAL/source_availability/day=01/part-1.parquet/",
        "/EPHEMERAL/source_availability/day=01/part-1.parquet",
        "C:/victim.txt",
        "C:victim.txt",
        "EPHEMERAL\\source_availability\\day=01\\part-1.parquet",
        "ephemeral/source_availability/day=01/part-1.parquet",
        "RAW_ROLLING/source_availability/day=01/part-1.parquet",
        "EPHEMERAL/other/day=01/part-1.parquet",
        "EPHEMERAL/source_availability/day=02/part-1.parquet",
        "EPHEMERAL/source_availability/day=01/part-2.parquet",
    ] {
        edit_manifest_job(&root, "source_availability", 0, |job| {
            job["dst_path"] = json!(tampered);
        })?;
        assert_tampered_manifest_refused(&ws, &request, tampered, "dst_path")?;
    }
    // A partition or part_gen outside the layout is refused even when dst_path matches it.
    for (partition, part_gen, dst_path) in [
        ("..", 1, "EPHEMERAL/source_availability/../part-1.parquet"),
        (
            "day=01",
            0,
            "EPHEMERAL/source_availability/day=01/part-0.parquet",
        ),
    ] {
        edit_manifest_job(&root, "source_availability", 0, |job| {
            job["partition"] = json!(partition);
            job["part_gen"] = json!(part_gen);
            job["dst_path"] = json!(dst_path);
        })?;
        assert_tampered_manifest_refused(&ws, &request, dst_path, "outside the archive layout")?;
    }

    // The untampered manifest loads again and its due removal runs.
    fs::write(&path, &untampered)?;
    let outcome = execute_archive_maintenance(&root, &STORES, &allow_all, GRACE, T1)?;
    assert_eq!(outcome.applied.len(), 1, "{outcome:?}");
    assert!(sources.iter().all(|p| !p.exists()), "due sources kept");
    assert!(other.exists() && victim.exists());
    Ok(())
}

#[test]
fn a_source_in_the_archive_layout_is_refused_in_a_manifest_and_in_a_request() -> TestResult {
    let ws = Workspace::new()?;
    let root = ws.archive_root();
    let sources = ws.write_sources("p")?;
    let request = ws.request(RetentionClass::Ephemeral, "day=01", sources.clone());
    let copy = run(&request, T0)?.dst_path;
    let other = root.join("_manifest").join("other.json");
    fs::write(&other, b"{}")?;
    let staged = root.join("_staging").join("job").join("a.arrows");
    fs::create_dir_all(staged.parent().ok_or("no parent")?)?;
    fs::copy(&sources[0], &staged)?;
    let path = manifest_path(&root, "source_availability");
    let untampered = fs::read(&path)?;
    // (path named as a source, file whose bytes and sha256 are recorded): only the path rule stands
    // between the file and the unlink of a due Ephemeral job. The last two name `other` through
    // another spelling (one file on Windows and default macOS volumes; a climb back into the root).
    let climbing = ws
        .root
        .join("src")
        .join("p")
        .join("..")
        .join("..")
        .join("archive")
        .join("_manifest")
        .join("other.json");
    let targets = [
        (other.clone(), other.clone()),
        (retention_log_path(&root), retention_log_path(&root)),
        (root.join(WRITER_LOCK_FILE), root.join(WRITER_LOCK_FILE)),
        (copy.clone(), copy.clone()),
        (staged.clone(), staged),
        (
            ws.root.join("ARCHIVE").join("_MANIFEST").join("other.json"),
            other.clone(),
        ),
        (climbing, other.clone()),
    ];
    for (named, content) in &targets {
        let bytes = fs::read(content)?;
        let text = named.to_str().ok_or("non-UTF-8 path")?;
        edit_manifest_job(&root, "source_availability", 0, |job| {
            job["sources"][0] = json!({
                "bytes": bytes.len(),
                "path": text,
                "sha256": encode_hex(&Sha256::digest(&bytes)),
            });
        })?;
        assert_tampered_manifest_refused(&ws, &request, text, "lies in the layout")?;
    }
    edit_manifest_job(&root, "source_availability", 0, |job| {
        job["sources"][0]["path"] = json!("archive/_manifest/other.json");
    })?;
    assert_tampered_manifest_refused(&ws, &request, "relative", "is not absolute")?;
    fs::write(&path, &untampered)?;

    // A request naming a file of the layout is refused before the archive root is locked.
    let inside = write_sources_in(&root.join("RAW_ROLLING").join("x"))?;
    let before = snapshot(&ws.root)?;
    let result = run(&ws.request(RetentionClass::Ephemeral, "day=02", inside), T0);
    assert!(
        matches!(&result, Err(RetentionError::InvalidRequest(reason)) if reason.contains("lies in the layout")),
        "{result:?}"
    );
    let changed = list_changed_paths(&before, &snapshot(&ws.root)?);
    assert!(changed.is_empty(), "a refused request wrote {changed:?}");
    assert!(other.exists() && copy.exists());
    Ok(())
}

#[test]
fn two_manifest_jobs_on_one_part_gen_are_refused() -> TestResult {
    let ws = Workspace::new()?;
    let sources = ws.write_sources("p")?;
    let first = ws.request(
        RetentionClass::Ephemeral,
        "day=01",
        vec![sources[0].clone()],
    );
    run(&first, T0)?;
    let second = ws.request(
        RetentionClass::Ephemeral,
        "day=02",
        vec![sources[1].clone()],
    );
    run(&second, T0)?;
    // Job 2 moved onto job 1's archive file: its own entry is consistent, but its copy handling
    // would then replace or remove job 1's copy.
    edit_manifest_job(&ws.archive_root(), "source_availability", 1, |job| {
        job["part_gen"] = json!(1);
        job["partition"] = json!("day=01");
        job["dst_path"] = json!("EPHEMERAL/source_availability/day=01/part-1.parquet");
    })?;
    assert_tampered_manifest_refused(&ws, &second, "shared part_gen", "repeats part_gen 1")
}

// ---------------------------------------------------------------- single writer · budget

#[test]
fn a_held_writer_lock_refuses_the_run_without_touching_the_archive() -> TestResult {
    let ws = Workspace::new()?;
    let request = ws.request(RetentionClass::Ephemeral, "day=01", ws.write_sources("p")?);
    run(&request, T0)?;
    let lock_path = ws.archive_root().join(WRITER_LOCK_FILE);
    assert!(lock_path.is_file(), "the run left no lock file");
    let before = snapshot(&ws.root)?;
    {
        let held = OpenOptions::new().write(true).open(&lock_path)?;
        held.try_lock()?;
        let result = run(&request, T1);
        assert!(
            matches!(&result, Err(RetentionError::WriterBusy { path }) if *path == lock_path),
            "{result:?}"
        );
    }
    assert_eq!(
        snapshot(&ws.root)?,
        before,
        "a refused run changed the archive"
    );

    // Released lock (closed handle): the next run proceeds.
    assert_eq!(run(&request, T1)?.state, JobState::SourceRemoved);
    Ok(())
}

#[test]
fn storage_budget_passes_at_exactly_the_required_free_space_and_refuses_one_byte_less() -> TestResult
{
    let multiplier = DecimalMilli(1500);
    for min_free in [ByteSize(1), ByteSize(10 << 30)] {
        let ws = Workspace::new()?;
        let sources = ws.write_sources("p")?;
        let planned = sources
            .iter()
            .map(|p| fs::metadata(p).map(|m| m.len()))
            .sum::<Result<u64, _>>()?;
        let preflight = Preflight {
            min_free,
            write_multiplier: multiplier,
        };
        let required = min_free.0.max((planned * 1500).div_ceil(1000));
        assert_eq!(compute_required_free_bytes(&preflight, planned)?, required);
        let mut request = ws.request(RetentionClass::Ephemeral, "day=01", sources);
        request.preflight = preflight;

        let result = execute_archive_job(&request, &FixedFreeSpace(required - 1), T0);
        assert!(
            matches!(
                &result,
                Err(RetentionError::InsufficientSpace { available, required: needed, .. })
                    if *available == required - 1 && *needed == required
            ),
            "{result:?}"
        );
        assert_eq!(
            list_names(&ws.archive_root())?,
            vec![WRITER_LOCK_FILE.to_string()],
            "a refused job wrote a manifest, staging or log"
        );

        let outcome = execute_archive_job(&request, &FixedFreeSpace(required), T0)?;
        assert_eq!(outcome.state, JobState::Verified);
    }
    let rounding = Preflight {
        min_free: ByteSize(0),
        write_multiplier: multiplier,
    };
    assert_eq!(
        compute_required_free_bytes(&rounding, 1)?,
        2,
        "1.5 B rounds up"
    );
    let negative = Preflight {
        min_free: ByteSize(0),
        write_multiplier: DecimalMilli(-1),
    };
    assert!(compute_required_free_bytes(&negative, 1).is_err());
    Ok(())
}

#[test]
fn system_free_space_probe_reads_the_temporary_volume() -> TestResult {
    let ws = Workspace::new()?;
    assert!(SystemFreeSpaceProbe.read_available_bytes(&ws.root)? > 0);
    Ok(())
}

// ---------------------------------------------------------------- hash mismatch

#[test]
fn corrupted_copy_keeps_sources_records_failed_and_is_retried() -> TestResult {
    let ws = Workspace::new()?;
    let sources = ws.write_sources("p")?;
    let request = ws.request(RetentionClass::Ephemeral, "day=01", sources.clone());
    let outcome = run(&request, T0)?;

    let mut bytes = fs::read(&outcome.dst_path)?;
    let middle = bytes.len() / 2;
    bytes[middle] ^= 0xff;
    fs::write(&outcome.dst_path, &bytes)?;

    let result = run(&request, T1);
    assert!(
        matches!(result, Err(RetentionError::VerifyMismatch { .. })),
        "{result:?}"
    );
    assert!(
        sources.iter().all(|p| p.exists()),
        "source removed despite a corrupted copy"
    );
    let manifest = load_manifest(&ws.archive_root(), "source_availability")?;
    let job = manifest.jobs.first().ok_or("no job")?;
    assert_eq!(job.state, JobState::Failed);
    let report = job.verify.as_ref().ok_or("no verify report")?;
    assert!(!report.sha256_equal);
    assert_eq!(
        read_log_lines(&ws.archive_root())?.len(),
        1,
        "source_removed logged"
    );
    // The copy that failed verification left the published tree (only verified copies stay).
    assert!(!outcome.dst_path.exists(), "failed copy kept");
    assert!(list_part_files(&ws.archive_root())?.is_empty());

    // Next run re-creates the copy; its grace starts again.
    let outcome = run(&request, T1)?;
    assert_eq!(outcome.state, JobState::Verified);
    assert_eq!(
        outcome.source_disposition,
        SourceDisposition::GracePending {
            remaining_ms: GRACE
        }
    );
    let outcome = run(&request, T1 + GRACE)?;
    assert_eq!(outcome.state, JobState::SourceRemoved);
    assert_eq!(validate_retention_log(&ws.archive_root())?.lines, 2);

    // Interrupted unlink (source `b` already gone, `a` back in place) and then a corrupted copy:
    // the originals no longer hold the sealed content, so the failed copy is the only trace of
    // `b` and stays where it is.
    ws.reset()?;
    let sources = ws.write_sources("p")?;
    let request = ws.request(RetentionClass::Ephemeral, "day=01", sources.clone());
    run(&request, T0)?;
    let outcome = run(&request, T1)?;
    ws.write_sources("p")?;
    fs::remove_file(&sources[1])?;
    let mut bytes = fs::read(&outcome.dst_path)?;
    let middle = bytes.len() / 2;
    bytes[middle] ^= 0xff;
    fs::write(&outcome.dst_path, &bytes)?;
    let result = run(&request, T1 + 1);
    assert!(
        matches!(result, Err(RetentionError::VerifyMismatch { .. })),
        "{result:?}"
    );
    assert_eq!(
        fs::read(&outcome.dst_path)?,
        bytes,
        "the only copy of b was removed"
    );
    assert!(sources[0].exists(), "a source was unlinked");
    let manifest = load_manifest(&ws.archive_root(), "source_availability")?;
    assert_eq!(
        manifest.jobs.first().ok_or("no job")?.state,
        JobState::Failed
    );
    Ok(())
}

/// How a verified copy fails its re-verification before source removal.
#[derive(Debug, Clone, Copy)]
enum CopyFault {
    /// Bytes as recorded, but the reader derives another logical hash (a reader regression,
    /// simulated by a canonical manifest edit of the expected hash).
    ReaderRegression,
    /// The copy cannot be read (a directory in its place).
    Unreadable,
    /// One byte of the Parquet key-value metadata changed: readable, same rows and logical hash,
    /// another sha256.
    BytesChanged,
    /// Only the first half of the copy: its sha256 is computed but differs and the Parquet reader
    /// fails, so the re-hash decides — the bytes changed (not a transient read error).
    Truncated,
}

#[test]
fn a_reverified_copy_leaves_the_published_tree_only_when_its_bytes_changed() -> TestResult {
    let ws = Workspace::new()?;
    let root = ws.archive_root();
    for fault in [
        CopyFault::ReaderRegression,
        CopyFault::Unreadable,
        CopyFault::BytesChanged,
        CopyFault::Truncated,
    ] {
        ws.reset()?;
        let sources = ws.write_sources("p")?;
        let request = ws.request(RetentionClass::Ephemeral, "day=01", sources.clone());
        let copy = run(&request, T0)?;
        let recorded = fs::read(&copy.dst_path)?;
        match fault {
            CopyFault::ReaderRegression => {
                let path = manifest_path(&root, "source_availability");
                let mut manifest: Value = serde_json::from_slice(&fs::read(&path)?)?;
                manifest["jobs"][0]["logical_hash"] = json!("0".repeat(64));
                fs::write(&path, encode_canonical(&manifest)?)?;
            }
            CopyFault::Unreadable => {
                fs::remove_file(&copy.dst_path)?;
                fs::create_dir(&copy.dst_path)?;
            }
            CopyFault::BytesChanged => {
                let needle: &[u8] = b"test.rows.v1";
                let found: Vec<usize> = recorded
                    .windows(needle.len())
                    .enumerate()
                    .filter(|(_, window)| *window == needle)
                    .map(|(at, _)| at)
                    .collect();
                let [at] = found.as_slice() else {
                    return Err(format!("schema_version found at {found:?}").into());
                };
                let mut bytes = recorded.clone();
                bytes[at + needle.len() - 1] = b'2';
                fs::write(&copy.dst_path, &bytes)?;
            }
            CopyFault::Truncated => fs::write(&copy.dst_path, &recorded[..recorded.len() / 2])?,
        }

        let outcome = execute_archive_maintenance(&root, &STORES, &allow_all, GRACE, T1)?;
        assert!(
            matches!(outcome.refused.as_slice(), [refused] if refused.reason.contains("failed verification")),
            "{fault:?}: {outcome:?}"
        );
        match fault {
            CopyFault::ReaderRegression => assert_eq!(
                fs::read(&copy.dst_path)?,
                recorded,
                "a copy with the recorded bytes was removed"
            ),
            CopyFault::Unreadable => {
                assert!(copy.dst_path.is_dir(), "an unreadable copy was removed")
            }
            CopyFault::BytesChanged | CopyFault::Truncated => assert!(
                !copy.dst_path.exists(),
                "{fault:?}: a copy whose bytes changed stayed in the published tree"
            ),
        }
        assert!(
            sources.iter().all(|p| p.exists()),
            "{fault:?}: a source was unlinked"
        );
        let manifest = load_manifest(&root, "source_availability")?;
        let job = manifest.jobs.first().ok_or("no job")?;
        assert_eq!(job.state, JobState::Failed, "{fault:?}");
        assert_eq!(
            list_stalled(&outcome.stalled),
            vec![(copy.job_id.clone(), StallKind::Failed)],
            "{fault:?}"
        );
    }
    Ok(())
}

#[test]
fn validate_archive_copy_reports_each_mismatch() -> TestResult {
    let ws = Workspace::new()?;
    let sources = ws.write_sources("p")?;
    let request = ws.request(RetentionClass::Ephemeral, "day=01", sources.clone());
    let outcome = run(&request, T0)?;
    let seal = compute_seal(&sources)?;
    let good = CopyExpectation {
        row_count: seal.row_count,
        logical_hash: seal.logical_hash.clone(),
        sha256: encode_hex(&Sha256::digest(fs::read(&outcome.dst_path)?)),
    };
    assert!(validate_archive_copy(&outcome.dst_path, &good).is_match());

    let wrong_rows = CopyExpectation {
        row_count: 4,
        ..good.clone()
    };
    let report = validate_archive_copy(&outcome.dst_path, &wrong_rows);
    assert!(!report.rows_equal && report.logical_hash_equal && report.sha256_equal);

    let bytes = fs::read(&outcome.dst_path)?;
    fs::write(&outcome.dst_path, &bytes[..bytes.len() / 2])?;
    let report = validate_archive_copy(&outcome.dst_path, &good);
    assert!(!report.is_match() && !report.sha256_equal && report.read_error.is_some());
    Ok(())
}

// ---------------------------------------------------------------- crash convergence (T113c)

/// A file-system obstacle that makes a real [`execute_archive_job`] run fail part-way.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Obstacle {
    /// `_staging/<job_id>` is a plain file: fails after the manifest reservation (`staged`).
    StagingPathIsFile,
    /// The destination partition directory is a plain file: fails at the latest at promotion.
    DestinationDirIsFile,
    /// `retention_log.jsonl` is a directory: fails after the manifest `verified`, before the
    /// `archived` line.
    LogIsDirectory,
    /// `retention_log.jsonl` is read-only during the removal run: fails after the unlink and the
    /// manifest `source_removed`, before the `source_removed` line.
    LogIsReadOnly,
}

#[test]
fn t113c_a_run_failing_at_any_step_converges_once_the_obstacle_is_gone() -> TestResult {
    let ws = Workspace::new()?;
    let partition = "year=2026/month=09";
    let request = ws.request(RetentionClass::Ephemeral, partition, ws.write_sources("p")?);
    run(&request, T0)?;
    run(&request, T1)?;
    let reference = functional_state(&ws.root)?;
    assert!(
        reference.keys().any(|k| k.ends_with("part-1.parquet")),
        "reference run published nothing"
    );

    for obstacle in [
        Obstacle::StagingPathIsFile,
        Obstacle::DestinationDirIsFile,
        Obstacle::LogIsDirectory,
        Obstacle::LogIsReadOnly,
    ] {
        ws.reset()?;
        let request = ws.request(RetentionClass::Ephemeral, partition, ws.write_sources("p")?);
        let root = ws.archive_root();
        let seal = compute_seal(&request.sources)?;
        let job_id = compute_job_id(&request.store, partition, &seal.input_gen)?;
        let log = retention_log_path(&root);
        let fail_at = if obstacle == Obstacle::LogIsReadOnly {
            run(&request, T0)?;
            T1
        } else {
            T0
        };

        let blocker = match obstacle {
            Obstacle::StagingPathIsFile => root.join("_staging").join(&job_id),
            Obstacle::DestinationDirIsFile => root
                .join("EPHEMERAL")
                .join("source_availability")
                .join("year=2026"),
            Obstacle::LogIsDirectory | Obstacle::LogIsReadOnly => log.clone(),
        };
        let writable = match obstacle {
            Obstacle::StagingPathIsFile | Obstacle::DestinationDirIsFile => {
                fs::create_dir_all(blocker.parent().ok_or("no parent")?)?;
                fs::write(&blocker, b"obstacle")?;
                None
            }
            Obstacle::LogIsDirectory => {
                fs::create_dir_all(&blocker)?;
                None
            }
            Obstacle::LogIsReadOnly => {
                let writable = fs::metadata(&blocker)?.permissions();
                let mut read_only = writable.clone();
                read_only.set_readonly(true);
                fs::set_permissions(&blocker, read_only)?;
                Some(writable)
            }
        };

        let result = run(&request, fail_at);
        assert!(result.is_err(), "{obstacle:?} did not fail: {result:?}");
        assert_ne!(
            functional_state(&ws.root)?,
            reference,
            "{obstacle:?} failed only after the final state"
        );

        match (obstacle, writable) {
            (Obstacle::LogIsReadOnly, Some(writable)) => fs::set_permissions(&blocker, writable)?,
            (Obstacle::LogIsDirectory, _) => fs::remove_dir(&blocker)?,
            _ => fs::remove_file(&blocker)?,
        }
        run(&request, fail_at + RERUN_DELAY_MS)?;
        run(&request, T1 + RERUN_DELAY_MS)?;
        assert_eq!(
            functional_state(&ws.root)?,
            reference,
            "{obstacle:?}: rerun did not converge"
        );
        assert_no_partial_state(&root)?;
        assert_eq!(validate_retention_log(&root)?.lines, 2, "{obstacle:?}");
    }
    Ok(())
}

#[test]
fn an_interrupted_unlink_is_finished_but_a_changed_or_missing_source_is_refused() -> TestResult {
    let ws = Workspace::new()?;

    // Crash after unlinking `a` only: the rerun removes `b` and logs `source_removed` once.
    let sources = ws.write_sources("p")?;
    let request = ws.request(RetentionClass::Ephemeral, "day=01", sources.clone());
    run(&request, T0)?;
    fs::remove_file(&sources[0])?;
    let outcome = run(&request, T1)?;
    assert_eq!(outcome.state, JobState::SourceRemoved);
    assert_eq!(outcome.recorded, vec![RetentionAction::SourceRemoved]);
    assert!(!sources[1].exists(), "remaining source kept");
    assert_eq!(validate_retention_log(&ws.archive_root())?.lines, 2);

    // `a` gone and `b` rewritten after sealing: nothing is unlinked.
    ws.reset()?;
    let sources = ws.write_sources("p")?;
    let request = ws.request(RetentionClass::Ephemeral, "day=01", sources.clone());
    run(&request, T0)?;
    fs::remove_file(&sources[0])?;
    fs::write(&sources[1], b"rewritten after sealing")?;
    let result = run(&request, T1);
    assert!(
        matches!(&result, Err(RetentionError::SourceChanged { path, .. }) if *path == sources[1]),
        "{result:?}"
    );
    assert_eq!(fs::read(&sources[1])?, b"rewritten after sealing");
    let manifest = load_manifest(&ws.archive_root(), "source_availability")?;
    assert_eq!(
        manifest.jobs.first().ok_or("no job")?.state,
        JobState::Verified
    );
    assert_eq!(validate_retention_log(&ws.archive_root())?.lines, 1);

    // A missing source that no published job records: SourceMissing, nothing archived.
    ws.reset()?;
    let sources = ws.write_sources("p")?;
    let missing = ws.root.join("src").join("p").join("missing.arrows");
    let with_missing = vec![sources[0].clone(), missing.clone()];
    let result = run(
        &ws.request(RetentionClass::Ephemeral, "day=02", with_missing.clone()),
        T0,
    );
    assert!(
        matches!(&result, Err(RetentionError::SourceMissing { path }) if *path == missing),
        "{result:?}"
    );
    assert!(!ws.archive_root().join("_manifest").exists());

    // A published job for other paths does not stand in for the missing one.
    run(
        &ws.request(RetentionClass::Ephemeral, "day=02", sources.clone()),
        T0,
    )?;
    let result = run(
        &ws.request(RetentionClass::Ephemeral, "day=02", with_missing),
        T0,
    );
    assert!(
        matches!(&result, Err(RetentionError::SourceMissing { path }) if *path == missing),
        "{result:?}"
    );
    assert!(sources.iter().all(|p| p.exists()));
    Ok(())
}

#[test]
fn abandoned_staging_is_removed_after_its_ttl_marked_by_marker_time_unmarked_by_quiet_time()
-> TestResult {
    let ws = Workspace::new()?;
    let staging = ws.archive_root().join("_staging");
    let orphan = staging.join("0123456789abcdef0123456789abcdef");
    fs::create_dir_all(&orphan)?;
    fs::write(
        orphan.join(".archive_job.json"),
        br#"{"created_at_ms":1790000000000,"job_id":"0123456789abcdef0123456789abcdef"}"#,
    )?;
    fs::write(orphan.join("part.parquet"), b"partial")?;
    // No marker (a crash before the marker, or a writer outside the lock): its age is the newest
    // modification time inside it, on the wall clock.
    let unmarked = staging.join("fedcba9876543210fedcba9876543210");
    fs::create_dir_all(unmarked.join("nested"))?;
    fs::write(unmarked.join("nested").join("rows.arrows"), b"partial")?;
    let written_at = read_wall_clock_ms()?;
    let loose_file = staging.join("loose.bin");
    fs::write(&loose_file, b"not a job directory")?;

    let sources = ws.write_sources("p")?;
    let request = ws.request(RetentionClass::Ephemeral, "day=02", sources);
    run(&request, T0 + ORPHAN_STAGING_TTL_MS - 1)?;
    assert!(orphan.exists(), "marked orphan removed before its TTL");
    run(&request, T0 + ORPHAN_STAGING_TTL_MS)?;
    assert!(!orphan.exists(), "marked orphan kept after its TTL");
    assert!(unmarked.exists(), "unmarked directory removed after 24h");

    // Read-only boundary around the unmarked TTL (a minute of margin for the file clock).
    let root = ws.archive_root();
    let before = written_at + UNMARKED_STAGING_TTL_MS - 60_000;
    let after = read_wall_clock_ms()? + UNMARKED_STAGING_TTL_MS + 60_000;
    assert!(find_orphan_staging(&root, before)?.is_empty());
    assert_eq!(find_orphan_staging(&root, after)?, vec![unmarked.clone()]);
    run(&request, after)?;
    assert!(
        !unmarked.exists(),
        "unmarked directory kept after its quiet TTL"
    );
    assert!(
        loose_file.exists(),
        "a plain file under _staging was touched"
    );
    Ok(())
}

#[test]
fn a_corrupt_staging_marker_fails_the_run_and_a_manifest_temp_leftover_is_cleaned() -> TestResult {
    let ws = Workspace::new()?;
    run(
        &ws.request(RetentionClass::Ephemeral, "day=00", ws.write_sources("p0")?),
        T0,
    )?;
    let request = ws.request(RetentionClass::Ephemeral, "day=01", ws.write_sources("p1")?);

    let corrupt = ws
        .archive_root()
        .join("_staging")
        .join("0123456789abcdef0123456789abcdef");
    fs::create_dir_all(&corrupt)?;
    fs::write(corrupt.join(".archive_job.json"), b"{}")?;
    let before = snapshot(&ws.root)?;
    let result = run(&request, T0);
    assert!(
        matches!(result, Err(RetentionError::ManifestInvalid { .. })),
        "{result:?}"
    );
    assert_eq!(
        snapshot(&ws.root)?,
        before,
        "a failed run changed the archive"
    );
    fs::remove_dir_all(&corrupt)?;

    let manifest_temp = ws
        .archive_root()
        .join("_manifest")
        .join("source_availability.json.tmp");
    fs::write(&manifest_temp, b"{\"torn")?;
    assert_eq!(run(&request, T0)?.state, JobState::Verified);
    assert!(!manifest_temp.exists(), "manifest temp leftover kept");
    assert_no_partial_state(&ws.archive_root())?;
    assert_eq!(list_part_files(&ws.archive_root())?.len(), 2);
    Ok(())
}

// ---------------------------------------------------------------- manifest-driven maintenance

const STORES: [&str; 1] = ["source_availability"];

fn allow_all(_job: &PendingJob) -> Result<(), String> {
    Ok(())
}

/// (job id, kind) of reported stalled jobs, in report order.
fn list_stalled(stalled: &[StalledJob]) -> Vec<(String, StallKind)> {
    stalled
        .iter()
        .map(|job| (job.entry.job_id.clone(), job.kind))
        .collect()
}

#[test]
fn maintenance_unlinks_due_sources_from_the_manifest_and_a_quiet_run_writes_nothing() -> TestResult
{
    let ws = Workspace::new()?;
    let root = ws.archive_root();

    // Nothing pending on a missing archive root: no lock, the root is not even created.
    let outcome = execute_archive_maintenance(&root, &STORES, &allow_all, GRACE, T1)?;
    assert_eq!(outcome, MaintenanceOutcome::default());
    assert!(!root.exists());

    let sources = ws.write_sources("p")?;
    run(
        &ws.request(RetentionClass::Ephemeral, "day=01", sources.clone()),
        T0,
    )?;
    let before = snapshot(&ws.root)?;
    assert!(!plan_archive_maintenance(&root, &STORES, GRACE, T1 - 1)?.has_work());
    let outcome = execute_archive_maintenance(&root, &STORES, &allow_all, GRACE, T1 - 1)?;
    assert_eq!(outcome, MaintenanceOutcome::default());
    assert_eq!(snapshot(&ws.root)?, before, "a quiet run changed bytes");

    let plan = plan_archive_maintenance(&root, &STORES, GRACE, T1)?;
    assert_eq!(
        plan.pending.iter().map(|job| job.work).collect::<Vec<_>>(),
        vec![PendingWork::SourceRemoval]
    );
    assert_eq!(snapshot(&ws.root)?, before, "planning wrote");
    let outcome = execute_archive_maintenance(&root, &STORES, &allow_all, GRACE, T1)?;
    assert_eq!(outcome.applied.len(), 1);
    assert_eq!(
        outcome.applied[0].recorded,
        vec![RetentionAction::SourceRemoved]
    );
    assert!(outcome.refused.is_empty());
    assert!(sources.iter().all(|p| !p.exists()), "due sources kept");
    let manifest = load_manifest(&root, "source_availability")?;
    assert_eq!(
        manifest.jobs.first().ok_or("no job")?.state,
        JobState::SourceRemoved
    );
    assert_eq!(validate_retention_log(&root)?.lines, 2);

    let after = snapshot(&ws.root)?;
    let outcome = execute_archive_maintenance(&root, &STORES, &allow_all, GRACE, T1 + GRACE)?;
    assert_eq!(outcome, MaintenanceOutcome::default());
    assert_eq!(snapshot(&ws.root)?, after, "a repeated run changed bytes");
    Ok(())
}

#[test]
fn maintenance_keeps_refused_jobs_repairs_a_missing_log_line_and_removes_orphans() -> TestResult {
    let ws = Workspace::new()?;
    let root = ws.archive_root();
    let kept = ws.write_sources("kept")?;
    let removed = ws.write_sources("removed")?;
    let kept_id = run(
        &ws.request(RetentionClass::RawRolling, "day=01", kept.clone()),
        T0,
    )?
    .job_id;
    run(
        &ws.request(RetentionClass::RawRolling, "day=02", removed.clone()),
        T0,
    )?;
    let orphan = root
        .join("_staging")
        .join("0123456789abcdef0123456789abcdef");
    fs::create_dir_all(&orphan)?;
    fs::write(
        orphan.join(".archive_job.json"),
        format!("{{\"created_at_ms\":{T0},\"job_id\":\"0123456789abcdef0123456789abcdef\"}}"),
    )?;

    let refuse_kept = |job: &PendingJob| {
        if job.entry.job_id == kept_id {
            Err("test refusal".to_string())
        } else {
            Ok(())
        }
    };
    let outcome = execute_archive_maintenance(&root, &STORES, &refuse_kept, GRACE, T1)?;
    assert_eq!(outcome.refused.len(), 1);
    assert_eq!(outcome.refused[0].reason, "test refusal");
    assert_eq!(outcome.applied.len(), 1);
    assert_eq!(outcome.removed_staging, vec![orphan.clone()]);
    assert!(
        kept.iter().all(|p| p.exists()),
        "a refused job lost sources"
    );
    assert!(removed.iter().all(|p| !p.exists()));

    // The writer lock is honoured once there is work.
    {
        let held = OpenOptions::new()
            .write(true)
            .open(root.join(WRITER_LOCK_FILE))?;
        held.try_lock()?;
        let result = execute_archive_maintenance(&root, &STORES, &allow_all, GRACE, T1);
        assert!(
            matches!(result, Err(RetentionError::WriterBusy { .. })),
            "{result:?}"
        );
    }

    // Drop the last line (a crash between the manifest update and the append): the next run
    // appends it again from the manifest, without touching any source.
    let log = retention_log_path(&root);
    let text = fs::read_to_string(&log)?;
    let body = text.strip_suffix('\n').ok_or("no trailing newline")?;
    let cut = body.rfind('\n').map_or(0, |index| index + 1);
    fs::write(&log, &text[..cut])?;
    let plan = plan_archive_maintenance(&root, &STORES, GRACE, T1)?;
    let works: Vec<PendingWork> = plan.pending.iter().map(|job| job.work).collect();
    assert_eq!(
        works,
        vec![PendingWork::SourceRemoval, PendingWork::LogRecord]
    );
    let outcome = execute_archive_maintenance(&root, &STORES, &refuse_kept, GRACE, T1 + 1)?;
    assert_eq!(outcome.applied.len(), 1);
    assert_eq!(outcome.applied[0].job.work, PendingWork::LogRecord);
    assert_eq!(
        outcome.applied[0].recorded,
        vec![RetentionAction::SourceRemoved]
    );
    assert_eq!(fs::read_to_string(&log)?.lines().count(), 3);
    assert!(kept.iter().all(|p| p.exists()));
    Ok(())
}

#[test]
fn a_job_that_failed_reverification_is_reported_stalled_on_every_run_until_sealed_again()
-> TestResult {
    let ws = Workspace::new()?;
    let root = ws.archive_root();
    let request = ws.request(RetentionClass::Ephemeral, "day=01", ws.write_sources("p")?);
    let copy = run(&request, T0)?;
    let mut bytes = fs::read(&copy.dst_path)?;
    let middle = bytes.len() / 2;
    bytes[middle] ^= 0xff;
    fs::write(&copy.dst_path, &bytes)?;
    let failed = vec![(copy.job_id.clone(), StallKind::Failed)];

    // The run whose re-verification fails refuses the job and already reports it stalled.
    let outcome = execute_archive_maintenance(&root, &STORES, &allow_all, GRACE, T1)?;
    assert_eq!(outcome.refused.len(), 1);
    assert_eq!(list_stalled(&outcome.stalled), failed);

    // Every later plan and run reports it again; nothing is pending, so nothing is written.
    let before = snapshot(&ws.root)?;
    for now in [T1 + 1, T1 + 10 * GRACE] {
        let plan = plan_archive_maintenance(&root, &STORES, GRACE, now)?;
        assert!(!plan.has_work(), "{plan:?}");
        assert_eq!(list_stalled(&plan.stalled), failed);
        let outcome = execute_archive_maintenance(&root, &STORES, &allow_all, GRACE, now)?;
        assert_eq!(
            outcome,
            MaintenanceOutcome {
                stalled: plan.stalled,
                ..MaintenanceOutcome::default()
            }
        );
    }
    assert_eq!(snapshot(&ws.root)?, before, "reporting a stalled job wrote");

    // A new seal of the same sources retries the job and ends the report.
    assert_eq!(run(&request, T1 + 10 * GRACE)?.state, JobState::Verified);
    let plan = plan_archive_maintenance(&root, &STORES, GRACE, T1 + 10 * GRACE)?;
    assert!(plan.stalled.is_empty(), "{plan:?}");
    Ok(())
}

#[test]
fn a_staged_job_is_stalled_exactly_when_its_staging_marker_is_an_orphan() -> TestResult {
    let ws = Workspace::new()?;
    let root = ws.archive_root();
    let request = ws.request(RetentionClass::Ephemeral, "day=01", ws.write_sources("p")?);
    let seal = compute_seal(&request.sources)?;
    let job_id = compute_job_id(&request.store, &request.partition, &seal.input_gen)?;

    // A plain file at `_staging/<job_id>` stops the run right after the `staged` reservation.
    let staging = root.join("_staging").join(&job_id);
    fs::create_dir_all(root.join("_staging"))?;
    fs::write(&staging, b"obstacle")?;
    assert!(run(&request, T0).is_err());
    let manifest = load_manifest(&root, "source_availability")?;
    assert_eq!(
        manifest
            .jobs
            .first()
            .map(|job| (job.state, job.staged_at_ms)),
        Some((JobState::Staged, T0))
    );
    // The staging directory as a run that stopped after writing its marker leaves it.
    fs::remove_file(&staging)?;
    fs::create_dir_all(&staging)?;
    fs::write(
        staging.join(".archive_job.json"),
        format!("{{\"created_at_ms\":{T0},\"job_id\":\"{job_id}\"}}"),
    )?;

    let plan = plan_archive_maintenance(&root, &STORES, GRACE, T0 + ORPHAN_STAGING_TTL_MS - 1)?;
    assert!(
        plan.stalled.is_empty() && plan.orphan_staging.is_empty(),
        "{plan:?}"
    );
    let now = T0 + ORPHAN_STAGING_TTL_MS;
    let staged = vec![(job_id.clone(), StallKind::Staged)];
    let plan = plan_archive_maintenance(&root, &STORES, GRACE, now)?;
    assert_eq!(list_stalled(&plan.stalled), staged);
    assert_eq!(plan.orphan_staging, vec![staging.clone()]);

    // The run removes the orphan directory and still reports the job: only a new seal ends it.
    let outcome = execute_archive_maintenance(&root, &STORES, &allow_all, GRACE, now)?;
    assert_eq!(outcome.removed_staging, vec![staging.clone()]);
    assert_eq!(list_stalled(&outcome.stalled), staged);
    assert!(!staging.exists());
    Ok(())
}

#[test]
fn a_build_artifact_row_without_reader_is_exempt_from_the_consumer_rule() -> TestResult {
    let text = VALID_POLICY.replacen("readers = [\"replay\"]", "readers = [\"\u{2014}\"]", 1);
    let policy = parse_storage_policy(&text)?;
    let codes = |policy: &StoragePolicy| -> Vec<(String, &'static str)> {
        validate_storage_policy(policy)
            .iter()
            .map(|d| (d.subject.clone(), d.kind.code()))
            .collect()
    };
    assert_eq!(codes(&policy), vec![("store i".to_string(), "no_consumer")]);

    let exempt = parse_storage_policy(&text.replacen(
        "class = \"RAW_ROLLING\"",
        "class = \"BUILD_ARTIFACT\"",
        1,
    ))?;
    assert!(codes(&exempt).is_empty());
    let row = exempt
        .stores
        .iter()
        .find(|store| store.id == "i")
        .ok_or("no row i")?;
    assert!(row.is_consumer_exempt() && row.has_no_readers());
    Ok(())
}

// ---------------------------------------------------------------- retention log chain

#[test]
fn retention_log_chain_links_every_line_and_detects_tampering() -> TestResult {
    let ws = Workspace::new()?;
    for partition in ["day=01", "day=02"] {
        let request = ws.request(
            RetentionClass::Ephemeral,
            partition,
            ws.write_sources(partition)?,
        );
        run(&request, T0)?;
        run(&request, T1)?;
    }
    let path = retention_log_path(&ws.archive_root());
    let text = fs::read_to_string(&path)?;
    let lines: Vec<&str> = text.lines().collect();
    assert_eq!(lines.len(), 4);
    let mut prev = "0".repeat(64);
    for line in &lines {
        let value: Value = serde_json::from_str(line)?;
        assert_eq!(value["prev_sha256"], prev.as_str());
        prev = encode_hex(&Sha256::digest(line.as_bytes()));
    }
    let summary = validate_retention_log(&ws.archive_root())?;
    assert_eq!((summary.lines, summary.last_sha256.clone()), (4, prev));

    // Tamper with line 2 (still canonical JSON): line 3's prev_sha256 no longer matches.
    let tampered = text.replacen(
        &format!("\"at_ms\":{T1}"),
        &format!("\"at_ms\":{}", T1 + 1),
        1,
    );
    assert_ne!(tampered, text);
    fs::write(&path, &tampered)?;
    let result = validate_retention_log(&ws.archive_root());
    assert!(
        matches!(result, Err(RetentionError::LogInvalid { line: 3, .. })),
        "{result:?}"
    );
    let request = ws.request(
        RetentionClass::Ephemeral,
        "day=03",
        ws.write_sources("day=03")?,
    );
    let result = run(&request, T0);
    assert!(
        matches!(result, Err(RetentionError::LogInvalid { .. })),
        "{result:?}"
    );

    // A torn tail after a broken complete line: the read-only validator reports it, and a writer
    // run does not cut it (complete lines must verify first), it stops at the broken line.
    let torn = format!("{tampered}{{\"action\"");
    fs::write(&path, &torn)?;
    let result = validate_retention_log(&ws.archive_root());
    assert!(
        matches!(result, Err(RetentionError::LogInvalid { .. })),
        "{result:?}"
    );
    let result = run(&request, T0);
    assert!(
        matches!(result, Err(RetentionError::LogInvalid { line: 3, .. })),
        "{result:?}"
    );
    assert_eq!(
        fs::read_to_string(&path)?,
        torn,
        "a broken log was modified"
    );
    Ok(())
}

#[test]
fn a_torn_log_tail_left_by_a_crashed_append_is_removed_and_the_record_is_appended_again()
-> TestResult {
    let ws = Workspace::new()?;
    let log = retention_log_path(&ws.archive_root());

    // Crash while appending another job's line: the next job, of another partition, proceeds.
    let first = ws.request(
        RetentionClass::Ephemeral,
        "day=01",
        ws.write_sources("day=01")?,
    );
    run(&first, T0)?;
    let committed = fs::read(&log)?;
    let torn_tail = b"{\"action\"";
    fs::write(&log, [&committed[..], &torn_tail[..]].concat())?;
    let result = validate_retention_log(&ws.archive_root());
    assert!(
        matches!(result, Err(RetentionError::LogInvalid { .. })),
        "the read-only validator accepted a torn tail: {result:?}"
    );
    let second = ws.request(
        RetentionClass::Ephemeral,
        "day=02",
        ws.write_sources("day=02")?,
    );
    let outcome = run(&second, T0)?;
    assert_eq!(outcome.recorded, vec![RetentionAction::Archived]);
    assert_eq!(outcome.removed_log_tail_bytes, torn_tail.len() as u64);
    assert_eq!(validate_retention_log(&ws.archive_root())?.lines, 2);
    assert!(
        fs::read(&log)?.starts_with(&committed),
        "a committed line changed"
    );

    // Crash while appending the job's own `source_removed` line (manifest and unlink done): the
    // rerun appends it again and converges to the uninterrupted state.
    ws.reset()?;
    let request = ws.request(
        RetentionClass::Ephemeral,
        "day=01",
        ws.write_sources("day=01")?,
    );
    run(&request, T0)?;
    run(&request, T1)?;
    let reference = functional_state(&ws.root)?;
    let full = fs::read(&log)?;
    let last_line_start = full[..full.len() - 1]
        .iter()
        .rposition(|b| *b == b'\n')
        .ok_or("one line only")?
        + 1;
    let torn_len = (full.len() - last_line_start) / 2;
    fs::write(&log, &full[..last_line_start + torn_len])?;

    let outcome = run(&request, T1 + RERUN_DELAY_MS)?;
    assert_eq!(outcome.state, JobState::SourceRemoved);
    assert_eq!(outcome.recorded, vec![RetentionAction::SourceRemoved]);
    assert_eq!(outcome.removed_log_tail_bytes, torn_len as u64);
    assert_eq!(validate_retention_log(&ws.archive_root())?.lines, 2);
    assert_eq!(functional_state(&ws.root)?, reference);
    assert_no_partial_state(&ws.archive_root())?;

    // Nothing torn: the next run reports 0 and changes no byte.
    let before = snapshot(&ws.root)?;
    let outcome = run(&request, T1 + GRACE)?;
    assert_eq!(
        (outcome.removed_log_tail_bytes, outcome.recorded.len()),
        (0, 0)
    );
    assert_eq!(snapshot(&ws.root)?, before);
    Ok(())
}

#[test]
fn retention_log_with_a_duplicate_or_non_canonical_line_is_invalid() -> TestResult {
    let ws = Workspace::new()?;
    run(
        &ws.request(RetentionClass::Ephemeral, "day=01", ws.write_sources("p")?),
        T0,
    )?;
    let path = retention_log_path(&ws.archive_root());
    let text = fs::read_to_string(&path)?;
    let line = text.strip_suffix('\n').ok_or("no trailing newline")?;

    // Same (job_id, action) again, correctly chained.
    let mut duplicate: Value = serde_json::from_str(line)?;
    duplicate["prev_sha256"] = json!(encode_hex(&Sha256::digest(line.as_bytes())));
    let duplicate = String::from_utf8(encode_canonical(&duplicate)?)?;
    fs::write(&path, format!("{text}{duplicate}\n"))?;
    let result = validate_retention_log(&ws.archive_root());
    assert!(
        matches!(result, Err(RetentionError::LogInvalid { line: 2, .. })),
        "{result:?}"
    );

    // Same record, non-canonical bytes (whitespace after a colon).
    let spaced = line.replacen("\"action\":", "\"action\": ", 1);
    assert_ne!(spaced, line);
    fs::write(&path, format!("{spaced}\n"))?;
    let result = validate_retention_log(&ws.archive_root());
    assert!(
        matches!(result, Err(RetentionError::LogInvalid { line: 1, .. })),
        "{result:?}"
    );
    Ok(())
}

// ---------------------------------------------------------------- storage policy loader

const VALID_POLICY: &str = r#"
schema_version = "crypto.v3.storage_policy.v1"
policy_id = "storage-policy-test"
budget_total = "76.5GB"

[gate]
min_free = "115GB"
min_runway_days = 30
sample_count = 3
min_sample_interval_hours = 48
max_consecutive_delta = "20GB"

[preflight]
min_free = "10GB"
write_multiplier = "1.5"

[census]
free_space_interval = "30s"
zone_bytes_interval = "5m"

[[zone]]
id = "Z1"
name = "lake"
cap = "10GB"

[[zone]]
id = "Z2"
name = "everything else"
cap = "66.5GB"

[[watermark]]
id = "W0"
actions = []
trading_effect = "none"

[[watermark]]
id = "W1"
budget_used_pct_at_least = 80
free_below = "50GB"
runway_days_below = 14
actions = ["alarm", "maintenance_now"]
trading_effect = "none"

[[watermark]]
id = "W5"
on_write_failure = true
actions = ["release_ballast", "p0_commit"]
trading_effect = "no_new_risk"

[[store]]
id = "a"
name = "ledger"
path = "data/runtime_v3/ledger.sqlite3"
format = "sqlite_wal"
writer = "runtime ledger task"
readers = ["runtime", "audit (read-only)"]
class = "SOR_PERMANENT"
active_ttl = "permanent"
cap = { alarm = "1GB", zone = "Z1" }
zone = "Z1"
on_expiry = "rotation only when the growth condition holds"
on_cap = "alarm and watermark only"
tests = ["T116", "T117", "T121"]

[[store]]
id = "i"
name = "sealed tape"
path = "data/lake/tape/"
format = "parquet_zstd"
writer = "crypto-store"
readers = ["replay"]
class = "RAW_ROLLING"
active_ttl = { duration = "30d" }
cap = { zone = "Z2" }
zone = "Z2"
on_expiry = "slice extraction then policy delete"
on_cap = "oldest hour first"

[[store]]
id = "c"
name = "readmodel"
path = "data/runtime_v3/readmodel/"
format = "arrow_ipc"
writer = "runtime::projection"
readers = ["surface"]
class = "EPHEMERAL"
active_ttl = { generations = 2 }
cap = { bytes = "50MB", zone = "Z2" }
zone = "Z2"
on_expiry = "delete third generation"
on_cap = "stop projection and alarm"

[[store]]
id = "g"
name = "staging"
path = "data/archive/_staging/"
format = "arrow_ipc"
writer = "ingest/archive job"
readers = ["crypto-store"]
class = "EPHEMERAL"
active_ttl = { lifecycle = "job lifetime" }
cap = { bytes = "5GB" }
zone = "Z2"
on_expiry = "job owned delete, orphans after 24h"
on_cap = "refuse new job"

[[store]]
id = "p"
name = "replay runs"
path = "data/replay_v3/runs/"
format = "mixed"
writer = "crypto-runtime replay"
readers = ["crypto_research"]
class = "DERIVED_REBUILDABLE"
active_ttl = "lru"
cap = { bytes = "20GB", zone = "Z2" }
zone = "Z2"
on_expiry = "lru"
on_cap = "refuse new replay"
"#;

#[test]
fn policy_loader_parses_units_ttl_forms_and_a_clean_contract() -> TestResult {
    let policy = parse_storage_policy(VALID_POLICY)?;
    assert_eq!(policy.budget_total, ByteSize(76 * (1 << 30) + (1 << 29)));
    assert_eq!(policy.preflight.write_multiplier, DecimalMilli(1500));
    assert_eq!(policy.census.free_space_interval, DurationMs(30_000));
    assert_eq!(policy.census.zone_bytes_interval, DurationMs(300_000));
    assert_eq!(policy.stores.len(), 5);
    assert!(
        policy
            .stores
            .iter()
            .all(|store| store.source_role == SourceRole::Original),
        "source_role defaults to original"
    );
    let defects = validate_storage_policy(&policy);
    assert!(defects.is_empty(), "{defects:?}");

    assert_eq!(ByteSize::parse("50MB"), Ok(ByteSize(50 << 20)));
    assert_eq!(ByteSize::parse("1.5KB"), Ok(ByteSize(1536)));
    assert!(
        ByteSize::parse("0.1KB").is_err(),
        "fractional bytes accepted"
    );
    assert!(ByteSize::parse("10gb").is_err(), "unknown unit accepted");
    assert!(ByteSize::parse("GB").is_err());
    assert_eq!(DurationMs::parse("30d"), Ok(DurationMs(30 * 86_400_000)));
    assert_eq!(DurationMs::parse("24h"), Ok(DurationMs(86_400_000)));
    assert!(DurationMs::parse("0d").is_err() && DurationMs::parse("1.5h").is_err());
    assert!(DecimalMilli::parse("1.2345").is_err());
    Ok(())
}

#[test]
fn policy_loader_rejects_toml_floats_anywhere() -> TestResult {
    for (from, to, key) in [
        (
            "budget_total = \"76.5GB\"",
            "budget_total = 76.5",
            "budget_total",
        ),
        (
            "write_multiplier = \"1.5\"",
            "write_multiplier = 1.5",
            "preflight.write_multiplier",
        ),
        (
            "min_runway_days = 30",
            "min_runway_days = 30.0",
            "gate.min_runway_days",
        ),
        (
            "budget_used_pct_at_least = 80",
            "budget_used_pct_at_least = 8e1",
            "watermark[1].budget_used_pct_at_least",
        ),
    ] {
        let text = VALID_POLICY.replacen(from, to, 1);
        assert_ne!(text, VALID_POLICY);
        match parse_storage_policy(&text) {
            Err(RetentionError::Policy(message)) => {
                assert!(message.contains(key), "{message} does not name {key}");
            }
            other => return Err(format!("float {key} accepted: {other:?}").into()),
        }
    }
    let unknown = VALID_POLICY.replacen("[gate]\n", "[gate]\nbogus = 1\n", 1);
    assert!(matches!(
        parse_storage_policy(&unknown),
        Err(RetentionError::Toml(_))
    ));
    let wrong_schema = VALID_POLICY.replacen("storage_policy.v1", "storage_policy.v0", 1);
    assert!(matches!(
        parse_storage_policy(&wrong_schema),
        Err(RetentionError::Policy(_))
    ));
    Ok(())
}

#[test]
fn policy_validation_reports_unbounded_unowned_no_consumer_zone_defects() -> TestResult {
    let text = VALID_POLICY
        .replacen("cap = { bytes = \"20GB\", zone = \"Z2\" }\n", "", 1)
        .replacen("writer = \"runtime::projection\"", "writer = \"  \"", 1)
        .replacen("readers = [\"replay\"]", "readers = []", 1)
        .replacen(
            "cap = { bytes = \"5GB\" }\nzone = \"Z2\"",
            "cap = { bytes = \"5GB\" }\nzone = \"Z9\"",
            1,
        )
        .replacen("cap = \"66.5GB\"", "cap = \"66GB\"", 1);
    let policy = parse_storage_policy(&text)?;
    let found: Vec<(String, &str)> = validate_storage_policy(&policy)
        .iter()
        .map(|d| (d.subject.clone(), d.kind.code()))
        .collect();
    let expected = vec![
        ("store i".to_string(), "no_consumer"),
        ("store c".to_string(), "unowned"),
        ("store g".to_string(), "undefined_zone"),
        ("store p".to_string(), "unbounded"),
        ("policy".to_string(), "zone_sum_mismatch"),
    ];
    assert_eq!(found, expected);

    let duplicated = VALID_POLICY.replacen("id = \"c\"", "id = \"a\"", 1);
    let defects = validate_storage_policy(&parse_storage_policy(&duplicated)?);
    assert!(
        defects.iter().any(|d| d.kind.code() == "duplicate_id"),
        "{defects:?}"
    );
    Ok(())
}

#[test]
fn policy_validation_reads_dashes_as_empty_alarm_only_as_unbounded_and_checks_the_cap_zone()
-> TestResult {
    let text = VALID_POLICY
        .replacen(
            "writer = \"runtime ledger task\"",
            "writer = \" \u{2014} \"",
            1,
        )
        .replacen(
            "readers = [\"replay\"]",
            "readers = [\"-\", \"\u{2013}\"]",
            1,
        )
        .replacen(
            "cap = { bytes = \"50MB\", zone = \"Z2\" }",
            "cap = { alarm = \"50MB\" }",
            1,
        )
        .replacen(
            "cap = { bytes = \"20GB\", zone = \"Z2\" }",
            "cap = { bytes = \"20GB\", zone = \"Z1\" }",
            1,
        );
    let defects = validate_storage_policy(&parse_storage_policy(&text)?);
    let found: Vec<(String, &str)> = defects
        .iter()
        .map(|d| (d.subject.clone(), d.kind.code()))
        .collect();
    assert_eq!(
        found,
        vec![
            ("store a".to_string(), "unowned"),
            ("store i".to_string(), "no_consumer"),
            ("store c".to_string(), "unbounded"),
            ("store p".to_string(), "invalid_value"),
        ]
    );
    let alarm_only = defects
        .iter()
        .find(|d| d.subject == "store c")
        .ok_or("no store c defect")?;
    assert_eq!(alarm_only.kind, DefectKind::Unbounded { alarm_only: true });
    assert!(
        alarm_only.to_string().contains("alarm-only"),
        "{alarm_only}"
    );
    let cap_zone = defects
        .iter()
        .find(|d| d.subject == "store p")
        .ok_or("no store p defect")?;
    assert!(
        matches!(&cap_zone.kind, DefectKind::InvalidValue { field, .. } if field == "cap.zone"),
        "{cap_zone:?}"
    );
    Ok(())
}
