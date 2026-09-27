//! T111 (closed stream set; registry or schema mismatch = boot failure), the ARCHITECTURE.md
//! §10-5 allow-list and the §5-3 time-column rules of the lake schema check.
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use arrow::datatypes::{
    DataType, Field, Fields, IntervalUnit, Schema, TimeUnit, UnionFields, UnionMode,
};
use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::Venue;
use crypto_store::lake::{
    LakeError, LakeSchema, LakeStream, is_lake_registry_stream, load_lake_schema, mark_source_name,
    parse_lake_schema, parse_venue, validate_allowed_arrow_type, validate_lake_arrow_schema,
    validate_lake_schemas, venue_name,
};
use crypto_store::retention::RetentionClass;
use serde_json::{Value, json};

use crate::fixture::{TestResult, sha256_hex};

pub fn domain_schema_path(name: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("crypto-domain")
        .join("schemas")
        .join("lake")
        .join(name)
}

/// `schema` with column `name` retyped to `data_type` (name and nullability kept).
fn retype(schema: &LakeSchema, name: &str, data_type: DataType) -> Schema {
    let fields: Vec<Field> = schema
        .arrow_schema
        .fields()
        .iter()
        .map(|field| {
            if field.name() == name {
                Field::new(name, data_type.clone(), field.is_nullable())
            } else {
                field.as_ref().clone()
            }
        })
        .collect();
    Schema::new(fields)
}

fn check(schema: &LakeSchema, actual: &Schema) -> Result<(), LakeError> {
    validate_lake_arrow_schema(schema, actual, Path::new("staged/part-000000.arrows"))
}

#[test]
fn only_registered_lake_streams_have_a_handle() -> TestResult {
    assert_eq!(LakeStream::parse("bars_1m")?, LakeStream::Bars1m);
    assert_eq!(LakeStream::parse("mark_1m")?, LakeStream::Mark1m);
    for name in ["funding_8h", "book_top20", "Bars_1m", "bars_1m ", "", "R1"] {
        assert!(
            matches!(
                LakeStream::parse(name),
                Err(LakeError::UnregisteredStream { .. })
            ),
            "{name:?} must have no lake handle"
        );
    }
    // The predicate behind the compile-time assertion of crypto_store::lake::schema.
    for stream in LakeStream::ALL {
        assert!(is_lake_registry_stream(stream.registry_id()));
    }
    for id in ["R2", "R7", "R8", "R11", "R13", "r1", ""] {
        assert!(
            !is_lake_registry_stream(id),
            "{id} is not a lake registry stream"
        );
    }
    Ok(())
}

#[test]
fn embedded_schemas_are_the_files_and_pass_the_boot_check() -> TestResult {
    validate_lake_schemas()?;
    for (stream, file) in [
        (LakeStream::Bars1m, "bar_ohlcv.v1.json"),
        (LakeStream::Mark1m, "mark_ohlc.v1.json"),
    ] {
        let schema = load_lake_schema(stream)?;
        assert_eq!(
            schema.sha256,
            sha256_hex(&fs::read(domain_schema_path(file))?)
        );
        assert_eq!(schema.zstd_level, 3);
        assert_eq!(schema.row_group_rows, 1_048_576);
        assert_eq!(schema.interval_us, 60_000_000);
        assert_eq!(schema.retention_class, RetentionClass::RollupPermanent);
        assert_eq!(schema.arrow_schema.fields().len(), stream.columns().len());
    }
    assert_eq!(
        load_lake_schema(LakeStream::Mark1m)?.venues,
        vec![Venue::BinanceUm]
    );
    Ok(())
}

