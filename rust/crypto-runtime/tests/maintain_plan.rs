//! `maintain --plan|--once` and `archive seal|verify` (ARCHITECTURE.md §3-2 · §3-3 · §3-6 · §3-7
//! · §4-2).
//!
//! The real `config/v3/storage_policy.toml` and `ARCHITECTURE.md` are read-only inputs; every byte
//! measurement and every archive write happens in a `TempDir`.
use std::error::Error;
use std::fs::{self, File};
use std::io;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use arrow::array::{ArrayRef, Int64Array, StringArray};
use arrow::datatypes::{DataType, Field, Schema};
use arrow::ipc::writer::StreamWriter;
use arrow::record_batch::RecordBatch;
use crypto_domain::canonical::encode_canonical;
use crypto_runtime::archive::{SealCommand, execute_archive_seal};
use crypto_runtime::error::StorageCommandError;
use crypto_runtime::maintain::arch_table::ArchMismatch;
use crypto_runtime::maintain::disk_usage::UnmeasuredReason;
use crypto_runtime::maintain::once::{
    LakeStagingStatus, MaintenanceStatus, OnceCommand, build_once_json, build_once_report,
    build_once_summary_line, evaluate_watermark, execute_maintenance_once,
};
use crypto_runtime::maintain::plan_json::build_plan_json;
use crypto_runtime::maintain::{Plan, RowPlan, ZonePlan, build_plan, build_plan_report};
use crypto_store::lake::LakeStagingCleanup;
use crypto_store::retention::{
    DEFAULT_SOURCE_REMOVAL_GRACE_MS, FreeSpaceProbe, JobState, PendingWork,
    UNMARKED_STAGING_TTL_MS, load_storage_policy, manifest_path,
};
use serde_json::{Value, json};
use tempfile::TempDir;

type TestResult = Result<(), Box<dyn Error>>;

/// Summary line of the real policy on an empty root (the first four counts decide the exit code).
const CLEAN_SUMMARY: &str =
    "unbounded=0 unowned=0 no_consumer=0 arch_mismatch=0 overrides=4 exempt=4 unattributed_bytes=0";
/// Rows whose class the ARCH §3-2 class cell does not name, each with an `arch_override` reason.
const OVERRIDE_IDS: [&str; 4] = ["b", "q", "s", "t"];
/// BUILD_ARTIFACT rows without a reader (ARCH reader "—"), exempt from the consumer rule.
const EXEMPT_IDS: [&str; 4] = ["t", "u", "v", "w"];
const T0: i64 = 1_790_000_000_000;
const GRACE: i64 = DEFAULT_SOURCE_REMOVAL_GRACE_MS;
const GB: u64 = 1 << 30;

/// Free-space probe answering a fixed figure (`None` = the reading fails).
struct FixedFreeSpace(Option<u64>);

impl FreeSpaceProbe for FixedFreeSpace {
    fn read_available_bytes(&self, _path: &Path) -> io::Result<u64> {
        self.0.ok_or_else(|| io::Error::other("probe failure"))
    }
}

const PLENTY: FixedFreeSpace = FixedFreeSpace(Some(500 * GB));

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
    assert_eq!(plan.consumer_exempt, EXEMPT_IDS);
    assert_eq!(plan.summary().to_string(), CLEAN_SUMMARY);
    let ids: Vec<&str> = plan.rows.iter().map(|row| row.id.as_str()).collect();
    // Rows a~y plus z (피드) and ab (매크로), added 2026-10-07.
    let expected: Vec<String> = ('a'..='z')
        .map(String::from)
        .chain(["ab".to_string()])
        .collect();
    assert_eq!(ids, expected);
    assert_eq!(plan.zones.len(), 12);
    assert_eq!(plan.budget_total, 76 * (1 << 30) + (1 << 29));
    assert!(plan.rows.iter().all(|row| row.usage.bytes == 0));
    assert_eq!(plan.unattributed.bytes, 0);
    Ok(())
}

