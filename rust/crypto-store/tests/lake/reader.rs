//! Lake reader (C20-04 T04 · T05, C20-09): guard before data, explicit coverage refusal, series
//! independence, PIT revision selection, Int64 time column refusal and zone normalization on lake
//! Parquet files.
use std::fs::{self, File};
use std::path::Path;
use std::sync::Arc;

use arrow::array::{Array, ArrayRef, Int64Array, TimestampMicrosecondArray};
use arrow::datatypes::{DataType, Field, Schema, TimeUnit};
use arrow::record_batch::RecordBatch;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_store::holdout::{HoldoutLedger, LEDGER_PATH};
use crypto_store::lake::{
    BarRow, LakeError, LakeReader, LakeRow, LakeStream, load_lake_manifest, load_lake_schema,
    resolve_lake_path, select_visible_revisions, verify_lake_manifest,
};
use parquet::arrow::ArrowWriter;

use crate::fixture::{
    AllowAll, AnyResult, DAY, DenyWindow, FEB_01, JAN_31, Job, LAG, Lake, MINUTE, TestResult, bar,
    bars, marks,
};

const LATE: i64 = i64::MAX;

fn lake_with_btc_bars() -> AnyResult<Lake> {
    let lake = Lake::new()?;
    lake.ingest(&Job::bars(Symbol::BTC, "a").stage(
        &lake.lake,
        &[bars(FEB_01 - 60 * MINUTE, 60), bars(FEB_01, 60)],
    )?)?;
    Ok(lake)
}

#[test]
fn reads_see_only_the_union_of_collected_windows() -> TestResult {
    // Job "a" collected [Jan 31, Feb 2); job "later" collected [Feb 3, Feb 4); Feb 2 never was.
    let lake = lake_with_btc_bars()?;
    let later = Job {
        window: Some((FEB_01 + 2 * DAY, FEB_01 + 3 * DAY)),
        ..Job::bars(Symbol::BTC, "later")
    };
    lake.ingest(&later.stage(&lake.lake, &[bars(FEB_01 + 2 * DAY, 30)])?)?;
    let reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &AllowAll)?;
    assert_eq!(
        reader.coverage(Symbol::BTC, LakeStream::Bars1m),
        vec![(JAN_31, FEB_01 + DAY), (FEB_01 + 2 * DAY, FEB_01 + 3 * DAY)]
    );
    let read = reader.read_bars(
        Symbol::BTC,
        FEB_01 - 10 * MINUTE,
        FEB_01 + 10 * MINUTE,
        LATE,
    )?;
    assert_eq!(read.rows, bars(FEB_01 - 10 * MINUTE, 20));
    assert_eq!(
        (
            read.coverage_start_us,
            read.coverage_end_us,
            read.generation
        ),
        (JAN_31, FEB_01 + DAY, 2)
    );
    // Inside a collected window a minute without a row is a GAP of the venue: no error.
    let gap = FEB_01 + 2 * DAY + 60 * MINUTE;
    assert!(
        reader
            .read_bars(Symbol::BTC, gap, gap + 30 * MINUTE, LATE)?
            .rows
            .is_empty()
    );
    for (t0, t1, missing) in [
        (
            FEB_01 + DAY - MINUTE,
            FEB_01 + 2 * DAY + MINUTE,
            (FEB_01 + DAY, FEB_01 + 2 * DAY),
        ),
        (
            FEB_01 + 3 * DAY,
            FEB_01 + 4 * DAY,
            (FEB_01 + 3 * DAY, FEB_01 + 4 * DAY),
        ),
    ] {
        let result = reader.read_bars(Symbol::BTC, t0, t1, LATE);
        assert!(
            matches!(result, Err(LakeError::NotCollected { missing_t0_us, missing_t1_us, .. })
                if (missing_t0_us, missing_t1_us) == missing),
            "{result:?}"
        );
    }
    let inverted = reader.read_bars(Symbol::BTC, FEB_01, FEB_01, LATE);
    assert!(matches!(inverted, Err(LakeError::InvalidReadWindow { .. })));
    Ok(())
}

