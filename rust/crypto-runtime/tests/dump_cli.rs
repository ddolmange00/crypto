//! `bars dump` · `map dump` (PLAN I23 C30-04~09 exports, `crypto_runtime::dump`): the JSONL line
//! contracts, an error line (never a silent skip) for a FINAL_LOCK window refused by the real
//! holdout ledger (read-only input), and the exit codes 1 / 2 — on a tiny BTC lake in a TempDir:
//! 2019-12-31 22:00 … 2020-01-01 02:59 with 01:30 missing (GAP), the first two hours inside
//! FINAL_LOCK HF1-KRAKEN [2018-01-01, 2020-01-01).
use std::error::Error;
use std::fs::{self, File};
use std::io;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use arrow::ipc::writer::StreamWriter;
use crypto_domain::num::Px;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_runtime::lake::{LakeIngestCommand, execute_lake_ingest_command};
use crypto_runtime::replay::manifest::compute_config_hash;
use crypto_store::lake::{
    BarRow, LakeRow, LakeStream, StagedFileReader, compute_staging_job_id, load_lake_schema,
};
use crypto_store::retention::FreeSpaceProbe;
use serde_json::{Value, json};
use tempfile::TempDir;

type TestResult = Result<(), Box<dyn Error>>;

const MINUTE: i64 = 60_000_000;
const HOUR: i64 = 60 * MINUTE;
/// 2020-01-01T00:00:00Z.
const JAN_01: i64 = 1_577_836_800_000_000;
/// First staged minute, 2019-12-31T22:00:00Z.
const T0: i64 = JAN_01 - 2 * HOUR;
const ROWS: i64 = 300;
/// 2020-01-01T01:30 is never staged.
const MISSING: i64 = 210;
const LAG: i64 = 250_000;
const NOW: i64 = 1_790_000_000_000_000;
const GB: u64 = 1 << 30;
const BASE: i64 = 7_000_000_000_000;
const VOLUME: i128 = 1_000_000_000;

struct FixedFreeSpace(u64);

impl FreeSpaceProbe for FixedFreeSpace {
    fn read_available_bytes(&self, _path: &Path) -> io::Result<u64> {
        Ok(self.0)
    }
}

fn repo_file(parts: &[&str]) -> PathBuf {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..");
    parts.iter().fold(root, |path, part| path.join(part))
}

/// Minute `index` after `T0`: open `BASE + index · 0.01`, close +0.005, high +0.015, low −0.01.
fn bar(index: i64) -> BarRow {
    let open_time_us = T0 + index * MINUTE;
    let open = BASE + index * 1_000_000;
    BarRow {
        open_time_us,
        revision: 0,
        available_at_us: open_time_us + MINUTE + LAG,
        open_e8: open,
        high_e8: open + 1_500_000,
        low_e8: open - 1_000_000,
        close_e8: open + 500_000,
        volume_e8: VOLUME,
        quote_volume_e8: None,
        trade_count: Some(10),
        taker_buy_volume_e8: None,
        taker_buy_quote_volume_e8: None,
    }
}

