//! Isolated lake/holdout fixtures. Never reads the operational lake or holdout ledger.
use std::io;
use std::path::{Path, PathBuf};

use crypto_domain::canonical::encode_canonical;
use crypto_domain::num::Px;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_runtime::replay::kernel_input_identity::hash_mmr_terms;
use crypto_runtime::replay::kernel_run::{
    KernelRunSpec, build_lake_tape, load_kernel_run, open_lakes,
};
use crypto_runtime::replay::kernel_stage::{
    KernelStageCommand, TapeChunking, build_run_spec, execute_kernel_stage,
};
use crypto_runtime::replay::manifest::{compute_config_hash, load_manifest_for_stage};
use crypto_store::holdout::{Declaration, DeclaredKind, HoldoutLedger, append_declaration};
use crypto_store::lake::{
    BarRow, IngestRequest, LiveStagingOutcome, LiveStagingRequest, StagingWindow, ZoneCap,
    execute_lake_ingest, write_live_staging_job,
};
use crypto_store::ledger::Watermark;
use crypto_store::retention::{ByteSize, DecimalMilli, FreeSpaceProbe, Preflight};
use serde_json::{Value, json};

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
const MIN: i64 = 60_000_000;
const FROM: i64 = 1_706_745_600_000_000; // 2024-02-01T00:00:00Z

struct Plenty;
impl FreeSpaceProbe for Plenty {
    fn read_available_bytes(&self, _: &Path) -> io::Result<u64> {
        Ok(500 * 1024 * 1024 * 1024)
    }
}

fn ingest_bars(root: &Path, start: i64, count: i64, price: i64) -> Fallible<()> {
    ingest_transformed_bars(root, start, count, price, None)
}

fn ingest_transformed_bars(
    root: &Path,
    start: i64,
    count: i64,
    price: i64,
    transform: Option<&dyn Fn(&mut BarRow)>,
) -> Fallible<()> {
    let lake = root.join("lake");
    std::fs::create_dir_all(&lake)?;
    let mut rows: Vec<_> = (0..count)
        .map(|index| BarRow {
            open_time_us: start + index * MIN,
            revision: 0,
            available_at_us: start + (index + 1) * MIN,
            open_e8: price,
            high_e8: price + 100,
            low_e8: price - 100,
            close_e8: price,
            volume_e8: 100_000_000,
            quote_volume_e8: Some(i128::from(price)),
            trade_count: Some(1),
            taker_buy_volume_e8: Some(50_000_000),
            taker_buy_quote_volume_e8: Some(i128::from(price) / 2),
        })
        .collect();
    if let Some(transform) = transform {
        for row in &mut rows {
            transform(row);
        }
    }
    let preflight = Preflight {
        min_free: ByteSize(1024 * 1024),
        write_multiplier: DecimalMilli(1500),
    };
    let cap = ZoneCap {
        zone: "fixture".to_string(),
        cap_bytes: 1024 * 1024 * 1024,
    };
    let staged = write_live_staging_job(
        &LiveStagingRequest {
            lake_root: &lake,
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            window: StagingWindow {
                t0_us: start,
                t1_us: start + count * MIN,
            },
            producer: "isolated kernel reuse fixture",
            capture_id: "fixture",
            created_at_us: FROM + 86_400 * 1_000_000,
            watermark: Watermark::W0,
            preflight: &preflight,
            staging_zone: &cap,
        },
        &rows,
        &Plenty,
    )?;
    let job_dir = match staged {
        LiveStagingOutcome::Staged { job_dir, .. }
        | LiveStagingOutcome::AlreadyStaged { job_dir, .. } => job_dir,
    };
    execute_lake_ingest(
        &IngestRequest {
            lake_root: lake,
            job_dir,
            preflight,
            zone_cap: cap,
        },
        &Plenty,
        FROM + 86_400 * 1_000_000,
    )?;
    Ok(())
}

fn command(root: &Path) -> Fallible<KernelStageCommand> {
    command_with_bar_transform(root, None)
}

