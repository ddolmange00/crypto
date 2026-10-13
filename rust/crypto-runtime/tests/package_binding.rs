//! I41 real registry -> ScenarioBook binding and kernel swap with held inventory/orders.
#[path = "../../crypto-scenario/tests/book_fixture/mod.rs"]
mod book_fixture;
mod kernel_fixture;
mod package_binding_fixture;
mod package_programs;
use package_binding_fixture::verify_swap;
#[path = "../../crypto-scenario/tests/trigger_fixture/mod.rs"]
mod trigger_fixture;

use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{CardKind, CardVariant};
use crypto_domain::strategy::{AvailablePrimitives, PackageKey};
use crypto_domain::strategy_activation::{
    ACTIVATION_SCHEMA, ActivePackage, PackageActivation, RegistrySnapshot,
};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Direction, MapBias, MapBiasSource};
use crypto_runtime::bundle_cli::load_bundle_catalog;
use crypto_runtime::strategy_registry::{
    AdmissionPurpose, PackageRegistry, RegistryCardSelector, RegistryContext, RegistryLimits,
};
use crypto_scenario::book::{CardPackageRequest, CardPackageSelector, ScenarioBook, WhyNot};
use crypto_scenario::bundle::facts::{FactSnapshot, Observation, TrendObservation};
use crypto_scenario::cards::policy::ScenarioPolicy;
use crypto_scenario::recipe::CampaignCommonBounds;
use std::collections::{BTreeMap, BTreeSet};
type Fallible<T> = Result<T, Box<dyn std::error::Error>>;

fn binding(id: &str) -> Fallible<ActivePackage> {
    let catalog = load_bundle_catalog(&kernel_fixture::repo_root().join("strategies"))?;
    let key = PackageKey {
        id: id.into(),
        version: "0.53.0".into(),
    };
    let bundle = catalog.fetch(&key).ok_or("reference")?;
    Ok(ActivePackage {
        key,
        content_hash: bundle.manifest().content_hash,
        ir_hash: bundle.manifest().ir_hash,
        priority: 5,
        symbols: BTreeSet::from([Symbol::BTC]),
        scenario_tfs: BTreeSet::from([Tf::H1]),
    })
}
fn registry(id: Option<&str>, config_hash: Digest32) -> Fallible<PackageRegistry> {
    Ok(PackageRegistry::create(
        package_binding_fixture::catalog::load_catalog()?,
        RegistryContext {
            available: AvailablePrimitives::v3_initial(
                crypto_runtime::replay::kernel_run::KERNEL_ENGINE_VERSION,
            ),
            common_policy_hash: canonical_digest(
                "crypto.v3.BundleCommonPolicy.v1",
                &(ScenarioPolicy::v3_initial(), CampaignCommonBounds::INITIAL),
            )?,
            policy_fingerprint: Digest32([3; 32]),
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
            // Current + original archive only; retain the existing bounded byte budget.
            max_frozen_bytes: 256 * 1024,
            max_active: 4,
            max_command_receipts: 8,
            max_request_bytes: 16 * 1024,
        },
        RegistrySnapshot {
            generation: 0,
            active: id.map(binding).transpose()?.into_iter().collect(),
        },
    )?)
}
fn swap(id: Option<&str>, at: Ts, epoch: u64) -> Fallible<PackageActivation> {
    Ok(PackageActivation {
        schema: ACTIVATION_SCHEMA.into(),
        command_id: "swap".into(),
        nonce: "swap-nonce".into(),
        requested_at: at,
        expected_generation: 0,
        expected_kill_epoch: epoch,
        active: id.map(binding).transpose()?.into_iter().collect(),
    })
}
fn confirmed_h4() -> TrendObservation {
    TrendObservation {
        tf: Tf::H4,
        value: Some(book_fixture::trend(
            Tf::H4,
            MapBias::Up,
            MapBiasSource::D1,
            Direction::Up,
        )),
        available_at: book_fixture::hour(0),
        valid_until: book_fixture::hour(4),
    }
}
fn card_request(
    at: Ts,
    variant: CardVariant,
    trends: &[TrendObservation],
) -> CardPackageRequest<'_> {
    static CAPS: std::sync::LazyLock<crypto_scenario::tags::SymbolCapabilities> =
        std::sync::LazyLock::new(book_fixture::caps_ready);
    CardPackageRequest {
        decision_at: at,
        symbol: Symbol::BTC,
        scenario_tf: Tf::H1,
        variant,
        kind: variant.kind(),
        alignment: Alignment::With,
        facts: FactSnapshot {
            capabilities: Some(&CAPS),
            trends,
            grade: Some(Observation {
                value: crypto_domain::level::Grade::Major,
                available_at: book_fixture::hour(0),
                valid_until: None,
            }),
            ..FactSnapshot::default()
        },
    }
}

