//! Native retained accounting, instrument-specific marks and evaluation-purpose refusals.
mod kernel_fixture;
use crypto_campaign::accounting::{
    CampaignLedger, FillTarget, FundingSettlement, LedgerFill, Liquidity,
};
use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::{CampaignId, Digest32, LayerId};
use crypto_domain::num::{E8, Money, Qty, Rate, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{ShadowFill, ShadowFillFields};
use crypto_domain::symbol::{Side, Symbol};
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::ContextSeries;
use crypto_runtime::replay::kernel_run::{load_kernel_run, validate_kernel_evaluation};
use crypto_runtime::replay::kernel_stage::account::{read_account, read_account_by_symbol};
use crypto_store::holdout::HoldoutLedger;
use kernel_fixture::*;
use std::collections::BTreeMap;

#[test]
fn shared_account_uses_each_symbol_price_and_preserves_signed_funding_and_missing_marks()
-> Fallible<()> {
    let config = synthetic_config()?;
    let mut state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: E8,
            e_rt: 98.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    state
        .campaigns
        .get_mut(&CAMPAIGN)
        .ok_or("BTC")?
        .ledger
        .record_funding(
            FundingSettlement {
                at: Ts(SYNTH_START + MINUTE),
                mark: px(100.0),
                rate: Some(Rate(100_000)),
            },
            Rate(10_000),
        )?;
    let mut short = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 200.0,
            qty: 2 * E8,
            e_rt: 198.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?
    .campaigns
    .remove(&CAMPAIGN)
    .ok_or("ETH")?;
    let id = CampaignId(CAMPAIGN.0 + 1);
    short.campaign_id = id;
    short.symbol = Symbol::ETH;
    short.side = Side::Short;
    short.ledger = CampaignLedger::open(id, Side::Short, config.policies.scenario.fees);
    let fill = ShadowFill::try_from(ShadowFillFields {
        intent_hash: Digest32([9; 32]),
        qty: Qty(2 * E8),
        px: px(200.0),
        fee: crypto_shadow::costs::compute_fill_fee(
            px(200.0),
            Qty(2 * E8),
            crypto_shadow::costs::Liquidity::Maker,
            &config.policies.fees,
        )?,
        arm: crypto_domain::shadow::FillArm::TradeThrough,
        filled_at: Ts(SYNTH_START),
        late: false,
    })?;
    short.ledger.record_fill(LedgerFill {
        fill: &fill,
        target: FillTarget::Increase {
            layer_id: LayerId(1),
            kind: LayerKind::Build(EntryStage::Confirmation),
            u_px: px(2.0),
        },
        liquidity: Liquidity::Maker,
        decision_mid: None,
    })?;
    short.ledger.record_funding(
        FundingSettlement {
            at: Ts(SYNTH_START + MINUTE),
            mark: px(200.0),
            rate: Some(Rate(200_000)),
        },
        Rate(10_000),
    )?;
    state.campaigns.insert(id, short);
    let init = Money(10_000 * i128::from(E8) * i128::from(E8));
    let prices = BTreeMap::from([
        (Symbol::BTC, Some(px(110.0))),
        (Symbol::ETH, Some(px(190.0))),
    ]);
    let account = read_account_by_symbol(&state, init, &prices)?;
    let e16 = i128::from(E8) * i128::from(E8);
    assert_eq!(
        account.unrealized,
        Some(Money(30 * e16)),
        "BTC +10 and ETH +20"
    );
    assert_eq!(account.fees, Money(e16 / 10));
    assert_eq!(
        account.funding,
        Money(-7 * e16 / 10),
        "long pays; short receives"
    );
    assert_eq!(account.equity, Some(Money(10_030 * e16 + 6 * e16 / 10)));
    assert_eq!(
        account.open_qty,
        BTreeMap::from([(Symbol::BTC, Qty(E8)), (Symbol::ETH, Qty(-2 * E8))])
    );
    assert_eq!(account.funding_settlements, 2);
    assert_eq!(account.funding_fallback_settlements, 0);
    assert!(read_account(&state, init, Some(px(110.0))).is_err());
    let missing = read_account_by_symbol(
        &state,
        init,
        &BTreeMap::from([(Symbol::BTC, Some(px(110.0)))]),
    )?;
    assert_eq!(missing.wallet, account.wallet);
    assert!(missing.equity.is_none() && missing.unrealized.is_none());
    Ok(())
}

#[test]
fn native_report_uses_admitted_cut_and_does_not_mutate_the_kernel() -> Fallible<()> {
    let config = synthetic_config()?;
    let bars = vec![
        minute_bar(SYNTH_START, 100.0, 101.0, 99.0, 100.5)?,
        minute_bar(SYNTH_START + MINUTE, 900.0, 901.0, 899.0, 900.5)?,
    ];
    let book = synthetic_book(&bars)?;
    let context = ContextSeries::default();
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: bars[1].close_time()?,
            context: &context,
        }],
        None,
    )?;
    let initial = kernel.read_economic_report()?;
    assert_eq!(initial.as_of_us, None);
    assert_eq!(initial.marks[0].price_e8, None);
    let step = bar_step(&bars[0])?;
    kernel.step(&step.batch, &step.payloads)?;
    let head = kernel.chain().head();
    let state = kernel.state().build_summary();
    let report = kernel.read_economic_report()?;
    assert_eq!(report.as_of_us, Some(bars[0].close_time()?.0));
    assert_eq!(report.marks[0].price_e8.as_deref(), Some("10050000000"));
    assert_eq!(report.net_e16.as_deref(), Some("0"));
    assert!(report.prefix_confirmed);
    assert_eq!(kernel.chain().head(), head);
    assert_eq!(kernel.state().build_summary(), state);
    assert_eq!(
        report,
        serde_json::from_value(serde_json::to_value(&report)?)?
    );
    Ok(())
}

