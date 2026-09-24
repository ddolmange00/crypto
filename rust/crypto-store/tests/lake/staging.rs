//! Staging job refusals (staging_job.v1.json fields, source uris, the directory listing, the IPC
//! stream framing): every refused job leaves no manifest, no part file and no in-flight directory,
//! and keeps its staging directory.
use std::fs::{self, File};
use std::path::{Path, PathBuf};

use arrow::ipc::writer::FileWriter;
use crypto_domain::symbol::Symbol;
use crypto_store::lake::{BarRow, LakeError, LakeRow, LakeStream, load_lake_schema};
use serde_json::{Value, json};

use crate::fixture::{
    AnyResult, FEB_01, Job, Lake, MINUTE, TestResult, bars, edit_job_json, part_files,
    refresh_file_record,
};

pub const SOURCE: &str = "BTCUSDT-1m-2024-01";

/// Two staged files around the 2024-02-01 month boundary (30 rows each).
pub fn stage_default(lake: &Lake) -> AnyResult<PathBuf> {
    Job::bars(Symbol::BTC, SOURCE).stage(
        &lake.lake,
        &[bars(FEB_01 - 30 * MINUTE, 30), bars(FEB_01, 30)],
    )
}

/// The ingest is refused with an error `accept` recognizes, and nothing was published.
pub fn assert_refused(
    lake: &Lake,
    dir: &Path,
    label: &str,
    accept: impl Fn(&LakeError) -> bool,
) -> TestResult {
    let result = lake.ingest(dir);
    match &result {
        Err(error) if accept(error) => {}
        other => return Err(format!("{label}: unexpected {other:?}").into()),
    }
    assert!(!lake.manifest_path().exists(), "{label}: manifest written");
    assert!(
        part_files(&lake.lake)?.is_empty(),
        "{label}: part file written"
    );
    assert!(
        !dir.join(".inflight").exists(),
        "{label}: in-flight leftovers"
    );
    Ok(())
}

pub fn is_job_field(error: &LakeError, wanted: &str) -> bool {
    matches!(error, LakeError::JobInvalid { field, .. } if field == wanted)
}

fn is_file_mismatch(error: &LakeError, wanted: &str) -> bool {
    matches!(error, LakeError::StagedFileMismatch { field, .. } if field == wanted)
}

/// (label, edit of job.json, refused field — `=<field>` for a staged-file mismatch).
type JobEdit = (&'static str, fn(&mut Value), &'static str);

#[test]
fn job_json_field_refusals() -> TestResult {
    let cases: [JobEdit; 21] = [
        (
            "file sha256",
            |v| v["files"][0]["sha256"] = json!("0".repeat(64)),
            "=sha256",
        ),
        (
            "file bytes",
            |v| v["files"][0]["bytes"] = json!(1),
            "=bytes",
        ),
        ("file rows", |v| v["files"][0]["rows"] = json!(29), "=rows"),
        (
            "min open",
            |v| v["files"][1]["min_open_time_us"] = json!(FEB_01 - 1),
            "=min_open_time_us",
        ),
        (
            "max open",
            |v| v["files"][1]["max_open_time_us"] = json!(FEB_01 + MINUTE),
            "=max_open_time_us",
        ),
        (
            "job_id",
            |v| v["job_id"] = json!("binance_um-BTC-bars_1m-0000000000000000"),
            "job_id",
        ),
        (
            "schema",
            |v| v["schema"] = json!("crypto.v3.lake.staging_job.v2"),
            "schema",
        ),
        (
            "schema sha",
            |v| v["lake_schema_sha256"] = json!("0".repeat(64)),
            "lake_schema_sha256",
        ),
        (
            "schema id",
            |v| v["lake_schema"] = json!("crypto.v3.lake.mark_ohlc.v1"),
            "lake_schema_sha256",
        ),
        ("unknown key", |v| v["extra"] = json!(1), "job.json"),
        (
            "missing key",
            |v| {
                if let Some(object) = v.as_object_mut() {
                    object.remove("window");
                }
            },
            "job.json",
        ),
        (
            "non-core symbol",
            |v| v["symbol"] = json!("DOGE"),
            "job.json",
        ),
        (
            "unit",
            |v| v["source_time_unit"] = json!("NANOS"),
            "job.json",
        ),
        (
            "float lag",
            |v| v["publish_lag_us"] = json!(2_000_000.0),
            "job.json",
        ),
        (
            "label",
            |v| v["label_semantics"] = json!("END"),
            "label_semantics",
        ),
        (
            "empty interval",
            |v| v["empty_interval_semantics"] = json!("NO_TRADE"),
            "empty_interval_semantics",
        ),
        (
            "negative lag",
            |v| v["publish_lag_us"] = json!(-1),
            "publish_lag_us",
        ),
        (
            "blank evidence",
            |v| v["publish_lag_evidence"] = json!("  "),
            "publish_lag_us",
        ),
        (
            "empty window",
            |v| v["window"]["t1_us"] = v["window"]["t0_us"].clone(),
            "window",
        ),
        (
            "overlapping files",
            |v| v["files"][1]["min_open_time_us"] = json!(FEB_01 - MINUTE),
            "files",
        ),
        (
            "file name",
            |v| v["files"][0]["path"] = json!("data.arrows"),
            "files.path",
        ),
    ];
    for (label, edit, field) in cases {
        let lake = Lake::new()?;
        let dir = stage_default(&lake)?;
        edit_job_json(&dir, edit)?;
        let accept = |error: &LakeError| match field.strip_prefix('=') {
            Some(file_field) => is_file_mismatch(error, file_field),
            None => is_job_field(error, field),
        };
        assert_refused(&lake, &dir, label, accept)?;
    }
    Ok(())
}

