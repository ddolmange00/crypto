//! Real native fresh loads → typed artifact → authenticated owners → the same kernel builder.
use super::*;
use crate::kernel::{FaultPlan, KernelPolicies};
use crate::live::recorder::resident::ResidentSourceIdentity;
use crate::replay::kernel_run::assemble_kernel_config_with_original;
use crypto_domain::{
    ids::Digest32,
    num::{Dur, Px},
    time::Tf,
};
use serde_json::json;
use std::path::PathBuf;
type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
const SEED: i64 = 1_719_792_000_000_000;
const HUGE: i128 = (1_i128 << 100) + 123;

fn codec() -> CheckpointLimits {
    CheckpointLimits {
        max_file_bytes: 64 << 20,
        max_frame_bytes: 4 << 20,
        max_frame_uncompressed_bytes: 4 << 20,
        max_tokens: 2_000_000,
        max_text_bytes: 32 << 20,
        max_scalar_bytes: 65536,
        max_depth: 128,
        frame_rows: 4096,
        frame_text_bytes: 65536,
    }
}
fn owners() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 2_000_000,
        max_string_bytes: 32 << 20,
    }
}
fn write_doc(root: &Path, path: &str, value: serde_json::Value) -> Fallible<()> {
    let path = root.join(path);
    std::fs::create_dir_all(path.parent().ok_or("fixture parent")?)?;
    std::fs::write(path, serde_json::to_vec(&value)?)?;
    Ok(())
}
fn fixture(root: &Path) -> Fallible<KernelRunSpec> {
    let repo = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
    let mut policies = KernelPolicies::v3_initial();
    policies.context.sentiment = true;
    policies.context.liquidity = true;
    policies.context.cot = true;
    policies.context.oi_aggregate = true;
    let spec = KernelRunSpec {
        name: "original-global-owners".into(),
        venue: Venue::BinanceUm,
        symbols: CORE_SYMBOLS.to_vec(),
        from_us: SEED,
        to_us: SEED,
        stfs: vec![Tf::H1, Tf::H4],
        trend_bars: 1500,
        tick: Px(1),
        lake_root: root.join("lake"),
        ledger: root.join("holdout.jsonl"),
        mmr_table: repo.join("config/v3/mmr_table.v1.toml"),
        strategies_root: repo.join("strategies"),
        registry_manifest: repo.join("config/v3/strategy_registry.v1.toml"),
        clear_at: None,
        policies,
        faults: FaultPlan::default(),
        injection: None,
    };
    write_doc(
        root,
        "lake/macro/macro_calendar.v1.json",
        json!({"schema":"crypto.v3.macro_calendar.v1","coverage":{"start_us":SEED-Dur::DAY.0,"end_us":SEED+Dur::DAY.0},"events":[{"kind":"FOMC","date_et":"2024-06-30","time_et":"21:00","release_at_us":SEED+Dur::HOUR.0,"available_at_us":SEED-Dur::MINUTE.0}]}),
    )?;
    write_doc(
        root,
        "lake/macro/us_macro_daily.v1.json",
        json!({"schema":"crypto.v3.us_macro_daily.v1","series":[
        {"id":"SP500","observations":[["2024-06-28",500_000_000,SEED-Dur::DAY.0,null]]},
        {"id":"VIXCLS","observations":[["2024-06-28",200_000_000,SEED-Dur::DAY.0,null]]},
        {"id":"DGS10","observations":[["2024-06-28",400_000_000,SEED-Dur::DAY.0,null]]},
        {"id":"DTWEXBGS","observations":[["2024-06-28",100_000_000,SEED-Dur::DAY.0,null]]}]}),
    )?;
    write_doc(
        root,
        "lake/macro/macro_surprise.v1.json",
        json!({"schema":"crypto.v3.macro_surprise.v1","rows":[{"kind":"CPI","release_at_us":SEED-Dur::MINUTE.0,"status":"MEASURED","direction":"SUPPORTS_LONG","z_e8":150_000_000}]}),
    )?;
    for currency in ["BTC", "ETH"] {
        write_doc(
            root,
            &format!("lake/options/dvol_{}.v1.json", currency.to_lowercase()),
            json!({"schema":"crypto.v3.options_dvol.v1","currency":currency,"rows":[{"at_us":SEED,"close_e8":500_000_000}]}),
        )?;
        write_doc(
            root,
            &format!("lake/options/gamma_{}.v1.json", currency.to_lowercase()),
            json!({"schema":"crypto.v3.options_gamma.v1","rows":[{"snapshot_at_us":SEED,"currency":currency,"spot_e8":100_000_000,"gex_total_e8":-123_456_789,"gamma_notional_total_e8":123,"sign_convention":"dealer_long_call_short_put","call_wall_e8":110_000_000,"put_wall_e8":90_000_000,"walls":[]}]}),
        )?;
    }
    write_doc(
        root,
        "lake/cross_venue/premium_btc.v1.json",
        json!({"schema":"crypto.v3.cross_venue_premium.v1","rows":[{"symbol":"BTC","at_us":SEED,"premium_vs_perp_pct_e8":-1234567}]}),
    )?;
    write_doc(
        root,
        "lake/sentiment/fear_greed.v1.json",
        json!({"schema":"crypto.v3.fear_greed.v1","symbol":null,"rows":[{"at_us":SEED-Dur::DAY.0,"available_at_us":SEED,"value":12}]}),
    )?;
    std::fs::create_dir_all(root.join("lake/liquidity"))?;
    std::fs::write(
        root.join("lake/liquidity/stablecoin_supply.v1.json"),
        format!(
            r#"{{"schema":"crypto.v3.stablecoin_supply.v1","symbol":null,"rows":[{{"at_us":{},"available_at_us":{},"total_circulating_usd_e8":{}}}]}}"#,
            SEED - Dur::DAY.0,
            SEED,
            HUGE
        ),
    )?;
    for (symbol, codes) in [
        (Symbol::BTC, ["133741", "133742"]),
        (Symbol::ETH, ["146021", "146022"]),
    ] {
        let rows: Vec<_> = codes.into_iter().map(|code| json!({"as_of":"2024-06-25","market_code":code,"release_at_us":SEED-Dur::DAY.0,"available_at_us":SEED,"open_interest_base_e8":100,"lev_money_long_base_e8":40,"lev_money_short_base_e8":30,"provenance":"A_OBSERVED"})).collect();
        write_doc(
            root,
            &format!(
                "lake/positioning/cftc_tff_{}.v1.json",
                symbol.code().to_lowercase()
            ),
            json!({"schema":"crypto.v3.cftc_tff.v1","symbol":symbol.code(),"rows":rows}),
        )?;
    }
    for symbol in CORE_SYMBOLS {
        std::fs::write(
            root.join(format!(
                "lake/cross_venue/oi_aggregate_{}.v1.json",
                symbol.code().to_lowercase()
            )),
            format!(
                r#"{{"schema":"crypto.v3.cross_venue_oi_aggregate.v1","symbol":"{}","rows":[{{"at_us":{},"available_at_us":{},"complete":true,"aggregate_single_base_e8":{},"weighted_funding_per_hour_e8":-123,"venues_expected":["binance","bybit"],"venues_present":["binance","bybit"],"weighted_funding_venues":["binance","bybit"]}}]}}"#,
                symbol.code(),
                SEED - Dur::HOUR.0,
                SEED,
                HUGE
            ),
        )?;
    }
    let outbox = root.join("exchange_v3/semantic/outbox");
    std::fs::create_dir_all(&outbox)?;
    let row = json!({"schema":"crypto.v3.classification_outbox.v1","instrument_ids":["BTCUSDT","original-unlisted-source"],"envelope":{"validation_status":"FALLBACK","fallback_reason":"TIMEOUT","classification":null,"model":"original-model","prompt_version":"original-prompt","input_hash":"ab".repeat(32),"generated_at":SEED-Dur::MINUTE.0,"available_at":SEED,"expires_at":SEED+Dur::HOUR.0}});
    std::fs::write(
        outbox.join("2024-07.jsonl"),
        format!("{}\n", serde_json::to_string(&row)?),
    )?;
    Ok(spec)
}

