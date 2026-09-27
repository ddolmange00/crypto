//! `lake ingest` (C20-02 · C20-12): month parts + manifest generation + staging removal, the
//! contract field sets, idempotent re-ingest, overlapping jobs, key conflicts and refused
//! corrections, StorageBudget preflight, the writer lock, crash convergence and unlisted
//! destinations.
use std::collections::BTreeSet;
use std::fs::{self, File};
use std::path::Path;

use crypto_domain::symbol::{Symbol, Venue};
use crypto_store::lake::{
    IngestRequest, LakeError, LakeStream, RowRule, execute_lake_ingest, load_lake_manifest,
    load_lake_schema, load_staging_job, resolve_lake_path, verify_lake_manifest,
};
use crypto_store::retention::{ByteSize, DecimalMilli, Preflight, RetentionError};
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use parquet::basic::Compression;
use serde_json::Value;

use crate::fixture::{
    AnyResult, FEB_01, FixedFreeSpace, GB, JAN_31, Job, LAG, Lake, MINUTE, NOW, TestResult, bar,
    bars, copy_dir, part_files, snapshot, test_zone_cap,
};
use crate::schema::domain_schema_path;

const PLENTY: FixedFreeSpace = FixedFreeSpace(500 * GB);

fn assert_keys(value: &Value, schema: &Value, label: &str) -> TestResult {
    let keys: BTreeSet<&str> = value
        .as_object()
        .ok_or(label)?
        .keys()
        .map(String::as_str)
        .collect();
    let required: BTreeSet<&str> = schema["required"]
        .as_array()
        .ok_or(label)?
        .iter()
        .filter_map(Value::as_str)
        .collect();
    let properties: BTreeSet<&str> = schema["properties"]
        .as_object()
        .ok_or(label)?
        .keys()
        .map(String::as_str)
        .collect();
    assert_eq!(keys, required, "{label}: keys vs required");
    // The only optional property: `available_at_rule` of a staging job, absent = PUBLISH_LAG
    // (written only by live capture jobs, crypto_store::lake::live_staging).
    let optional: BTreeSet<&str> = properties.difference(&required).copied().collect();
    let allowed: BTreeSet<&str> = if label == "job" {
        ["available_at_rule"].into_iter().collect()
    } else {
        BTreeSet::new()
    };
    assert_eq!(optional, allowed, "{label}: optional properties");
    Ok(())
}

fn read_json(path: &Path) -> AnyResult<Value> {
    Ok(serde_json::from_slice(&fs::read(path)?)?)
}

#[test]
fn ingest_writes_month_parts_and_a_verified_generation() -> TestResult {
    let lake = Lake::new()?;
    let job = Job::bars(Symbol::BTC, "BTCUSDT-1m-2024-01");
    let dir = job.stage(
        &lake.lake,
        &[bars(FEB_01 - 30 * MINUTE, 30), bars(FEB_01, 30)],
    )?;
    let outcome = lake.ingest(&dir)?;
    assert_eq!(
        (
            outcome.rows_added,
            outcome.rows_already_present,
            outcome.files
        ),
        (60, 0, 2)
    );
    assert_eq!((outcome.generation, outcome.already_applied), (1, false));
    assert!(!dir.exists(), "the staging job is removed on completion");
    let parts = part_files(&lake.lake)?;
    assert_eq!(
        parts,
        vec![
            "binance_um/BTC/bars_1m/year=2024/month=01/part-000001-0000.parquet",
            "binance_um/BTC/bars_1m/year=2024/month=02/part-000001-0001.parquet",
        ]
    );
    let loaded = load_lake_manifest(&lake.manifest_path(), Venue::BinanceUm)?;
    let manifest = &loaded.manifest;
    assert_eq!(manifest.previous_sha256, None);
    assert_eq!(manifest.writer, "crypto-runtime lake ingest 0.1.0");
    assert_eq!(manifest.seal.content_hash, outcome.seal_content_hash);
    let series = &manifest.series[0];
    assert_eq!(
        (series.rows, series.day_count, series.files.len()),
        (60, 2, 2)
    );
    assert_eq!(series.min_open_time_us, Some(FEB_01 - 30 * MINUTE));
    assert_eq!(series.max_open_time_us, Some(FEB_01 + 29 * MINUTE));
    assert_eq!((series.publish_lag_us, series.jobs.len()), (LAG, 1));
    assert_eq!(series.sources[0].job_id, job.id());

    let schema = load_lake_schema(LakeStream::Bars1m)?;
    let entry = &series.files[0];
    let builder = ParquetRecordBatchReaderBuilder::try_new(File::open(resolve_lake_path(
        &lake.lake,
        &entry.path,
    ))?)?;
    let metadata = builder.metadata();
    assert_eq!(metadata.num_row_groups(), 1);
    for column in metadata.row_group(0).columns() {
        assert!(matches!(column.compression(), Compression::ZSTD(_)));
    }
    let kv: Vec<(String, Option<String>)> = metadata
        .file_metadata()
        .key_value_metadata()
        .ok_or("key-value metadata")?
        .iter()
        .map(|kv| (kv.key.clone(), kv.value.clone()))
        .collect();
    for (key, value) in [
        ("lake_schema", "crypto.v3.lake.bar_ohlcv.v1"),
        ("lake_schema_sha256", schema.sha256.as_str()),
        ("content_hash", entry.content_hash.as_str()),
        ("retention_class", "ROLLUP_PERMANENT"),
    ] {
        assert!(
            kv.contains(&(key.to_string(), Some(value.to_string()))),
            "{key}"
        );
    }
    let report = verify_lake_manifest(&lake.manifest_path())?;
    assert!(report.is_pass(), "{:?}", report.failures);
    assert_eq!(report.computed_seal, Some(outcome.seal_content_hash));
    assert!(report.orphans.is_empty());
    Ok(())
}

