//! arrow_compat gate (ARCHITECTURE.md §10-5, C20-09): the pyarrow 25.0.1 IPC streams of
//! `tests/v3/golden/arrow_compat/` (plain and ZSTD bodies, every allowed Arrow type) read with
//! arrow-rs 59.3.0 with exact types and values; the Rust IPC stream and Parquet copies round-trip in
//! Rust and are pinned byte for byte in the golden directory, where
//! `python/tests/test_arrow_compat.py` reads them back with pyarrow. After an arrow/parquet or
//! pyarrow upgrade: regenerate (`CRYPTO_ARROW_COMPAT_BLESS=1` for the Rust copies, the README for
//! the pyarrow files) and run both sides.
use std::env;
use std::fs::{self, File};
use std::path::{Path, PathBuf};

use arrow::array::{Array, AsArray};
use arrow::datatypes::{
    DataType, Decimal128Type, Field, Float64Type, Int8Type, Int16Type, Int32Type, Int64Type,
    SchemaRef, TimeUnit, TimestampMicrosecondType,
};
use arrow::ipc::reader::StreamReader;
use arrow::ipc::writer::StreamWriter;
use arrow::record_batch::RecordBatch;
use crypto_store::lake::validate_allowed_arrow_type;
use parquet::arrow::ArrowWriter;
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use parquet::basic::{Compression, ZstdLevel};
use parquet::file::properties::WriterProperties;
use tempfile::TempDir;

use crate::fixture::{AnyResult, TestResult};

const BLESS_ENV: &str = "CRYPTO_ARROW_COMPAT_BLESS";
const PLAIN: &str = "pyarrow_allowed_types.arrows";
const ZSTD: &str = "pyarrow_allowed_types.zstd.arrows";
const RUST_IPC: &str = "rust_copy.arrows";
const RUST_PARQUET: &str = "rust_copy.parquet";
/// 38 nines: the largest unscaled Decimal128(38, 8) value.
const DECIMAL_MAX: i128 = 99_999_999_999_999_999_999_999_999_999_999_999_999;

fn golden_dir() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("tests")
        .join("v3")
        .join("golden")
        .join("arrow_compat")
}

fn read_stream(path: &Path) -> AnyResult<(SchemaRef, Vec<RecordBatch>)> {
    let reader = StreamReader::try_new(File::open(path)?, None)?;
    let schema = reader.schema();
    let batches = reader.collect::<Result<Vec<_>, _>>()?;
    Ok((schema, batches))
}

fn expected_fields() -> Vec<Field> {
    [
        ("c_int8", DataType::Int8),
        ("c_int16", DataType::Int16),
        ("c_int32", DataType::Int32),
        ("c_int64", DataType::Int64),
        ("c_bool", DataType::Boolean),
        ("c_utf8", DataType::Utf8),
        ("c_binary", DataType::Binary),
        ("c_fixed_size_binary", DataType::FixedSizeBinary(32)),
        (
            "c_timestamp_us_utc",
            DataType::Timestamp(TimeUnit::Microsecond, Some("UTC".into())),
        ),
        ("c_decimal128", DataType::Decimal128(38, 8)),
        ("ratio_f64", DataType::Float64),
    ]
    .into_iter()
    .map(|(name, data_type)| Field::new(name, data_type, true))
    .collect()
}

fn column<'a>(batch: &'a RecordBatch, name: &str) -> AnyResult<&'a dyn Array> {
    Ok(batch.column_by_name(name).ok_or(name.to_string())?.as_ref())
}