fn seal(
    spec: &KernelRunSpec,
    original: OriginalAuxiliaryInputs,
) -> Fallible<(crate::kernel::KernelConfig, ResidentGenesis)> {
    let registry = original.registry_identity()?;
    let mut genesis = None;
    let (config, _) = assemble_kernel_config_with_original(
        spec,
        BTreeMap::from([("registry_input".into(), registry)]),
        Some(original),
        |fp, loaded| {
            let identity = AuxContextSnapshotIdentity::capture(
                loaded.macro_ctx,
                loaded.text_ctx,
                loaded.options_ctx,
                loaded.cross_venue_ctx,
            )?;
            fp.config_hashes.insert(
                "resident_aux".into(),
                canonical_digest("crypto.v3.ResidentAux.v1", &identity)?,
            );
            let source = CORE_SYMBOLS
                .into_iter()
                .map(|symbol| ResidentSourceIdentity {
                    symbol,
                    history_start: Ts(SEED - Dur::MINUTE.0),
                    history: Digest32([1; 32]),
                    context: Digest32([2; 32]),
                })
                .collect();
            let captured = ResidentGenesis::capture(Ts(SEED), spec.venue, source, fp.clone())?;
            let key = captured.run_key();
            genesis = Some(captured);
            Ok(key)
        },
    )?;
    Ok((config, genesis.ok_or("derived genesis")?))
}