#[test]
fn evaluation_guard_refuses_locked_and_unclassified_windows_before_market_reads() -> Fallible<()> {
    let start = AUG_20_2026;
    let mut spec = lake_spec("economic-guard", start, 1, true);
    let ledger = HoldoutLedger::load(&spec.ledger)?;
    validate_kernel_evaluation(&spec, &ledger)?;
    spec.lake_root = repo_root().join("data/nonexistent-economic-guard-fixture");
    for (symbol, from, to) in [
        (Symbol::BTC, "2025-11-01T00:00:00Z", "2025-11-08T00:00:00Z"),
        (Symbol::BNB, "2025-01-01T00:00:00Z", "2025-01-08T00:00:00Z"),
        (Symbol::BTC, "2009-01-01T00:00:00Z", "2009-01-02T00:00:00Z"),
    ] {
        spec.symbols = vec![symbol];
        spec.from_us = crypto_runtime::dump::parse_minute_instant("from", from)?;
        spec.to_us = crypto_runtime::dump::parse_minute_instant("to", to)?;
        let failure = match load_kernel_run(&spec, None) {
            Err(error) => error,
            Ok(_) => return Err("accepted".into()),
        };
        assert!(
            matches!(
                failure,
                crypto_runtime::replay::ReplayError::Holdout(_)
                    | crypto_runtime::replay::ReplayError::Manifest { .. }
            ),
            "{failure}"
        );
    }
    Ok(())
}