#[test]
fn job_and_manifest_have_exactly_the_contract_fields() -> TestResult {
    let lake = Lake::new()?;
    let dir =
        Job::bars(Symbol::ETH, "ETHUSDT-1m-2024-01").stage(&lake.lake, &[bars(JAN_31, 10)])?;
    let job = serde_json::to_value(&load_staging_job(&dir)?.job)?;
    let job_schema = read_json(&domain_schema_path("staging_job.v1.json"))?;
    assert_keys(&job, &job_schema, "job")?;
    assert_keys(
        &job["window"],
        &job_schema["properties"]["window"],
        "window",
    )?;
    assert_keys(
        &job["sources"][0],
        &job_schema["properties"]["sources"]["items"],
        "source",
    )?;
    assert_keys(
        &job["files"][0],
        &job_schema["properties"]["files"]["items"],
        "file",
    )?;

    lake.ingest(&dir)?;
    let manifest = read_json(&lake.manifest_path())?;
    let schema = read_json(&domain_schema_path("manifest.v1.json"))?;
    let series = &schema["properties"]["series"]["items"];
    assert_keys(&manifest, &schema, "manifest")?;
    assert_keys(&manifest["seal"], &schema["properties"]["seal"], "seal")?;
    assert_keys(&manifest["series"][0], series, "series")?;
    for (field, label) in [
        ("files", "file entry"),
        ("sources", "source entry"),
        ("jobs", "job entry"),
    ] {
        assert_keys(
            &manifest["series"][0][field][0],
            &series["properties"][field]["items"],
            label,
        )?;
    }
    Ok(())
}

#[test]
fn reingesting_an_applied_job_is_a_no_op() -> TestResult {
    let lake = Lake::new()?;
    let job = Job::bars(Symbol::BTC, "a");
    let first = lake.ingest(&job.stage(&lake.lake, &[bars(JAN_31, 90)])?)?;
    let before = snapshot(&lake.lake)?;
    let dir = job.stage(&lake.lake, &[bars(JAN_31, 90)])?;
    let again = lake.ingest_with(&dir, &PLENTY, NOW + 1)?;
    assert!(again.already_applied);
    assert_eq!(
        (again.rows_added, again.files, again.generation),
        (first.rows_added, first.files, first.generation)
    );
    assert_eq!(again.seal_content_hash, first.seal_content_hash);
    assert!(!dir.exists());
    assert_eq!(
        snapshot(&lake.lake)?,
        before,
        "the lake is unchanged byte for byte"
    );
    Ok(())
}

#[test]
fn overlapping_jobs_count_rows_already_present() -> TestResult {
    let lake = Lake::new()?;
    lake.ingest(&Job::bars(Symbol::BTC, "a").stage(&lake.lake, &[bars(JAN_31, 100)])?)?;
    let second = lake.ingest(
        &Job::bars(Symbol::BTC, "b").stage(&lake.lake, &[bars(JAN_31 + 50 * MINUTE, 100)])?,
    )?;
    assert_eq!(
        (
            second.rows_added,
            second.rows_already_present,
            second.files,
            second.generation
        ),
        (50, 50, 1, 2)
    );
    let after_second = load_lake_manifest(&lake.manifest_path(), Venue::BinanceUm)?;
    let series = &after_second.manifest.series[0];
    assert_eq!(
        (series.rows, series.files.len(), series.jobs.len()),
        (150, 2, 2)
    );
    assert!(series.sources[0].uri < series.sources[1].uri);
    assert!(verify_lake_manifest(&lake.manifest_path())?.is_pass());

    let third = lake.ingest(
        &Job::bars(Symbol::BTC, "c").stage(&lake.lake, &[bars(JAN_31 + 10 * MINUTE, 20)])?,
    )?;
    assert_eq!(
        (
            third.rows_added,
            third.rows_already_present,
            third.files,
            third.generation
        ),
        (0, 20, 0, 3)
    );
    let after_third = load_lake_manifest(&lake.manifest_path(), Venue::BinanceUm)?;
    assert_eq!(
        after_third.manifest.previous_sha256,
        Some(after_second.sha256)
    );
    assert_eq!(
        after_third.manifest.series[0].content_root,
        after_second.manifest.series[0].content_root
    );
    assert_eq!(third.seal_content_hash, second.seal_content_hash);
    Ok(())
}

