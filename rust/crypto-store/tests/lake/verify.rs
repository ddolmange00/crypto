//! `lake verify` (C20-02 `integrity=PASS`) and T114: repeated runs agree, tamper detection (a
//! flipped byte → sha256; a rewritten row with a fresh sha256 → content_hash, content_root, seal),
//! orphans reported without failing, strict manifest path shapes and canonical bytes, and daily →
//! monthly compaction with ZSTD 3 → 9 keeping `content_root` and the seal.
use std::fs::{self, File};

use crypto_domain::canonical::encode_canonical;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_store::lake::{
    BarRow, CompactRequest, LakeError, LakeReader, LakeRow, LakeStream, execute_lake_compaction,
    load_lake_manifest, load_lake_schema, resolve_lake_path, verify_lake_manifest,
};
use parquet::arrow::ArrowWriter;
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use serde_json::{Value, json};

use crate::fixture::{
    AllowAll, AnyResult, DAY, FEB_01, FixedFreeSpace, GB, JAN_31, Job, Lake, MINUTE, NOW,
    TestResult, bars, marks, part_files, sha256_hex, test_preflight,
};

const PLENTY: FixedFreeSpace = FixedFreeSpace(500 * GB);

fn lake_with_two_series() -> AnyResult<Lake> {
    let lake = Lake::new()?;
    lake.ingest(&Job::bars(Symbol::BTC, "a").stage(
        &lake.lake,
        &[bars(FEB_01 - 30 * MINUTE, 30), bars(FEB_01, 30)],
    )?)?;
    lake.ingest(&Job::marks(Symbol::BTC, "m").stage(&lake.lake, &[marks(FEB_01, 30)])?)?;
    Ok(lake)
}

fn failure_checks(report: &crypto_store::lake::LakeVerifyReport) -> Vec<(String, &'static str)> {
    report
        .failures
        .iter()
        .map(|f| (f.subject.clone(), f.check))
        .collect()
}

#[test]
fn two_verify_runs_agree_and_pass() -> TestResult {
    let lake = lake_with_two_series()?;
    let first = verify_lake_manifest(&lake.manifest_path())?;
    let second = verify_lake_manifest(&lake.manifest_path())?;
    assert!(first.is_pass(), "{:?}", first.failures);
    assert_eq!(first, second);
    assert_eq!(
        first.computed_seal.as_deref(),
        Some(first.recorded_seal.as_str())
    );
    assert_eq!(
        (
            first.venue,
            first.generation,
            first.series,
            first.files,
            first.rows
        ),
        (Venue::BinanceUm, 2, 2, 3, 90)
    );
    assert!(first.orphans.is_empty());
    Ok(())
}

#[test]
fn a_flipped_byte_fails_the_sha256_check() -> TestResult {
    let lake = lake_with_two_series()?;
    let part = &part_files(&lake.lake)?[0];
    let path = resolve_lake_path(&lake.lake, part);
    let mut bytes = fs::read(&path)?;
    let middle = bytes.len() / 2;
    bytes[middle] ^= 0x5a;
    fs::write(&path, &bytes)?;
    let report = verify_lake_manifest(&lake.manifest_path())?;
    assert!(!report.is_pass());
    assert!(
        failure_checks(&report).contains(&(part.clone(), "sha256")),
        "{:?}",
        report.failures
    );
    Ok(())
}