fn command_with_bar_transform(
    root: &Path,
    transform: Option<&dyn Fn(&mut BarRow)>,
) -> Fallible<KernelStageCommand> {
    let repo = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
    let ledger = root.join("holdout.jsonl");
    let mut seed = encode_canonical(&json!({
        "schema": "crypto.v3.holdout_ledger.v1", "seq": 1, "prev_sha256": "0".repeat(64),
        "kind": "BURNED", "id": "ISOLATED-SEED", "identity": null, "unit": null,
        "venue": "*", "symbols": ["BTC"], "reason": "isolated fixture seed", "source": "test",
        "created_at_us": FROM - 86_400 * 1_000_000,
        "window": {"t0_us": FROM - 2 * 86_400 * 1_000_000, "t1_us": FROM - 86_400 * 1_000_000,
            "end_open": false}
    }))?;
    seed.push(b'\n');
    std::fs::write(&ledger, seed)?;
    append_declaration(
        &ledger,
        &Declaration {
            kind: DeclaredKind::Research,
            id: "FIXTURE-RESEARCH".to_string(),
            unit: None,
            symbols: vec![Symbol::BTC],
            t0_us: FROM,
            t1_us: FROM + 60 * MIN,
            reason: "isolated fixture".to_string(),
            source: "test".to_string(),
            now_us: FROM,
        },
    )?;
    let manifest = root.join("run.json");
    std::fs::write(
        &manifest,
        serde_json::to_vec(&json!({
            "schema": "crypto.v3.scenario_replay.manifest.v1", "run_id": "reuse-fixture",
            "stage": "kernel", "venue": "binance_um", "symbols": [{"symbol": "BTC", "windows": [{
                "from": "2024-02-01T00:00:00Z", "to": "2024-02-01T01:00:00Z"
            }]}], "stfs": ["H1", "H4"], "history_start_rule": "WARMUP_AFTER_LOCK",
            "policy_set": "v3_initial", "tick": null, "trend_bars": 1500,
            "horizon": "CARD_TTL", "config_hash": compute_config_hash(Px(1),1500)?.to_hex(),
            "registered_at": "2024-01-31T00:00:00Z"
        }))?,
    )?;
    let mmr_table = root.join("mmr.toml");
    std::fs::copy(repo.join("config/v3/mmr_table.v1.toml"), &mmr_table)?;
    let macro_dir = root.join("lake/macro");
    std::fs::create_dir_all(&macro_dir)?;
    std::fs::write(
        macro_dir.join("macro_calendar.v1.json"),
        serde_json::to_vec(&json!({
            "schema": "crypto.v3.macro_calendar.v1", "coverage": {
                "start_us": FROM - 86_400 * 1_000_000, "end_us": FROM + 86_400 * 1_000_000
            }, "events": []
        }))?,
    )?;
    std::fs::write(
        macro_dir.join("us_macro_daily.v1.json"),
        serde_json::to_vec(&json!({
            "schema": "crypto.v3.us_macro_daily.v1", "series": [
                {"id": "SP500", "observations": []}, {"id": "VIXCLS", "observations": []},
                {"id": "DGS10", "observations": []}, {"id": "DTWEXBGS", "observations": []}
            ]
        }))?,
    )?;
    std::fs::write(
        macro_dir.join("macro_surprise.v1.json"),
        serde_json::to_vec(&json!({
            "schema": "crypto.v3.macro_surprise.v1", "rows": []
        }))?,
    )?;
    ingest_transformed_bars(root, FROM, 60, 4_200_000_000_000, transform)?;
    let registry_manifest = root.join("registry.toml");
    std::fs::copy(
        repo.join("config/v3/strategy_registry.v1.toml"),
        &registry_manifest,
    )?;
    Ok(KernelStageCommand {
        data_axes: Default::default(),
        manifest,
        out: root.join("result.jsonl"),
        lake_root: root.join("lake"),
        ledger,
        mmr_table,
        strategies_root: repo.join("strategies"),
        registry_manifest,
        chunking: TapeChunking::Whole,
        grid: None,
        resume: false,
    })
}

