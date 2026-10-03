//! `replay --stage kernel` (PLAN I33 C90-02 ③ standalone; `crypto_runtime::replay::kernel_stage`):
//! the same manifest twice gives byte-identical output with one account line per KST midnight;
//! the month-streamed Tape gives the same lines, DecisionHash and RunKey as the whole Tape and as
//! the one-shot `kernel_run` path (continuous state across the chunk boundary); FINAL_LOCK and
//! unopened VALIDATION windows, and a manifest of another stage, are refused before any read.
use std::path::{Path, PathBuf};

use crypto_domain::num::Px;
use crypto_runtime::config::ablation::ArmConfig;
use crypto_runtime::config::check::compute_arm_config_hash;
use crypto_runtime::replay::ReplayError;
use crypto_runtime::replay::kernel_run::execute_kernel_run;
use crypto_runtime::replay::kernel_stage::{
    KernelStageCommand, TapeChunking, build_run_spec, execute_kernel_stage,
};
use crypto_runtime::replay::manifest::{compute_config_hash, load_manifest_for_stage};
use crypto_store::holdout::HoldoutLedger;
use serde_json::Value;

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;

const US_PER_DAY: i64 = 86_400_000_000;
const KST_MIDNIGHT_UTC_OFFSET: i64 = 15 * 3_600_000_000;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn write_manifest(dir: &Path, stage: &str, windows: &[(&str, &str, &str)]) -> Fallible<PathBuf> {
    let config_hash = compute_config_hash(Px(1), 1500)?.to_hex();
    let symbols: Vec<Value> = windows
        .iter()
        .map(|(symbol, from, to)| {
            serde_json::json!({"symbol": symbol, "windows": [{"from": from, "to": to}]})
        })
        .collect();
    let manifest = serde_json::json!({
        "schema": "crypto.v3.scenario_replay.manifest.v1",
        "run_id": "kernel_stage_test",
        "stage": stage,
        "venue": "binance_um",
        "symbols": symbols,
        "stfs": ["H1", "H4"],
        "history_start_rule": "WARMUP_AFTER_LOCK",
        "policy_set": "v3_initial",
        "tick": null,
        "trend_bars": 1500,
        "horizon": "CARD_TTL",
        "config_hash": config_hash,
        "registered_at": "2026-09-29T00:00:00Z",
    });
    let path = dir.join(format!("manifest_{stage}.json"));
    std::fs::write(&path, serde_json::to_string_pretty(&manifest)?)?;
    Ok(path)
}

fn build_command(manifest: PathBuf, out: PathBuf, chunking: TapeChunking) -> KernelStageCommand {
    let root = repo_root();
    KernelStageCommand {
        data_axes: Default::default(),
        manifest,
        out,
        lake_root: root.join("data/lake"),
        ledger: root.join("config/v3/holdout_ledger.jsonl"),
        mmr_table: root.join("config/v3/mmr_table.v1.toml"),
        strategies_root: root.join("strategies"),
        registry_manifest: root.join("config/v3/strategy_registry.v1.toml"),
        chunking,
        grid: None,
        resume: false,
    }
}

fn read_lines(path: &Path) -> Fallible<Vec<Value>> {
    let text = std::fs::read_to_string(path)?;
    Ok(text
        .lines()
        .map(serde_json::from_str)
        .collect::<Result<Vec<Value>, _>>()?)
}

fn lines_of<'l>(lines: &'l [Value], schema: &str) -> Vec<&'l Value> {
    lines.iter().filter(|l| l["schema"] == schema).collect()
}