#[test]
fn scenario_book_pins_a_and_new_b_cards_without_rebinding_a_and_rejects_empty_or_stale()
-> Fallible<()> {
    use book_fixture::{
        Extras, approach, approaching, btc_1h, hour, policy, run_step_selected, trend,
    };
    let mut registry = registry(Some("REFERENCE_A"), Digest32([3; 32]))?;
    let old = registry.clone();
    let caps = BTreeMap::new();
    let mut book = ScenarioBook::create();
    let mut symbols = btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?;
    symbols[0].trends = vec![confirmed_h4()];
    symbols[0].stfs[0].trend = Some(trend(Tf::H1, MapBias::Up, MapBiasSource::D1, Direction::Up));
    let selector = RegistryCardSelector {
        current: &registry,
        previous: &old,
        observed: &caps,
        previous_observed: &caps,
        barrier: hour(1),
        previous_barrier: None,
    };
    let out = run_step_selected(
        &mut book,
        hour(1),
        &symbols,
        &Extras::default(),
        &policy(),
        &[],
        &selector,
    )?;
    let a = book_fixture::card_of(&out, CardKind::SB)?;
    let a_pin = a.pin.package.clone().ok_or("A card pin")?;
    assert_eq!(a_pin.key.id, "REFERENCE_A");
    registry.require_entry_programs(&a_pin)?;
    let ready = registry.assess_readiness(&a_pin);
    assert!(ready.compatibility.passed() && ready.programs.passed());
    assert!(ready.research.judgment.passed() && !ready.research.promoted);
    assert!(
        !ready.ready(),
        "technical eligibility is not common approval"
    );
    let mut foreign = (*a_pin).clone();
    foreign.ir_hash = Digest32([7; 32]);
    assert!(
        registry
            .assess_readiness(&foreign)
            .compatibility
            .reason()
            .is_some_and(|reason| reason.starts_with("PACKAGE_COMPATIBILITY:"))
    );
    assert_eq!(a.pin.recipe_versions[0].recipe_id.0, "A");
    let line = crypto_runtime::replay::lines::build_revision_line(&out.revisions[0]);
    assert_eq!(line.package.as_ref(), Some(&a_pin));
    let serialized = serde_json::to_vec(&a)?;
    let decoded: crypto_domain::scenario::ScenarioCard = serde_json::from_slice(&serialized)?;
    assert_eq!(decoded.pin.package, Some(a_pin.clone()));
    registry.apply_activation(
        &swap(Some("REFERENCE_B"), hour(2), 1)?,
        hour(2),
        book_fixture::T0,
        1,
        &caps,
    )?;
    let selector = RegistryCardSelector {
        current: &registry,
        previous: &old,
        observed: &caps,
        previous_observed: &caps,
        barrier: hour(2),
        previous_barrier: None,
    };
    let mut symbols = btc_1h(vec![approaching()], vec![approach(hour(2))?], hour(2))?;
    symbols[0].trends = vec![confirmed_h4()];
    symbols[0].stfs[0].trend = Some(trend(Tf::H1, MapBias::Up, MapBiasSource::D1, Direction::Up));
    let out = run_step_selected(
        &mut book,
        hour(2),
        &symbols,
        &Extras::default(),
        &policy(),
        &[],
        &selector,
    )?;
    let b = book_fixture::card_of(&out, CardKind::SX)?;
    assert_eq!(b.pin.package.as_ref().ok_or("B pin")?.key.id, "REFERENCE_B");
    assert_eq!(
        book.read_card(a.card_id)?
            .ok_or("retained A")?
            .card
            .pin
            .package,
        Some(a_pin.clone())
    );
    assert!(registry.fetch_pinned(&a_pin).is_ok());
    assert!(!registry.can_increase(&a_pin, Symbol::BTC, Tf::H1, &caps));
    let empty = self::registry(None, Digest32([3; 32]))?;
    let stale = BTreeMap::from([(
        (Some(Symbol::BTC), Capability::Ohlcv1m),
        CapabilityState::Stale,
    )]);
    for (current, observed) in [(&empty, &caps), (&registry, &stale)] {
        let selector = RegistryCardSelector {
            current,
            previous: current,
            observed,
            previous_observed: observed,
            barrier: hour(2),
            previous_barrier: None,
        };
        let out = run_step_selected(
            &mut ScenarioBook::create(),
            hour(2),
            &symbols,
            &Extras::default(),
            &policy(),
            &[],
            &selector,
        )?;
        assert!(out.revisions.is_empty());
        assert!(
            out.funnel
                .iter()
                .any(|f| f.reason == WhyNot::PackageIneligible)
        );
    }
    Ok(())
}