#[test]
fn source_uri_must_be_a_public_archive_object_or_a_relative_path() -> TestResult {
    for uri in [
        "https://example.com/BTCUSDT-1m-2024-01.zip",
        "https://data.binance.vision/data/x.zip?x=1",
        "https://data.binance.vision/data/x.zip#part",
        "https://data.binance.vision/",
        "http://data.binance.vision/data/x.zip",
        "../secret/x.zip",
        "C:/data/x.zip",
        "/abs/x.zip",
        "data\\replay\\x.zip",
        "research/lab/Kraken_OHLCVT.zip!../x.csv",
    ] {
        let lake = Lake::new()?;
        let dir = stage_default(&lake)?;
        edit_job_json(&dir, |v| v["sources"][0]["uri"] = json!(uri))?;
        assert_refused(&lake, &dir, uri, |e| is_job_field(e, "sources.uri"))?;
    }
    for uri in [
        "https://data.binance.vision/data/futures/um/monthly/klines/BTCUSDT/1m/x.zip",
        "data/replay/datasets/btc.csv",
        "research/lab/Kraken_OHLCVT.zip!XBTUSD_1.csv",
    ] {
        crypto_store::lake::validate_source_uri(uri)?;
    }
    Ok(())
}

#[test]
fn unregistered_stream_in_job_is_refused() -> TestResult {
    let lake = Lake::new()?;
    let dir = stage_default(&lake)?;
    edit_job_json(&dir, |v| v["stream"] = json!("funding_1m"))?;
    assert_refused(
        &lake,
        &dir,
        "stream",
        |e| matches!(e, LakeError::UnregisteredStream { name } if name == "funding_1m"),
    )
}

#[test]
fn directory_must_hold_exactly_the_job() -> TestResult {
    let lake = Lake::new()?;
    let dir = stage_default(&lake)?;
    fs::write(dir.join("notes.txt"), b"x")?;
    assert_refused(&lake, &dir, "extra entry", |e| is_job_field(e, "directory"))?;

    let lake = Lake::new()?;
    let dir = stage_default(&lake)?;
    fs::remove_file(dir.join("part-000001.arrows"))?;
    assert_refused(&lake, &dir, "missing file", |e| is_job_field(e, "files"))?;

    let lake = Lake::new()?;
    let dir = stage_default(&lake)?;
    fs::remove_file(dir.join("job.json"))?;
    assert_refused(&lake, &dir, "no job.json", |e| {
        matches!(e, LakeError::Io { .. })
    })?;

    let lake = Lake::new()?;
    let dir = stage_default(&lake)?;
    let renamed = dir.with_file_name("binance_um-BTC-bars_1m-ffffffffffffffff");
    fs::rename(&dir, &renamed)?;
    assert_refused(&lake, &renamed, "dir name", |e| is_job_field(e, "job_id"))?;

    let lake = Lake::new()?;
    let dir = stage_default(&lake)?;
    let outside = lake
        .lake
        .join("elsewhere")
        .join(Job::bars(Symbol::BTC, SOURCE).id());
    fs::create_dir_all(outside.parent().ok_or("parent")?)?;
    fs::rename(&dir, &outside)?;
    assert_refused(&lake, &outside, "outside _staging", |e| {
        is_job_field(e, "--job")
    })
}

#[test]
fn stream_framing_must_end_with_its_marker() -> TestResult {
    let lake = Lake::new()?;
    let dir = stage_default(&lake)?;
    let file = dir.join("part-000000.arrows");
    let mut bytes = fs::read(&file)?;
    bytes.extend_from_slice(&[0xff, 0xff, 0xff, 0xff, 0, 0, 0, 0]);
    fs::write(&file, &bytes)?;
    refresh_file_record(&dir, 0)?;
    assert_refused(&lake, &dir, "trailing bytes", |e| {
        is_file_mismatch(e, "end-of-stream marker")
    })?;

    let lake = Lake::new()?;
    let dir = stage_default(&lake)?;
    let file = dir.join("part-000000.arrows");
    let bytes = fs::read(&file)?;
    fs::write(&file, &bytes[..bytes.len() - 8])?;
    refresh_file_record(&dir, 0)?;
    assert_refused(&lake, &dir, "truncated", |e| {
        is_file_mismatch(e, "end-of-stream marker")
    })?;

    // The Arrow IPC file format (Feather v2) is not the stream format the contract names.
    let lake = Lake::new()?;
    let dir = stage_default(&lake)?;
    let schema = load_lake_schema(LakeStream::Bars1m)?;
    let batch = BarRow::build_batch(&bars(FEB_01 - 30 * MINUTE, 30), &schema.arrow_schema)?;
    let mut writer = FileWriter::try_new(
        File::create(dir.join("part-000000.arrows"))?,
        &schema.arrow_schema,
    )?;
    writer.write(&batch)?;
    writer.finish()?;
    refresh_file_record(&dir, 0)?;
    assert_refused(&lake, &dir, "file format", |e| {
        matches!(e, LakeError::Arrow { .. })
    })
}