#[test]
fn a_rewritten_row_with_a_fresh_sha256_fails_the_content_hash() -> TestResult {
    let lake = lake_with_two_series()?;
    let loaded = load_lake_manifest(&lake.manifest_path(), Venue::BinanceUm)?;
    let entry = loaded.manifest.series[0].files[0].clone();
    let path = resolve_lake_path(&lake.lake, &entry.path);
    let schema = load_lake_schema(LakeStream::Bars1m)?;
    let mut rows = Vec::new();
    for batch in ParquetRecordBatchReaderBuilder::try_new(File::open(&path)?)?.build()? {
        rows.extend(BarRow::decode_batch(&batch?).map_err(|f| f.to_string())?);
    }
    rows[3].close_e8 += 1;
    let mut writer = ArrowWriter::try_new(File::create(&path)?, schema.arrow_schema.clone(), None)?;
    writer.write(&BarRow::build_batch(&rows, &schema.arrow_schema)?)?;
    writer.close()?;
    let bytes = fs::read(&path)?;
    let mut manifest: Value = serde_json::from_slice(&fs::read(lake.manifest_path())?)?;
    manifest["series"][0]["files"][0]["sha256"] = json!(sha256_hex(&bytes));
    manifest["series"][0]["files"][0]["bytes"] = json!(bytes.len());
    fs::write(lake.manifest_path(), encode_canonical(&manifest)?)?;

    let report = verify_lake_manifest(&lake.manifest_path())?;
    let checks = failure_checks(&report);
    assert!(
        checks.contains(&(entry.path.clone(), "content_hash")),
        "{checks:?}"
    );
    assert!(
        checks.contains(&("BTC/bars_1m".to_string(), "content_root")),
        "{checks:?}"
    );
    assert!(
        checks
            .iter()
            .any(|(_, check)| *check == "seal content_hash"),
        "{checks:?}"
    );
    assert!(!checks.contains(&(entry.path, "sha256")), "{checks:?}");
    Ok(())
}

#[test]
fn orphans_are_reported_and_do_not_fail_integrity() -> TestResult {
    let lake = lake_with_two_series()?;
    let stray = "binance_um/BTC/bars_1m/year=2024/month=01/part-000009-0000.parquet";
    fs::write(resolve_lake_path(&lake.lake, stray), b"x")?;
    fs::write(lake.lake.join("binance_um").join("notes.txt"), b"x")?;
    let report = verify_lake_manifest(&lake.manifest_path())?;
    assert!(report.is_pass(), "{:?}", report.failures);
    assert_eq!(
        report.orphans,
        vec![stray.to_string(), "binance_um/notes.txt".to_string()]
    );
    Ok(())
}

#[test]
fn manifest_paths_and_bytes_are_strict() -> TestResult {
    let lake = lake_with_two_series()?;
    let original: Value = serde_json::from_slice(&fs::read(lake.manifest_path())?)?;
    let good = "binance_um/BTC/bars_1m/year=2024/month=01/part-000001-0000.parquet";
    assert_eq!(original["series"][0]["files"][0]["path"], json!(good));
    for bad in [
        "binance_um/BTC/bars_1m/year=2024/month=01/../month=01/part-000001-0000.parquet",
        "/binance_um/BTC/bars_1m/year=2024/month=01/part-000001-0000.parquet",
        "C:/binance_um/BTC/bars_1m/year=2024/month=01/part-000001-0000.parquet",
        "binance_um\\BTC\\bars_1m\\year=2024\\month=01\\part-000001-0000.parquet",
        "kraken/BTC/bars_1m/year=2024/month=01/part-000001-0000.parquet",
        "binance_um/btc/bars_1m/year=2024/month=01/part-000001-0000.parquet",
        "binance_um/BTC/mark_1m/year=2024/month=01/part-000001-0000.parquet",
        "binance_um/BTC/bars_1m/year=2024/month=02/part-000001-0000.parquet",
        "binance_um/BTC/bars_1m/year=2024/month=01/part-000002-0000.parquet",
        "binance_um/BTC/bars_1m/year=2024/month=01/part-00001-0000.parquet",
        "binance_um/BTC/bars_1m/year=2024/month=01/part-000001-0000.parquet/x",
        "binance_um/BTC/bars_1m/year=2024/month=1/part-000001-0000.parquet",
    ] {
        let mut manifest = original.clone();
        manifest["series"][0]["files"][0]["path"] = json!(bad);
        fs::write(lake.manifest_path(), encode_canonical(&manifest)?)?;
        let result = verify_lake_manifest(&lake.manifest_path());
        assert!(
            matches!(result, Err(LakeError::ManifestInvalid { .. })),
            "{bad}: {result:?}"
        );
    }
    fs::write(lake.manifest_path(), serde_json::to_vec_pretty(&original)?)?;
    let pretty = verify_lake_manifest(&lake.manifest_path());
    assert!(
        matches!(pretty, Err(LakeError::ManifestInvalid { .. })),
        "{pretty:?}"
    );
    let misplaced = lake.lake.join("binance_um.json");
    fs::write(&misplaced, encode_canonical(&original)?)?;
    assert!(matches!(
        verify_lake_manifest(&misplaced),
        Err(LakeError::ManifestInvalid { .. })
    ));
    Ok(())
}