#[test]
fn same_key_with_other_values_refuses_the_whole_job() -> TestResult {
    let lake = Lake::new()?;
    lake.ingest(&Job::bars(Symbol::BTC, "a").stage(&lake.lake, &[bars(JAN_31, 100)])?)?;
    let manifest_before = fs::read(lake.manifest_path())?;
    let parts_before = part_files(&lake.lake)?;
    let mut rows = bars(JAN_31 + 90 * MINUTE, 20);
    rows[5].close_e8 += 1;
    let dir = Job::bars(Symbol::BTC, "c").stage(&lake.lake, &[rows])?;
    let result = lake.ingest(&dir);
    assert!(
        matches!(result, Err(LakeError::KeyConflict { open_time_us, revision: 0, .. }) if open_time_us == JAN_31 + 95 * MINUTE),
        "{result:?}"
    );
    assert_eq!(fs::read(lake.manifest_path())?, manifest_before);
    assert_eq!(part_files(&lake.lake)?, parts_before);
    assert!(dir.join("job.json").exists() && !dir.join(".inflight").exists());

    // A correction (higher revision) has no staging path: historical staging is revision 0 only.
    let mut correction = bar(JAN_31 + 95 * MINUTE, 1);
    correction.close_e8 += 1;
    let refused = lake.ingest(&Job::bars(Symbol::BTC, "d").stage(&lake.lake, &[vec![correction]])?);
    assert!(
        matches!(
            refused,
            Err(LakeError::RowRule {
                rule: RowRule::RevisionZero,
                row: 0,
                ..
            })
        ),
        "{refused:?}"
    );
    assert_eq!(fs::read(lake.manifest_path())?, manifest_before);
    Ok(())
}

#[test]
fn a_series_keeps_one_publish_lag() -> TestResult {
    let lake = Lake::new()?;
    lake.ingest(&Job::bars(Symbol::BTC, "a").stage(&lake.lake, &[bars(JAN_31, 10)])?)?;
    let later = Job {
        publish_lag_us: LAG + 1,
        ..Job::bars(Symbol::BTC, "b")
    };
    let mut rows = bars(JAN_31 + 10 * MINUTE, 10);
    for row in &mut rows {
        row.available_at_us += 1;
    }
    let result = lake.ingest(&later.stage(&lake.lake, &[rows])?);
    assert!(
        matches!(result, Err(LakeError::SeriesContract { .. })),
        "{result:?}"
    );
    Ok(())
}

#[test]
fn storage_budget_preflight_refuses_before_any_write() -> TestResult {
    let lake = Lake::new()?;
    let dir = Job::bars(Symbol::BTC, "a").stage(&lake.lake, &[bars(JAN_31, 100)])?;
    let result = lake.ingest_with(&dir, &FixedFreeSpace(10 * GB - 1), NOW);
    assert!(
        matches!(result, Err(LakeError::Retention(RetentionError::InsufficientSpace { available, required, .. }))
            if available == 10 * GB - 1 && required == 10 * GB),
        "{result:?}"
    );
    assert!(
        !lake.lake.join(".writer.lock").exists(),
        "refused before the lock"
    );
    assert!(!lake.manifest_path().exists() && dir.join("job.json").exists());

    // Above min_free the planned write (the staged bytes) × write_multiplier decides.
    let staged: u64 = fs::read_dir(&dir)?
        .map(|entry| Ok(entry?.metadata()?.len()))
        .collect::<AnyResult<Vec<u64>>>()?
        .into_iter()
        .sum::<u64>()
        - fs::metadata(dir.join("job.json"))?.len();
    let need = (staged * 1500).div_ceil(1000);
    let request = IngestRequest {
        lake_root: lake.lake.clone(),
        job_dir: dir.clone(),
        preflight: Preflight {
            min_free: ByteSize(0),
            write_multiplier: DecimalMilli(1500),
        },
        zone_cap: test_zone_cap(),
    };
    let short = execute_lake_ingest(&request, &FixedFreeSpace(need - 1), NOW);
    assert!(
        matches!(short, Err(LakeError::Retention(RetentionError::InsufficientSpace { required, .. })) if required == need),
        "{short:?}"
    );
    execute_lake_ingest(&request, &FixedFreeSpace(need), NOW)?;
    Ok(())
}

