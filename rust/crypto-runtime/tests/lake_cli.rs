//! `lake ingest|verify` (ARCHITECTURE.md §3-2 rows f·g · §3-7, C20-02 · C20-12): the storage
//! policy gates of `lake ingest` (the real `config/v3/storage_policy.toml` is a read-only input),
//! the one-line results, and the binary's exit codes 0 / 1 / 2. Every lake byte lives in a TempDir.
use std::error::Error;
use std::fs::{self, File};
use std::io;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use arrow::ipc::writer::StreamWriter;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_runtime::error::StorageCommandError;
use crypto_runtime::lake::{LakeIngestCommand, build_ingest_line, execute_lake_ingest_command};
use crypto_store::lake::{
    BarRow, LakeError, LakeRow, LakeStream, StagedFileReader, compute_staging_job_id,
    load_lake_schema,
};
use crypto_store::retention::{FreeSpaceProbe, RetentionError};
use serde_json::{Value, json};
use tempfile::TempDir;

type TestResult = Result<(), Box<dyn Error>>;

const MINUTE: i64 = 60_000_000;
/// 2024-02-01T00:00:00Z.
const FEB_01: i64 = 1_706_745_600_000_000;
const LAG: i64 = 2_000_000;
const NOW: i64 = 1_790_000_000_000_000;
const GB: u64 = 1 << 30;

struct FixedFreeSpace(u64);

impl FreeSpaceProbe for FixedFreeSpace {
    fn read_available_bytes(&self, _path: &Path) -> io::Result<u64> {
        Ok(self.0)
    }
}

fn policy_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("config")
        .join("v3")
        .join("storage_policy.toml")
}

fn bar(open_time_us: i64) -> BarRow {
    let base = 4_200_000_000_000;
    BarRow {
        open_time_us,
        revision: 0,
        available_at_us: open_time_us + MINUTE + LAG,
        open_e8: base,
        high_e8: base + 50_000_000,
        low_e8: base - 50_000_000,
        close_e8: base + 10_000_000,
        volume_e8: 12_345_678_900,
        quote_volume_e8: None,
        trade_count: Some(10),
        taker_buy_volume_e8: None,
        taker_buy_quote_volume_e8: None,
    }
}

/// A 30-row BTC bars staging job under `lake/_staging/<job_id>` (sha256 via the public reader).
fn stage_job(lake: &Path) -> Result<PathBuf, Box<dyn Error>> {
    let schema = load_lake_schema(LakeStream::Bars1m)?;
    let source = "ab".repeat(32);
    let job_id = compute_staging_job_id(
        Venue::BinanceUm,
        Symbol::BTC,
        LakeStream::Bars1m,
        &[source.as_str()],
    );
    let dir = lake.join("_staging").join(&job_id);
    fs::create_dir_all(&dir)?;
    let rows: Vec<BarRow> = (0..30).map(|i| bar(FEB_01 + i * MINUTE)).collect();
    let path = dir.join("part-000000.arrows");
    let mut writer = StreamWriter::try_new(File::create(&path)?, &schema.arrow_schema)?;
    writer.write(&BarRow::build_batch(&rows, &schema.arrow_schema)?)?;
    writer.finish()?;
    let mut reader = StagedFileReader::<BarRow>::open(&path, &schema)?;
    while reader.read_next()?.is_some() {}
    let (sha256, bytes) = reader.finish()?;
    let job = json!({
        "schema": "crypto.v3.lake.staging_job.v1", "job_id": job_id, "created_at_us": NOW,
        "producer": "crypto-runtime lake_cli test", "venue": "binance_um", "symbol": "BTC",
        "stream": "bars_1m", "lake_schema": "crypto.v3.lake.bar_ohlcv.v1",
        "lake_schema_sha256": schema.sha256, "source_time_unit": "MILLIS",
        "label_semantics": "START", "empty_interval_semantics": "GAP", "publish_lag_us": LAG,
        "publish_lag_evidence": "test", "window": {"t0_us": FEB_01, "t1_us": FEB_01 + 30 * MINUTE},
        "sources": [{"uri": "https://data.binance.vision/data/x.zip", "sha256": source, "bytes": 1,
                     "source_revision": "CHECKSUM x", "retrieved_at_us": NOW}],
        "files": [{"path": "part-000000.arrows", "rows": 30, "bytes": bytes, "sha256": sha256,
                   "min_open_time_us": FEB_01, "max_open_time_us": FEB_01 + 29 * MINUTE}],
    });
    fs::write(dir.join("job.json"), serde_json::to_vec_pretty(&job)?)?;
    Ok(dir)
}

fn run(args: &[&str]) -> io::Result<Output> {
    Command::new(env!("CARGO_BIN_EXE_crypto-runtime"))
        .args(args)
        .output()
}

fn text(path: &Path) -> Result<&str, Box<dyn Error>> {
    Ok(path.to_str().ok_or("path is not UTF-8")?)
}