#[test]
fn barrier_activation_does_not_bind_earlier_catchup_cards_to_future_package() -> Fallible<()> {
    let trends = [confirmed_h4()];
    let old = registry(Some("REFERENCE_A"), Digest32([3; 32]))?;
    let mut current = old.clone();
    let caps = BTreeMap::new();
    let at = book_fixture::hour(2);
    current.apply_activation(
        &swap(Some("REFERENCE_B"), at, 1)?,
        at,
        book_fixture::T0,
        1,
        &caps,
    )?;
    let selector = RegistryCardSelector {
        current: &current,
        previous: &old,
        observed: &caps,
        previous_observed: &caps,
        barrier: at,
        previous_barrier: None,
    };
    assert_eq!(
        selector
            .select(card_request(
                book_fixture::hour(1),
                CardVariant::SbR,
                &trends
            ))?
            .binding
            .ok_or("catchup A")?
            .pin
            .key
            .id,
        "REFERENCE_A"
    );
    assert!(
        selector
            .select(card_request(at, CardVariant::SbR, &trends))?
            .binding
            .is_none()
    );
    assert_eq!(
        selector
            .select(card_request(at, CardVariant::SxA, &trends))?
            .binding
            .ok_or("current B")?
            .pin
            .key
            .id,
        "REFERENCE_B"
    );
    assert!(
        selector
            .select(card_request(
                book_fixture::hour(3),
                CardVariant::SbR,
                &trends
            ))
            .is_err()
    );
    let bounded = RegistryCardSelector {
        previous_barrier: Some(book_fixture::hour(1)),
        ..selector
    };
    assert!(
        bounded
            .select(card_request(
                book_fixture::hour(1),
                CardVariant::SbR,
                &trends
            ))?
            .binding
            .is_none()
    );
    Ok(())
}

#[test]
fn entry_builder_preserves_full_pin_and_pin_changes_change_the_idempotency_key() -> Fallible<()> {
    use crypto_scenario::intent::{IntentRequest, StageDecision, build_entry_intent};
    use crypto_scenario::trigger::TriggerLedger;
    use trigger_fixture::{card, p, sb_scout_hit};
    let registry = registry(Some("REFERENCE_A"), Digest32([3; 32]))?;
    let pin = registry
        .select_pins(
            Symbol::BTC,
            Tf::H1,
            CardVariant::SbR,
            CardKind::SB,
            &BTreeMap::new(),
        )?
        .pop()
        .ok_or("pin")?;
    let mut ctx = card(CardVariant::SbR)?;
    ctx.package = Some(Box::new(pin.clone()));
    let hit = sb_scout_hit(&ctx)?;
    let request = IntentRequest {
        ctx: &ctx,
        hit: &hit,
        decision_at: hit.event.available_at,
        quote: None,
        room_limit_px: p("101.5"),
        reference_px: None,
        open_orders: &[],
        btc_support_held: None,
    };
    let decision = build_entry_intent(
        &request,
        &mut TriggerLedger::default(),
        |_| true,
        &trigger_fixture::policy(),
    )?;
    let StageDecision::Post { intent, .. } = decision else {
        return Err(format!("{decision:?}").into());
    };
    assert_eq!(intent.body.package, Some(Box::new(pin)));
    let mut changed = intent.body.clone();
    changed.package.as_mut().ok_or("pin")?.registry_generation += 1;
    assert_ne!(
        intent.intent_hash,
        crypto_domain::trigger::EntryIntent::seal(changed)?.intent_hash
    );
    Ok(())
}

#[test]
fn actual_kernel_swap_cancels_old_increase_without_changing_held_pin_or_protection() -> Fallible<()>
{
    verify_swap(false, false)?;
    verify_swap(true, false)
}

#[test]
fn activation_at_bar_close_keeps_fills_that_happened_before_the_command_boundary() -> Fallible<()> {
    verify_swap(false, true)
}
