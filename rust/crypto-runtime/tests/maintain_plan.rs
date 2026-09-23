//! `maintain --plan` and `archive seal|verify` (ARCHITECTURE.md §3-2 · §3-3 · §3-6 · §3-7).
//!
//! The real `config/v3/storage_policy.toml` and `ARCHITECTURE.md` are read-only inputs; every byte
//! measurement and every archive write happens in a `TempDir`.
use std::error::Error;
use std::fs::{self, File};
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::sync::Arc;

use arrow::array::{ArrayRef, Int64Array, StringArray};
use arrow::datatypes::{DataType, Field, Schema};
use arrow::ipc::writer::StreamWriter;
use arrow::record_batch::RecordBatch;
use crypto_runtime::maintain::arch_table::ArchMismatch;
use crypto_runtime::maintain::disk_usage::UnmeasuredReason;
use crypto_runtime::maintain::{Plan, RowPlan, ZonePlan, build_plan, build_plan_report};
use tempfile::TempDir;

type TestResult = Result<(), Box<dyn Error>>;

/// The four exit-deciding counts of a clean plan.
const CLEAN_COUNTS: &str = "unbounded=0 unowned=0 no_consumer=0 arch_mismatch=0";
/// Rows whose class the ARCH §3-2 class cell does not name, each with an `arch_override` reason.
const OVERRIDE_IDS: [&str; 4] = ["b", "q", "s", "t"];

fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

fn policy_path() -> PathBuf {
    repo_root()
        .join("config")
        .join("v3")
        .join("storage_policy.toml")
}

fn arch_path() -> PathBuf {
    repo_root().join("ARCHITECTURE.md")
}

/// Real policy with `edit` applied to its top-level table, written to `dir/name`.
fn write_edited_policy(
    dir: &Path,
    name: &str,
    edit: impl FnOnce(&mut toml::Table) -> Result<(), String>,
) -> Result<PathBuf, Box<dyn Error>> {
    let mut table: toml::Table = toml::from_str(&fs::read_to_string(policy_path())?)?;
    edit(&mut table)?;
    let path = dir.join(name);
    fs::write(&path, toml::to_string(&table)?)?;
    Ok(path)
}

fn stores_mut(table: &mut toml::Table) -> Result<&mut Vec<toml::Value>, String> {
    match table.get_mut("store") {
        Some(toml::Value::Array(stores)) => Ok(stores),
        _ => Err("policy has no [[store]] array".to_string()),
    }
}

fn find_store<'a>(table: &'a mut toml::Table, id: &str) -> Result<&'a mut toml::Table, String> {
    stores_mut(table)?
        .iter_mut()
        .filter_map(toml::Value::as_table_mut)
        .find(|store| store.get("id").and_then(toml::Value::as_str) == Some(id))
        .ok_or_else(|| format!("store {id} not in the policy"))
}

fn set_store_value(
    table: &mut toml::Table,
    id: &str,
    key: &str,
    value: &str,
) -> Result<(), String> {
    find_store(table, id)?.insert(key.into(), toml::Value::String(value.into()));
    Ok(())
}

fn remove_store(table: &mut toml::Table, id: &str) -> Result<(), String> {
    stores_mut(table)?.retain(|store| store.get("id").and_then(toml::Value::as_str) != Some(id));
    Ok(())
}

fn find_row<'a>(plan: &'a Plan, id: &str) -> Result<&'a RowPlan, String> {
    plan.rows
        .iter()
        .find(|row| row.id == id)
        .ok_or_else(|| format!("row {id} missing"))
}

fn find_zone<'a>(plan: &'a Plan, id: &str) -> Result<&'a ZonePlan, String> {
    plan.zones
        .iter()
        .find(|zone| zone.id == id)
        .ok_or_else(|| format!("zone {id} missing"))
}

fn summary_counts(plan: &Plan) -> (usize, usize, usize, usize) {
    let summary = plan.summary();
    (
        summary.unbounded,
        summary.unowned,
        summary.no_consumer,
        summary.arch_mismatch,
    )
}

fn build_path(root: &Path, relative: &str) -> PathBuf {
    relative
        .split('/')
        .fold(root.to_path_buf(), |path, segment| path.join(segment))
}