#[test]
fn selected_provider_flags_restore_from_original_without_current_registry_and_quota_changes_refuse()
-> Fallible<()> {
    use crate::replay::context::data_axes::DataAxisSwitches;
    use crate::strategy_registry::bootstrap::RegistrySetup;
    use crypto_scenario::evidence::EvidenceProvider;

    let root = tempfile::tempdir()?;
    let mut spec = fixture(root.path())?;
    // The live draft packages select no data axis since v57 (alignment = dial); restore is
    // exercised on a current-engine copy of the four-axis MAJOR_REJECTION 1.0.9 declaration.
    let (strategies, registry) = build_four_axis_registry(root.path())?;
    spec.strategies_root = strategies;
    spec.registry_manifest = registry;
    DataAxisSwitches::default().apply(&mut spec.policies.context);
    let setup = RegistrySetup::load(&spec.registry_manifest, &spec.strategies_root)?;
    let providers = setup.read_selected_context_providers()?;
    assert_eq!(providers, std::collections::BTreeSet::from([
        EvidenceProvider::FearGreed,
        EvidenceProvider::StablecoinLiquidity,
        EvidenceProvider::CotPositioning,
        EvidenceProvider::OiAggregateFunding,
    ]));
    DataAxisSwitches::from_providers(providers).apply(&mut spec.policies.context);
    let original = OriginalAuxiliaryInputs::load_with_registry(&spec, setup)?;
    let expected = original.binding()?;
    let pointer = original.publish_artifact(&spec, root.path(), "selected-origins", codec())?;
    let (_, genesis) = seal(&spec, original)?;

    spec.lake_root = root.path().join("absent-providers");
    spec.strategies_root = root.path().join("absent-packages");
    spec.registry_manifest = root.path().join("absent-registry");
    spec.mmr_table = root.path().join("absent-mmr");
    DataAxisSwitches::default().apply(&mut spec.policies.context);
    let restored = OriginalAuxiliaryInputs::read_artifact_selected(
        &mut spec, root.path(), &pointer, &genesis, codec(), owners(), &CheckpointReadControl::default(),
    )?;
    let switches = spec.policies.context;
    assert!(switches.sentiment && switches.liquidity && switches.cot && switches.oi_aggregate);
    assert_eq!(restored.binding()?, expected);
    let (_, same) = seal(&spec, restored)?;
    assert_eq!(same, genesis);

    spec.policies.margin_source_limit += 1;
    let refused = OriginalAuxiliaryInputs::read_artifact_selected(
        &mut spec, root.path(), &pointer, &genesis, codec(), owners(), &CheckpointReadControl::default(),
    ).err().ok_or("changed native source quota must reject original artifact")?;
    assert!(refused.to_string().contains("margin_source_limit"), "{refused}");
    Ok(())
}

