//! Changed full declarations drive actual card creation and TTL without changing common policy.
use super::super::{Fallible, book_fixture};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::scenario::{CardKind, ScenarioRevisionKind};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::strategy_activation::{ActivePackage, RegistrySnapshot};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::trend::{Direction, MapBias, MapBiasSource};
use crypto_runtime::strategy_registry::{
    AdmissionPurpose, PackageRegistry, RegistryCardSelector, RegistryContext, RegistryLimits,
};
use crypto_scenario::book::{ScenarioBook, StepOutput, WhyNot};
use crypto_scenario::bundle::{BundleCatalog, compile_bundle};
use crypto_scenario::recipe::{CampaignCommonBounds, RecipeCatalog, compile_package};
use std::collections::{BTreeMap, BTreeSet};

fn custom_registry(create: bool, ttl: u32, room: &str) -> Fallible<PackageRegistry> {
    custom_registry_with_invalidation(create, ttl, room, "{ fact = { always = false } }")
}

pub(super) fn custom_registry_with_invalidation(
    create: bool,
    ttl: u32,
    room: &str,
    invalidate: &str,
) -> Fallible<PackageRegistry> {
    custom_registry_with_recipe_limits(create, ttl, room, invalidate, |_| {})
}

pub(super) fn custom_registry_with_recipe(
    change: impl FnOnce(&mut crypto_scenario::recipe::package::RecipePackage),
) -> Fallible<PackageRegistry> {
    custom_registry_with_recipe_limits(true, 24, "1.2", "{ fact = { always = false } }", change)
}