fn write_file(root: &Path, relative: &str, len: usize) -> TestResult {
    let path = build_path(root, relative);
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(path, vec![b'x'; len])?;
    Ok(())
}

/// Directory link `link` → `target`: symlink on Unix, junction on Windows (no privilege needed).
fn create_dir_link(link: &Path, target: &Path) -> TestResult {
    #[cfg(unix)]
    std::os::unix::fs::symlink(target, link)?;
    #[cfg(windows)]
    {
        let output = Command::new("cmd")
            .args(["/C", "mklink", "/J"])
            .arg(link)
            .arg(target)
            .output()?;
        if !output.status.success() {
            return Err(format!("mklink /J failed: {output:?}").into());
        }
    }
    Ok(())
}

fn run_cli(cwd: &Path, args: &[&str]) -> Result<Output, Box<dyn Error>> {
    Ok(Command::new(env!("CARGO_BIN_EXE_crypto-runtime"))
        .current_dir(cwd)
        .args(args)
        .output()?)
}

fn write_ipc(path: &Path, start: i64, symbols: &[&str]) -> TestResult {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let schema = Arc::new(Schema::new(vec![
        Field::new("ts_us", DataType::Int64, false),
        Field::new("symbol", DataType::Utf8, false),
    ]));
    let ts = (0..symbols.len())
        .map(|offset| i64::try_from(offset).map(|offset| start + offset))
        .collect::<Result<Vec<i64>, _>>()?;
    let columns: Vec<ArrayRef> = vec![
        Arc::new(Int64Array::from(ts)),
        Arc::new(StringArray::from(symbols.to_vec())),
    ];
    let batch = RecordBatch::try_new(Arc::clone(&schema), columns)?;
    let mut writer = StreamWriter::try_new(File::create(path)?, &schema)?;
    writer.write(&batch)?;
    writer.finish()?;
    Ok(())
}

#[test]
fn real_policy_matches_architecture_without_defects() -> TestResult {
    let empty_root = TempDir::new()?;
    let plan = build_plan(&policy_path(), &arch_path(), empty_root.path())?;
    assert_eq!(summary_counts(&plan), (0, 0, 0, 0));
    assert!(plan.defects.is_empty(), "{:?}", plan.defects);
    assert!(
        plan.arch_mismatches.is_empty(),
        "{:?}",
        plan.arch_mismatches
    );
    assert!(plan.is_clean());
    let overrides: Vec<&str> = plan
        .arch_overrides
        .iter()
        .map(|arch_override| arch_override.id.as_str())
        .collect();
    assert_eq!(overrides, OVERRIDE_IDS);
    assert_eq!(
        plan.summary().to_string(),
        format!("{CLEAN_COUNTS} overrides=4 unattributed_bytes=0")
    );
    let ids: Vec<&str> = plan.rows.iter().map(|row| row.id.as_str()).collect();
    let expected: Vec<String> = ('a'..='w').map(String::from).collect();
    assert_eq!(ids, expected);
    assert_eq!(plan.zones.len(), 12);
    assert_eq!(plan.budget_total, 76 * (1 << 30) + (1 << 29));
    assert!(plan.rows.iter().all(|row| row.usage.bytes == 0));
    assert_eq!(plan.unattributed.bytes, 0);
    Ok(())
}

#[test]
fn empty_readers_is_one_no_consumer_and_a_deleted_row_is_an_arch_mismatch() -> TestResult {
    let dir = TempDir::new()?;
    let no_readers = write_edited_policy(dir.path(), "no_readers.toml", |table| {
        find_store(table, "o")?.insert("readers".into(), toml::Value::Array(Vec::new()));
        Ok(())
    })?;
    let plan = build_plan(&no_readers, &arch_path(), dir.path())?;
    assert_eq!(summary_counts(&plan), (0, 0, 1, 0));
    assert!(!plan.is_clean());

    let deleted =
        write_edited_policy(dir.path(), "deleted.toml", |table| remove_store(table, "t"))?;
    let plan = build_plan(&deleted, &arch_path(), dir.path())?;
    assert_eq!(
        plan.arch_mismatches,
        vec![ArchMismatch::MissingInPolicy {
            id: "t".to_string(),
            name: "ballast".to_string(),
        }]
    );
    assert_eq!(plan.summary().arch_mismatch, 1);
    assert!(!plan.is_clean());

    let renamed = write_edited_policy(dir.path(), "renamed.toml", |table| {
        set_store_value(table, "u", "name", "rust target")
    })?;
    let plan = build_plan(&renamed, &arch_path(), dir.path())?;
    assert_eq!(
        plan.summary().arch_mismatch,
        1,
        "{:?}",
        plan.arch_mismatches
    );

    // Row f receives registry streams R1, R3~R6, R9, R10 (§3-3): removing it also unroutes them.
    let unrouted = write_edited_policy(dir.path(), "unrouted.toml", |table| {
        remove_store(table, "f")
    })?;
    let plan = build_plan(&unrouted, &arch_path(), dir.path())?;
    assert_eq!(
        plan.summary().arch_mismatch,
        1 + 7,
        "{:?}",
        plan.arch_mismatches
    );
    Ok(())
}

