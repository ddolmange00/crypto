//! Actual pinned bodies -> management permissions -> bounded receipt, on restored inventory.
//! This does not replace the normal-history first-entry/fill/manage acceptance.
use super::super::{Fallible, kernel_fixture};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::{RecipeId, RecipeVersion, canonical_digest};
use crypto_domain::scenario::{CardKind, CardVariant};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::strategy_activation::{ActivePackage, RegistrySnapshot};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_runtime::replay::kernel_run::KERNEL_ENGINE_VERSION;
use crypto_runtime::strategy_registry::{
    AdmissionPurpose, PackageRegistry, RegistryContext, RegistryLimits,
};
use crypto_scenario::bundle::expression::{Expression, Fact};
use crypto_scenario::bundle::management::ManagementPermissions;
use crypto_scenario::bundle::source::BundleDeclaration;
use crypto_scenario::bundle::{BundleCatalog, compile_bundle};
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::recipe::{CampaignCommonBounds, RecipeCatalog, compile_package};
use std::collections::{BTreeMap, BTreeSet};

pub(super) fn registry(
    allow: bool,
    config_hash: crypto_domain::ids::Digest32,
) -> Fallible<PackageRegistry> {
    registry_with_owner("A", allow, config_hash, None)
}

pub(super) fn registry_with_owner(
    owner: &str,
    allow: bool,
    config_hash: crypto_domain::ids::Digest32,
    build_when: Option<Expression>,
) -> Fallible<PackageRegistry> {
    registry_with_regime(owner, allow, config_hash, build_when, None)
}

pub(super) fn registry_with_regime(
    owner: &str,
    allow: bool,
    config_hash: crypto_domain::ids::Digest32,
    build_when: Option<Expression>,
    regime_when: Option<Expression>,
) -> Fallible<PackageRegistry> {
    registry_with_recipe_change(owner, allow, config_hash, build_when, regime_when, |_| {})
}

pub(super) fn registry_with_recipe_change(
    owner: &str,
    allow: bool,
    config_hash: crypto_domain::ids::Digest32,
    build_when: Option<Expression>,
    regime_when: Option<Expression>,
    change: impl FnOnce(&mut crypto_scenario::recipe::package::RecipePackage),
) -> Fallible<PackageRegistry> {
    let (recipe_source, bundle_source) = match owner {
        "A" => (
            include_str!("../../../../strategies/packages/A/1.0.0/strategy.toml"),
            include_str!("../../../../strategies/packages/REFERENCE_A/0.33.0/bundle.toml"),
        ),
        "B" => (
            include_str!("../../../../strategies/packages/B/1.0.0/strategy.toml"),
            include_str!("../../../../strategies/packages/REFERENCE_B/0.33.0/bundle.toml"),
        ),
        _ => return Err("fixture owner".into()),
    };
    let mut recipes = RecipeCatalog::default();
    let mut recipe = compile_package(recipe_source)?.package;
    change(&mut recipe);
    let recipe = compile_package(&toml::to_string(&recipe)?)?;
    let table: toml::Table = bundle_source.parse()?;
    let mut source: BundleDeclaration = serde_json::from_value(serde_json::to_value(table)?)?;
    source.recipes[0].key.version = recipe.package.version.clone();
    source.recipes[0].content_hash = recipe.manifest.fingerprint;
    recipes.insert(recipe)?;
    source.id = if allow {
        "MANAGEMENT_ALLOW"
    } else {
        "MANAGEMENT_DENY"
    }
    .into();
    source.compatibility = crypto_domain::strategy::BundleCompatibility {
        engine_versions: BTreeSet::from([KERNEL_ENGINE_VERSION.into()]),
        primitives: AvailablePrimitives::v3_initial(KERNEL_ENGINE_VERSION).versions,
    };
    if let Some(regime_when) = regime_when {
        source.regime.eligible_when = regime_when;
    }
    let binding = &mut source.management.bindings[0];
    binding.build_when = build_when.unwrap_or(Expression::Fact(Fact::Always(allow)));
    binding.pyramid_when = Expression::Fact(Fact::Always(allow && owner == "A"));
    binding.promote_when = Expression::Fact(Fact::Always(allow));
    binding.replan_when = Expression::Fact(Fact::Always(allow));
    let body = compile_bundle(
        &toml::to_string(&source)?,
        &recipes,
        &AvailablePrimitives::v3_initial(KERNEL_ENGINE_VERSION),
        &CampaignCommonBounds::INITIAL,
        &ScenarioPolicy::v3_initial(),
    )?;
    let active = ActivePackage {
        key: body.manifest().key.clone(),
        content_hash: body.manifest().content_hash,
        ir_hash: body.manifest().ir_hash,
        priority: 5,
        symbols: BTreeSet::from([Symbol::BTC]),
        scenario_tfs: BTreeSet::from([Tf::H1]),
    };
    let mut catalog = BundleCatalog::default();
    catalog.insert(body)?;
    Ok(PackageRegistry::create(
        catalog,
        RegistryContext {
            available: AvailablePrimitives::v3_initial(KERNEL_ENGINE_VERSION),
            common_policy_hash: canonical_digest(
                "crypto.v3.BundleCommonPolicy.v1",
                &(ScenarioPolicy::v3_initial(), CampaignCommonBounds::INITIAL),
            )?,
            policy_fingerprint: crypto_domain::ids::Digest32([3; 32]),
            config_hash,
            symbols: BTreeSet::from([Symbol::BTC]),
            scenario_tfs: BTreeSet::from([Tf::H1]),
            capabilities: BTreeMap::from([(
                (Some(Symbol::BTC), Capability::Ohlcv1m),
                CapabilityState::Ready,
            )]),
            purpose: AdmissionPurpose::FrameworkQualification,
        },
        RegistryLimits {
            max_package_versions: 14,
            max_frozen_bytes: 256 * 1024,
            max_active: 4,
            max_command_receipts: 8,
            max_request_bytes: 16 * 1024,
        },
        RegistrySnapshot {
            generation: 0,
            active: vec![active],
        },
    )?)
}

