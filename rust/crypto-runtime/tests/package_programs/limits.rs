//! Changed full declarations drive actual card creation and TTL without changing common policy.
use super::super::{Fallible, book_fixture};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::scenario::{CardKind, ScenarioRevisionKind};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::strategy_activation::{ActivePackage, RegistrySnapshot};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::num::{E8, Rate};
use crypto_domain::trend::{Alignment, Direction, MapBias, MapBiasSource};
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
    custom_registry_with_recipe_limits(create, ttl, room, invalidate, false, |_| {})
}

pub(super) fn custom_registry_with_recipe(
    change: impl FnOnce(&mut crypto_scenario::recipe::package::RecipePackage),
) -> Fallible<PackageRegistry> {
    custom_registry_with_recipe_limits(
        true,
        24,
        "1.2",
        "{ fact = { always = false } }",
        false,
        change,
    )
}

fn custom_registry_with_recipe_limits(
    create: bool,
    ttl: u32,
    room: &str,
    invalidate: &str,
    competitor: bool,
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
    let text = include_str!("../../../../strategies/packages/REFERENCE_A/0.55.0/bundle.toml")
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
    let mut active = vec![active];
    let mut catalog = BundleCatalog::default();
    catalog.insert(bundle)?;
    if competitor {
        declaration.id = "SECONDARY_A".into();
        declaration.scenario.limits.min_room_r =
            crypto_scenario::recipe::decimal::DecimalText::parse("1.2")?;
        let secondary = compile_bundle(
            &toml::to_string(&declaration)?,
            &recipes,
            &available,
            &CampaignCommonBounds::INITIAL,
            &common,
        )?;
        active.push(ActivePackage {
            key: secondary.manifest().key.clone(),
            content_hash: secondary.manifest().content_hash,
            ir_hash: secondary.manifest().ir_hash,
            priority: 4,
            symbols: BTreeSet::from([Symbol::BTC]),
            scenario_tfs: BTreeSet::from([Tf::H1]),
        });
        catalog.insert(secondary)?;
    }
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
            max_package_versions: 2,
            max_frozen_bytes: 128 * 1024,
            max_active: 2,
            max_command_receipts: 8,
            max_request_bytes: 16 * 1024,
        },
        RegistrySnapshot {
            generation: 0,
            active,
        },
    )?)
}

#[test]
fn selected_package_room_failure_does_not_fall_through_to_another_eligible_package() -> Fallible<()>
{
    // Establish that this geometry can create a real card under the lower floor alone.
    let baseline = custom_registry(true, 24, "1.2")?;
    let out = create(&baseline, &mut ScenarioBook::create())?;
    assert_eq!(
        book_fixture::card_of(&out, CardKind::SB)?.kind,
        CardKind::SB
    );
    let registry = custom_registry_with_recipe_limits(
        true,
        24,
        "100",
        "{ fact = { always = false } }",
        true,
        |_| {},
    )?;
    let (out, observed) = create_observed(&registry, &mut ScenarioBook::create())?;
    assert!(out.revisions.is_empty());
    assert!(
        out.funnel
            .iter()
            .any(|r| r.kind == CardKind::SB && r.reason == WhyNot::PackageRoomFail)
    );
    let attempts: Vec<_> = out
        .package_decisions
        .iter()
        .filter(|r| r.kind == CardKind::SB)
        .collect();
    assert_eq!(attempts.len(), 2);
    let primary = attempts
        .iter()
        .find(|r| r.assessment.package.key.id == "REFERENCE_A")
        .ok_or("primary assessment")?;
    let secondary = attempts
        .iter()
        .find(|r| r.assessment.package.key.id == "SECONDARY_A")
        .ok_or("secondary assessment")?;
    assert!(primary.assessment.eligible && primary.assessment.drop_reason.is_none());
    assert!(secondary.assessment.eligible);
    assert_eq!(
        secondary.assessment.drop_reason.as_deref(),
        Some("PACKAGE_PRIORITY_RANKED_OUT")
    );
    assert_ne!(
        primary.assessment.package.content_hash,
        secondary.assessment.package.content_hash
    );
    let observed = observed
        .first()
        .ok_or("native no-card evaluation missing")?;
    assert_eq!(observed.created, 0);
    assert_eq!(observed.omitted, 0);
    assert_eq!(observed.packages, out.package_decisions);
    assert!(observed.refusals.iter().any(|row| row.kind == CardKind::SB
        && row.reason == "PACKAGE_ROOM_FAIL"
        && row.gate.is_some()));
    let bytes = serde_json::to_vec(observed)?;
    let restored: crypto_runtime::kernel::scenario_observation::ScenarioEvaluation =
        serde_json::from_slice(&bytes)?;
    assert_eq!(&restored, observed);
    Ok(())
}
pub(super) fn create(registry: &PackageRegistry, book: &mut ScenarioBook) -> Fallible<StepOutput> {
    Ok(create_observed(registry, book)?.0)
}
fn create_observed(
    registry: &PackageRegistry,
    book: &mut ScenarioBook,
) -> Fallible<(
    StepOutput,
    Vec<crypto_runtime::kernel::scenario_observation::ScenarioEvaluation>,
)> {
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
    let output = run_step_selected(
        book,
        hour(1),
        &input,
        &Extras::default(),
        &policy(),
        &[],
        &selector,
    )?;
    let observations = observe_output(&input, &output);
    Ok((output, observations))
}