#[test]
fn class_difference_needs_an_override_reason() -> TestResult {
    let dir = TempDir::new()?;
    let arch = arch_path();
    let reclassed = write_edited_policy(dir.path(), "reclassed.toml", |table| {
        set_store_value(table, "c", "class", "DERIVED_REBUILDABLE")
    })?;
    let plan = build_plan(&reclassed, &arch, dir.path())?;
    assert_eq!(
        plan.arch_mismatches,
        vec![ArchMismatch::ClassDiffers {
            id: "c".to_string(),
            arch: "EPHEMERAL".to_string(),
            policy: "DERIVED_REBUILDABLE",
        }]
    );
    assert_eq!(plan.summary().overrides, OVERRIDE_IDS.len());

    let explained = write_edited_policy(dir.path(), "explained.toml", |table| {
        set_store_value(table, "c", "class", "DERIVED_REBUILDABLE")?;
        set_store_value(table, "c", "arch_override", "test reason")
    })?;
    let plan = build_plan(&explained, &arch, dir.path())?;
    assert!(plan.is_clean(), "{:?}", plan.arch_mismatches);
    assert_eq!(plan.summary().overrides, OVERRIDE_IDS.len() + 1);
    assert!(
        plan.arch_overrides
            .iter()
            .any(|o| o.id == "c" && o.reason == "test reason" && o.arch == "EPHEMERAL")
    );

    for (name, reason) in [("no_reason.toml", None), ("blank_reason.toml", Some("  "))] {
        let edited = write_edited_policy(dir.path(), name, |table| {
            let store = find_store(table, "s")?;
            store.remove("arch_override");
            if let Some(reason) = reason {
                store.insert("arch_override".into(), toml::Value::String(reason.into()));
            }
            Ok(())
        })?;
        let plan = build_plan(&edited, &arch, dir.path())?;
        assert!(
            matches!(
                plan.arch_mismatches.as_slice(),
                [ArchMismatch::ClassDiffers { id, policy: "SOR_PERMANENT", .. }] if id == "s"
            ),
            "{name}: {:?}",
            plan.arch_mismatches
        );
        assert_eq!(plan.summary().overrides, OVERRIDE_IDS.len() - 1);
    }

    let unused = write_edited_policy(dir.path(), "unused.toml", |table| {
        set_store_value(table, "c", "arch_override", "stale reason")
    })?;
    let plan = build_plan(&unused, &arch, dir.path())?;
    assert_eq!(
        plan.arch_mismatches,
        vec![ArchMismatch::UnusedOverride {
            id: "c".to_string(),
            policy: "EPHEMERAL",
        }]
    );
    Ok(())
}

