//! Readiness counterexamples: an admitted immutable body is not necessarily executable.
use super::super::{Fallible, book_fixture, card_request, confirmed_h4};
use super::management::registry_with_recipe_change;
use crypto_domain::ids::Digest32;
use crypto_domain::scenario::CardVariant;
use crypto_domain::time::Tf;
use crypto_domain::trend::Health;
use crypto_runtime::strategy_registry::RegistryCardSelector;
use crypto_scenario::book::CardPackageSelector;
use crypto_scenario::bundle::expression::{Expression, Fact, TrendFact};
use crypto_scenario::recipe::package::TakeProfitEvent;
use std::collections::BTreeMap;

#[test]
fn unsupported_declaration_refuses_its_judgment_even_in_an_inactive_boolean_branch() -> Fallible<()>
{
    let unavailable = Expression::Fact(Fact::Health(TrendFact {
        timeframe: Tf::D1,
        value: Health::Healthy,
    }));
    for case in 0..3 {
        let registry = registry_with_recipe_change(
            "A",
            true,
            Digest32([3; 32]),
            (case == 1).then(|| {
                Expression::All(vec![
                    Expression::Fact(Fact::Always(false)),
                    unavailable.clone(),
                ])
            }),
            (case == 0).then(|| unavailable.clone()),
            |recipe| {
                if case == 2 {
                    recipe
                        .management
                        .take_profit_events
                        .insert(TakeProfitEvent::Accept);
                }
            },
        )?;
        let caps = BTreeMap::new();
        let selector = RegistryCardSelector {
            current: &registry,
            previous: &registry,
            observed: &caps,
            previous_observed: &caps,
            barrier: book_fixture::hour(1),
            previous_barrier: None,
        };
        let trends = [confirmed_h4()];
        let selected = selector.select(card_request(
            book_fixture::hour(1),
            CardVariant::SbR,
            &trends,
        ))?;
        assert!(selected.binding.is_none());
        let row = selected.assessments.first().ok_or("explicit refusal")?;
        assert!(row.readiness.compatibility.passed());
        assert!(row.readiness.research.judgment.passed());
        assert!(!row.readiness.research.promoted);
        let element = [
            "regime:",
            "A.management.build:",
            "A.management.take_profit_events",
        ][case];
        assert!(
            row.readiness
                .programs
                .reason()
                .is_some_and(|r| r.starts_with(&format!("PACKAGE_PROGRAM_UNSUPPORTED:{element}")))
        );
        assert_eq!(row.drop_reason.as_deref(), row.readiness.programs.reason());
        assert!(registry.require_entry_programs(&row.package).is_err());
    }
    Ok(())
}

#[test]
fn admitted_ready_mask_cannot_replace_missing_or_gapped_producer_inputs() -> Fallible<()> {
    use crypto_domain::capability::CapabilityState;
    let registry = super::super::registry(Some("REFERENCE_A"), Digest32([3; 32]))?;
    let observed = BTreeMap::new();
    let at = book_fixture::hour(1);
    let selector = RegistryCardSelector {
        current: &registry,
        previous: &registry,
        observed: &observed,
        previous_observed: &observed,
        barrier: at,
        previous_barrier: None,
    };
    let trends = [confirmed_h4()];
    for status in [
        CapabilityState::Missing,
        CapabilityState::Gapped,
        CapabilityState::Ready,
    ] {
        let mut caps = book_fixture::caps_ready();
        caps.bars.insert(Tf::M1, status);
        let mut request = card_request(at, CardVariant::SbR, &trends);
        request.facts.capabilities = Some(&caps);
        let selected = selector.select(request)?;
        assert_eq!(selected.binding.is_some(), status == CapabilityState::Ready);
        let result = &selected.assessments[0].readiness;
        assert!(
            result.compatibility.passed()
                && result.programs.passed()
                && result.research.judgment.passed()
        );
        assert_eq!(result.inputs.passed(), status == CapabilityState::Ready);
        if status != CapabilityState::Ready {
            assert!(
                result
                    .inputs
                    .reason()
                    .is_some_and(|r| r.contains(&format!("Some({status:?})")))
            );
        }
    }
    Ok(())
}