#[test]
fn original_global_artifact_restores_native_inputs_with_all_provider_paths_absent() -> Fallible<()>
{
    let root = tempfile::tempdir()?;
    let mut spec = fixture(root.path())?;
    let mut original = OriginalAuxiliaryInputs::load(&spec)?;
    original.mmr.max_notional = Money(HUGE);
    let expected = original.binding()?;
    let pointer = original.publish_artifact(&spec, root.path(), "origins", codec())?;
    let (before, genesis) = seal(&spec, original)?;
    spec.lake_root = root.path().join("absent-original-providers");
    spec.strategies_root = root.path().join("absent-original-packages");
    spec.registry_manifest = root.path().join("absent-original-registry");
    spec.mmr_table = root.path().join("absent-original-mmr");
    assert!(OriginalAuxiliaryInputs::load(&spec).is_err());
    let restored = OriginalAuxiliaryInputs::read_artifact(
        &spec,
        root.path(),
        &pointer,
        &genesis,
        codec(),
        owners(),
    )?;
    assert_eq!(restored.binding()?, expected);
    assert_eq!(restored.mmr.max_notional.0, HUGE);
    assert_eq!(
        restored
            .macro_ctx
            .data_axes
            .liquidity
            .as_ref()
            .ok_or("liquidity owner")?
            .rows[0]
            .total_circulating_usd_e8
            .0,
        HUGE
    );
    assert!(
        !restored
            .macro_ctx
            .read_windows(Ts(SEED + Dur::HOUR.0))
            .is_empty()
    );
    assert_eq!(
        restored
            .options_ctx
            .read_gamma(Symbol::BTC, Ts(SEED))
            .ok_or("gamma")?
            .gex_total_e8,
        -123_456_789
    );
    assert_eq!(restored.text_ctx.read_fallback_alerts().len(), 1);
    let (after, same) = seal(&spec, restored)?;
    assert_eq!(same, genesis);
    assert_eq!(before.run_key, after.run_key);
    assert_eq!(before.recipes, after.recipes);
    assert_eq!(
        before.package_registry.journal(),
        after.package_registry.journal()
    );
    Ok(())
}