#[test]
fn an_override_may_keep_or_tighten_the_source_removal_rule_but_never_loosen_it() -> TestResult {
    let dir = TempDir::new()?;
    let arch = arch_path();
    let baseline = build_plan(&policy_path(), &arch, dir.path())?
        .summary()
        .arch_mismatch;
    let mismatches_of = |plan: &Plan, id: &str| -> Vec<ArchMismatch> {
        plan.arch_mismatches
            .iter()
            .filter(|mismatch| mismatch.store_id() == id)
            .cloned()
            .collect()
    };

    // Row n: ARCH names SOR_PERMANENT (COLD copy first), the override would unlink after grace.
    let loosened = write_edited_policy(dir.path(), "loosened.toml", |table| {
        set_store_value(table, "n", "class", "RAW_ROLLING")?;
        set_store_value(table, "n", "arch_override", "test: outbox months roll")
    })?;
    let plan = build_plan(&loosened, &arch, dir.path())?;
    assert_eq!(
        mismatches_of(&plan, "n"),
        vec![ArchMismatch::OverrideLoosensRemoval {
            id: "n".to_string(),
            arch: "SOR_PERMANENT(감사)".to_string(),
            policy: "RAW_ROLLING",
        }]
    );
    assert_eq!(plan.summary().arch_mismatch, baseline + 1);
    assert!(!plan.arch_overrides.iter().any(|o| o.id == "n"));
    let root = dir.path().to_string_lossy().into_owned();
    let (policy, arch_text) = (
        loosened.to_string_lossy().into_owned(),
        arch.to_string_lossy().into_owned(),
    );
    let args = [
        "maintain", "--plan", "--policy", &policy, "--arch", &arch_text, "--root", &root,
    ];
    let output = run_cli(dir.path(), &args)?;
    assert_eq!(output.status.code(), Some(1));

    // Same or stricter rule stays an override: f ROLLUP → SOR (same tier), c EPHEMERAL → SOR;
    // a cell naming no class ("—" row t, "원 클래스 유지" row s) takes only the strictest tier.
    for (id, class, loosens) in [
        ("f", "SOR_PERMANENT", false),
        ("c", "SOR_PERMANENT", false),
        ("c", "EVALUATION_WINDOW", false),
        ("t", "BUILD_ARTIFACT", false),
        ("t", "SOR_PERMANENT", false),
        ("t", "EVALUATION_WINDOW", true),
        ("s", "DERIVED_REBUILDABLE", true),
        ("f", "EVALUATION_WINDOW", true),
    ] {
        let edited = write_edited_policy(dir.path(), "edited.toml", |table| {
            set_store_value(table, id, "class", class)?;
            set_store_value(table, id, "arch_override", "test reason")
        })?;
        let plan = build_plan(&edited, &arch, dir.path())?;
        assert_eq!(
            mismatches_of(&plan, id).len(),
            usize::from(loosens),
            "{id} {class}: {:?}",
            plan.arch_mismatches
        );
        assert_eq!(
            plan.arch_overrides.iter().any(|o| o.id == id),
            !loosens,
            "{id} {class}"
        );
    }

    // `archive seal` runs the same comparison for its row before touching the archive root.
    let outbox = build_path(
        dir.path(),
        "data/exchange_v3/semantic/outbox/2026-09.arrows",
    );
    write_ipc(&outbox, 0, &["BTCUSDT", "ETHUSDT"])?;
    let outbox_text = outbox.to_string_lossy().into_owned();
    let real_policy = policy_path().to_string_lossy().into_owned();
    for (name, policy, refused) in [("loosened", &policy, true), ("real", &real_policy, false)] {
        let archive_root = dir.path().join(format!("archive_{name}"));
        let archive = archive_root.to_string_lossy().into_owned();
        let args = [
            "archive",
            "seal",
            "--store",
            "n",
            "--partition",
            "month=2026-09",
            "--src",
            &outbox_text,
            "--schema-version",
            "test.outbox.v1",
            "--archive-root",
            &archive,
            "--policy",
            policy,
            "--arch",
            &arch_text,
        ];
        let output = run_cli(dir.path(), &args)?;
        let stdout = String::from_utf8(output.stdout)?;
        let stderr = String::from_utf8_lossy(&output.stderr);
        if refused {
            assert_eq!(output.status.code(), Some(2), "{name}: {stdout}{stderr}");
            assert!(stderr.contains("store n"), "{name}: {stderr}");
            assert!(stderr.contains("RAW_ROLLING"), "{name}: {stderr}");
            assert!(!archive_root.exists(), "{name}: archive root created");
        } else {
            assert_eq!(output.status.code(), Some(0), "{name}: {stdout}{stderr}");
            assert!(stdout.contains("source=cold_copy_required"), "{stdout}");
        }
        assert!(outbox.is_file(), "{name}: the original was removed");
    }
    Ok(())
}