#[test]
fn readers_follow_the_arch_cell_build_artifacts_are_exempt_and_a_deleted_row_is_a_mismatch()
-> TestResult {
    let dir = TempDir::new()?;
    // Row o: the ARCH cell names crypto_semantic; no reader = no_consumer and a readers mismatch.
    let no_readers = write_edited_policy(dir.path(), "no_readers.toml", |table| {
        find_store(table, "o")?.insert("readers".into(), toml::Value::Array(Vec::new()));
        Ok(())
    })?;
    let plan = build_plan(&no_readers, &arch_path(), dir.path())?;
    assert_eq!(summary_counts(&plan), (0, 0, 1, 1));
    assert!(
        matches!(plan.arch_mismatches.as_slice(), [ArchMismatch::ReadersDiffer { id, .. }] if id == "o"),
        "{:?}",
        plan.arch_mismatches
    );
    assert!(!plan.is_clean());

    // Row u: the ARCH cell is "—"; a reader only in the policy is a mismatch, not an exemption.
    let consumer = write_edited_policy(dir.path(), "consumer.toml", |table| {
        let readers = vec![toml::Value::String("cargo(증분 빌드)".into())];
        find_store(table, "u")?.insert("readers".into(), toml::Value::Array(readers));
        Ok(())
    })?;
    let plan = build_plan(&consumer, &arch_path(), dir.path())?;
    assert_eq!(
        plan.arch_mismatches,
        vec![ArchMismatch::ReadersDiffer {
            id: "u".to_string(),
            arch: "—".to_string(),
            policy: vec!["cargo(증분 빌드)".to_string()],
        }]
    );
    assert_eq!(plan.summary().exempt, EXEMPT_IDS.len() - 1);
    assert_eq!(plan.summary().no_consumer, 0);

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

    // Row f receives registry streams R1, R3~R6, R9, R10, R12~R19 (§3-3): removing it
    // also unroutes them.
    let unrouted = write_edited_policy(dir.path(), "unrouted.toml", |table| {
        remove_store(table, "f")
    })?;
    let plan = build_plan(&unrouted, &arch_path(), dir.path())?;
    assert_eq!(
        plan.summary().arch_mismatch,
        1 + 15,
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
        // A staging-export row keeps the class rule for its copy: SOR → RAW_ROLLING loosens.
        ("x", "RAW_ROLLING", true),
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
    write_file(root.path(), "data/lake/_catalog/gen-000001.duckdb", 4)?;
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
    assert_eq!(stdout.lines().last(), Some(CLEAN_SUMMARY), "{stdout}");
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
            "unbounded=0 unowned=1 no_consumer=0 arch_mismatch=0 overrides=4 exempt=4 unattributed_bytes=0"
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
    assert_eq!(lines.next(), Some(CLEAN_SUMMARY), "{stdout}");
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

// ---------------------------------------------------------------- plan JSON (desk SCR-06)

#[test]
fn plan_json_carries_rows_zones_budget_summary_and_unattributed() -> TestResult {
    let dir = TempDir::new()?;
    write_file(dir.path(), "data/runtime_v3/ledger.sqlite3", 5)?;
    write_file(dir.path(), "data/runtime.sqlite3", 23)?;
    let plan = build_plan(&policy_path(), &arch_path(), dir.path())?;
    let value = build_plan_json(&plan);
    assert_eq!(value["clean"], true);
    assert_eq!(value["summary"]["exempt"], 4);
    assert_eq!(value["summary"]["arch_mismatch"], 0);
    assert_eq!(value["summary"]["unattributed_bytes"], 23);
    let rows = value["rows"].as_array().ok_or("rows")?;
    assert_eq!(rows.len(), 27);
    assert_eq!(
        (&rows[0]["id"], &rows[0]["bytes"], &rows[0]["alarm_bytes"]),
        (&json!("a"), &json!(5), &json!(GB))
    );
    let row_t = rows.iter().find(|row| row["id"] == "t").ok_or("row t")?;
    assert_eq!(row_t["consumer_exempt"], true);
    let zones = value["zones"].as_array().ok_or("zones")?;
    assert_eq!(zones.len(), 12);
    let z5 = zones.iter().find(|zone| zone["id"] == "Z5").ok_or("Z5")?;
    assert_eq!(
        (&z5["used_bytes"], &z5["status"]),
        (&json!(5), &json!("ok"))
    );
    assert_eq!(value["budget"]["used_bytes"], 5);
    assert_eq!(
        value["unattributed"]["entries"],
        json!([{"path": "data/runtime.sqlite3", "bytes": 23}])
    );

    // The CLI prints the same document with the text report's exit code.
    let (root, policy, arch) = (
        dir.path().to_string_lossy().into_owned(),
        policy_path().to_string_lossy().into_owned(),
        arch_path().to_string_lossy().into_owned(),
    );
    let args = [
        "maintain", "--plan", "--json", "--policy", &policy, "--arch", &arch, "--root", &root,
    ];
    let output = run_cli(dir.path(), &args)?;
    assert_eq!(output.status.code(), Some(0));
    assert_eq!(serde_json::from_slice::<Value>(&output.stdout)?, value);
    Ok(())
}

// ---------------------------------------------------------------- staging exports (rows x·y)

fn seal_command(root: &Path, store: &str, partition: &str, sources: Vec<PathBuf>) -> SealCommand {
    SealCommand {
        policy_path: policy_path(),
        arch_path: arch_path(),
        archive_root: build_path(root, "data/archive"),
        repo_root: root.to_path_buf(),
        store_id: store.to_string(),
        partition: partition.to_string(),
        schema_version: "test.v1".to_string(),
        sources,
    }
}

#[test]
fn staging_export_rows_are_measured_sealed_into_their_class_and_dropped_after_grace() -> TestResult
{
    let dir = TempDir::new()?;
    let root = dir.path();
    let evidence = build_path(
        root,
        "data/archive/_legacy_staging/evidence/job-1/fills.arrows",
    );
    let diagnostic = build_path(
        root,
        "data/archive/_legacy_staging/diagnostic/job-2/availability.arrows",
    );
    write_ipc(&evidence, 0, &["BTCUSDT", "ETHUSDT"])?;
    write_ipc(&diagnostic, 0, &["SOLUSDT"])?;
    let plan = build_plan(&policy_path(), &arch_path(), root)?;
    assert_eq!(
        find_row(&plan, "x")?.usage.bytes,
        fs::metadata(&evidence)?.len()
    );
    assert_eq!(
        find_row(&plan, "y")?.usage.bytes,
        fs::metadata(&diagnostic)?.len()
    );
    assert!(
        plan.unattributed.entries.is_empty(),
        "{:?}",
        plan.unattributed.entries
    );

    // Row y's location does not cover row x's staging.
    let command = seal_command(root, "y", "source=runtime", vec![evidence.clone()]);
    let result = execute_archive_seal(&command, &PLENTY, T0);
    assert!(
        matches!(result, Err(StorageCommandError::SourceOutsideStore { .. })),
        "{result:?}"
    );
    let archive = build_path(root, "data/archive");
    for (store, source, class) in [
        ("x", &evidence, "SOR_PERMANENT"),
        ("y", &diagnostic, "RAW_ROLLING"),
    ] {
        let command = seal_command(root, store, "source=runtime", vec![source.clone()]);
        let sealed = execute_archive_seal(&command, &PLENTY, T0)?;
        assert_eq!(sealed.state, JobState::Verified, "{store}");
        assert!(
            sealed.dst_path.starts_with(archive.join(class).join(store)),
            "{:?}",
            sealed.dst_path
        );
        let removed = execute_archive_seal(&command, &PLENTY, T0 + GRACE)?;
        assert_eq!(removed.state, JobState::SourceRemoved, "{store}");
        assert!(!source.exists(), "{store}: staging export kept");
        assert!(sealed.dst_path.is_file(), "{store}: copy lost");
    }
    // The copies count as archive shares outside B_v3; the empty staging parent is not legacy.
    let plan = build_plan(&policy_path(), &arch_path(), root)?;
    let shares: Vec<(&str, Option<&str>)> = plan
        .archives
        .iter()
        .flat_map(|archive| &archive.shares)
        .map(|share| (share.origin.as_str(), share.zone.as_deref()))
        .collect();
    assert_eq!(shares, vec![("x", None), ("y", None)]);
    assert!(
        plan.unattributed.entries.is_empty(),
        "{:?}",
        plan.unattributed.entries
    );
    assert!(plan.is_clean());
    Ok(())
}

// ---------------------------------------------------------------- maintain --once

#[test]
fn watermark_takes_the_most_severe_step_that_holds_and_a_census_failure_is_w1() -> TestResult {
    let policy = load_storage_policy(&policy_path())?;
    let total = policy.budget_total.0;
    let at_least = |pct: u64| (total * pct).div_ceil(100);
    let level = |used: u64, free: Option<u64>| {
        evaluate_watermark(&policy.watermarks, used, total, free)
            .map(|level| (level.id, level.reasons))
    };
    let id = |used: u64, free: Option<u64>| level(used, free).map(|(id, _)| id);
    let w = |name: &str| Some(name.to_string());
    assert_eq!(id(0, Some(50 * GB)), w("W0"));
    assert_eq!(id(0, Some(50 * GB - 1)), w("W1"));
    assert_eq!(id(0, Some(30 * GB - 1)), w("W2"));
    assert_eq!(id(0, Some(20 * GB - 1)), w("W3"));
    assert_eq!(id(0, Some(10 * GB - 1)), w("W4"));
    assert_eq!(id(at_least(80) - 1, Some(100 * GB)), w("W0"));
    assert_eq!(id(at_least(80), Some(100 * GB)), w("W1"));
    assert_eq!(id(at_least(95), Some(100 * GB)), w("W4"));
    // The more severe axis applies.
    assert_eq!(id(at_least(85), Some(15 * GB)), w("W3"));
    assert_eq!(id(at_least(90), Some(40 * GB)), w("W3"));
    // Unreadable free bytes = W1 (§4-2), never milder than what the budget axis says.
    assert_eq!(
        level(0, None),
        Some(("W1".to_string(), vec!["census_failed".to_string()]))
    );
    assert_eq!(id(at_least(95), None), w("W4"));
    assert_eq!(evaluate_watermark(&[], 0, total, None), None);
    Ok(())
}

fn once_command(root: &Path, dry_run: bool) -> OnceCommand {
    OnceCommand {
        policy_path: policy_path(),
        arch_path: arch_path(),
        repo_root: root.to_path_buf(),
        dry_run,
    }
}

#[test]
fn maintain_once_removes_due_staging_exports_and_refuses_a_job_its_row_does_not_cover() -> TestResult
{
    let dir = TempDir::new()?;
    let root = dir.path();
    let evidence = build_path(
        root,
        "data/archive/_legacy_staging/evidence/job-1/fills.arrows",
    );
    let tape = build_path(root, "data/runtime_v3/tape/20260924/00.arrows");
    write_ipc(&evidence, 0, &["BTCUSDT", "ETHUSDT"])?;
    write_ipc(&tape, 0, &["BTCUSDT"])?;
    let evidence_bytes = fs::metadata(&evidence)?.len();
    let seal_x = seal_command(root, "x", "source=runtime", vec![evidence.clone()]);
    let seal_h = seal_command(root, "h", "date=2026-09-24", vec![tape.clone()]);
    execute_archive_seal(&seal_x, &PLENTY, T0)?;
    execute_archive_seal(&seal_h, &PLENTY, T0)?;

    // Row h's manifest edited to name a file outside row h (same bytes, so the same sha256).
    let archive = build_path(root, "data/archive");
    let foreign = build_path(root, "elsewhere/00.arrows");
    fs::create_dir_all(foreign.parent().ok_or("no parent")?)?;
    fs::copy(&tape, &foreign)?;
    let h_manifest = manifest_path(&archive, "h");
    let mut manifest: Value = serde_json::from_slice(&fs::read(&h_manifest)?)?;
    manifest["jobs"][0]["sources"][0]["path"] = json!(foreign.to_string_lossy());
    fs::write(&h_manifest, encode_canonical(&manifest)?)?;

    // Before the grace nothing is pending: no byte written.
    let log = archive.join("retention_log.jsonl");
    let log_before = fs::read(&log)?;
    let report = execute_maintenance_once(&once_command(root, false), &PLENTY, T0 + GRACE - 1)?;
    assert!(report.is_clean());
    assert_eq!(
        report.maintenance,
        MaintenanceStatus::Done(Default::default())
    );
    assert_eq!(fs::read(&log)?, log_before);

    // Dry run at the grace: two removals pending, h would be refused, nothing written.
    let report = execute_maintenance_once(&once_command(root, true), &PLENTY, T0 + GRACE)?;
    let MaintenanceStatus::Planned { plan, refusals } = &report.maintenance else {
        return Err(format!("{:?}", report.maintenance).into());
    };
    assert_eq!(plan.pending.len(), 2);
    assert_eq!(
        refusals
            .iter()
            .map(|(job, _)| job.store.as_str())
            .collect::<Vec<_>>(),
        vec!["h"]
    );
    assert!(!report.is_clean());
    assert!(evidence.exists());
    assert_eq!(fs::read(&log)?, log_before);

    // The run: row x's staging export goes, row h's job is refused and both of its files stay.
    let report = execute_maintenance_once(&once_command(root, false), &PLENTY, T0 + GRACE)?;
    let MaintenanceStatus::Done(outcome) = &report.maintenance else {
        return Err(format!("{:?}", report.maintenance).into());
    };
    assert_eq!(outcome.applied.len(), 1);
    assert_eq!(
        (
            outcome.applied[0].job.store.as_str(),
            outcome.applied[0].job.work
        ),
        ("x", PendingWork::SourceRemoval)
    );
    assert_eq!(outcome.refused.len(), 1);
    assert!(
        outcome.refused[0]
            .reason
            .contains("is not under a location of store h"),
        "{}",
        outcome.refused[0].reason
    );
    assert!(!evidence.exists(), "due staging export kept");
    assert!(
        tape.exists() && foreign.exists(),
        "a refused job lost a file"
    );
    assert!(!report.is_clean());
    let line = build_once_summary_line(&report);
    assert!(
        line.starts_with("mode=once watermark=W0 free_bytes=536870912000 "),
        "{line}"
    );
    assert!(
        line.ends_with(&format!(
            "runway=unmeasured maintenance=done source_removals=1 source_bytes={evidence_bytes} log_records=1 orphan_staging=0 lake_staging=done lake_orphan_staging=0 refused=1 stalled=0 removed_log_tail_bytes=0"
        )),
        "{line}"
    );
    Ok(())
}

#[test]
fn maintain_once_reports_a_failed_job_as_stalled_and_exits_1_on_every_run_until_it_is_resealed()
-> TestResult {
    let dir = TempDir::new()?;
    let root = dir.path();
    let tape = build_path(root, "data/runtime_v3/tape/20260924/00.arrows");
    write_ipc(&tape, 0, &["BTCUSDT", "ETHUSDT"])?;
    let seal_h = seal_command(root, "h", "date=2026-09-24", vec![tape.clone()]);
    let sealed = execute_archive_seal(&seal_h, &PLENTY, T0)?;
    let mut bytes = fs::read(&sealed.dst_path)?;
    let middle = bytes.len() / 2;
    bytes[middle] ^= 0xff;
    fs::write(&sealed.dst_path, &bytes)?;

    // The run at the grace: re-verification fails, the job is refused and stalled.
    let report = execute_maintenance_once(&once_command(root, false), &PLENTY, T0 + GRACE)?;
    let line = build_once_summary_line(&report);
    assert!(
        line.ends_with("refused=1 stalled=1 removed_log_tail_bytes=0"),
        "{line}"
    );
    assert!(!report.is_clean());
    assert!(tape.exists(), "the source of a failed job was removed");

    // Every later run reports it again, dry run included; nothing is pending, nothing is written.
    let h_manifest = manifest_path(&build_path(root, "data/archive"), "h");
    let manifest_before = fs::read(&h_manifest)?;
    for dry_run in [false, true] {
        let report =
            execute_maintenance_once(&once_command(root, dry_run), &PLENTY, T0 + 2 * GRACE)?;
        assert!(!report.is_clean(), "dry_run={dry_run}");
        let line = build_once_summary_line(&report);
        assert!(
            line.ends_with("refused=0 stalled=1 removed_log_tail_bytes=0"),
            "{line}"
        );
        let text = build_once_report(&report);
        assert!(
            text.contains(&format!("stalled failed h {}", sealed.job_id)),
            "{text}"
        );
        let value = build_once_json(&report);
        assert_eq!(value["clean"], false);
        assert_eq!(value["summary"]["stalled"], 1);
        let stalled = &value["maintenance"]["stalled"][0];
        assert_eq!(stalled["job_id"], sealed.job_id.as_str());
        assert_eq!(stalled["state"], "failed");
        assert_eq!(stalled["verify"]["sha256_equal"], false);
    }
    assert_eq!(fs::read(&h_manifest)?, manifest_before, "reporting wrote");

    let (root_text, policy, arch) = (
        root.to_string_lossy().into_owned(),
        policy_path().to_string_lossy().into_owned(),
        arch_path().to_string_lossy().into_owned(),
    );
    let args = [
        "maintain",
        "--once",
        "--dry-run",
        "--policy",
        &policy,
        "--arch",
        &arch,
        "--root",
        &root_text,
    ];
    let output = run_cli(root, &args)?;
    let stdout = String::from_utf8(output.stdout)?;
    assert_eq!(output.status.code(), Some(1), "{stdout}");
    assert!(
        stdout
            .lines()
            .last()
            .is_some_and(|last| last.contains(" stalled=1 ")),
        "{stdout}"
    );

    // A new seal of the same source retries the job: the report is clean again.
    assert_eq!(
        execute_archive_seal(&seal_h, &PLENTY, T0 + 2 * GRACE)?.state,
        JobState::Verified
    );
    let report = execute_maintenance_once(&once_command(root, true), &PLENTY, T0 + 2 * GRACE)?;
    assert!(report.is_clean(), "{}", build_once_report(&report));
    Ok(())
}

#[test]
fn cli_maintain_once_writes_nothing_without_pending_work_and_prints_json_on_request() -> TestResult
{
    let dir = TempDir::new()?;
    let (root, policy, arch) = (
        dir.path().to_string_lossy().into_owned(),
        policy_path().to_string_lossy().into_owned(),
        arch_path().to_string_lossy().into_owned(),
    );
    let base = ["--policy", &policy, "--arch", &arch, "--root", &root];
    let output = run_cli(dir.path(), &[&["maintain", "--once"][..], &base].concat())?;
    let stdout = String::from_utf8(output.stdout)?;
    assert_eq!(
        output.status.code(),
        Some(0),
        "{stdout}{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let last = stdout.lines().last().ok_or("no output")?;
    assert!(last.starts_with("mode=once watermark=W"), "{last}");
    assert!(
        last.ends_with(
            "maintenance=done source_removals=0 source_bytes=0 log_records=0 orphan_staging=0 lake_staging=done lake_orphan_staging=0 refused=0 stalled=0 removed_log_tail_bytes=0"
        ),
        "{last}"
    );
    assert!(!dir.path().join("data").exists(), "a quiet run wrote");

    let args = [&["maintain", "--once", "--dry-run", "--json"][..], &base].concat();
    let output = run_cli(dir.path(), &args)?;
    assert_eq!(output.status.code(), Some(0));
    let value: Value = serde_json::from_slice(&output.stdout)?;
    assert_eq!(value["mode"], "dry_run");
    assert_eq!(value["maintenance"]["status"], "planned");
    assert_eq!(value["maintenance"]["lake_staging"]["status"], "planned");
    assert_eq!(value["summary"]["lake_orphan_staging"], 0);
    assert_eq!(value["census"]["zones"].as_array().map(Vec::len), Some(12));
    assert_eq!(value["census"]["free_space_interval_ms"], 30_000);
    assert_eq!(value["census"]["zone_bytes_interval_ms"], 300_000);
    assert!(value["census"]["runway_days"].is_null());
    assert!(!dir.path().join("data").exists(), "a dry run wrote");

    // --dry-run belongs to --once; --plan and --once exclude each other.
    for extra in [["--plan", "--dry-run"], ["--plan", "--once"]] {
        let args = [&["maintain"][..], &extra, &base].concat();
        assert_eq!(
            run_cli(dir.path(), &args)?.status.code(),
            Some(2),
            "{extra:?}"
        );
    }
    Ok(())
}

// ---------------------------------------------------------------- maintain --once: lake staging

/// Wall clock in ms: the staging rules read file modification times.
fn read_wall_clock_ms() -> Result<i64, Box<dyn Error>> {
    Ok(i64::try_from(
        SystemTime::now().duration_since(UNIX_EPOCH)?.as_millis(),
    )?)
}

const LAKE_JOB: &str = "data/lake/_staging/binance_um-BTC-bars_1m-0123456789abcdef";
const LAKE_DOWNLOAD: &str =
    "data/lake/_staging/_download/binance_um/monthly/klines/BTCUSDT/1m/BTCUSDT-1m-2024-01.zip";
const ARCHIVE_ORPHAN: &str = "data/archive/_staging/fedcba9876543210fedcba9876543210";

#[test]
fn maintain_once_collects_lake_staging_after_the_archive_part_and_skips_it_while_the_lake_is_locked()
-> TestResult {
    let dir = TempDir::new()?;
    let root = dir.path();
    write_file(root, &format!("{LAKE_JOB}/job.json"), 10)?;
    write_file(root, &format!("{LAKE_JOB}/part-000000.arrows"), 100)?;
    write_file(root, LAKE_DOWNLOAD, 50)?;
    write_file(root, "data/lake/_staging/loose.txt", 5)?;
    write_file(root, &format!("{ARCHIVE_ORPHAN}/rows.arrows"), 20)?;
    let now = read_wall_clock_ms()? + UNMARKED_STAGING_TTL_MS + 60_000;
    let lake_due = vec![build_path(root, LAKE_DOWNLOAD), build_path(root, LAKE_JOB)];
    let lock = build_path(root, "data/lake/.writer.lock");

    // Dry run: the due staging of both roots is listed; nothing removed, no lock file.
    let report = execute_maintenance_once(&once_command(root, true), &PLENTY, now)?;
    assert_eq!(
        report.lake_staging,
        LakeStagingStatus::Planned(lake_due.clone())
    );
    let text = build_once_report(&report);
    for path in [ARCHIVE_ORPHAN, LAKE_JOB, LAKE_DOWNLOAD] {
        let line = format!("due_staging {}", build_path(root, path).display());
        assert!(text.contains(&line), "{text}");
    }
    assert!(
        text.contains(" orphan_staging=1 lake_staging=planned lake_orphan_staging=2 "),
        "{text}"
    );
    assert!(report.is_clean());
    assert!(lake_due.iter().all(|path| path.exists()) && !lock.exists());

    // The lake writer lock is held (an ingest runs): the archive part runs, the lake part is
    // skipped and reported, never waited for, and the run stays clean.
    let holder = File::create(&lock)?;
    holder.try_lock()?;
    let report = execute_maintenance_once(&once_command(root, false), &PLENTY, now)?;
    let MaintenanceStatus::Done(outcome) = &report.maintenance else {
        return Err(format!("{:?}", report.maintenance).into());
    };
    assert_eq!(
        outcome.removed_staging,
        vec![build_path(root, ARCHIVE_ORPHAN)]
    );
    assert_eq!(
        report.lake_staging,
        LakeStagingStatus::Done(LakeStagingCleanup::WriterBusy {
            lock: lock.clone(),
            due: lake_due.clone(),
        })
    );
    assert!(report.is_clean());
    let text = build_once_report(&report);
    assert!(text.contains("lake_staging skipped: writer lock"), "{text}");
    assert!(
        text.contains(" orphan_staging=1 lake_staging=writer_busy lake_orphan_staging=0 "),
        "{text}"
    );
    assert!(
        lake_due.iter().all(|path| path.exists()),
        "removed under a held lock"
    );
    drop(holder);

    // The next run removes them; plain files and download directories stay.
    let report = execute_maintenance_once(&once_command(root, false), &PLENTY, now)?;
    assert_eq!(
        report.lake_staging,
        LakeStagingStatus::Done(LakeStagingCleanup::Removed {
            removed: lake_due.clone(),
            failed: Vec::new(),
        })
    );
    assert!(report.is_clean());
    let text = build_once_report(&report);
    for path in &lake_due {
        let line = format!("removed_staging {}", path.display());
        assert!(text.contains(&line), "{text}");
    }
    assert!(
        text.ends_with(
            "maintenance=done source_removals=0 source_bytes=0 log_records=0 orphan_staging=0 lake_staging=done lake_orphan_staging=2 refused=0 stalled=0 removed_log_tail_bytes=0\n"
        ),
        "{text}"
    );
    assert!(lake_due.iter().all(|path| !path.exists()));
    assert!(build_path(root, "data/lake/_staging/loose.txt").exists());
    assert!(build_path(root, "data/lake/_staging/_download/binance_um/monthly").is_dir());
    let value = build_once_json(&report);
    assert_eq!(value["summary"]["lake_staging"], "done");
    assert_eq!(value["summary"]["lake_orphan_staging"], 2);
    let lake_root = build_path(root, "data/lake").display().to_string();
    assert_eq!(value["maintenance"]["lake_root"], json!(lake_root));
    let paths: Vec<String> = lake_due
        .iter()
        .map(|path| path.display().to_string())
        .collect();
    assert_eq!(value["maintenance"]["lake_staging"]["paths"], json!(paths));
    Ok(())
}

#[test]
fn maintain_once_reports_a_lake_root_it_cannot_locate_and_still_runs_the_archive_part() -> TestResult
{
    let dir = TempDir::new()?;
    let root = dir.path();
    write_file(root, &format!("{ARCHIVE_ORPHAN}/rows.arrows"), 20)?;
    let now = read_wall_clock_ms()? + UNMARKED_STAGING_TTL_MS + 60_000;
    // Row f without its part-file location `data/lake/<venue>/…`.
    let policy = write_edited_policy(root, "policy.toml", |table| {
        set_store_value(table, "f", "path", "data/lake/_manifests/")
    })?;
    let command = OnceCommand {
        policy_path: policy,
        ..once_command(root, false)
    };
    let report = execute_maintenance_once(&command, &PLENTY, now)?;
    let MaintenanceStatus::Done(outcome) = &report.maintenance else {
        return Err(format!("{:?}", report.maintenance).into());
    };
    assert_eq!(
        outcome.removed_staging,
        vec![build_path(root, ARCHIVE_ORPHAN)]
    );
    let LakeStagingStatus::Failed(reason) = &report.lake_staging else {
        return Err(format!("{:?}", report.lake_staging).into());
    };
    assert!(
        reason.contains("row f declares 0 lake part-file locations"),
        "{reason}"
    );
    assert_eq!(report.lake_root, None);
    assert!(!report.is_clean());
    let text = build_once_report(&report);
    assert!(text.contains("lake_staging failed: "), "{text}");
    assert!(
        text.contains(" orphan_staging=1 lake_staging=failed lake_orphan_staging=0 "),
        "{text}"
    );
    Ok(())
}

/// Seal jobs written by the resident record verbatim sources (`\\?\C:\…`, canonicalized repo
/// root) while `maintain --once` resolves the root with `std::path::absolute` (plain `C:\…`).
/// One spelling must not refuse the other's source, and verbatim spelling must not widen the row.
#[cfg(windows)]
#[test]
fn source_location_check_accepts_verbatim_and_plain_spellings_of_one_path() -> TestResult {
    use crypto_runtime::archive::{find_policy_store, validate_source_locations};
    let policy = load_storage_policy(&policy_path())?;
    let h = find_policy_store(&policy, "h")?;
    let plain_root = PathBuf::from(r"C:\Users\op\crypto");
    let verbatim_root = PathBuf::from(r"\\?\C:\Users\op\crypto");
    let plain_src = plain_root.join(r"data\runtime_v3\tape\20261007\17-0000.arrows");
    let verbatim_src = verbatim_root.join(r"data\runtime_v3\tape\20261007\17-0000.arrows");
    for root in [&plain_root, &verbatim_root] {
        for source in [&plain_src, &verbatim_src] {
            validate_source_locations(h, std::slice::from_ref(source), root)?;
        }
        let outside = verbatim_root.join(r"data\runtime_v3\elsewhere\17-0000.arrows");
        let error = validate_source_locations(h, &[outside], root)
            .expect_err("a verbatim source outside row h stays refused");
        assert!(error.to_string().contains("is not under a location of store h"));
        let other_drive = PathBuf::from(r"\\?\D:\Users\op\crypto\data\runtime_v3\tape\x.arrows");
        assert!(validate_source_locations(h, &[other_drive], root).is_err());
    }
    Ok(())
}