#[test]
fn sealed_result_is_reused_but_policy_and_warmup_changes_preserve_and_refuse_it() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let mut command = command(dir.path())?;
    let first = execute_kernel_stage(&command)?;
    assert!(!first.reused);
    let original = std::fs::read(&command.out)?;
    let mut repeated = command.clone();
    repeated.out = dir.path().join("repeated.jsonl");
    let again = execute_kernel_stage(&repeated)?;
    assert_eq!(again.runs[0].summary, first.runs[0].summary);
    assert_eq!(std::fs::read(&repeated.out)?, original);
    assert!(first.runs[0].summary.transitions > 0);
    assert!(
        execute_kernel_stage(&command).is_err(),
        "no implicit overwrite"
    );
    command.resume = true;
    let resumed = execute_kernel_stage(&command)?;
    assert!(resumed.reused);
    assert_eq!(resumed.runs[0].summary, first.runs[0].summary);
    command.grid = Some(2);
    assert!(execute_kernel_stage(&command).is_err(), "different policy");
    let mut policy_changed = command.clone();
    policy_changed.out = dir.path().join("policy-changed.jsonl");
    let policy_result = execute_kernel_stage(&policy_changed)?;
    assert_ne!(
        policy_result.runs[0].summary.run_key,
        first.runs[0].summary.run_key
    );
    assert_eq!(
        first_header(&policy_changed.out)?["tape_hash"],
        first_header(&command.out)?["tape_hash"]
    );
    command.grid = None;
    // The Tape's hour is unchanged; only warm-up input outside that hour is added.
    ingest_bars(dir.path(), FROM - 60 * MIN, 60, 4_100_000_000_000)?;
    assert!(
        execute_kernel_stage(&command).is_err(),
        "different warm-up dataset"
    );
    assert_eq!(std::fs::read(&command.out)?, original);
    command.out = dir.path().join("changed.jsonl");
    let changed = execute_kernel_stage(&command)?;
    assert_ne!(
        changed.runs[0].summary.run_key,
        first.runs[0].summary.run_key
    );
    Ok(())
}

#[test]
fn changed_package_body_invalidates_cache_and_source_changes_during_load_are_refused()
-> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let mut command = command(dir.path())?;
    let source = command
        .strategies_root
        .join("packages/A/1.0.0/strategy.toml");
    let package = dir.path().join("strategies/packages/A/1.0.0/strategy.toml");
    std::fs::create_dir_all(package.parent().ok_or("package directory")?)?;
    std::fs::copy(source, &package)?;
    for id in ["REFERENCE_A", "REFERENCE_B"] {
        let source = command
            .strategies_root
            .join("packages")
            .join(id)
            .join("0.1.0");
        let dest = dir
            .path()
            .join("strategies/packages")
            .join(id)
            .join("0.1.0");
        std::fs::create_dir_all(&dest)?;
        for name in ["bundle.spkir.json", "bundle_manifest.json"] {
            std::fs::copy(source.join(name), dest.join(name))?;
        }
    }
    command.strategies_root = dir.path().join("strategies");
    let first = execute_kernel_stage(&command)?;
    let bytes = std::fs::read(&command.out)?;
    let header = first_header(&command.out)?;
    let text = std::fs::read_to_string(&package)?;
    assert!(text.contains("width_a = \"0.5\""));
    std::fs::write(
        &package,
        text.replace("width_a = \"0.5\"", "width_a = \"0.4\""),
    )?;
    command.resume = true;
    assert!(execute_kernel_stage(&command).is_err());
    assert_eq!(std::fs::read(&command.out)?, bytes);
    command.out = dir.path().join("package-changed.jsonl");
    let changed = execute_kernel_stage(&command)?;
    assert_ne!(
        changed.runs[0].summary.run_key,
        first.runs[0].summary.run_key
    );
    let updated = first_header(&command.out)?;
    assert_ne!(updated["package_set_hash"], header["package_set_hash"]);
    assert_ne!(updated["fingerprint_digest"], header["fingerprint_digest"]);
    assert_eq!(updated["tape_hash"], header["tape_hash"]);

    let ledger = HoldoutLedger::load(&command.ledger)?;
    let valid = load_manifest_for_stage(&command.manifest, &command.ledger, &ledger, "kernel")?;
    let spec = build_run_spec(&valid, &valid.windows[0], &command)?;
    let ingest_error = std::cell::RefCell::new(None);
    let transform = |tape| {
        // Source books and Tape were already loaded; a newer manifest must not label them.
        if let Err(error) = ingest_bars(dir.path(), FROM - 60 * MIN, 60, 4_100_000_000_000) {
            *ingest_error.borrow_mut() = Some(error.to_string());
        }
        tape
    };
    let loaded = load_kernel_run(&spec, Some(&transform));
    if let Some(error) = ingest_error.into_inner() {
        return Err(error.into());
    }
    let error = loaded.err().ok_or("changed source accepted")?;
    assert!(
        error.to_string().contains("source datasets changed"),
        "{error}"
    );
    Ok(())
}