#[test]
fn bytes_belong_to_the_deepest_location_and_outside_locations_are_listed() -> TestResult {
    let root = TempDir::new()?;
    write_file(root.path(), "data/runtime_v3/ledger.sqlite3", 5)?;
    write_file(root.path(), "data/runtime_v3/ledger.sqlite3-wal", 6)?;
    write_file(
        root.path(),
        "data/lake/binance/BTCUSDT/bar_1m/year=2026/p.parquet",
        100,
    )?;
    write_file(root.path(), "data/lake/_manifests/bar_1m.json", 9)?;
    write_file(
        root.path(),
        "data/lake/tape/date=2026-09-24/hour=01.parquet",
        50,
    )?;
    write_file(root.path(), "data/lake/_catalog.duckdb", 4)?;
    write_file(root.path(), "data/lake/_staging/job1/a.arrows", 7)?;
    write_file(root.path(), "data/archive/_staging/job2/part.parquet", 8)?;
    write_file(
        root.path(),
        "data/archive/SOR_PERMANENT/n/x/part-1.parquet",
        11,
    )?;
    write_file(root.path(), "data/archive/retention_log.jsonl", 2)?;
    write_file(root.path(), "rust/target/debug/a.rlib", 3)?;
    let plan = build_plan(&policy_path(), &arch_path(), root.path())?;
    let bytes = |id: &str| find_row(&plan, id).map(|row| row.usage.bytes);
    assert_eq!(bytes("a")?, 11);
    assert_eq!(bytes("f")?, 109);
    assert_eq!(bytes("i")?, 50);
    assert_eq!(bytes("j")?, 0);
    assert_eq!(bytes("r")?, 4);
    assert_eq!(bytes("g")?, 15);
    assert_eq!(bytes("s")?, 13);
    assert_eq!(bytes("u")?, 3);
    let j = find_row(&plan, "j")?;
    assert_eq!(
        j.usage.shared.first().map(|(_, owner)| owner.as_str()),
        Some("i")
    );
    let w = find_row(&plan, "w")?;
    assert_eq!(w.usage.unmeasured.len(), 1);
    assert_eq!(find_row(&plan, "v")?.usage.unmeasured.len(), 2);
    assert_eq!(
        find_zone(&plan, "Z2").map(|z| (z.used, z.partial))?,
        (50, false)
    );
    assert_eq!(find_zone(&plan, "Z1")?.used, 113);
    // Row a (11) plus the archive copy of row n (11), which counts in n's zone.
    assert_eq!(
        find_zone(&plan, "Z5").map(|z| (z.used, z.archive_bytes))?,
        (22, 11)
    );
    assert!(find_zone(&plan, "Z12")?.partial);
    assert_eq!(plan.unattributed.bytes, 0);
    Ok(())
}