#[test]
fn selected_registry_refuses_missing_axes_before_market_reads_and_keeps_holdout_guard()
-> Fallible<()> {
    use crypto_runtime::replay::context::data_axes::DataAxisSwitches;
    use crypto_runtime::replay::kernel_run::{
        execute_kernel_run_observed, execute_kernel_run_observed_with_registry,
    };
    use crypto_runtime::strategy_registry::bootstrap::RegistrySetup;

    let isolated = tempfile::tempdir()?;
    let mut spec = lake_spec("selected-economic-guard", AUG_20_2026, 1, true);
    // The live draft packages treat alignment as a dial and select no data axes (v57), so the
    // guard is exercised on a compiled current-engine package whose regime reads one axis.
    let (strategies_root, registry_manifest) = build_axis_selecting_registry(isolated.path())?;
    spec.strategies_root = strategies_root;
    spec.registry_manifest = registry_manifest;
    spec.ledger = isolated.path().join("absent-holdout.jsonl");
    spec.lake_root = isolated.path().join("absent-lake");
    let setup = RegistrySetup::load(&spec.registry_manifest, &spec.strategies_root)?;
    let failure =
        match execute_kernel_run_observed_with_registry(&spec, setup, None, None, &mut |_, _| {}) {
            Err(error) => error,
            Ok(_) => return Err("accepted selected providers with disabled axes".into()),
        };
    assert!(
        failure
            .to_string()
            .contains("selected registry providers differ")
    );

    let setup = RegistrySetup::load(&spec.registry_manifest, &spec.strategies_root)?;
    DataAxisSwitches::from_providers(setup.read_selected_context_providers()?)
        .apply(&mut spec.policies.context);
    let failure =
        match execute_kernel_run_observed_with_registry(&spec, setup, None, None, &mut |_, _| {}) {
            Err(error) => error,
            Ok(_) => return Err("accepted missing evaluation holdout ledger".into()),
        };
    assert!(matches!(
        failure,
        crypto_runtime::replay::ReplayError::Holdout(_)
    ));

    spec.policies.context = crypto_runtime::replay::context::ContextSwitches::V3_INITIAL;
    let failure = match execute_kernel_run_observed(&spec, None, None, &mut |_, _| {}) {
        Err(error) => error,
        Ok(_) => return Err("legacy entry bypassed missing holdout ledger".into()),
    };
    assert!(matches!(
        failure,
        crypto_runtime::replay::ReplayError::Holdout(_)
    ));
    Ok(())
}

/// A temporary strategies root with MAJOR_REJECTION at the current engine whose regime reads the
/// STABLECOIN_LIQUIDITY axis, compiled, and an explicit registry setup activating it.
fn build_axis_selecting_registry(
    root: &std::path::Path,
) -> Fallible<(std::path::PathBuf, std::path::PathBuf)> {
    let repo = repo_root();
    let strategies = root.join("strategies");
    let recipe = strategies.join("packages/MJR_REJECTION/1.0.0");
    std::fs::create_dir_all(&recipe)?;
    std::fs::copy(
        repo.join("strategies/packages/MJR_REJECTION/1.0.0/strategy.toml"),
        recipe.join("strategy.toml"),
    )?;
    let bundle = strategies.join("packages/MAJOR_REJECTION/9.0.0");
    std::fs::create_dir_all(&bundle)?;
    let source =
        std::fs::read_to_string(repo.join("strategies/packages/MAJOR_REJECTION/1.0.10/bundle.toml"))?;
    let eligible = "eligible_when = { fact = { always = true } }";
    if !source.contains(eligible) || !source.contains("version = \"1.0.10\"") {
        return Err("MAJOR_REJECTION 1.0.10 source changed".into());
    }
    let source = source.replacen("version = \"1.0.10\"", "version = \"9.0.0\"", 1).replacen(
        eligible,
        "eligible_when = { any = [{ fact = { alignment = \"WITH\" } }, { fact = { evidence = { source = \"STABLECOIN_LIQUIDITY\", stance = \"SUPPORTING\", phase = \"REGIME\", optional = true } } }] }",
        1,
    );
    std::fs::write(bundle.join("bundle.toml"), source)?;
    crypto_runtime::bundle_cli::execute_bundle_compile(&strategies)?;
    let manifest: serde_json::Value =
        serde_json::from_slice(&std::fs::read(bundle.join("bundle_manifest.json"))?)?;
    let hash = |key: &str| {
        manifest[key]
            .as_str()
            .map(str::to_owned)
            .ok_or_else(|| format!("manifest lacks {key}"))
    };
    let draft =
        std::fs::read_to_string(repo.join("config/v3/strategy_registry.major_draft.v1.toml"))?;
    let head = draft
        .split("[[initial.active]]")
        .next()
        .ok_or("draft registry has no active block")?;
    let registry = root.join("registry.toml");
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
