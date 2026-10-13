//! Synthetic identity contract; no operating lake or FINAL window is opened.
mod i47_fixture;
use std::path::PathBuf;

use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Px};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_runtime::kernel::{FaultPlan, KernelPolicies};
use crypto_runtime::replay::context::{
    CrossVenueContext, MacroContext, OptionsContext, TextContext,
};
use crypto_runtime::replay::kernel_identity::build_fingerprint;
use crypto_runtime::replay::kernel_run::KernelRunSpec;
use i47_fixture::*;

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn spec() -> KernelRunSpec {
    KernelRunSpec {
        name: "i47-synthetic-identity".into(),
        venue: Venue::BinanceUm,
        symbols: vec![Symbol::BTC],
        from_us: 0,
        to_us: 1,
        stfs: vec![Tf::H1, Tf::H4],
        trend_bars: 1500,
        tick: Px(1),
        lake_root: PathBuf::new(),
        ledger: PathBuf::new(),
        mmr_table: PathBuf::new(),
        strategies_root: PathBuf::new(),
        registry_manifest: PathBuf::new(),
        clear_at: None,
        policies: KernelPolicies::v3_initial(),
        faults: FaultPlan::default(),
        injection: None,
    }
}

#[test]
fn default_off_identity_matches_base_commit() -> TestResult {
    let build = |spec: &KernelRunSpec| {
        build_fingerprint(
            spec,
            Digest32([7; 32]),
            &MacroContext::default().identity(),
            &TextContext::default(),
            &OptionsContext::default().identity(),
            &CrossVenueContext::default().identity(),
        )
    };
    let mut spec = spec();
    let mut fingerprint = build(&spec)?;
    let original_digest = fingerprint.digest()?;
    let original_quota = fingerprint
        .config_hashes
        .remove("margin_source_limit")
        .ok_or("margin source quota identity missing")?;
    spec.policies.margin_source_limit += 1;
    let mut changed = build(&spec)?;
    assert_ne!(
        original_digest,
        changed.digest()?,
        "quota changes run identity"
    );
    let changed_quota = changed
        .config_hashes
        .remove("margin_source_limit")
        .ok_or("changed margin source quota identity missing")?;
    assert_ne!(original_quota, changed_quota);
    assert_eq!(
        serde_json::to_string(&fingerprint)?,
        serde_json::to_string(&changed)?
    );

    // Preserve the historical v47 capture. Rebase only its eight explicit engine labels;
    // v54's separate quota identity is checked above. All older OFF fields remain byte exact.
    let historical = include_str!("fixtures/i47/default_off_fingerprint.json").trim();
    let old_engine = "crypto-runtime.kernel.v47";
    assert_eq!(historical.matches(old_engine).count(), 8);
    // v58 (D-44) lowered `mgmt.emergency_m` 0.5 → 0.1, the one intended change to the scenario
    // policy hash; every other OFF field stays byte exact.
    let (v47_scenario, v58_scenario) = (
        "42a56b507669b2d8d6733237c2cb1039daa14cc6847b82cdfaecaaf8e3b4d088",
        "61ea602c503b92c1e9c86fa7a110cdc334b9d7c4e63665085d80c60e3b59cc14",
    );
    assert_eq!(historical.matches(v47_scenario).count(), 1);
    // v59 (D-46) serialises `trend.w1_ema_warmup_factor` and `trend.max_bridged_gap_bars`, the one
    // intended change to the trend policy hash; D-45 `map.blocking_rule` at its default is not
    // serialised, so the map hash stays byte exact.
    let (v47_trend, v59_trend) = (
        "47c746246b4bf90e74b57c01aa13271bd2a000995e868ef5407a0278e54c24f0",
        "6eb1757d447d75a4a393ec6634d141c81e3f25748aa510a35b76c8b6afbfff4a",
    );
    assert_eq!(historical.matches(v47_trend).count(), 1);
    // v62 (D-70) serialises `map.overlay` (the indicator overlay views, on by default), the one
    // intended change to the map policy hash.
    let (v47_map, v62_map) = (
        "a204061a8b415a33133a754b0fed309c318e3d8d06293d0ee1c07c568fc530ba",
        "6b7b3e56be347677adcea0625868801fdaa8492cfe62230a97069a213ba8c4de",
    );
    assert_eq!(historical.matches(v47_map).count(), 1);
    assert_eq!(
        serde_json::to_string(&fingerprint)?,
        historical
            .replace(
                old_engine,
                crypto_runtime::replay::kernel_run::KERNEL_ENGINE_VERSION
            )
            .replace(v47_scenario, v58_scenario)
            .replace(v47_trend, v59_trend)
            .replace(v47_map, v62_map)
    );
    Ok(())
}