#[test]
fn archive_copies_count_in_the_origin_zone_and_uncovered_data_bytes_are_unattributed() -> TestResult
{
    let root = TempDir::new()?;
    let archived = [
        (
            "data/archive/SOR_PERMANENT/e/year=2026/month=09/part-1.parquet",
            17,
        ),
        ("data/archive/SOR_PERMANENT/d/year=2026/part-1.parquet", 3),
        ("data/archive/.writer.lock", 1),
        ("data/archive/_manifest/e.json", 4),
        ("data/archive/pt_legacy_20260923/old/x.bin", 5),
        ("data/archive/SOR_PERMANENT/zz/p.parquet", 6),
        ("data/archive/notes.txt", 2),
        ("data/runtime.sqlite3", 23),
        ("data/replay/runs/r1/store.sqlite3", 7),
        ("data/runtime_v3/ledger.sqlite3", 5),
        ("data/runtime_v3/stray.bin", 9),
        ("rust/target/x", 3),
        ("python/other.bin", 100),
    ];
    for (relative, len) in archived {
        write_file(root.path(), relative, len)?;
    }
    let plan = build_plan(&policy_path(), &arch_path(), root.path())?;
    // Row s: copies of e (17) and d (3), writer lock (1), manifest (4); legacy excluded.
    assert_eq!(find_row(&plan, "s")?.usage.bytes, 25);
    let z5 = find_zone(&plan, "Z5")?;
    assert_eq!((z5.used, z5.archive_bytes), (5 + 17, 17));
    assert!(
        z5.stores.iter().any(|store| store == "s:e"),
        "{:?}",
        z5.stores
    );
    let shares: Vec<(&str, Option<&str>, u64)> = plan
        .archives
        .iter()
        .flat_map(|archive| &archive.shares)
        .map(|share| (share.origin.as_str(), share.zone.as_deref(), share.bytes))
        .collect();
    assert_eq!(shares, vec![("d", None, 3), ("e", Some("Z5"), 17)]);
    assert_eq!(
        plan.unattributed.entries,
        vec![
            ("data/replay".to_string(), 7),
            ("data/runtime.sqlite3".to_string(), 23),
            ("data/runtime_v3".to_string(), 9),
            ("data/archive/SOR_PERMANENT/zz".to_string(), 6),
            ("data/archive/notes.txt".to_string(), 2),
            ("data/archive/pt_legacy_20260923".to_string(), 5),
        ]
    );
    assert_eq!(plan.unattributed.bytes, 7 + 23 + 9 + 6 + 2 + 5);
    // Unattributed bytes are information: the plan stays clean.
    assert!(plan.is_clean());
    let report = build_plan_report(&plan);
    assert!(
        report.contains("archive s data/archive: d 3B -> no zone, e 17B -> Z5; legacy 13B"),
        "{report}"
    );
    assert!(report.ends_with("unattributed_bytes=52\n"), "{report}");
    Ok(())
}

#[test]
fn links_are_unmeasured_never_zero() -> TestResult {
    let root = TempDir::new()?;
    let target = root.path().join("link_target");
    write_file(&target, "x.bin", 50)?;
    fs::create_dir_all(build_path(root.path(), "data/runtime_v3"))?;
    fs::create_dir_all(build_path(root.path(), "data/lake/tape"))?;
    create_dir_link(
        &build_path(root.path(), "data/runtime_v3/checkpoints"),
        &target,
    )?;
    create_dir_link(&build_path(root.path(), "data/lake/tape/linked"), &target)?;
    write_file(
        root.path(),
        "data/lake/tape/date=2026-09-23/hour=01.parquet",
        8,
    )?;
    let plan = build_plan(&policy_path(), &arch_path(), root.path())?;
    let b = find_row(&plan, "b")?;
    assert_eq!(b.usage.bytes, 0);
    assert_eq!(
        b.usage.unmeasured,
        vec![(
            "data/runtime_v3/checkpoints".to_string(),
            UnmeasuredReason::Link
        )]
    );
    assert!(find_zone(&plan, "Z5")?.partial);
    let i = find_row(&plan, "i")?;
    assert_eq!(i.usage.bytes, 8);
    assert_eq!(
        i.usage.unmeasured,
        vec![("data/lake/tape/linked".to_string(), UnmeasuredReason::Link)]
    );
    assert_eq!(
        find_zone(&plan, "Z2").map(|z| (z.used, z.partial))?,
        (8, true)
    );
    Ok(())
}

#[test]
fn cli_plan_prints_the_summary_line_and_exits_by_defects() -> TestResult {
    let dir = TempDir::new()?;
    let root = dir.path().to_string_lossy().into_owned();
    let policy = policy_path().to_string_lossy().into_owned();
    let arch = arch_path().to_string_lossy().into_owned();
    let args = [
        "maintain", "--plan", "--policy", &policy, "--arch", &arch, "--root", &root,
    ];
    let output = run_cli(dir.path(), &args)?;
    let stdout = String::from_utf8(output.stdout)?;
    let clean_line = format!("{CLEAN_COUNTS} overrides=4 unattributed_bytes=0");
    assert_eq!(stdout.lines().last(), Some(clean_line.as_str()), "{stdout}");
    assert_eq!(output.status.code(), Some(0));

    let broken = write_edited_policy(dir.path(), "broken.toml", |table| {
        set_store_value(table, "c", "writer", " ")
    })?;
    let broken = broken.to_string_lossy().into_owned();
    let args = [
        "maintain", "--plan", "--policy", &broken, "--arch", &arch, "--root", &root,
    ];
    let output = run_cli(dir.path(), &args)?;
    let stdout = String::from_utf8(output.stdout)?;
    assert_eq!(
        stdout.lines().last(),
        Some(
            "unbounded=0 unowned=1 no_consumer=0 arch_mismatch=0 overrides=4 unattributed_bytes=0"
        )
    );
    assert_eq!(output.status.code(), Some(1));
    Ok(())
}