#[test]
fn lake_ingest_command_checks_the_policy_rows_then_ingests() -> TestResult {
    let temp = TempDir::new()?;
    let root = temp.path().to_path_buf();
    let lake = root.join("data").join("lake");
    let command = LakeIngestCommand {
        job_dir: stage_job(&lake)?,
        lake_root: lake.clone(),
        policy_path: policy_path(),
        repo_root: root.clone(),
    };
    let plenty = FixedFreeSpace(500 * GB);
    let outside_lake = LakeIngestCommand {
        lake_root: root.join("elsewhere"),
        ..command.clone()
    };
    let result = execute_lake_ingest_command(&outside_lake, &plenty, NOW);
    assert!(
        matches!(&result, Err(StorageCommandError::SourceOutsideStore { store, .. }) if store == "f"),
        "{result:?}"
    );
    let outside_staging = LakeIngestCommand {
        job_dir: root.join("data").join("archive").join("x"),
        ..command.clone()
    };
    let result = execute_lake_ingest_command(&outside_staging, &plenty, NOW);
    assert!(
        matches!(&result, Err(StorageCommandError::SourceOutsideStore { store, .. }) if store == "g"),
        "{result:?}"
    );
    let short = execute_lake_ingest_command(&command, &FixedFreeSpace(GB), NOW);
    assert!(
        matches!(&short, Err(StorageCommandError::Lake(LakeError::Retention(RetentionError::InsufficientSpace { required, .. }))) if *required == 10 * GB),
        "the policy [preflight] min_free applies: {short:?}"
    );
    let outcome = execute_lake_ingest_command(&command, &plenty, NOW)?;
    let line = build_ingest_line(&outcome);
    let expected = format!(
        "lake ingest job={} venue=binance_um symbol=BTC stream=bars_1m rows_added=30 rows_already_present=0 files=1 generation=1 outcome=ingested seal content_hash={}",
        outcome.job_id, outcome.seal_content_hash
    );
    assert_eq!(line, expected);
    assert_eq!(outcome.seal_content_hash.len(), 64);
    Ok(())
}

#[test]
fn lake_binary_lines_json_and_exit_codes() -> TestResult {
    let temp = TempDir::new()?;
    let root = temp.path().to_path_buf();
    let lake = root.join("data").join("lake");
    let command = LakeIngestCommand {
        job_dir: stage_job(&lake)?,
        lake_root: lake.clone(),
        policy_path: policy_path(),
        repo_root: root.clone(),
    };
    let outcome = execute_lake_ingest_command(&command, &FixedFreeSpace(500 * GB), NOW)?;
    let manifest = lake.join("_manifests").join("binance_um.json");

    let pass = run(&["lake", "verify", "--manifest", text(&manifest)?])?;
    assert_eq!(pass.status.code(), Some(0), "{pass:?}");
    let expected = format!(
        "lake verify venue=binance_um generation=1 series=1 files=1 rows=30 orphans=0 integrity=PASS seal content_hash={}\n",
        outcome.seal_content_hash
    );
    assert_eq!(String::from_utf8(pass.stdout.clone())?, expected);
    let again = run(&["lake", "verify", "--manifest", text(&manifest)?])?;
    assert_eq!(again.stdout, pass.stdout, "two runs print the same seal");

    let json = run(&["lake", "verify", "--manifest", text(&manifest)?, "--json"])?;
    assert_eq!(json.status.code(), Some(0));
    let document: Value = serde_json::from_slice(&json.stdout)?;
    assert_eq!(document["integrity"], json!("PASS"));
    assert_eq!(
        document["seal"]["computed"],
        json!(outcome.seal_content_hash)
    );

    let part = lake
        .join("binance_um")
        .join("BTC")
        .join("bars_1m")
        .join("year=2024")
        .join("month=02")
        .join("part-000001-0000.parquet");
    let mut bytes = fs::read(&part)?;
    let middle = bytes.len() / 2;
    bytes[middle] ^= 0x5a;
    fs::write(&part, &bytes)?;
    let fail = run(&["lake", "verify", "--manifest", text(&manifest)?])?;
    assert_eq!(fail.status.code(), Some(1), "{fail:?}");
    assert!(String::from_utf8(fail.stdout)?.contains(" integrity=FAIL "));

    let missing = lake.join("_manifests").join("kraken.json");
    assert_eq!(
        run(&["lake", "verify", "--manifest", text(&missing)?])?
            .status
            .code(),
        Some(2)
    );
    let absent_job = lake
        .join("_staging")
        .join("binance_um-BTC-bars_1m-0000000000000000");
    let refused = run(&[
        "lake",
        "ingest",
        "--job",
        text(&absent_job)?,
        "--lake-root",
        text(&lake)?,
        "--policy",
        text(&policy_path())?,
        "--root",
        text(&root)?,
    ])?;
    assert_eq!(refused.status.code(), Some(2), "{refused:?}");
    Ok(())
}
