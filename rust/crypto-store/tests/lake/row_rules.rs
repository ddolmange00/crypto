//! Row rules of the lake schemas (every bar rule, window, epoch plausibility, mark source) and the
//! staged Arrow schema variants (Int64 time, zone, extra column, LargeUtf8, "+00:00" and ZSTD bodies
//! accepted and normalized). Every refused job publishes nothing.
use std::fs::File;
use std::path::PathBuf;
use std::sync::Arc;

use arrow::array::{
    Array, ArrayRef, Int64Array, LargeStringArray, StringArray, TimestampMicrosecondArray,
};
use arrow::datatypes::{DataType, Field, Schema, SchemaRef, TimeUnit};
use arrow::record_batch::RecordBatch;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_store::lake::{
    BarRow, LakeError, LakeRow, LakeStream, MarkRow, RowRule, load_lake_schema, resolve_lake_path,
};
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use serde_json::json;

use crate::fixture::{
    AnyResult, FEB_01, Job, Lake, MINUTE, TestResult, bars, edit_job_json, marks, part_files,
};
use crate::staging::{SOURCE, assert_refused, is_job_field, stage_default};

/// (label, edit of the first file, rule, file row index the refusal names).
type RowCase = (&'static str, fn(&mut Vec<BarRow>), RowRule, u64);

/// A bars job whose first file went through `edit`.
fn assert_row_rule(label: &str, edit: fn(&mut Vec<BarRow>), rule: RowRule, row: u64) -> TestResult {
    let lake = Lake::new()?;
    let mut first = bars(FEB_01 - 30 * MINUTE, 30);
    edit(&mut first);
    let dir = Job::bars(Symbol::BTC, SOURCE).stage(&lake.lake, &[first, bars(FEB_01, 30)])?;
    assert_refused(
        &lake,
        &dir,
        label,
        |e| matches!(e, LakeError::RowRule { rule: r, row: at, .. } if *r == rule && *at == row),
    )
}

#[test]
fn every_bar_row_rule_refuses_the_whole_job() -> TestResult {
    let cases: [RowCase; 17] = [
        (
            "revision",
            |r| r[5].revision = -1,
            RowRule::RevisionNonNegative,
            5,
        ),
        (
            "minute",
            |r| r[5].open_time_us += 1_000_000,
            RowRule::MinuteAligned,
            5,
        ),
        (
            "close time",
            |r| r[5].available_at_us = r[5].open_time_us + MINUTE - 1_000,
            RowRule::AvailableAfterClose,
            5,
        ),
        ("lag", |r| r[5].available_at_us += 1, RowRule::PublishLag, 5),
        ("duplicate", |r| r[6] = r[5].clone(), RowRule::KeyOrder, 6),
        ("order", |r| r.swap(3, 4), RowRule::KeyOrder, 4),
        (
            "low above open",
            |r| r[2].low_e8 = r[2].open_e8 + 1,
            RowRule::PriceOrder,
            2,
        ),
        ("low zero", |r| r[2].low_e8 = 0, RowRule::PriceOrder, 2),
        (
            "high below close",
            |r| r[2].high_e8 = r[2].close_e8 - 1,
            RowRule::PriceOrder,
            2,
        ),
        (
            "volume",
            |r| r[2].volume_e8 = -1,
            RowRule::VolumeNonNegative,
            2,
        ),
        (
            "quote volume",
            |r| r[2].quote_volume_e8 = Some(-1),
            RowRule::QuoteVolumeNonNegative,
            2,
        ),
        (
            "taker buy",
            |r| r[2].taker_buy_volume_e8 = Some(-1),
            RowRule::TakerBuyVolumeNonNegative,
            2,
        ),
        (
            "taker quote",
            |r| r[2].taker_buy_quote_volume_e8 = Some(-1),
            RowRule::TakerBuyQuoteVolumeNonNegative,
            2,
        ),
        (
            "taker above volume",
            |r| r[2].taker_buy_volume_e8 = Some(r[2].volume_e8 + 1),
            RowRule::TakerBuyWithinVolume,
            2,
        ),
        (
            "taker above quote",
            |r| r[2].taker_buy_quote_volume_e8 = r[2].quote_volume_e8.map(|q| q + 1),
            RowRule::TakerBuyQuoteWithinQuoteVolume,
            2,
        ),
        (
            "trades",
            |r| r[2].trade_count = Some(-1),
            RowRule::TradeCountNonNegative,
            2,
        ),
        (
            "decimal precision",
            |r| r[2].volume_e8 = 10_i128.pow(38),
            RowRule::DecimalPrecision,
            2,
        ),
    ];
    for (label, edit, rule, row) in cases {
        assert_row_rule(label, edit, rule, row)?;
    }
    Ok(())
}

#[test]
fn rows_outside_the_window_or_the_epoch_window_are_refused() -> TestResult {
    let lake = Lake::new()?;
    let dir = stage_default(&lake)?;
    edit_job_json(&dir, |v| v["window"]["t1_us"] = json!(FEB_01))?;
    assert_refused(&lake, &dir, "window", |e| {
        matches!(
            e,
            LakeError::RowRule {
                rule: RowRule::InsideWindow,
                ..
            }
        )
    })?;

    // 1970-01-21T00:00Z: what seconds read as milliseconds turn into (T01) — whole minutes, so
    // only the source_time_unit plausibility window refuses them.
    let lake = Lake::new()?;
    let dir = Job::bars(Symbol::BTC, SOURCE).stage(&lake.lake, &[bars(1_728_000_000_000, 30)])?;
    assert_refused(&lake, &dir, "1970", |e| {
        matches!(
            e,
            LakeError::RowRule {
                rule: RowRule::SourceTimeUnit,
                ..
            }
        )
    })
}

/// Batch `batch` with column `index` replaced.
fn replace_column(
    batch: &RecordBatch,
    index: usize,
    field: Field,
    array: ArrayRef,
) -> AnyResult<(SchemaRef, RecordBatch)> {
    let mut fields: Vec<Field> = batch
        .schema()
        .fields()
        .iter()
        .map(|f| f.as_ref().clone())
        .collect();
    let mut columns = batch.columns().to_vec();
    fields[index] = field;
    columns[index] = array;
    let schema = Arc::new(Schema::new(fields));
    Ok((Arc::clone(&schema), RecordBatch::try_new(schema, columns)?))
}

fn stage_custom(
    lake: &Lake,
    job: &Job,
    schema: &SchemaRef,
    batch: RecordBatch,
    zstd: bool,
) -> AnyResult<PathBuf> {
    let rows = batch.num_rows() as i64;
    let range = (rows, FEB_01 - 30 * MINUTE, FEB_01 - MINUTE);
    job.stage_batches(&lake.lake, schema, &[vec![batch]], &[range], zstd)
}

#[test]
fn staged_schema_variants() -> TestResult {
    let schema = load_lake_schema(LakeStream::Bars1m)?;
    let rows = bars(FEB_01 - 30 * MINUTE, 30);
    let batch = BarRow::build_batch(&rows, &schema.arrow_schema)?;
    let job = Job::bars(Symbol::BTC, SOURCE);

    let times: Vec<i64> = rows.iter().map(|r| r.open_time_us).collect();
    let (int_schema, int_batch) = replace_column(
        &batch,
        0,
        Field::new("open_time", DataType::Int64, false),
        Arc::new(Int64Array::from(times.clone())),
    )?;
    let lake = Lake::new()?;
    let dir = stage_custom(&lake, &job, &int_schema, int_batch, false)?;
    assert_refused(&lake, &dir, "int64 time", |e| {
        matches!(e, LakeError::TimeColumnNotTimestamp { .. })
    })?;

    let zulu = DataType::Timestamp(TimeUnit::Microsecond, Some("Z".into()));
    let (z_schema, z_batch) = replace_column(
        &batch,
        0,
        Field::new("open_time", zulu, false),
        Arc::new(TimestampMicrosecondArray::from(times).with_timezone("Z")),
    )?;
    let lake = Lake::new()?;
    let dir = stage_custom(&lake, &job, &z_schema, z_batch, false)?;
    assert_refused(&lake, &dir, "tz Z", |e| {
        matches!(e, LakeError::UnsupportedTimezone { .. })
    })?;

    let mut fields: Vec<Field> = batch
        .schema()
        .fields()
        .iter()
        .map(|f| f.as_ref().clone())
        .collect();
    fields.push(Field::new("note", DataType::Utf8, true));
    let mut columns = batch.columns().to_vec();
    columns.push(Arc::new(StringArray::from(vec![Some("x"); rows.len()])));
    let extra_schema = Arc::new(Schema::new(fields));
    let extra_batch = RecordBatch::try_new(Arc::clone(&extra_schema), columns)?;
    let lake = Lake::new()?;
    let dir = stage_custom(&lake, &job, &extra_schema, extra_batch, false)?;
    assert_refused(&lake, &dir, "extra column", |e| {
        matches!(e, LakeError::SchemaMismatch { .. })
    })
}

#[test]
fn mark_rows_need_a_known_source_and_a_plain_utf8_column() -> TestResult {
    let schema = load_lake_schema(LakeStream::Mark1m)?;
    let rows = marks(FEB_01 - 30 * MINUTE, 30);
    let batch = MarkRow::build_batch(&rows, &schema.arrow_schema)?;
    let job = Job::marks(Symbol::BTC, SOURCE);

    let mut names: Vec<&str> = vec!["MARK_OFFICIAL"; rows.len()];
    names[7] = "MARK_BOGUS";
    let (bogus_schema, bogus_batch) = replace_column(
        &batch,
        7,
        Field::new("mark_source", DataType::Utf8, false),
        Arc::new(StringArray::from(names)),
    )?;
    let lake = Lake::new()?;
    let dir = stage_custom(&lake, &job, &bogus_schema, bogus_batch, false)?;
    assert_refused(&lake, &dir, "mark source", |e| {
        matches!(
            e,
            LakeError::RowRule {
                rule: RowRule::MarkSourceName,
                row: 7,
                ..
            }
        )
    })?;

    let (large_schema, large_batch) = replace_column(
        &batch,
        7,
        Field::new("mark_source", DataType::LargeUtf8, false),
        Arc::new(LargeStringArray::from(vec!["MARK_OFFICIAL"; rows.len()])),
    )?;
    let lake = Lake::new()?;
    let dir = stage_custom(&lake, &job, &large_schema, large_batch, false)?;
    assert_refused(&lake, &dir, "large utf8", |e| {
        matches!(e, LakeError::ForbiddenArrowType { .. })
    })?;

    // Kraken has no mark stream in the lake (mark_ohlc.v1 venues = binance_um only).
    let lake = Lake::new()?;
    let kraken = Job {
        venue: Venue::Kraken,
        ..Job::marks(Symbol::BTC, SOURCE)
    };
    let dir = kraken.stage(&lake.lake, &[rows])?;
    let result = lake.ingest(&dir);
    assert!(
        matches!(&result, Err(error) if is_job_field(error, "empty_interval_semantics")),
        "{result:?}"
    );
    Ok(())
}

#[test]
fn offset_zone_and_zstd_bodies_are_accepted_and_normalized() -> TestResult {
    let schema = load_lake_schema(LakeStream::Bars1m)?;
    let rows = bars(FEB_01 - 30 * MINUTE, 30);
    let batch = BarRow::build_batch(&rows, &schema.arrow_schema)?;
    let job = Job::bars(Symbol::BTC, SOURCE);
    let offset = DataType::Timestamp(TimeUnit::Microsecond, Some("+00:00".into()));
    let mut fields: Vec<Field> = batch
        .schema()
        .fields()
        .iter()
        .map(|f| f.as_ref().clone())
        .collect();
    let mut columns = batch.columns().to_vec();
    for index in [0, 2] {
        let values = columns[index]
            .as_any()
            .downcast_ref::<TimestampMicrosecondArray>()
            .ok_or("timestamp column")?
            .clone()
            .with_timezone("+00:00");
        fields[index] = Field::new(fields[index].name(), offset.clone(), false);
        columns[index] = Arc::new(values);
    }
    let offset_schema = Arc::new(Schema::new(fields));
    let offset_batch = RecordBatch::try_new(Arc::clone(&offset_schema), columns)?;

    let utc_lake = Lake::new()?;
    let utc = utc_lake.ingest(&stage_custom(
        &utc_lake,
        &job,
        &schema.arrow_schema,
        batch,
        false,
    )?)?;
    let offset_lake = Lake::new()?;
    let offset_run = offset_lake.ingest(&stage_custom(
        &offset_lake,
        &job,
        &offset_schema,
        offset_batch,
        true,
    )?)?;
    assert_eq!(utc.rows_added, 30);
    assert_eq!(offset_run.seal_content_hash, utc.seal_content_hash);
    let written = part_files(&offset_lake.lake)?;
    let path = resolve_lake_path(&offset_lake.lake, &written[0]);
    let reader = ParquetRecordBatchReaderBuilder::try_new(File::open(path)?)?;
    assert_eq!(
        reader.schema().field(0).data_type(),
        &DataType::Timestamp(TimeUnit::Microsecond, Some("UTC".into()))
    );
    Ok(())
}