/// Stages and ingests the BTC bars_1m job into `<root>/data/lake`.
fn build_lake(root: &Path) -> Result<PathBuf, Box<dyn Error>> {
    let lake = root.join("data").join("lake");
    let schema = load_lake_schema(LakeStream::Bars1m)?;
    let source = "cd".repeat(32);
    let venue = Venue::BinanceUm;
    let job_id = compute_staging_job_id(venue, Symbol::BTC, LakeStream::Bars1m, &[source.as_str()]);
    let dir = lake.join("_staging").join(&job_id);
    fs::create_dir_all(&dir)?;
    let rows: Vec<BarRow> = (0..ROWS).filter(|i| *i != MISSING).map(bar).collect();
    let path = dir.join("part-000000.arrows");
    let mut writer = StreamWriter::try_new(File::create(&path)?, &schema.arrow_schema)?;
    writer.write(&BarRow::build_batch(&rows, &schema.arrow_schema)?)?;
    writer.finish()?;
    let mut reader = StagedFileReader::<BarRow>::open(&path, &schema)?;
    while reader.read_next()?.is_some() {}
    let (sha256, bytes) = reader.finish()?;
    let job = json!({
        "schema": "crypto.v3.lake.staging_job.v1", "job_id": job_id, "created_at_us": NOW,
        "producer": "crypto-runtime dump_cli test", "venue": "binance_um", "symbol": "BTC",
        "stream": "bars_1m", "lake_schema": "crypto.v3.lake.bar_ohlcv.v1",
        "lake_schema_sha256": schema.sha256, "source_time_unit": "MILLIS",
        "label_semantics": "START", "empty_interval_semantics": "GAP", "publish_lag_us": LAG,
        "publish_lag_evidence": "test", "window": {"t0_us": T0, "t1_us": T0 + ROWS * MINUTE},
        "sources": [{"uri": "https://data.binance.vision/data/x.zip", "sha256": source, "bytes": 1,
                     "source_revision": "CHECKSUM x", "retrieved_at_us": NOW}],
        "files": [{"path": "part-000000.arrows", "rows": rows.len(), "bytes": bytes,
                   "sha256": sha256, "min_open_time_us": T0,
                   "max_open_time_us": T0 + (ROWS - 1) * MINUTE}],
    });
    fs::write(dir.join("job.json"), serde_json::to_vec_pretty(&job)?)?;
    let command = LakeIngestCommand {
        job_dir: dir,
        lake_root: lake.clone(),
        policy_path: repo_file(&["config", "v3", "storage_policy.toml"]),
        repo_root: root.to_path_buf(),
    };
    execute_lake_ingest_command(&command, &FixedFreeSpace(500 * GB), NOW)?;
    write_macro_artifacts(&lake)?;
    Ok(lake)
}

/// The lake's macro artifacts (PLAN I38-c · I38-f; the replay refuses to run without them, STRATEGY OBS-07 "거시
/// 달력 파일 없음 → 부팅 실패"): a calendar covering 2019-01-01 … 2021-01-01 with no release in the tiny window,
/// empty daily series (regime UNKNOWN) and no surprise rows, so the dumps below are the same as before the macro
/// layer.
fn write_macro_artifacts(lake: &Path) -> Result<(), Box<dyn Error>> {
    let dir = lake.join("macro");
    fs::create_dir_all(&dir)?;
    let calendar = json!({
        "schema": "crypto.v3.macro_calendar.v1",
        "coverage": {"start_us": 1_546_300_800_000_000_i64, "end_us": 1_609_459_200_000_000_i64},
        "events": [],
    });
    fs::write(
        dir.join("macro_calendar.v1.json"),
        serde_json::to_vec(&calendar)?,
    )?;
    let series: Vec<Value> = ["SP500", "VIXCLS", "DGS10", "DTWEXBGS"]
        .iter()
        .map(|id| json!({"id": id, "observations": []}))
        .collect();
    let daily = json!({"schema": "crypto.v3.us_macro_daily.v1", "series": series});
    fs::write(
        dir.join("us_macro_daily.v1.json"),
        serde_json::to_vec(&daily)?,
    )?;
    let surprise = json!({"schema": "crypto.v3.macro_surprise.v1", "rows": []});
    fs::write(
        dir.join("macro_surprise.v1.json"),
        serde_json::to_vec(&surprise)?,
    )?;
    Ok(())
}

fn run(args: &[&str]) -> io::Result<Output> {
    Command::new(env!("CARGO_BIN_EXE_crypto-runtime"))
        .args(args)
        .output()
}

fn text(path: &Path) -> Result<&str, Box<dyn Error>> {
    Ok(path.to_str().ok_or("path is not UTF-8")?)
}