#[test]
fn t05_history_before_the_coverage_start_is_an_explicit_error() -> TestResult {
    let lake = lake_with_btc_bars()?;
    let reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &AllowAll)?;
    let start = FEB_01 - 60 * MINUTE;
    let result = reader.read_bars(Symbol::BTC, start - DAY, start + MINUTE, LATE);
    assert!(
        matches!(result, Err(LakeError::InsufficientHistory { coverage_start_us, .. }) if coverage_start_us == JAN_31),
        "{result:?}"
    );
    assert_eq!(
        reader
            .read_bars(Symbol::BTC, start, start + MINUTE, LATE)?
            .rows
            .len(),
        1
    );
    Ok(())
}

#[test]
fn t04_series_are_independent() -> TestResult {
    let lake = lake_with_btc_bars()?;
    let expected = LakeReader::open(&lake.lake, Venue::BinanceUm, &AllowAll)?.read_bars(
        Symbol::BTC,
        FEB_01 - 60 * MINUTE,
        FEB_01 + 60 * MINUTE,
        LATE,
    )?;
    let reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &AllowAll)?;
    let marks_missing = reader.read_marks(Symbol::BTC, FEB_01, FEB_01 + MINUTE, LATE);
    assert!(
        matches!(marks_missing, Err(LakeError::SeriesMissing { .. })),
        "{marks_missing:?}"
    );
    assert!(
        reader
            .read_bars(Symbol::ETH, FEB_01, FEB_01 + MINUTE, LATE)
            .is_err()
    );

    lake.ingest(&Job::marks(Symbol::BTC, "m").stage(&lake.lake, &[marks(FEB_01, 30)])?)?;
    let manifest = load_lake_manifest(&lake.manifest_path(), Venue::BinanceUm)?.manifest;
    let mark_series = manifest
        .find_series(Symbol::BTC, LakeStream::Mark1m)
        .ok_or("mark series")?;
    fs::remove_file(resolve_lake_path(&lake.lake, &mark_series.files[0].path))?;
    let reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &AllowAll)?;
    assert!(matches!(
        reader.read_marks(Symbol::BTC, FEB_01, FEB_01 + MINUTE, LATE),
        Err(LakeError::Io { .. })
    ));
    let bars_read = reader.read_bars(
        Symbol::BTC,
        FEB_01 - 60 * MINUTE,
        FEB_01 + 60 * MINUTE,
        LATE,
    )?;
    assert_eq!(
        bars_read.rows, expected.rows,
        "a broken mark series leaves bar reads unchanged"
    );
    Ok(())
}

#[test]
fn the_guard_refuses_before_any_file_is_opened() -> TestResult {
    let lake = lake_with_btc_bars()?;
    let guard = DenyWindow {
        symbol: Symbol::BTC,
        t0: FEB_01,
        t1: FEB_01 + DAY,
    };
    let reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &guard)?;
    fs::remove_dir_all(lake.lake.join("binance_um"))?;
    let refused = reader.read_bars(Symbol::BTC, FEB_01 - MINUTE, FEB_01 + MINUTE, LATE);
    assert!(
        matches!(refused, Err(LakeError::ReadRefused { .. })),
        "{refused:?}"
    );
    let allowed = reader.read_bars(Symbol::BTC, FEB_01 - 10 * MINUTE, FEB_01, LATE);
    assert!(matches!(allowed, Err(LakeError::Io { .. })), "{allowed:?}");
    Ok(())
}

#[test]
fn the_holdout_ledger_is_the_production_guard() -> TestResult {
    const JUL_01_2019: i64 = 1_561_939_200_000_000;
    let lake = lake_with_btc_bars()?;
    let ledger_path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .join(LEDGER_PATH);
    let ledger = HoldoutLedger::load(&ledger_path)?;
    let reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &ledger)?;
    // BTC 2024-02 meets no FINAL_LOCK window of the committed ledger.
    let read = reader.read_bars(
        Symbol::BTC,
        FEB_01 - 10 * MINUTE,
        FEB_01 + 10 * MINUTE,
        LATE,
    )?;
    assert_eq!(read.rows.len(), 20);
    // HF1-KRAKEN locks BTC [2018-01-01, 2020-01-01) on every venue ("*"): refused before any read.
    let locked = reader.read_bars(Symbol::BTC, JUL_01_2019, JUL_01_2019 + DAY, LATE);
    assert!(
        matches!(locked, Err(LakeError::ReadRefused { .. })),
        "{locked:?}"
    );
    Ok(())
}