#[test]
fn opted_in_fingerprint_pins_each_artifact_and_rule_constants() -> TestResult {
    let dir = temp_root()?;
    seed(dir.path())?;
    let cotrows = cot_rows(Symbol::BTC, 52, true)?;
    write_cot(dir.path(), Symbol::BTC, cotrows.clone())?;
    write(
        dir.path(),
        "sentiment/fear_greed.v1.json",
        &document(
            "crypto.v3.fear_greed.v1",
            None,
            vec![sentiment(20, BASE, BASE)],
        ),
    )?;
    write(
        dir.path(),
        "liquidity/stablecoin_supply.v1.json",
        &supply_document(2, 1),
    )?;
    write_oi(dir.path(), Symbol::BTC, oi_rows(6250))?;
    let mut on = spec();
    on.policies.context = all_axes();
    let fingerprint = || -> Fallible<String> {
        let macro_ctx = MacroContext::load(dir.path(), all_axes(), (BASE, END))?;
        let cross_ctx = CrossVenueContext::load(dir.path(), all_axes(), END)?;
        Ok(build_fingerprint(
            &on,
            Digest32([7; 32]),
            &macro_ctx.identity(),
            &TextContext::default(),
            &OptionsContext::default().identity(),
            &cross_ctx.identity(),
        )?
        .digest()?
        .to_hex())
    };
    let original = fingerprint()?;
    write(
        dir.path(),
        "sentiment/fear_greed.v1.json",
        &document(
            "crypto.v3.fear_greed.v1",
            None,
            vec![sentiment(21, BASE, BASE)],
        ),
    )?;
    assert_ne!(original, fingerprint()?, "sentiment digest");
    let before = fingerprint()?;
    write(
        dir.path(),
        "liquidity/stablecoin_supply.v1.json",
        &supply_document(3, 1),
    )?;
    assert_ne!(before, fingerprint()?, "liquidity digest");
    let before = fingerprint()?;
    let mut cotrows = cotrows;
    cotrows[0]["lev_money_long_base_e8"] = serde_json::json!(51001);
    write_cot(dir.path(), Symbol::BTC, cotrows)?;
    assert_ne!(before, fingerprint()?, "COT source digest");
    let before = fingerprint()?;
    write_oi(dir.path(), Symbol::BTC, oi_rows(6251))?;
    assert_ne!(before, fingerprint()?, "OI digest");
    let macro_ctx = MacroContext::load(dir.path(), all_axes(), (BASE, END))?;
    let cross_ctx = CrossVenueContext::load(dir.path(), all_axes(), END)?;
    let mut identity = macro_ctx.identity();
    identity
        .data_axes
        .as_mut()
        .ok_or("slow identity")?
        .sentiment
        .as_mut()
        .ok_or("sentiment identity")?
        .1
        .fear_max += 1;
    let changed = build_fingerprint(
        &on,
        Digest32([7; 32]),
        &identity,
        &TextContext::default(),
        &OptionsContext::default().identity(),
        &cross_ctx.identity(),
    )?
    .digest()?
    .to_hex();
    assert_ne!(fingerprint()?, changed, "policy constants");
    Ok(())
}

#[test]
fn replay_help_exposes_explicit_opt_in_flags() -> TestResult {
    let out = std::process::Command::new(env!("CARGO_BIN_EXE_crypto-runtime"))
        .args(["replay", "--help"])
        .output()?;
    assert!(out.status.success());
    let text = String::from_utf8(out.stdout)?;
    for flag in [
        "--sentiment-context",
        "--liquidity-context",
        "--cot-context",
        "--oi-aggregate-context",
    ] {
        assert!(text.contains(flag), "missing {flag}");
    }
    Ok(())
}

#[test]
fn replay_spec_applies_each_selected_axis_without_changing_other_switches() -> TestResult {
    use crypto_runtime::replay::context::data_axes::DataAxisSwitches;
    use crypto_runtime::replay::kernel_stage::{KernelStageCommand, TapeChunking, build_run_spec};
    use crypto_runtime::replay::manifest::{ReplayManifest, RunWindow, ValidManifest};
    let window = RunWindow {
        symbol: Symbol::BTC,
        from_us: BASE,
        to_us: BASE + Dur::HOUR.0,
        history_start: crypto_domain::num::Ts(BASE),
    };
    let valid = ValidManifest {
        venue: Venue::BinanceUm,
        stfs: vec![Tf::H1, Tf::H4],
        tick: Px(1),
        windows: vec![window],
        config_hash: Digest32([0; 32]),
        manifest_hash: Digest32([0; 32]),
        manifest: ReplayManifest {
            schema: "synthetic".into(),
            run_id: "i47".into(),
            stage: "kernel".into(),
            venue: "binance_um".into(),
            symbols: vec![],
            stfs: vec!["H1".into(), "H4".into()],
            history_start_rule: "WARMUP_AFTER_LOCK".into(),
            policy_set: "v3_initial".into(),
            tick: None,
            trend_bars: 1500,
            horizon: "CARD_TTL".into(),
            config_hash: String::new(),
            registered_at: String::new(),
        },
    };
    for axis in 0..4 {
        let selected = DataAxisSwitches {
            sentiment: axis == 0,
            liquidity: axis == 1,
            cot: axis == 2,
            oi_aggregate: axis == 3,
        };
        let command = KernelStageCommand {
            manifest: PathBuf::new(),
            out: PathBuf::new(),
            lake_root: PathBuf::new(),
            ledger: PathBuf::new(),
            mmr_table: PathBuf::new(),
            strategies_root: PathBuf::new(),
            registry_manifest: PathBuf::new(),
            chunking: TapeChunking::Whole,
            grid: None,
            resume: false,
            data_axes: selected,
        };
        let actual = build_run_spec(&valid, &window, &command)?.policies.context;
        let mut expected = crypto_runtime::replay::context::ContextSwitches::V3_INITIAL;
        selected.apply(&mut expected);
        assert_eq!(actual, expected);
        assert_eq!(
            [
                actual.sentiment,
                actual.liquidity,
                actual.cot,
                actual.oi_aggregate
            ],
            [axis == 0, axis == 1, axis == 2, axis == 3]
        );
    }
    Ok(())
}