fn read_lines(path: &Path) -> Result<Vec<Value>, Box<dyn Error>> {
    let body = fs::read_to_string(path)?;
    assert!(body.ends_with('\n'), "every line ends with \\n");
    let lines = body.lines().map(serde_json::from_str::<Value>);
    Ok(lines.collect::<Result<_, _>>()?)
}

/// The H1 line of the bar opening at minute `first` (60 minutes, `missing` absent).
fn bar_line(first: i64, status: &str, present: i64) -> Value {
    let last = first + 59;
    let open = BASE + first * 1_000_000;
    let close = BASE + last * 1_000_000 + 500_000;
    json!({
        "schema": "crypto.v3.bars_dump.v1", "venue": "binance_um", "symbol": "BTC", "tf": "H1",
        "open_time_us": T0 + first * MINUTE, "close_time_us": T0 + first * MINUTE + HOUR,
        "status": status, "open_e8": open, "high_e8": BASE + last * 1_000_000 + 1_500_000,
        "low_e8": open - 1_000_000, "close_e8": close,
        "volume_e8": (i128::from(present) * VOLUME).to_string(), "present_minutes": present,
        "expected_minutes": 60, "revision": present,
    })
}

#[test]
fn dumps_write_the_line_contracts_and_report_refused_windows_as_error_lines() -> TestResult {
    let temp = TempDir::new()?;
    let root = temp.path().to_path_buf();
    let lake = build_lake(&root)?;
    let ledger = repo_file(&["config", "v3", "holdout_ledger.jsonl"]);
    let (lake, ledger) = (text(&lake)?.to_string(), text(&ledger)?.to_string());
    let roots = ["--lake-root", &lake, "--ledger", &ledger];
    let series = ["--venue", "binance_um", "--symbol", "BTC"];

    // bars dump: 23:00 and 00:00 closes lie in the refused December part (one error line), 01:00
    // is FINALIZED, 02:00 is GAPPED (01:30 missing), 03:00 = --to is excluded.
    let bars_out = root.join("bars.jsonl");
    let mut args = vec!["bars", "dump", "--tf", "H1", "--out", text(&bars_out)?];
    args.extend([
        "--from",
        "2019-12-31T23:00:00Z",
        "--to",
        "2020-01-01T03:00:00Z",
    ]);
    args.extend(series.iter().chain(&roots));
    let output = run(&args)?;
    assert_eq!(output.status.code(), Some(1), "{output:?}");
    let stdout = String::from_utf8(output.stdout)?;
    assert!(
        stdout.starts_with("bars dump venue=binance_um symbol=BTC tf=H1 "),
        "{stdout}"
    );
    assert!(
        stdout.contains(" lines=2 finalized=1 gapped=1 errors=1 "),
        "{stdout}"
    );
    let lines = read_lines(&bars_out)?;
    assert_eq!(lines.len(), 4);
    assert_eq!(lines[0]["schema"], json!("crypto.v3.bars_dump.error.v1"));
    let span = (&lines[0]["kind"], &lines[0]["t0_us"], &lines[0]["t1_us"]);
    assert_eq!(span, (&json!("REFUSED"), &json!(T0), &json!(JAN_01)));
    let reason = lines[0]["error"].as_str().unwrap_or_default();
    assert!(reason.contains("HF1-KRAKEN"), "{reason}");
    assert_eq!(lines[1], bar_line(120, "FINALIZED", 60));
    assert_eq!(lines[2], bar_line(180, "GAPPED", 59));
    let summary = &lines[3];
    assert_eq!(summary["schema"], json!("crypto.v3.bars_dump.summary.v1"));
    let counts = [
        "lines",
        "finalized",
        "gapped",
        "gapped_without_bar",
        "errors",
    ];
    let counts: Vec<&Value> = counts.iter().map(|key| &summary[*key]).collect();
    assert_eq!(
        counts,
        [&json!(2), &json!(1), &json!(1), &json!(0), &json!(1)]
    );

    // map dump: both closes are error lines — their history meets the refused span (and the
    // 02:00 sTF bar is GAPPED: close_e8 null); members are present but empty.
    let map_out = root.join("map.jsonl");
    let mut args = vec![
        "map",
        "dump",
        "--stf",
        "H1",
        "--members",
        "--out",
        text(&map_out)?,
    ];
    args.extend([
        "--from",
        "2020-01-01T01:00:00Z",
        "--to",
        "2020-01-01T03:00:00Z",
    ]);
    args.extend(series.iter().chain(&roots));
    let output = run(&args)?;
    assert_eq!(output.status.code(), Some(1), "{output:?}");
    let lines = read_lines(&map_out)?;
    assert_eq!(lines.len(), 3);
    let closes = [
        (JAN_01 + HOUR, json!(BASE + 179 * 1_000_000 + 500_000)),
        (JAN_01 + 2 * HOUR, Value::Null),
    ];
    for (line, (t_us, close)) in lines.iter().zip(closes) {
        assert_eq!(line["schema"], json!("crypto.v3.map_dump.v1"));
        assert_eq!((&line["t_us"], &line["close_e8"]), (&json!(t_us), &close));
        let empty = (
            &line["views"],
            &line["members"],
            &line["a_s_f64"],
            &line["active_below"],
        );
        assert_eq!(empty, (&json!([]), &json!([]), &Value::Null, &Value::Null));
        let error = line["error"].as_str().unwrap_or_default();
        assert!(
            error.contains("Refused") && error.contains("HF1-KRAKEN"),
            "{error}"
        );
    }
    let summary = &lines[2];
    assert_eq!(summary["schema"], json!("crypto.v3.map_dump.summary.v1"));
    let fields = [
        "lines",
        "errors",
        "per_close_us_p50",
        "warm_up_months",
        "history_start_us",
        "replay_loads",
    ];
    let fields: Vec<&Value> = fields.iter().map(|key| &summary[*key]).collect();
    // History of the 01:00 close starts 36 months before January 2020: 2017-01-01. No close
    // needed producer facts, so no replay was loaded.
    let expected = [
        &json!(2),
        &json!(2),
        &Value::Null,
        &json!(36),
        &json!(1_483_228_800_000_000_i64),
        &json!(0),
    ];
    assert_eq!(fields, expected);

    // lsm dump over the same closes: two close lines with the refused-history error (the LSM
    // gets no view set, so no track and no event), then the summary.
    let lsm_out = root.join("lsm.jsonl");
    let mut args = vec!["lsm", "dump", "--stf", "H1", "--out", text(&lsm_out)?];
    args.extend([
        "--from",
        "2020-01-01T01:00:00Z",
        "--to",
        "2020-01-01T03:00:00Z",
    ]);
    args.extend(series.iter().chain(&roots));
    let output = run(&args)?;
    assert_eq!(output.status.code(), Some(1), "{output:?}");
    let lines = read_lines(&lsm_out)?;
    assert_eq!(lines.len(), 3);
    for (line, t_us) in lines.iter().zip([JAN_01 + HOUR, JAN_01 + 2 * HOUR]) {
        assert_eq!(line["schema"], json!("crypto.v3.lsm_dump.close.v1"));
        assert_eq!((&line["t_us"], &line["views"]), (&json!(t_us), &json!(0)));
        let error = line["error"].as_str().unwrap_or_default();
        assert!(error.contains("HF1-KRAKEN"), "{error}");
    }
    let summary = &lines[2];
    assert_eq!(summary["schema"], json!("crypto.v3.lsm_dump.summary.v1"));
    let counts = ["closes", "errors", "events", "history_start_us"];
    let counts: Vec<&Value> = counts.iter().map(|key| &summary[*key]).collect();
    let expected = [
        &json!(2),
        &json!(2),
        &json!(0),
        &json!(1_483_228_800_000_000_i64),
    ];
    assert_eq!(counts, expected);

    // perf step --stage map over the same closes: one JSON line on stdout, the same in --out;
    // both closes are error lines, so there is no step sample.
    let perf_out = root.join("perf.json");
    let mut args = vec!["perf", "step", "--stage", "map", "--stf", "H1"];
    args.extend(["--out", text(&perf_out)?]);
    args.extend([
        "--from",
        "2020-01-01T01:00:00Z",
        "--to",
        "2020-01-01T03:00:00Z",
    ]);
    args.extend(series.iter().chain(&roots));
    let output = run(&args)?;
    assert_eq!(output.status.code(), Some(0), "{output:?}");
    let stdout = String::from_utf8(output.stdout)?;
    assert_eq!(fs::read_to_string(&perf_out)?, stdout);
    let report: Value = serde_json::from_str(stdout.trim_end())?;
    let fields = [
        "schema",
        "stage",
        "warm_up_runs",
        "measured_runs",
        "closes_per_run",
        "error_closes_per_run",
        "loads_per_run",
    ];
    let fields: Vec<&Value> = fields.iter().map(|key| &report[*key]).collect();
    let expected = [
        &json!("crypto.v3.perf_step.v1"),
        &json!("map"),
        &json!(1),
        &json!(5),
        &json!(2),
        &json!(2),
        &json!(0),
    ];
    assert_eq!(fields, expected);
    assert_eq!(report["step_us"]["samples"], json!(0));
    assert_eq!(report["run_ms"]["samples"], json!(5));

    // perf step --stage campaign over the same closes (C60-10): the scenario stage and the
    // campaign path per close, the measurement-only CLEAR authority recorded; the history starts at
    // the end of HF1-KRAKEN (the replay's WARMUP_AFTER_LOCK), both closes are map error lines, so
    // no card reaches the campaign path.
    let campaign_out = root.join("campaign.json");
    let mut args = vec!["perf", "step", "--stage", "campaign", "--stf", "H1"];
    args.extend(["--out", text(&campaign_out)?]);
    args.extend([
        "--from",
        "2020-01-01T01:00:00Z",
        "--to",
        "2020-01-01T03:00:00Z",
    ]);
    let mmr = repo_file(&["config", "v3", "mmr_table.v1.toml"]);
    args.extend(["--mmr-table", text(&mmr)?]);
    args.extend(series.iter().chain(&roots));
    let output = run(&args)?;
    assert_eq!(output.status.code(), Some(0), "{output:?}");
    let stdout = String::from_utf8(output.stdout)?;
    assert_eq!(fs::read_to_string(&campaign_out)?, stdout);
    let report: Value = serde_json::from_str(stdout.trim_end())?;
    let fields = ["stage", "closes_per_run", "error_closes_per_run"];
    let fields: Vec<&Value> = fields.iter().map(|key| &report[*key]).collect();
    assert_eq!(fields, [&json!("campaign"), &json!(2), &json!(2)]);
    for key in ["scenario_step_us", "campaign_us", "total_step_us"] {
        assert_eq!(report[key]["samples"], json!(10), "{key}");
    }
    assert!(
        report["authority"]
            .as_str()
            .is_some_and(|text| text.starts_with("CLEAR"))
    );
    assert_eq!(report["counts"]["candidates"], json!(0));

    // Refused before any output: --from off the 1-minute grid (exit 2, no file).
    let refused_out = root.join("refused.jsonl");
    let mut args = vec!["map", "dump", "--stf", "H1", "--out", text(&refused_out)?];
    args.extend([
        "--from",
        "2020-01-01T00:00:30Z",
        "--to",
        "2020-01-01T03:00:00Z",
    ]);
    args.extend(series.iter().chain(&roots));
    let output = run(&args)?;
    assert_eq!(output.status.code(), Some(2), "{output:?}");
    assert!(String::from_utf8(output.stderr)?.contains("on the 1-minute grid"));
    assert!(!refused_out.exists());
    Ok(())
}

