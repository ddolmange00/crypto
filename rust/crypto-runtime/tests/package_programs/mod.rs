//! Actual registry program consumption by ScenarioBook, using bounded synthetic input.
mod cache;
mod entry;
mod event_retention;
mod first_fill;
mod first_fill_held;
mod first_fill_l14;
mod lifecycle;
mod limits;
mod management;
mod management_axes;
mod management_events;
mod management_stf_lifetime;
mod readiness;
mod scenario_changes;
mod stages;
mod take_profit;
use super::{Fallible, book_fixture, card_request, confirmed_h4, registry};
use crypto_domain::ids::Digest32;
use crypto_domain::scenario::{CardKind, CardVariant};
use crypto_domain::trend::{Health, Maturity};
use crypto_runtime::strategy_registry::RegistryCardSelector;
use crypto_scenario::book::{CardPackageSelector, ScenarioBook, WhyNot};
use crypto_scenario::bundle::program::{FactIssue, Truth};
use std::collections::BTreeMap;

#[test]
fn real_registry_programs_refuse_missing_future_expired_and_exhausted_h4() -> Fallible<()> {
    let registry = registry(Some("REFERENCE_A"), Digest32([3; 32]))?;
    let caps = BTreeMap::new();
    let at = book_fixture::hour(1);
    let selector = RegistryCardSelector {
        current: &registry,
        previous: &registry,
        observed: &caps,
        previous_observed: &caps,
        barrier: at,
        previous_barrier: None,
    };
    let mut future = confirmed_h4();
    future.available_at = book_fixture::hour(2);
    let mut expired = confirmed_h4();
    expired.valid_until = at;
    let mut exhausted = confirmed_h4();
    exhausted.value.as_mut().ok_or("trend")?.maturity = Maturity::Exhausted;
    for (trends, truth, issue) in [
        (vec![], Truth::Unknown, Some(FactIssue::Missing)),
        (vec![future], Truth::Unknown, Some(FactIssue::Future)),
        (vec![expired], Truth::Unknown, Some(FactIssue::Expired)),
        (vec![exhausted], Truth::False, None),
    ] {
        let selected = selector.select(card_request(at, CardVariant::SbR, &trends))?;
        assert!(selected.binding.is_none());
        let assessment = selected.assessments.first().ok_or("denied trace")?;
        assert_eq!(assessment.regime.truth, truth);
        assert_eq!(assessment.regime.atoms[0].reading.issue, issue);
        assert_eq!(assessment.package.key.version, "0.53.0");
    }
    Ok(())
}

#[test]
fn same_book_input_is_admitted_or_denied_by_actual_package_regime_and_records_why() -> Fallible<()>
{
    use book_fixture::{
        Extras, approach, approaching, btc_1h, hour, policy, run_step_selected, trend,
    };
    use crypto_domain::time::Tf;
    use crypto_domain::trend::{Direction, MapBias, MapBiasSource};
    let a = registry(Some("REFERENCE_A"), Digest32([3; 32]))?;
    let b = registry(Some("REFERENCE_B"), Digest32([3; 32]))?;
    let caps = BTreeMap::new();
    for (registry, expected) in [(&a, Some(CardKind::SB)), (&b, Some(CardKind::SX))] {
        let selector = RegistryCardSelector {
            current: registry,
            previous: registry,
            observed: &caps,
            previous_observed: &caps,
            barrier: hour(1),
            previous_barrier: None,
        };
        let mut input = btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?;
        input[0].stfs[0].trend = Some(trend(Tf::H1, MapBias::Up, MapBiasSource::D1, Direction::Up));
        input[0].trends = vec![confirmed_h4()];
        let mut book = ScenarioBook::create();
        let accepted = run_step_selected(
            &mut book,
            hour(1),
            &input,
            &Extras::default(),
            &policy(),
            &[],
            &selector,
        )?;
        assert!(
            accepted
                .revisions
                .iter()
                .any(|r| Some(r.card.kind) == expected)
        );
        assert!(
            accepted
                .package_decisions
                .iter()
                .any(|r| r.assessment.eligible)
        );
        input[0].trends[0].value.as_mut().ok_or("trend")?.health = Health::Broken;
        let mut book = ScenarioBook::create();
        let changed = run_step_selected(
            &mut book,
            hour(1),
            &input,
            &Extras::default(),
            &policy(),
            &[],
            &selector,
        )?;
        if expected == Some(CardKind::SB) {
            assert!(changed.revisions.is_empty());
            assert!(
                changed
                    .funnel
                    .iter()
                    .any(|r| r.reason == WhyNot::PackageIneligible)
            );
            assert_eq!(
                changed.package_decisions[0].assessment.regime.truth,
                Truth::False
            );
        } else {
            assert!(
                changed
                    .revisions
                    .iter()
                    .any(|r| r.card.kind == CardKind::SX)
            );
        }
        let bytes = serde_json::to_vec(&changed.package_decisions)?;
        let decoded: Vec<crypto_scenario::book::PackageDecisionRecord> =
            serde_json::from_slice(&bytes)?;
        assert_eq!(decoded, changed.package_decisions);
        for record in &decoded {
            use crypto_domain::transition::DurableTransitionKind as K;
            let row = crypto_runtime::chain::DurableTransition::build(
                K::PackageEvaluated,
                record.at,
                record,
            )?;
            assert_eq!(
                crypto_store::ledger::lane_of(row.kind),
                crypto_store::ledger::LedgerLane::P2
            );
            assert!(crypto_store::ledger::is_sheddable(row.kind));
            assert_eq!(row.payload["schema"], "crypto.v3.package_decision.v1");
        }
    }
    Ok(())
}