#[test]
fn cli_plan_exits_1_on_a_defect_outside_the_summary_counts() -> TestResult {
    let dir = TempDir::new()?;
    let root = dir.path().to_string_lossy().into_owned();
    let arch = arch_path().to_string_lossy().into_owned();
    let zone_sum = write_edited_policy(dir.path(), "zone_sum.toml", |table| {
        table.insert("budget_total".into(), toml::Value::String("77GB".into()));
        Ok(())
    })?;
    let zone_sum = zone_sum.to_string_lossy().into_owned();
    let args = [
        "maintain", "--plan", "--policy", &zone_sum, "--arch", &arch, "--root", &root,
    ];
    let output = run_cli(dir.path(), &args)?;
    let stdout = String::from_utf8(output.stdout)?;
    let mut lines = stdout.lines().rev();
    let clean_line = format!("{CLEAN_COUNTS} overrides=4 unattributed_bytes=0");
    assert_eq!(lines.next(), Some(clean_line.as_str()), "{stdout}");
    assert_eq!(lines.next(), Some("other_defects=1"), "{stdout}");
    assert!(stdout.contains("zone_sum_mismatch"), "{stdout}");
    assert_eq!(output.status.code(), Some(1));
    Ok(())
}

#[test]
fn cli_archive_seal_then_verify_round_trip() -> TestResult {
    let dir = TempDir::new()?;
    let tape = build_path(dir.path(), "data/runtime_v3/tape/20260924");
    let first = tape.join("00.arrows");
    let second = tape.join("01.arrows");
    write_ipc(&first, 0, &["BTCUSDT", "ETHUSDT", "XRPUSDT"])?;
    write_ipc(&second, 3_600_000_000, &["ETHUSDT", "SOLUSDT"])?;
    let archive_root = dir.path().join("archive");
    let archive = archive_root.to_string_lossy().into_owned();
    let policy = policy_path().to_string_lossy().into_owned();
    let arch = arch_path().to_string_lossy().into_owned();
    let (first, second) = (
        first.to_string_lossy().into_owned(),
        second.to_string_lossy().into_owned(),
    );
    let seal = [
        "archive",
        "seal",
        "--store",
        "h",
        "--partition",
        "date=2026-09-24",
        "--src",
        &first,
        &second,
        "--schema-version",
        "test.tape.v1",
        "--archive-root",
        &archive,
        "--policy",
        &policy,
        "--arch",
        &arch,
    ];
    let output = run_cli(dir.path(), &seal)?;
    let stdout = String::from_utf8(output.stdout)?;
    assert_eq!(
        output.status.code(),
        Some(0),
        "{stdout}{}",
        String::from_utf8_lossy(&output.stderr)
    );
    assert_eq!(
        stdout.split_whitespace().last(),
        Some("removed_log_tail_bytes=0"),
        "{stdout}"
    );
    let field = |key: &str| {
        stdout
            .split_whitespace()
            .find_map(|part| part.strip_prefix(key))
            .map(str::to_string)
            .ok_or_else(|| format!("{key} missing in {stdout}"))
    };
    let job_id = field("job_id=")?;
    assert_eq!(field("rows=")?, "5");
    assert_eq!(field("state=")?, "verified");
    assert_eq!(field("source=")?, "grace_pending_ms=86400000");
    let dst = PathBuf::from(field("dst=")?);
    assert!(dst.starts_with(&archive_root) && dst.is_file(), "{dst:?}");
    assert!(dst.to_string_lossy().contains("RAW_ROLLING"), "{dst:?}");
    assert!(Path::new(&first).is_file() && Path::new(&second).is_file());

    let verify = [
        "archive",
        "verify",
        "--store",
        "h",
        "--job",
        &job_id,
        "--archive-root",
        &archive,
    ];
    let output = run_cli(dir.path(), &verify)?;
    assert_eq!(
        String::from_utf8(output.stdout)?.trim_end(),
        "rows_equal=true logical_hash_equal=true sha256_equal=true"
    );
    assert_eq!(output.status.code(), Some(0));

    let mut tampered = fs::read(&dst)?;
    tampered.push(0);
    fs::write(&dst, tampered)?;
    let output = run_cli(dir.path(), &verify)?;
    assert_eq!(
        String::from_utf8(output.stdout)?.trim_end(),
        "rows_equal=false logical_hash_equal=false sha256_equal=false"
    );
    assert_eq!(output.status.code(), Some(1));

    let unknown = [
        "archive",
        "verify",
        "--store",
        "h",
        "--job",
        "0000",
        "--archive-root",
        &archive,
    ];
    assert_eq!(run_cli(dir.path(), &unknown)?.status.code(), Some(2));
    Ok(())
}