fn first_header(path: &Path) -> Fallible<Value> {
    let text = std::fs::read_to_string(path)?;
    Ok(serde_json::from_str(text.lines().next().ok_or("header")?)?)
}

fn isolated_spec(command: &KernelStageCommand) -> Fallible<KernelRunSpec> {
    let ledger = HoldoutLedger::load(&command.ledger)?;
    let valid = load_manifest_for_stage(&command.manifest, &command.ledger, &ledger, "kernel")?;
    Ok(build_run_spec(&valid, &valid.windows[0], command)?)
}

#[test]
fn archive_replay_checks_run_and_warmup_receipts_before_using_borrowed_history() -> Fallible<()> {
    assert_supported_receipt_boundary()?;
    assert_unsupported_run_receipts()?;
    assert_unsupported_warmup_receipt()?;
    assert_receipt_after_run_end_is_not_admitted()?;
    Ok(())
}

fn assert_supported_receipt_boundary() -> Fallible<()> {
    let baseline_dir = tempfile::tempdir()?;
    let baseline_command = command(baseline_dir.path())?;
    let baseline = load_kernel_run(&isolated_spec(&baseline_command)?, None)?;
    let delayed_dir = tempfile::tempdir()?;
    let at = FROM + 3 * MIN;
    let transform = |row: &mut BarRow| {
        if row.open_time_us == at - MIN {
            row.available_at_us = at + 3_000_000;
        }
    };
    let delayed_command = command_with_bar_transform(delayed_dir.path(), Some(&transform))?;
    let delayed = load_kernel_run(&isolated_spec(&delayed_command)?, None)?;
    let step = delayed.tape.steps.get(2).ok_or("third minute")?;
    assert_eq!(step.batch.decision_at.0, at);
    assert_eq!(step.batch.boundary.0, at);
    assert!(step.batch.events.iter().any(|event| {
        matches!(
            step.payloads.get(&event.event_id),
            Some(crypto_runtime::kernel::EventPayload::Bar(bar))
                if bar.open_time.0 == at - MIN && !bar.late
        )
    }));
    assert_eq!(delayed.tape.tape_hash, baseline.tape.tape_hash);
    assert_ne!(
        delayed.fingerprint.config_hashes.get("datasets"),
        baseline.fingerprint.config_hashes.get("datasets"),
        "source identity retains the receipt even within the same modeled barrier"
    );
    Ok(())
}

fn assert_unsupported_run_receipts() -> Fallible<()> {
    for delay in [3_000_001, 3_400_000, 61_000_000] {
        let dir = tempfile::tempdir()?;
        let transform = |row: &mut BarRow| {
            if row.open_time_us == FROM + 2 * MIN {
                row.available_at_us += delay;
            }
        };
        let command = command_with_bar_transform(dir.path(), Some(&transform))?;
        let spec = isolated_spec(&command)?;
        let failure = load_kernel_run(&spec, None)
            .err()
            .ok_or("future source receipt entered borrowed replay history")?;
        assert!(
            failure.to_string().contains("replay.pit.v1 rejects"),
            "delay={delay}: {failure}"
        );
        let ledger = HoldoutLedger::load(&spec.ledger)?;
        let lakes = open_lakes(&spec, &ledger)?;
        let failure = build_lake_tape(&spec, &lakes)
            .err()
            .ok_or("future source receipt entered the original close's Tape cut")?;
        assert!(
            failure.to_string().contains("replay.pit.v1 rejects"),
            "delay={delay}: {failure}"
        );
    }
    Ok(())
}