#[test]
fn original_global_artifact_rejects_validly_encoded_changed_native_owners_and_bounds()
-> Fallible<()> {
    let root = tempfile::tempdir()?;
    let spec = fixture(root.path())?;
    let original = OriginalAuxiliaryInputs::load(&spec)?;
    let pointer = original.publish_artifact(&spec, root.path(), "origins", codec())?;
    let (_, genesis) = seal(&spec, original)?;
    let mut changed = OriginalAuxiliaryInputs::read_artifact(
        &spec,
        root.path(),
        &pointer,
        &genesis,
        codec(),
        owners(),
    )?;
    changed.mmr.rows.get_mut(&Symbol::BTC).ok_or("BTC MMR")?.cum = Money(1);
    let changed_pointer = changed.publish_artifact(&spec, root.path(), "origins", codec())?;
    assert!(
        OriginalAuxiliaryInputs::read_artifact(
            &spec,
            root.path(),
            &changed_pointer,
            &genesis,
            codec(),
            owners()
        )
        .is_err()
    );
    let restored = OriginalAuxiliaryInputs::read_artifact(
        &spec,
        root.path(),
        &pointer,
        &genesis,
        codec(),
        owners(),
    )?;
    let mut changed = restored;
    changed
        .macro_ctx
        .calendar
        .as_mut()
        .ok_or("calendar")?
        .coverage
        .1 = Ts(SEED + 2 * Dur::DAY.0);
    let changed_pointer = changed.publish_artifact(&spec, root.path(), "origins", codec())?;
    assert!(
        OriginalAuxiliaryInputs::read_artifact(
            &spec,
            root.path(),
            &changed_pointer,
            &genesis,
            codec(),
            owners()
        )
        .is_err()
    );
    for bound in [
        SnapshotLimits {
            max_entries: 20,
            ..owners()
        },
        SnapshotLimits {
            max_string_bytes: 20,
            ..owners()
        },
    ] {
        assert!(
            OriginalAuxiliaryInputs::read_artifact(
                &spec,
                root.path(),
                &pointer,
                &genesis,
                codec(),
                bound
            )
            .is_err()
        );
    }
    let mut other = spec.clone();
    other.policies.context.options_context = false;
    assert!(
        OriginalAuxiliaryInputs::read_artifact(
            &other,
            root.path(),
            &pointer,
            &genesis,
            codec(),
            owners()
        )
        .is_err()
    );
    Ok(())
}

/// MAJOR_REJECTION 1.0.9 (FEAR_GREED · STABLECOIN_LIQUIDITY · OI_AGGREGATE_FUNDING · COT) at the
/// current engine in a temporary strategies root, compiled, and a registry setup activating it.
fn build_four_axis_registry(root: &std::path::Path) -> Fallible<(PathBuf, PathBuf)> {
    let repo = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
    let strategies = root.join("four-axis-strategies");
    let recipe = strategies.join("packages/MJR_REJECTION/1.0.0");
    std::fs::create_dir_all(&recipe)?;
    std::fs::copy(
        repo.join("strategies/packages/MJR_REJECTION/1.0.0/strategy.toml"),
        recipe.join("strategy.toml"),
    )?;
    let bundle = strategies.join("packages/MAJOR_REJECTION/9.0.0");
    std::fs::create_dir_all(&bundle)?;
    let source = std::fs::read_to_string(
        repo.join("strategies/packages/MAJOR_REJECTION/1.0.9/bundle.toml"),
    )?
    .replacen("version = \"1.0.9\"", "version = \"9.0.0\"", 1)
    .replace(
        "crypto-runtime.kernel.v56",
        crate::replay::kernel_run::KERNEL_ENGINE_VERSION,
    );
    std::fs::write(bundle.join("bundle.toml"), source)?;
    crate::bundle_cli::execute_bundle_compile(&strategies)?;
    let manifest: serde_json::Value =
        serde_json::from_slice(&std::fs::read(bundle.join("bundle_manifest.json"))?)?;
    let hash = |key: &str| {
        manifest[key]
            .as_str()
            .map(str::to_owned)
            .ok_or_else(|| format!("manifest lacks {key}"))
    };
    let draft = std::fs::read_to_string(
        repo.join("config/v3/strategy_registry.major_draft.v1.toml"),
    )?;
    let head = draft
        .split("[[initial.active]]")
        .next()
        .ok_or("draft registry has no active block")?;
    let registry = root.join("four-axis-registry.toml");
    std::fs::write(
        &registry,
        format!(
            "{head}[[initial.active]]
key = {{ id = \"MAJOR_REJECTION\", version = \"9.0.0\" }}
content_hash = \"{}\"
ir_hash = \"{}\"
priority = 5
symbols = [\"BTC\", \"ETH\", \"SOL\", \"XRP\", \"BNB\"]
scenario_tfs = [\"H1\", \"H4\"]
",
            hash("content_hash")?,
            hash("ir_hash")?,
        ),
    )?;
    Ok((strategies, registry))
}