#[test]
fn pit_reads_see_only_revisions_available_at_decision_time() -> TestResult {
    let lake = lake_with_btc_bars()?;
    let reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &AllowAll)?;
    let first = FEB_01 - 60 * MINUTE;
    // Bar k is available at first + (k + 1) minutes + LAG: k = 0..=9 are visible.
    let decision = first + 10 * MINUTE + LAG;
    let read = reader.read_bars(Symbol::BTC, first, first + 60 * MINUTE, decision)?;
    assert_eq!(
        read.rows,
        bars(first, 10),
        "bars whose available_at is after decision_at are unseen"
    );

    let mut original = bar(first, 0);
    original.available_at_us = first + MINUTE;
    let mut backfill = bar(first, 1);
    backfill.close_e8 += 1;
    backfill.available_at_us = first + DAY;
    let rows = vec![original.clone(), backfill.clone()];
    assert_eq!(
        select_visible_revisions(rows.clone(), first + MINUTE),
        vec![original]
    );
    assert_eq!(
        select_visible_revisions(rows.clone(), first + DAY),
        vec![backfill]
    );
    assert!(select_visible_revisions(rows, first).is_empty());
    Ok(())
}

/// Rewrites lake part `path` with its rows and columns `0` and `2` rebuilt by `time_column`.
fn rewrite_part(
    path: &std::path::Path,
    rows: &[BarRow],
    time_column: impl Fn(Vec<i64>) -> (DataType, ArrayRef),
) -> TestResult {
    let schema = load_lake_schema(LakeStream::Bars1m)?;
    let batch = BarRow::build_batch(rows, &schema.arrow_schema)?;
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
            .values()
            .to_vec();
        let (data_type, array) = time_column(values);
        fields[index] = Field::new(fields[index].name(), data_type, false);
        columns[index] = array;
    }
    let schema = Arc::new(Schema::new(fields));
    let batch = RecordBatch::try_new(Arc::clone(&schema), columns)?;
    let mut writer = ArrowWriter::try_new(File::create(path)?, schema, None)?;
    writer.write(&batch)?;
    writer.close()?;
    Ok(())
}

#[test]
fn lake_files_with_int64_time_are_refused_and_offset_zones_normalized() -> TestResult {
    let lake = lake_with_btc_bars()?;
    let manifest = load_lake_manifest(&lake.manifest_path(), Venue::BinanceUm)?.manifest;
    let entry = manifest.series[0].files[0].clone();
    let path = resolve_lake_path(&lake.lake, &entry.path);
    let rows = bars(FEB_01 - 60 * MINUTE, 60);
    let window = (FEB_01 - 60 * MINUTE, FEB_01);

    rewrite_part(&path, &rows, |values| {
        let zoned = TimestampMicrosecondArray::from(values).with_timezone("+00:00");
        (
            DataType::Timestamp(TimeUnit::Microsecond, Some("+00:00".into())),
            Arc::new(zoned),
        )
    })?;
    let reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &AllowAll)?;
    assert_eq!(
        reader
            .read_bars(Symbol::BTC, window.0, window.1, LATE)?
            .rows,
        rows
    );

    rewrite_part(&path, &rows, |values| {
        (DataType::Int64, Arc::new(Int64Array::from(values)))
    })?;
    let result = reader.read_bars(Symbol::BTC, window.0, window.1, LATE);
    assert!(
        matches!(result, Err(LakeError::TimeColumnNotTimestamp { .. })),
        "{result:?}"
    );
    let report = verify_lake_manifest(&lake.manifest_path())?;
    assert!(!report.is_pass(), "verify reports the refused file");

    rewrite_part(&path, &rows, |values| {
        let zoned = TimestampMicrosecondArray::from(values).with_timezone("Z");
        (
            DataType::Timestamp(TimeUnit::Microsecond, Some("Z".into())),
            Arc::new(zoned),
        )
    })?;
    let result = reader.read_bars(Symbol::BTC, window.0, window.1, LATE);
    assert!(
        matches!(result, Err(LakeError::UnsupportedTimezone { .. })),
        "{result:?}"
    );
    Ok(())
}