fn assert_unsupported_warmup_receipt() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let command = command(dir.path())?;
    let start = FROM - 60 * MIN;
    let transform = |row: &mut BarRow| {
        if row.open_time_us == start + 2 * MIN {
            row.available_at_us += 3_400_000;
        }
    };
    ingest_transformed_bars(dir.path(), start, 60, 4_100_000_000_000, Some(&transform))?;
    let spec = isolated_spec(&command)?;
    let failure = load_kernel_run(&spec, None)
        .err()
        .ok_or("late warmup source was materialized into earlier higher-timeframe history")?;
    assert!(
        failure.to_string().contains("replay.pit.v1 rejects"),
        "{failure}"
    );
    Ok(())
}

fn assert_receipt_after_run_end_is_not_admitted() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let transform = |row: &mut BarRow| {
        if row.open_time_us == FROM + 59 * MIN {
            row.available_at_us += 250_000;
        }
    };
    let command = command_with_bar_transform(dir.path(), Some(&transform))?;
    let spec = isolated_spec(&command)?;
    let loaded = load_kernel_run(&spec, None)?;
    assert_eq!(loaded.tape.steps.len(), 60);
    assert!(loaded.tape.steps.windows(2).all(|pair| {
        pair[0].batch.decision_at < pair[1].batch.decision_at
            && pair[0].batch.boundary < pair[1].batch.boundary
    }));
    let last = loaded.tape.steps.last().ok_or("final cut")?;
    assert_eq!(last.batch.decision_at.0, spec.to_us);
    assert!(
        last.payloads.is_empty(),
        "receipt after --to must remain unseen"
    );
    Ok(())
}

#[test]
fn mmr_semantics_change_identity_but_comments_do_not() -> Fallible<()> {
    let dir = tempfile::tempdir()?;
    let mut command = command(dir.path())?;
    let text = std::fs::read_to_string(&command.mmr_table)?;
    let parse = crypto_campaign::feasibility::parse_mmr_table;
    let original = parse(&text)?;
    assert_eq!(
        hash_mmr_terms(&original)?,
        hash_mmr_terms(&parse(&format!("{text}\n# comment\n"))?)?
    );
    let mut modified = original;
    modified.max_notional.0 += 1;
    assert_ne!(hash_mmr_terms(&modified)?, hash_mmr_terms(&parse(&text)?)?);
    let first = execute_kernel_stage(&command)?;
    std::fs::write(
        &command.mmr_table,
        text.replace("mmr = 0.004", "mmr = 0.005"),
    )?;
    command.resume = true;
    assert!(
        execute_kernel_stage(&command).is_err(),
        "changed MMR is a changed input"
    );
    command.out = dir.path().join("mmr-changed.jsonl");
    let changed = execute_kernel_stage(&command)?;
    assert_ne!(
        changed.runs[0].summary.run_key,
        first.runs[0].summary.run_key
    );
    let lines: Vec<Value> = std::fs::read_to_string(&command.out)?
        .lines()
        .map(serde_json::from_str)
        .collect::<Result<_, _>>()?;
    assert_eq!(
        lines[0]["engine_version"],
        crypto_runtime::replay::kernel_run::KERNEL_ENGINE_VERSION
    );
    Ok(())
}