fn observe_output(
    input: &[book_fixture::SymbolData],
    output: &StepOutput,
) -> Vec<crypto_runtime::kernel::scenario_observation::ScenarioEvaluation> {
    use crypto_runtime::replay::driver::ReplaySink;
    let steps = input[0]
        .stfs
        .iter()
        .map(|stf| crypto_scenario::book::StfStep {
            views: &stf.views,
            trend: stf.trend,
            lsm_states: &stf.states,
            events: &stf.events,
            last_px: stf.last_px,
            origins: &stf.origins,
            leg: stf.leg,
            sweeps: &stf.sweeps,
            gapped: stf.gapped,
            late: false,
        })
        .collect::<Vec<_>>();
    let mut sink = crypto_runtime::kernel::symbol::LineSink::default();
    sink.observe_scenario_creation(book_fixture::hour(1), Symbol::BTC, &steps, output);
    sink.scenario_evaluations
}

#[test]
fn creation_observation_bounds_rows_and_bytes_without_reporting_an_empty_complete_evaluation()
-> Fallible<()> {
    let registry = custom_registry(true, 24, "100")?;
    let mut output = create(&registry, &mut ScenarioBook::create())?;
    let input = book_fixture::btc_1h(
        vec![book_fixture::approaching()],
        vec![book_fixture::approach(book_fixture::hour(1))?],
        book_fixture::hour(1),
    )?;
    let refusal = *output.funnel.first().ok_or("native refusal")?;
    output.funnel = vec![refusal; 300];
    output.package_decisions.clear();
    let observed = observe_output(&input, &output);
    assert_eq!(observed[0].refusals.len(), 256);
    assert_eq!(observed[0].omitted, 44);
    assert!(serde_json::to_vec(&observed[0])?.len() <= 128 << 10);
    let mut output = create(&registry, &mut ScenarioBook::create())?;
    let mut package = output
        .package_decisions
        .first()
        .ok_or("native package assessment")?
        .clone();
    let rows = 1 + package.assessment.regime.atoms.len() + package.assessment.create.atoms.len();
    package.assessment.drop_reason = Some("x".repeat(140 << 10));
    output.funnel.clear();
    output.package_decisions = vec![package];
    let observed = observe_output(&input, &output);
    assert!(observed[0].refusals.is_empty() && observed[0].packages.is_empty());
    assert_eq!(observed[0].omitted, rows as u64);
    assert!(serde_json::to_vec(&observed[0])?.len() < 1024);
    Ok(())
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

/// D-88 reachability through the real book step (package bundle compiled with the v64 common
/// policy): a WITH card whose net room sits between floor × 0.8 and the package floor is
/// created — the v61..v63 `max(row, floor)` rule refuses every net room under the floor
/// (`PackageRoomFail`, the "100" case above).
#[test]
fn d88_with_card_between_floor_times_ratio_and_floor_is_created() -> Fallible<()> {
    let baseline = custom_registry(true, 24, "1.2")?;
    let out = create(&baseline, &mut ScenarioBook::create())?;
    let card = book_fixture::card_of(&out, CardKind::SB)?;
    assert_eq!(card.alignment, Alignment::With);
    let net = card.net_room_r.0;
    // floor = net × 1.125: above the net room, and × 0.8 = 0.9 × net below it; it must stay a
    // valid bundle floor (≥ the AGAINST row 1.2).
    let floor = net + net / 8;
    assert!(floor >= 120 * E8 / 100, "fixture net room {net} too small");
    let text = format!("{}.{:08}", floor / E8, floor % E8);
    let room = custom_registry(true, 24, &text)?;
    let out = create(&room, &mut ScenarioBook::create())?;
    let created = book_fixture::card_of(&out, CardKind::SB)?;
    assert_eq!(created.net_room_r, card.net_room_r);
    assert!(created.net_room_r < Rate(floor));
    let threshold = book_fixture::policy()
        .package_gate_thresholds(Alignment::With, Some(Rate(floor)))
        .room_min_r;
    assert!(threshold <= created.net_room_r);
    assert!(
        !out.funnel
            .iter()
            .any(|r| r.reason == WhyNot::PackageRoomFail)
    );
    Ok(())
}