#[test]
fn same_manifest_twice_gives_identical_bytes_and_one_line_per_kst_midnight() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let manifest = write_manifest(
        dir.path(),
        "kernel",
        &[("BTC", "2026-08-20T00:00:00Z", "2026-08-27T00:00:00Z")],
    )?;
    let first = dir.path().join("first.jsonl");
    let second = dir.path().join("second.jsonl");
    let report = execute_kernel_stage(&build_command(
        manifest.clone(),
        first.clone(),
        TapeChunking::Monthly,
    ))?;
    execute_kernel_stage(&build_command(
        manifest,
        second.clone(),
        TapeChunking::Monthly,
    ))?;
    assert_eq!(
        std::fs::read(&first)?,
        std::fs::read(&second)?,
        "byte-identical"
    );

    let lines = read_lines(&first)?;
    assert_eq!(lines_of(&lines, "crypto.v3.kernel_replay.run.v1").len(), 1);
    let days = lines_of(&lines, "crypto.v3.kernel_replay.day.v1");
    assert_eq!(days.len(), 7, "KST midnights 08-20 15:00Z … 08-26 15:00Z");
    for (index, day) in days.iter().enumerate() {
        let at = day["at_us"].as_i64().ok_or("at_us")?;
        assert_eq!(at.rem_euclid(US_PER_DAY), KST_MIDNIGHT_UTC_OFFSET);
        assert_eq!(day["kst_date"], format!("2026-08-{}", 21 + index));
        assert!(day["equity_e16"].is_string(), "equity marked");
        assert_eq!(day["bankrupt"], false);
    }
    let summaries = lines_of(&lines, "crypto.v3.kernel_replay.summary.v1");
    let summary = summaries.first().ok_or("summary")?;
    assert_eq!(summary["schema"], "crypto.v3.kernel_replay.summary.v1");
    assert_eq!(summary["days"], 7);
    assert_eq!(report.runs.len(), 1);
    assert!(report.runs[0].summary.transitions > 0);
    assert_eq!(
        summary["decision_hash"],
        Value::from(report.runs[0].summary.decision_hash.clone())
    );
    Ok(())
}

/// `--grid 1` is the §12 baseline: same DecisionHash and RunKey as no grid selection, with the
/// row and its config hash on the header; a row outside 1..=38 is refused before any read
/// (T135; PLAN C90-03). No other row runs here (registration precedes every grid result).
#[test]
fn grid_row_1_reproduces_the_baseline_and_unregistered_rows_are_refused() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let manifest = write_manifest(
        dir.path(),
        "kernel",
        &[("BTC", "2026-08-20T00:00:00Z", "2026-08-23T00:00:00Z")],
    )?;
    let with_grid = |grid: Option<u8>, name: &str| {
        let mut command =
            build_command(manifest.clone(), dir.path().join(name), TapeChunking::Whole);
        command.grid = grid;
        command
    };
    let baseline = execute_kernel_stage(&with_grid(None, "baseline.jsonl"))?;
    let row_1 = execute_kernel_stage(&with_grid(Some(1), "grid_1.jsonl"))?;
    assert_eq!(
        row_1.runs[0].summary.decision_hash,
        baseline.runs[0].summary.decision_hash
    );
    assert_eq!(row_1.grid_row, Some(1));
    let header = |name: &str| -> Fallible<Value> {
        let lines = read_lines(&dir.path().join(name))?;
        Ok(lines_of(&lines, "crypto.v3.kernel_replay.run.v1")[0].clone())
    };
    let (base, grid) = (header("baseline.jsonl")?, header("grid_1.jsonl")?);
    assert_eq!(grid["run_key"], base["run_key"]);
    assert_eq!(base["grid_row"], Value::Null);
    assert_eq!(grid["grid_row"], 1);
    let baseline_hash = compute_arm_config_hash(&ArmConfig::baseline()?)?.to_hex();
    assert_eq!(grid["grid_config_hash"], Value::from(baseline_hash));

    for row in [0u8, 39] {
        let refused = execute_kernel_stage(&with_grid(Some(row), "refused.jsonl"));
        assert!(
            matches!(refused, Err(ReplayError::Manifest { rule: "grid", .. })),
            "row {row}: {refused:?}"
        );
        assert!(
            !dir.path().join("refused.jsonl").exists(),
            "refused before any write"
        );
    }
    Ok(())
}