/// A run manifest of BTC over `[from, to)` (both sTFs, the policy set's computed `config_hash`).
fn write_manifest(path: &Path, from: &str, to: &str) -> Result<(), Box<dyn Error>> {
    let config_hash = compute_config_hash(Px(1), 1500)?.to_hex();
    let manifest = json!({
        "schema": "crypto.v3.scenario_replay.manifest.v1", "run_id": "dump_cli", "stage": "scenario",
        "venue": "binance_um",
        "symbols": [{"symbol": "BTC", "windows": [{"from": from, "to": to}]}],
        "stfs": ["H1", "H4"], "history_start_rule": "WARMUP_AFTER_LOCK", "policy_set": "v3_initial",
        "tick": null, "trend_bars": 1500, "horizon": "CARD_TTL", "config_hash": config_hash,
        "registered_at": "2026-09-26T00:00:00Z",
    });
    fs::write(path, serde_json::to_vec_pretty(&manifest)?)?;
    Ok(())
}

#[test]
fn replay_refuses_a_locked_window_and_repeats_a_burned_window_byte_for_byte() -> TestResult {
    let temp = TempDir::new()?;
    let root = temp.path().to_path_buf();
    let lake = build_lake(&root)?;
    let ledger = repo_file(&["config", "v3", "holdout_ledger.jsonl"]);
    let (lake, ledger) = (text(&lake)?.to_string(), text(&ledger)?.to_string());
    let replay = |manifest: &Path, out: &Path| -> io::Result<Output> {
        let (manifest, out) = (manifest.to_string_lossy(), out.to_string_lossy());
        run(&[
            "replay",
            "--stage",
            "scenario",
            "--run-manifest",
            &manifest,
            "--out",
            &out,
            "--lake-root",
            &lake,
            "--ledger",
            &ledger,
        ])
    };
    // A window meeting FINAL_LOCK HF1-KRAKEN [2018-01-01, 2020-01-01) is refused before any output
    // (T27′ · T134).
    let locked = root.join("locked.json");
    write_manifest(&locked, "2019-12-31T22:00:00Z", "2020-01-01T03:00:00Z")?;
    let locked_out = root.join("locked.jsonl");
    let output = replay(&locked, &locked_out)?;
    assert_eq!(output.status.code(), Some(2), "{output:?}");
    assert!(String::from_utf8(output.stderr)?.contains("HF1-KRAKEN"));
    assert!(!locked_out.exists());
    // A BURNED window (B01) runs: the history starts at the lock's end, so no read is refused; the
    // two 1H closes are NOT_READY map error lines (exit 1) and a second run writes the same bytes.
    let burned = root.join("burned.json");
    write_manifest(&burned, "2020-01-01T01:00:00Z", "2020-01-01T03:00:00Z")?;
    let (first, second) = (root.join("first.jsonl"), root.join("second.jsonl"));
    let output = replay(&burned, &first)?;
    assert_eq!(output.status.code(), Some(1), "{output:?}");
    assert_eq!(replay(&burned, &second)?.status.code(), Some(1));
    assert_eq!(fs::read(&first)?, fs::read(&second)?);
    let lines = read_lines(&first)?;
    let errors: Vec<&Value> = lines
        .iter()
        .filter(|line| line["schema"] == json!("crypto.v3.scenario_replay.error.v1"))
        .collect();
    assert!(
        errors.iter().all(|line| line["source"] == json!("MAP")),
        "{errors:?}"
    );
    assert_eq!(errors.len(), 2);
    let summary = lines.last().ok_or("no summary")?;
    assert_eq!(
        summary["schema"],
        json!("crypto.v3.scenario_replay.summary.v1")
    );
    let window = &summary["windows"][0];
    assert_eq!(
        (&window["history_start_us"], &window["steps"]),
        (&json!(JAN_01), &json!(2))
    );
    Ok(())
}