/// (label, edit of the schema document).
type SchemaEdit = (&'static str, fn(&mut Value));

#[test]
fn schema_that_disagrees_with_registry_or_code_refuses_boot() -> TestResult {
    let original: Value = serde_json::from_slice(LakeStream::Bars1m.schema_bytes())?;
    let edits: [SchemaEdit; 13] = [
        ("registry R2", |v| {
            v["table"]["registry_stream"] = json!("R2")
        }),
        ("registry R12", |v| {
            v["table"]["registry_stream"] = json!("R12")
        }),
        ("stream name", |v| v["table"]["stream"] = json!("mark_1m")),
        ("store row", |v| v["table"]["store_row"] = json!("h")),
        ("column type", |v| v["columns"][1]["arrow"] = json!("int64")),
        ("nullability", |v| v["columns"][0]["nullable"] = json!(true)),
        ("unknown key", |v| v["table"]["extra"] = json!(1)),
        ("zstd level", |v| {
            v["table"]["compression"]["level"] = json!(99)
        }),
        ("interval", |v| v["table"]["interval_us"] = json!(60_000)),
        ("label", |v| v["table"]["label_semantics"] = json!("END")),
        ("sort key", |v| {
            v["table"]["sort_key"] = json!(["open_time"])
        }),
        ("venue map", |v| {
            v["table"]["venues"] = json!(["binance_um"])
        }),
        ("extra column", |v| {
            if let Some(columns) = v["columns"].as_array_mut() {
                columns.push(
                    json!({"name": "x", "arrow": "int64", "nullable": true, "description": "x"}),
                );
            }
        }),
    ];
    for (label, edit) in edits {
        let mut document = original.clone();
        edit(&mut document);
        let result = parse_lake_schema(LakeStream::Bars1m, &serde_json::to_vec(&document)?);
        assert!(
            matches!(result, Err(LakeError::SchemaContract { .. })),
            "{label}: {result:?}"
        );
    }
    let crossed = parse_lake_schema(LakeStream::Mark1m, LakeStream::Bars1m.schema_bytes());
    assert!(matches!(crossed, Err(LakeError::SchemaContract { .. })));
    Ok(())
}

#[test]
fn forbidden_arrow_types_are_refused() -> TestResult {
    let schema = load_lake_schema(LakeStream::Bars1m)?;
    let item = Arc::new(Field::new("item", DataType::Int64, true));
    let entries = Field::new(
        "entries",
        DataType::Struct(Fields::from(vec![
            Field::new("key", DataType::Utf8, false),
            Field::new("value", DataType::Int64, true),
        ])),
        false,
    );
    let forbidden = vec![
        DataType::LargeUtf8,
        DataType::LargeBinary,
        DataType::Utf8View,
        DataType::BinaryView,
        DataType::Float16,
        DataType::Float32,
        DataType::Float64,
        DataType::Timestamp(TimeUnit::Microsecond, None),
        DataType::Timestamp(TimeUnit::Millisecond, Some("UTC".into())),
        DataType::Timestamp(TimeUnit::Nanosecond, Some("UTC".into())),
        DataType::Date32,
        DataType::Date64,
        DataType::Duration(TimeUnit::Microsecond),
        DataType::Map(Arc::new(entries), false),
        DataType::Union(
            UnionFields::try_new(vec![0], vec![Field::new("a", DataType::Int64, true)])?,
            UnionMode::Sparse,
        ),
        DataType::List(Arc::clone(&item)),
        DataType::LargeList(Arc::clone(&item)),
        DataType::FixedSizeList(Arc::clone(&item), 2),
        DataType::Struct(Fields::from(vec![Field::new("a", DataType::Int64, true)])),
        DataType::Dictionary(Box::new(DataType::Int32), Box::new(DataType::Utf8)),
        DataType::UInt64,
        DataType::Null,
        DataType::Decimal256(38, 8),
        DataType::Decimal128(38, 2),
        DataType::FixedSizeBinary(16),
        DataType::Time64(TimeUnit::Microsecond),
        DataType::Interval(IntervalUnit::DayTime),
    ];
    for data_type in forbidden {
        for column in ["trade_count", "open_time"] {
            let result = check(&schema, &retype(&schema, column, data_type.clone()));
            assert!(
                matches!(&result, Err(LakeError::ForbiddenArrowType { column: c, .. }) if c == column),
                "{column} as {data_type}: {result:?}"
            );
        }
    }
    let allowed = [
        ("a", DataType::Int8),
        ("a", DataType::Int16),
        ("a", DataType::Int32),
        ("a", DataType::Int64),
        ("a", DataType::Boolean),
        ("a", DataType::Utf8),
        ("a", DataType::Binary),
        ("a", DataType::FixedSizeBinary(32)),
        (
            "a",
            DataType::Timestamp(TimeUnit::Microsecond, Some("UTC".into())),
        ),
        ("a", DataType::Decimal128(38, 8)),
        ("ratio_f64", DataType::Float64),
    ];
    for (column, data_type) in allowed {
        validate_allowed_arrow_type(Path::new("x"), column, &data_type)?;
    }
    Ok(())
}

#[test]
fn time_columns_must_be_microsecond_utc_timestamps() -> TestResult {
    let schema = load_lake_schema(LakeStream::Bars1m)?;
    check(&schema, &schema.arrow_schema)?;
    for column in ["open_time", "available_at"] {
        for not_time in [DataType::Int64, DataType::Utf8, DataType::Int32] {
            let result = check(&schema, &retype(&schema, column, not_time.clone()));
            assert!(
                matches!(&result, Err(LakeError::TimeColumnNotTimestamp { column: c, .. }) if c == column),
                "{column} as {not_time}: {result:?}"
            );
        }
        let offset = DataType::Timestamp(TimeUnit::Microsecond, Some("+00:00".into()));
        check(&schema, &retype(&schema, column, offset))?;
        for tz in ["Z", "utc", "Etc/UTC", "+09:00", ""] {
            let zoned = DataType::Timestamp(TimeUnit::Microsecond, Some(tz.into()));
            let result = check(&schema, &retype(&schema, column, zoned));
            assert!(
                matches!(result, Err(LakeError::UnsupportedTimezone { .. })),
                "{column} tz {tz:?}: {result:?}"
            );
        }
    }
    Ok(())
}

#[test]
fn column_names_order_and_nullability_are_strict() -> TestResult {
    let schema = load_lake_schema(LakeStream::Bars1m)?;
    let fields: Vec<Field> = schema
        .arrow_schema
        .fields()
        .iter()
        .map(|f| f.as_ref().clone())
        .collect();
    let mut extra = fields.clone();
    extra.push(Field::new("note", DataType::Utf8, true));
    let missing = fields[..fields.len() - 1].to_vec();
    let mut swapped = fields.clone();
    swapped.swap(3, 4);
    let mut renamed = fields.clone();
    renamed[9] = Field::new("trades", DataType::Int64, true);
    let mut nullable = fields.clone();
    nullable[3] = Field::new("open_e8", DataType::Int64, true);
    let mut required = fields.clone();
    required[8] = Field::new("quote_volume_e8", DataType::Decimal128(38, 8), false);
    for (label, variant) in [
        ("extra", extra),
        ("missing", missing),
        ("swapped", swapped),
        ("renamed", renamed),
        ("nullable", nullable),
        ("required", required),
    ] {
        let result = check(&schema, &Schema::new(variant));
        assert!(
            matches!(result, Err(LakeError::SchemaMismatch { .. })),
            "{label}: {result:?}"
        );
    }
    Ok(())
}

#[test]
fn venue_and_mark_source_names_are_their_serde_names() -> TestResult {
    for venue in [Venue::BinanceUm, Venue::Kraken] {
        assert_eq!(serde_json::to_value(venue)?, json!(venue_name(venue)));
        assert_eq!(parse_venue(venue_name(venue)), Some(venue));
    }
    for source in [
        MarkSource::MarkWs,
        MarkSource::MarkSampled,
        MarkSource::MarkOfficial,
        MarkSource::Last1m,
    ] {
        assert_eq!(
            serde_json::to_value(source)?,
            json!(mark_source_name(source))
        );
    }
    Ok(())
}