#[test]
fn cli_archive_seal_refusals_exit_2_without_creating_the_archive_root() -> TestResult {
    let dir = TempDir::new()?;
    let text = |path: PathBuf| path.to_string_lossy().into_owned();
    let tape_src = build_path(dir.path(), "data/runtime_v3/tape/20260924/00.arrows");
    let target_src = build_path(dir.path(), "rust/target/debug/00.arrows");
    let outside_src = build_path(dir.path(), "elsewhere/00.arrows");
    for source in [&tape_src, &target_src, &outside_src] {
        write_ipc(source, 0, &["BTCUSDT"])?;
    }
    // Five `..` climb from the tape file back to the temp root: a real file outside row h.
    let climbing_src = format!(
        "{}/../../../../../elsewhere/00.arrows",
        text(tape_src.clone())
    );
    let (tape_src, target_src, outside_src) = (text(tape_src), text(target_src), text(outside_src));
    let (tape, target, outside, climbing) = (
        tape_src.as_str(),
        target_src.as_str(),
        outside_src.as_str(),
        climbing_src.as_str(),
    );
    let real_policy = text(policy_path());
    let arch = text(arch_path());
    let defective = text(write_edited_policy(
        dir.path(),
        "defective.toml",
        |table| set_store_value(table, "c", "writer", " "),
    )?);
    let absolute_row = text(write_edited_policy(dir.path(), "absolute.toml", |table| {
        set_store_value(table, "h", "path", "C:/pt/<고정 이름>/<HH>.arrows")
    })?);
    let (real, defective, absolute_row) = (
        real_policy.as_str(),
        defective.as_str(),
        absolute_row.as_str(),
    );
    let not_under_h = "is not under a location of store h";
    let cases: [(&str, &str, &str, Vec<&str>, &str); 8] = [
        ("defective", defective, "h", vec![tape], "defect"),
        (
            "build_artifact",
            real,
            "u",
            vec![target],
            "BUILD_ARTIFACT is not an archive target",
        ),
        (
            "absolute_build_artifact",
            real,
            "w",
            vec![tape],
            "BUILD_ARTIFACT",
        ),
        ("unknown", real, "zz", vec![tape], "is not a row"),
        ("outside", real, "h", vec![outside], not_under_h),
        ("climbing", real, "h", vec![climbing], not_under_h),
        ("duplicate", real, "h", vec![tape, tape], "listed twice"),
        (
            "absolute_row",
            absolute_row,
            "h",
            vec![tape],
            "has no location inside the repository",
        ),
    ];
    for (name, policy, store, sources, reason) in cases {
        let archive_root = dir.path().join(format!("archive_{name}"));
        let archive = text(archive_root.clone());
        let mut args = vec!["archive", "seal", "--store", store];
        args.extend(["--partition", "date=2026-09-24", "--src"]);
        args.extend(sources);
        args.extend([
            "--schema-version",
            "test.v1",
            "--archive-root",
            archive.as_str(),
        ]);
        args.extend(["--policy", policy, "--arch", arch.as_str()]);
        let output = run_cli(dir.path(), &args)?;
        let stderr = String::from_utf8_lossy(&output.stderr);
        assert_eq!(output.status.code(), Some(2), "{name}: {stderr}");
        assert!(stderr.contains(reason), "{name}: {stderr}");
        assert!(!archive_root.exists(), "{name}: archive root created");
    }
    Ok(())
}