#[test]
fn t114_daily_to_monthly_compaction_and_recompression_keep_the_seal() -> TestResult {
    let lake = Lake::new()?;
    let january_1 = JAN_31 - 30 * DAY;
    for day in 0..3 {
        let job = Job::bars(Symbol::BTC, &format!("day-{day}"));
        lake.ingest(&job.stage(&lake.lake, &[bars(january_1 + day * DAY, 1_440)])?)?;
    }
    let before = load_lake_manifest(&lake.manifest_path(), Venue::BinanceUm)?;
    let old_files = before.manifest.series[0].files.clone();
    assert_eq!(old_files.len(), 3);
    let window = (january_1, january_1 + 3 * DAY);
    let old_reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &AllowAll)?;
    let old_rows = old_reader
        .read_bars(Symbol::BTC, window.0, window.1, i64::MAX)?
        .rows;

    let request = CompactRequest {
        lake_root: lake.lake.clone(),
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        stream: LakeStream::Bars1m,
        partition: "year=2024/month=01".to_string(),
        zstd_level: 9,
        preflight: test_preflight(),
    };
    let outcome = execute_lake_compaction(&request, &PLENTY, NOW + 10)?;
    let after = load_lake_manifest(&lake.manifest_path(), Venue::BinanceUm)?;
    let (old_series, new_series) = (&before.manifest.series[0], &after.manifest.series[0]);
    assert_eq!(outcome.generation, 4);
    assert_eq!(
        outcome.replaced,
        old_files.iter().map(|f| f.path.clone()).collect::<Vec<_>>()
    );
    assert_eq!(new_series.files.len(), 1);
    assert_eq!(
        new_series.files[0].path,
        "binance_um/BTC/bars_1m/year=2024/month=01/part-000004-0000.parquet"
    );
    assert!(
        old_files
            .iter()
            .all(|f| f.sha256 != new_series.files[0].sha256)
    );
    assert_eq!(new_series.content_root, old_series.content_root);
    assert_eq!(
        (new_series.rows, new_series.day_count),
        (old_series.rows, old_series.day_count)
    );
    assert_eq!(after.manifest.seal, before.manifest.seal);
    assert_eq!(after.manifest.previous_sha256, Some(before.sha256.clone()));
    assert_eq!(after.manifest.writer, "crypto-runtime lake compact 0.1.0");

    let report = verify_lake_manifest(&lake.manifest_path())?;
    assert!(report.is_pass(), "{:?}", report.failures);
    let old_paths: Vec<String> = old_files.iter().map(|f| f.path.clone()).collect();
    assert_eq!(
        report.orphans, old_paths,
        "replaced files stay, reported as orphans"
    );
    let new_reader = LakeReader::open(&lake.lake, Venue::BinanceUm, &AllowAll)?;
    assert_eq!(
        new_reader
            .read_bars(Symbol::BTC, window.0, window.1, i64::MAX)?
            .rows,
        old_rows
    );
    assert_eq!(
        old_reader
            .read_bars(Symbol::BTC, window.0, window.1, i64::MAX)?
            .rows,
        old_rows
    );

    let recompressed = execute_lake_compaction(
        &CompactRequest {
            zstd_level: 3,
            ..request
        },
        &PLENTY,
        NOW + 20,
    )?;
    assert_eq!(recompressed.content_root, old_series.content_root);
    assert_eq!(
        recompressed.seal_content_hash,
        before.manifest.seal.content_hash
    );
    assert!(verify_lake_manifest(&lake.manifest_path())?.is_pass());
    Ok(())
}