fn custom_registry_with_recipe_limits(
    create: bool,
    ttl: u32,
    room: &str,
    invalidate: &str,
    change: impl FnOnce(&mut crypto_scenario::recipe::package::RecipePackage),
) -> Fallible<PackageRegistry> {
    let common = book_fixture::policy();
    let available =
        AvailablePrimitives::v3_initial(crypto_runtime::replay::kernel_run::KERNEL_ENGINE_VERSION);
    let mut recipes = RecipeCatalog::default();
    let mut recipe = compile_package(include_str!(
        "../../../../strategies/packages/A/1.0.0/strategy.toml"
    ))?
    .package;
    change(&mut recipe);
    let used: BTreeSet<_> = recipe
        .stages
        .feeds
        .iter()
        .flat_map(|feed| feed.any_of.iter())
        .chain(recipe.management.hard_invalidations.iter())
        .chain(recipe.management.emergency_invalidations.iter())
        .chain(recipe.management.soft_disqualifiers.iter())
        .chain(recipe.management.add_blockers.iter())
        .chain(recipe.management.continuation_proofs.iter())
        .cloned()
        .collect();
    recipe
        .conditions
        .retain(|condition| used.contains(&condition.id));
    let compiled = compile_package(&toml::to_string(&recipe)?)?;
    recipes.insert(compiled)?;
    let text = include_str!("../../../../strategies/packages/REFERENCE_A/0.35.0/bundle.toml")
        .replace("max_ttl_bars = 24", &format!("max_ttl_bars = {ttl}"))
        .replace("min_room_r = \"1.2\"", &format!("min_room_r = \"{room}\""))
        .replace(
            "create_when = { fact = { grade = \"MAJOR\" } }",
            &format!("create_when = {{ fact = {{ always = {create} }} }}"),
        )
        .replace(
            "invalidate_when = { fact = { always = false } }",
            &format!("invalidate_when = {invalidate}"),
        );
    let table: toml::Table = text.parse()?;
    let mut declaration: crypto_scenario::bundle::source::BundleDeclaration =
        serde_json::from_value(serde_json::to_value(table)?)?;
    declaration.recipes[0].key.version = recipe.version.clone();
    declaration.recipes[0].content_hash =
        canonical_digest(crypto_scenario::recipe::PACKAGE_TAG, &recipe)?;
    declaration
        .entry
        .stages
        .retain(|entry| !recipe.stages.skipped.contains(&entry.stage));
    let bundle = compile_bundle(
        &toml::to_string(&declaration)?,
        &recipes,
        &available,
        &CampaignCommonBounds::INITIAL,
        &common,
    )?;
    let active = ActivePackage {
        key: bundle.manifest().key.clone(),
        content_hash: bundle.manifest().content_hash,
        ir_hash: bundle.manifest().ir_hash,
        priority: 5,
        symbols: BTreeSet::from([Symbol::BTC]),
        scenario_tfs: BTreeSet::from([Tf::H1]),
    };
    let mut catalog = BundleCatalog::default();
    catalog.insert(bundle)?;
    Ok(PackageRegistry::create(
        catalog,
        RegistryContext {
            available,
            common_policy_hash: canonical_digest(
                "crypto.v3.BundleCommonPolicy.v1",
                &(common, CampaignCommonBounds::INITIAL),
            )?,
            policy_fingerprint: Digest32([3; 32]),
            config_hash: Digest32([3; 32]),
            symbols: BTreeSet::from([Symbol::BTC]),
            scenario_tfs: BTreeSet::from([Tf::H1]),
            capabilities: BTreeMap::from([(
                (Some(Symbol::BTC), Capability::Ohlcv1m),
                CapabilityState::Ready,
            )]),
            purpose: AdmissionPurpose::FrameworkQualification,
        },
        RegistryLimits {
            max_package_versions: 1,
            max_frozen_bytes: 128 * 1024,
            max_active: 1,
            max_command_receipts: 8,
            max_request_bytes: 16 * 1024,
        },
        RegistrySnapshot {
            generation: 0,
            active: vec![active],
        },
    )?)
}
pub(super) fn create(registry: &PackageRegistry, book: &mut ScenarioBook) -> Fallible<StepOutput> {
    use book_fixture::{
        Extras, approach, approaching, btc_1h, hour, policy, run_step_selected, trend,
    };
    let mut input = btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?;
    input[0].trends = vec![super::super::confirmed_h4()];
    input[0].stfs[0].trend = Some(trend(Tf::H1, MapBias::Up, MapBiasSource::D1, Direction::Up));
    let caps = BTreeMap::new();
    let selector = RegistryCardSelector {
        current: registry,
        previous: registry,
        observed: &caps,
        previous_observed: &caps,
        barrier: hour(1),
        previous_barrier: None,
    };
    Ok(run_step_selected(
        book,
        hour(1),
        &input,
        &Extras::default(),
        &policy(),
        &[],
        &selector,
    )?)
}
#[test]
fn full_declaration_create_filter_room_floor_and_ttl_change_actual_book_results() -> Fallible<()> {
    let baseline = custom_registry(true, 24, "1.2")?;
    let out = create(&baseline, &mut ScenarioBook::create())?;
    let base = book_fixture::card_of(&out, CardKind::SB)?;
    let blocked = custom_registry(false, 24, "1.2")?;
    let out = create(&blocked, &mut ScenarioBook::create())?;
    assert!(out.revisions.is_empty());
    assert!(!out.package_decisions[0].assessment.eligible);
    let room = custom_registry(true, 24, "100")?;
    let out = create(&room, &mut ScenarioBook::create())?;
    assert!(out.revisions.is_empty());
    assert!(
        out.funnel
            .iter()
            .any(|r| r.reason == WhyNot::PackageRoomFail)
    );
    let short = custom_registry(true, 1, "1.2")?;
    let mut book = ScenarioBook::create();
    let out = create(&short, &mut book)?;
    let card = book_fixture::card_of(&out, CardKind::SB)?;
    assert_eq!(card.ttl_bars, 1);
    assert_eq!(card.emergency_px, base.emergency_px);
    assert_ne!(
        card.pin.package.as_ref().ok_or("pin")?.ir_hash,
        base.pin.package.as_ref().ok_or("pin")?.ir_hash
    );
    use book_fixture::{Extras, approaching, btc_1h, hour, policy, run_step_selected};
    let caps = BTreeMap::new();
    let selector = RegistryCardSelector {
        current: &short,
        previous: &short,
        observed: &caps,
        previous_observed: &caps,
        barrier: hour(2),
        previous_barrier: None,
    };
    let input = btc_1h(vec![approaching()], vec![], hour(2))?;
    let out = run_step_selected(
        &mut book,
        hour(2),
        &input,
        &Extras::default(),
        &policy(),
        &[],
        &selector,
    )?;
    assert!(out.revisions.iter().any(
        |r| r.card.card_id == card.card_id && r.revision.kind == ScenarioRevisionKind::Expired
    ));
    Ok(())
}