#[test]
fn a_held_writer_lock_refuses_without_waiting() -> TestResult {
    let lake = Lake::new()?;
    let dir = Job::bars(Symbol::BTC, "a").stage(&lake.lake, &[bars(JAN_31, 10)])?;
    let holder = File::create(lake.lake.join(".writer.lock"))?;
    holder.try_lock()?;
    let result = lake.ingest(&dir);
    assert!(
        matches!(
            result,
            Err(LakeError::Retention(RetentionError::WriterBusy { .. }))
        ),
        "{result:?}"
    );
    drop(holder);
    lake.ingest(&dir)?;
    Ok(())
}

/// Job A (January only) then job B (Jan 31 → Feb 1, two parts) at fixed clocks.
fn ingest_reference(lake: &Lake) -> TestResult {
    lake.ingest_with(&stage_a(lake)?, &PLENTY, NOW)?;
    lake.ingest_with(&stage_b(lake)?, &PLENTY, NOW + 1)?;
    Ok(())
}

fn stage_a(lake: &Lake) -> AnyResult<std::path::PathBuf> {
    Job::bars(Symbol::BTC, "a").stage(&lake.lake, &[bars(JAN_31, 100)])
}

fn stage_b(lake: &Lake) -> AnyResult<std::path::PathBuf> {
    Job::bars(Symbol::BTC, "b").stage(&lake.lake, &[bars(JAN_31 + 1_400 * MINUTE, 100)])
}

#[test]
fn a_crash_at_any_step_converges_on_rerun() -> TestResult {
    let reference = Lake::new()?;
    ingest_reference(&reference)?;
    let expected = snapshot(&reference.lake)?;

    // (1) parts renamed into the tree, manifest not swapped, a torn in-flight file left behind;
    // (2) nothing renamed yet; (3) manifest swapped, staging directory not removed yet.
    for crash_point in 1..=3 {
        let lake = Lake::new()?;
        lake.ingest_with(&stage_a(&lake)?, &PLENTY, NOW)?;
        let manifest_a = fs::read(lake.manifest_path())?;
        let parts_a = part_files(&lake.lake)?;
        let b_dir = stage_b(&lake)?;
        let saved = lake.root.join("saved-b");
        copy_dir(&b_dir, &saved)?;
        lake.ingest_with(&b_dir, &PLENTY, NOW + 1)?;
        copy_dir(&saved, &b_dir)?;
        if crash_point <= 2 {
            fs::write(lake.manifest_path(), &manifest_a)?;
            fs::create_dir_all(b_dir.join(".inflight"))?;
            fs::write(
                b_dir.join(".inflight").join("part-000002-0000.parquet"),
                b"torn",
            )?;
        }
        if crash_point == 2 {
            for part in part_files(&lake.lake)?
                .iter()
                .filter(|p| !parts_a.contains(p))
            {
                fs::remove_file(resolve_lake_path(&lake.lake, part))?;
            }
        }
        let rerun = lake.ingest_with(&b_dir, &PLENTY, NOW + 1)?;
        assert_eq!(
            rerun.already_applied,
            crash_point == 3,
            "crash point {crash_point}"
        );
        assert_eq!(snapshot(&lake.lake)?, expected, "crash point {crash_point}");
    }
    Ok(())
}

#[test]
fn an_unlisted_part_with_other_bytes_refuses_the_write() -> TestResult {
    let lake = Lake::new()?;
    lake.ingest(&stage_a(&lake)?)?;
    let manifest_before = fs::read(lake.manifest_path())?;
    let relative = "binance_um/BTC/bars_1m/year=2024/month=01/part-000002-0000.parquet";
    let blocker = resolve_lake_path(&lake.lake, relative);
    fs::write(&blocker, b"not lake data")?;
    let b_dir = stage_b(&lake)?;
    let result = lake.ingest(&b_dir);
    assert!(
        matches!(result, Err(LakeError::UnlistedDestination { .. })),
        "{result:?}"
    );
    assert_eq!(fs::read(lake.manifest_path())?, manifest_before);
    assert_eq!(fs::read(&blocker)?, b"not lake data");
    assert!(b_dir.join("job.json").exists() && !b_dir.join(".inflight").exists());
    assert!(
        !resolve_lake_path(
            &lake.lake,
            "binance_um/BTC/bars_1m/year=2024/month=02/part-000002-0001.parquet"
        )
        .exists()
    );
    let report = verify_lake_manifest(&lake.manifest_path())?;
    assert!(report.is_pass(), "{:?}", report.failures);
    assert_eq!(report.orphans, vec![relative.to_string()]);
    Ok(())
}