#[test]
fn monthly_chunks_match_the_whole_tape_and_the_one_shot_kernel() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let manifest = write_manifest(
        dir.path(),
        "kernel",
        &[("BTC", "2026-07-25T00:00:00Z", "2026-08-05T00:00:00Z")],
    )?;
    let whole = dir.path().join("whole.jsonl");
    let monthly = dir.path().join("monthly.jsonl");
    let whole_report = execute_kernel_stage(&build_command(
        manifest.clone(),
        whole.clone(),
        TapeChunking::Whole,
    ))?;
    let monthly_report = execute_kernel_stage(&build_command(
        manifest.clone(),
        monthly.clone(),
        TapeChunking::Monthly,
    ))?;
    let whole_lines = read_lines(&whole)?;
    let monthly_lines = read_lines(&monthly)?;
    assert_eq!(whole_lines[0]["chunks"], 1);
    assert_eq!(monthly_lines[0]["chunks"], 2, "July and August");
    let mut whole_header = whole_lines[0].clone();
    let mut monthly_header = monthly_lines[0].clone();
    for header in [&mut whole_header, &mut monthly_header] {
        header["tape_chunking"] = Value::Null;
        header["chunks"] = Value::Null;
    }
    assert_eq!(whole_header, monthly_header, "identity and steps");
    // Completion seals also bind the chunking metadata in each header; semantic records agree.
    let semantic_records = |lines: Vec<Value>| {
        lines
            .into_iter()
            .skip(1)
            .filter(|line| line["schema"] != "crypto.v3.kernel_replay.completed.v1")
            .collect::<Vec<_>>()
    };
    assert_eq!(
        semantic_records(whole_lines.clone()),
        semantic_records(monthly_lines)
    );
    assert_eq!(
        whole_report.runs[0].summary.decision_hash,
        monthly_report.runs[0].summary.decision_hash
    );
    assert!(lines_of(&whole_lines, "crypto.v3.kernel_replay.day.v1").len() == 11);

    let command = build_command(
        manifest,
        dir.path().join("unused.jsonl"),
        TapeChunking::Whole,
    );
    let ledger = HoldoutLedger::load(&command.ledger)?;
    let valid = load_manifest_for_stage(&command.manifest, &command.ledger, &ledger, "kernel")?;
    let spec = build_run_spec(&valid, &valid.windows[0], &command)?;
    let one_shot = execute_kernel_run(&spec, None)?;
    assert_eq!(one_shot.tape_hash, whole_lines[0]["tape_hash"]);
    assert_eq!(one_shot.run_key, whole_lines[0]["run_key"]);
    assert_eq!(
        one_shot.decision_hash,
        whole_report.runs[0].summary.decision_hash
    );
    assert_eq!(
        one_shot.transitions,
        whole_report.runs[0].summary.transitions
    );
    Ok(())
}

#[test]
fn locked_windows_and_another_stage_are_refused_before_any_read() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let root = repo_root();
    let ledger_path = root.join("config/v3/holdout_ledger.jsonl");
    let ledger = HoldoutLedger::load(&ledger_path)?;
    let refused = |windows: &[(&str, &str, &str)], stage: &str| -> Fallible<ReplayError> {
        let manifest = write_manifest(dir.path(), stage, windows)?;
        match load_manifest_for_stage(&manifest, &ledger_path, &ledger, "kernel") {
            Ok(_) => Err("accepted".into()),
            Err(error) => Ok(error),
        }
    };
    let final_lock = refused(
        &[("BNB", "2025-01-01T00:00:00Z", "2025-01-08T00:00:00Z")],
        "kernel",
    )?;
    assert!(
        matches!(final_lock, ReplayError::Holdout(_)),
        "FINAL_LOCK: {final_lock}"
    );
    let validation = refused(
        &[("BTC", "2025-11-01T00:00:00Z", "2025-11-08T00:00:00Z")],
        "kernel",
    )?;
    assert!(
        matches!(validation, ReplayError::Holdout(_)),
        "VALIDATION: {validation}"
    );
    let stage = refused(
        &[("BTC", "2026-08-20T00:00:00Z", "2026-08-21T00:00:00Z")],
        "scenario",
    )?;
    assert!(
        matches!(
            &stage,
            ReplayError::Manifest {
                rule: "fixed field",
                ..
            }
        ),
        "stage: {stage}"
    );
    Ok(())
}