#[test]
fn actual_pinned_programs_change_permissions_and_missing_owner_keeps_protection() -> Fallible<()> {
    use crypto_domain::num::Ts;
    use kernel_fixture::{CAMPAIGN, HOUR, LongCampaign, MINUTE, SYNTH_START};
    for (allow, missing_owner) in [(true, false), (false, false), (true, true)] {
        let mut config = kernel_fixture::synthetic_config()?;
        config.package_registry = registry(allow, config.config_hash)?;
        let pin = config
            .package_registry
            .select_pins(
                Symbol::BTC,
                Tf::H1,
                CardVariant::SbR,
                CardKind::SB,
                &BTreeMap::new(),
            )?
            .pop()
            .ok_or("pin")?;
        let mut state = kernel_fixture::long_campaign_state(
            &config,
            &LongCampaign {
                entry: 100.0,
                qty: 1_000_000,
                e_rt: 97.0,
                s_close: None,
                first_minute: SYNTH_START,
            },
        )?;
        state.package_registry = config.package_registry.clone();
        let owner = RecipeVersion {
            recipe_id: RecipeId("A".into()),
            version: "1.0.0".into(),
        };
        let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
        c.pin.package = Some(Box::new(pin.clone()));
        c.pin.recipe_versions = vec![owner.clone()];
        c.pin.entry_recipe = (!missing_owner).then_some(owner.clone());
        let mut fields = c.card.clone().into_fields();
        fields.pin.package = Some(Box::new(pin.clone()));
        fields.pin.recipe_versions = vec![owner.clone()];
        fields.allowed_recipes = vec![owner.recipe_id];
        c.card = crypto_domain::scenario::ScenarioCard::try_from(fields)?;
        c.fill_unmanaged = false;
        let protection = c.protection;
        let bars = [
            kernel_fixture::minute_bar(SYNTH_START + MINUTE, 100.2, 100.3, 100.1, 100.2)?,
            kernel_fixture::minute_bar(SYNTH_START + 2 * MINUTE, 100.2, 100.3, 100.1, 100.2)?,
        ];
        let book = kernel_fixture::synthetic_book(&bars)?;
        let mut kernel = Kernel::create(
            &config,
            vec![SymbolSource {
                symbol: Symbol::BTC,
                book: &book,
                history_start: Ts(SYNTH_START - 24 * HOUR),
                last_close: bars[1].close_time()?,
                context: &EMPTY_CONTEXT,
            }],
            None,
        )?;
        kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
        let step = kernel_fixture::bar_step(&bars[0])?;
        let rows = kernel.step(&step.batch, &step.payloads)?;
        let receipt = rows
            .iter()
            .find(|row| {
                row.kind == K::PackageEvaluated
                    && row.payload["schema"] == "crypto.v3.package_management.v3"
            })
            .ok_or("management receipt")?;
        let program_permissions = if allow && !missing_owner {
            ManagementPermissions {
                pyramid_accept: false,
                ..ManagementPermissions::COMMON
            }
        } else {
            ManagementPermissions::DENIED
        };
        // No observed pinned thesis or sTF close in this restored prefix: unknown axes block
        // increases and preserve replan/protection, rather than treating missing as false.
        let expected = ManagementPermissions {
            replan: allow && !missing_owner,
            ..ManagementPermissions::DENIED
        };
        let c = &kernel.state().campaigns[&CAMPAIGN];
        assert_eq!(c.mgmt.package_permissions, Some(expected));
        assert_eq!(c.protection, protection);
        assert_eq!(
            receipt.payload["permissions"],
            serde_json::to_value(expected)?
        );
        assert_eq!(c.mgmt.package_refusal.is_some(), missing_owner);
        assert_eq!(
            receipt.payload["package"]["content_hash"],
            serde_json::to_value(pin.content_hash)?
        );
        if !missing_owner {
            assert_eq!(
                receipt.payload["evaluation"]["permissions"],
                serde_json::to_value(program_permissions)?
            );
            assert_eq!(
                receipt.payload["evaluation"]["build"]["truth"],
                if allow { "TRUE" } else { "FALSE" }
            );
        }
        let temp = tempfile::Builder::new()
            .prefix("crypto_i43_management_")
            .tempdir()?;
        let path = temp.path().join("ledger.sqlite3");
        let mut writer = kernel_fixture::open_ledger_writer(&path, config.run_key)?;
        writer.append(&[receipt.to_record()], crypto_store::ledger::Watermark::W1)?;
        drop(writer);
        let reader = crypto_store::ledger::LedgerReader::open(
            &path,
            &crypto_store::ledger::LedgerPolicy::default(),
        )?;
        let saved = reader.rows_after(0).next().ok_or("row")??;
        assert_eq!(
            crypto_store::ledger::lane_of(saved.kind),
            crypto_store::ledger::LedgerLane::P2
        );
        assert_eq!(
            serde_json::from_str::<serde_json::Value>(&saved.payload)?,
            receipt.payload
        );
        reader.verify()?;
        drop(reader);
        let next = kernel_fixture::bar_step(&bars[1])?;
        let rows = kernel.step(&next.batch, &next.payloads)?;
        assert!(
            !rows.iter().any(|row| row.kind == K::PackageEvaluated
                && row.payload["schema"] == "crypto.v3.package_management.v3"),
            "unchanged minute must not append another trace"
        );
    }
    Ok(())
}