fn check_values(batch: &RecordBatch) -> TestResult {
    let int8: Vec<_> = column(batch, "c_int8")?
        .as_primitive::<Int8Type>()
        .iter()
        .collect();
    assert_eq!(int8, vec![Some(-128), Some(127), None, Some(0)]);
    let int16: Vec<_> = column(batch, "c_int16")?
        .as_primitive::<Int16Type>()
        .iter()
        .collect();
    assert_eq!(int16, vec![Some(-32768), Some(32767), Some(7), None]);
    let int32: Vec<_> = column(batch, "c_int32")?
        .as_primitive::<Int32Type>()
        .iter()
        .collect();
    assert_eq!(int32, vec![Some(i32::MIN), Some(i32::MAX), None, Some(1)]);
    let int64: Vec<_> = column(batch, "c_int64")?
        .as_primitive::<Int64Type>()
        .iter()
        .collect();
    assert_eq!(
        int64,
        vec![
            Some(i64::MIN),
            Some(i64::MAX),
            Some(1_726_963_200_000_000),
            None
        ]
    );
    let flags: Vec<_> = column(batch, "c_bool")?.as_boolean().iter().collect();
    assert_eq!(flags, vec![Some(true), Some(false), None, Some(true)]);
    let text: Vec<_> = column(batch, "c_utf8")?.as_string::<i32>().iter().collect();
    assert_eq!(
        text,
        vec![Some(""), Some("BTC"), Some("é漢字\n\"q\"\\"), None]
    );
    let binary: Vec<_> = column(batch, "c_binary")?
        .as_binary::<i32>()
        .iter()
        .collect();
    assert_eq!(
        binary,
        vec![
            Some(&b""[..]),
            Some(&[0x00, 0xff][..]),
            None,
            Some(&b"xyz"[..])
        ]
    );
    let ascending: Vec<u8> = (0..32).collect();
    let fixed: Vec<_> = column(batch, "c_fixed_size_binary")?
        .as_fixed_size_binary()
        .iter()
        .collect();
    assert_eq!(
        fixed,
        vec![
            Some(&ascending[..]),
            Some(&[0xff; 32][..]),
            None,
            Some(&[0; 32][..])
        ]
    );
    let times: Vec<_> = column(batch, "c_timestamp_us_utc")?
        .as_primitive::<TimestampMicrosecondType>()
        .iter()
        .collect();
    assert_eq!(
        times,
        vec![Some(0), Some(1_726_963_200_000_000), Some(-1), None]
    );
    let decimals: Vec<_> = column(batch, "c_decimal128")?
        .as_primitive::<Decimal128Type>()
        .iter()
        .collect();
    assert_eq!(
        decimals,
        vec![Some(DECIMAL_MAX), Some(-DECIMAL_MAX), Some(1), None]
    );
    let bits: Vec<_> = column(batch, "ratio_f64")?
        .as_primitive::<Float64Type>()
        .iter()
        .map(|v| v.map(f64::to_bits))
        .collect();
    assert_eq!(
        bits,
        vec![
            Some((-0.0f64).to_bits()),
            Some(1.5f64.to_bits()),
            Some(1),
            None
        ]
    );
    Ok(())
}

#[test]
fn pyarrow_golden_reads_with_exact_types_and_values() -> TestResult {
    let expected = expected_fields();
    for name in [PLAIN, ZSTD] {
        let (schema, batches) = read_stream(&golden_dir().join(name))?;
        let fields: Vec<Field> = schema.fields().iter().map(|f| f.as_ref().clone()).collect();
        assert_eq!(fields, expected, "{name}");
        for field in schema.fields() {
            validate_allowed_arrow_type(Path::new(name), field.name(), field.data_type())?;
        }
        assert_eq!(batches.len(), 1, "{name}");
        check_values(&batches[0])?;
    }
    Ok(())
}

fn write_rust_copies(dir: &Path, schema: &SchemaRef, batch: &RecordBatch) -> TestResult {
    let mut ipc = StreamWriter::try_new(File::create(dir.join(RUST_IPC))?, schema)?;
    ipc.write(batch)?;
    ipc.finish()?;
    let properties = WriterProperties::builder()
        .set_compression(Compression::ZSTD(ZstdLevel::try_new(3)?))
        .build();
    let mut parquet = ArrowWriter::try_new(
        File::create(dir.join(RUST_PARQUET))?,
        schema.clone(),
        Some(properties),
    )?;
    parquet.write(batch)?;
    parquet.close()?;
    Ok(())
}

#[test]
fn rust_copies_round_trip_and_match_the_pinned_bytes() -> TestResult {
    let (schema, batches) = read_stream(&golden_dir().join(PLAIN))?;
    let temp = TempDir::new()?;
    write_rust_copies(temp.path(), &schema, &batches[0])?;

    let (_, ipc_batches) = read_stream(&temp.path().join(RUST_IPC))?;
    assert_eq!(ipc_batches, batches);
    let parquet_batches =
        ParquetRecordBatchReaderBuilder::try_new(File::open(temp.path().join(RUST_PARQUET))?)?
            .build()?
            .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(parquet_batches.len(), 1);
    let fields: Vec<Field> = parquet_batches[0]
        .schema()
        .fields()
        .iter()
        .map(|f| f.as_ref().clone())
        .collect();
    assert_eq!(fields, expected_fields());
    check_values(&parquet_batches[0])?;

    for name in [RUST_IPC, RUST_PARQUET] {
        let written = fs::read(temp.path().join(name))?;
        let pinned = golden_dir().join(name);
        if env::var_os(BLESS_ENV).is_some() {
            fs::write(&pinned, &written)?;
        }
        assert!(
            fs::read(&pinned)? == written,
            "{name} differs from the pinned copy: after an arrow/parquet upgrade rerun with {BLESS_ENV}=1, then python/tests/test_arrow_compat.py"
        );
    }
    Ok(())
}