#[test]
fn explicit_registry_startup_is_pinned_and_source_changes_or_missing_setup_are_refused()
-> Fallible<()> {
    use crypto_domain::strategy::PackageKey;
    use crypto_domain::strategy_activation::ActivePackage;
    use crypto_domain::time::Tf;
    use crypto_runtime::bundle_cli::load_bundle_catalog;
    use crypto_runtime::strategy_registry::bootstrap::{RegistryDeclaration, RegistrySetup};
    use std::collections::BTreeSet;
    let dir = tempfile::Builder::new()
        .prefix("crypto_i41_startup_")
        .tempdir()?;
    let mut command = command(dir.path())?;
    let baseline = execute_kernel_stage(&command)?;
    let preserved = std::fs::read(&command.out)?;
    let text = std::fs::read_to_string(&command.registry_manifest)?;
    let mut declared: RegistryDeclaration = toml::from_str(&text)?;
    let key = PackageKey {
        id: "REFERENCE_A".to_string(),
        version: "0.46.0".to_string(),
    };
    let catalog = load_bundle_catalog(&command.strategies_root)?;
    let bundle = catalog.fetch(&key).ok_or("reference A")?;
    declared.initial.generation = 7;
    declared.initial.active = vec![ActivePackage {
        key,
        content_hash: bundle.manifest().content_hash,
        ir_hash: bundle.manifest().ir_hash,
        priority: 10,
        symbols: BTreeSet::from([Symbol::BTC]),
        scenario_tfs: BTreeSet::from([Tf::H1]),
    }];
    let updated = toml::to_string(&declared)?;
    std::fs::write(&command.registry_manifest, &updated)?;
    command.resume = true;
    assert!(execute_kernel_stage(&command).is_err());
    assert_eq!(std::fs::read(&command.out)?, preserved);
    let ledger = HoldoutLedger::load(&command.ledger)?;
    let valid = load_manifest_for_stage(&command.manifest, &command.ledger, &ledger, "kernel")?;
    let spec = build_run_spec(&valid, &valid.windows[0], &command)?;
    let loaded = load_kernel_run(&spec, None)?;
    assert_ne!(
        loaded.config.run_key.0.to_hex(),
        baseline.runs[0].summary.run_key
    );
    assert_eq!(loaded.config.package_registry.snapshot().generation, 7);
    assert_eq!(loaded.config.package_registry.snapshot().active.len(), 1);
    let pins = loaded.config.package_registry.select_pins(
        Symbol::BTC,
        Tf::H1,
        crypto_domain::scenario::CardVariant::SbR,
        crypto_domain::scenario::CardKind::SB,
        &std::collections::BTreeMap::new(),
    )?;
    let pin = pins.first().ok_or("loaded startup pin")?;
    assert_eq!(pin.config_hash, loaded.config.config_hash);
    assert_eq!(
        pin.policy_fingerprint,
        loaded.fingerprint.policy_fingerprint()?
    );
    assert_eq!(pin.registry_generation, 7);
    let hash = RegistrySetup::load(&command.registry_manifest, &command.strategies_root)?
        .identity_hash()?;
    std::fs::write(
        &command.registry_manifest,
        format!(
            "# comment
{updated}"
        ),
    )?;
    assert_eq!(
        hash,
        RegistrySetup::load(&command.registry_manifest, &command.strategies_root)?
            .identity_hash()?
    );
    let write_error = std::cell::RefCell::new(None);
    let transform = |tape| {
        if let Err(error) = std::fs::write(&command.registry_manifest, &text) {
            *write_error.borrow_mut() = Some(error.to_string());
        }
        tape
    };
    let error = load_kernel_run(&spec, Some(&transform))
        .err()
        .ok_or("registry changed during load accepted")?;
    if let Some(error) = write_error.into_inner() {
        return Err(error.into());
    }
    assert!(
        error.to_string().contains("source registry_input changed"),
        "{error}"
    );
    let mut missing = spec;
    missing.registry_manifest = dir.path().join("missing.toml");
    assert!(load_kernel_run(&missing, None).is_err());
    Ok(())
}

#[test]
fn registry_loader_rejects_unknown_fields_floats_and_exceeded_read_budgets() -> Fallible<()> {
    use crypto_runtime::strategy_registry::bootstrap::{MAX_SETUP_BYTES, RegistrySetup};
    let dir = tempfile::Builder::new()
        .prefix("crypto_i41_bounds_")
        .tempdir()?;
    let command = command(dir.path())?;
    let source = std::fs::read_to_string(&command.registry_manifest)?;
    for changed in [
        source.replace("purpose =", "unknown_field = 1\npurpose ="),
        source.replace("max_active = 16", "max_active = 16.0"),
        source.replace("max_package_versions = 256", "max_package_versions = 1"),
        source.replace("max_frozen_bytes = 8388608", "max_frozen_bytes = 1"),
        "#".repeat(MAX_SETUP_BYTES + 1),
    ] {
        std::fs::write(&command.registry_manifest, changed)?;
        assert!(RegistrySetup::load(&command.registry_manifest, &command.strategies_root).is_err());
    }
    Ok(())
}
