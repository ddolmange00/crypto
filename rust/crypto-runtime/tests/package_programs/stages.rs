//! Real registry -> created/repriced card plan -> production BUILD budget, with no effect bypass.
use super::super::{Fallible, book_fixture, confirmed_h4};
use super::limits::{create, custom_registry_with_recipe};
use crypto_campaign::reservation::{CampaignBudget, ReservationPolicy};
use crypto_domain::ids::CampaignId;
use crypto_domain::num::{Money, Rounding};
use crypto_domain::scenario::{CardKind, EntryStage};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Direction, MapBias, MapBiasSource};
use crypto_runtime::strategy_registry::RegistryCardSelector;
use crypto_scenario::book::ScenarioBook;
use crypto_scenario::cards::StageAnchor;
use crypto_scenario::recipe::package::BuildZoneUse;
use std::collections::BTreeMap;

#[test]
fn skipped_scout_stays_absent_after_touch_reprice_and_its_budget_is_not_redistributed()
-> Fallible<()> {
    use book_fixture::{Extras, TOUCH_A, btc_1h, hour, policy, run_step_selected, testing, trend};
    let registry = custom_registry_with_recipe(|recipe| {
        recipe.version = "1.0.1".into();
        recipe
            .stages
            .feeds
            .retain(|feed| feed.stage != EntryStage::Scout);
        recipe.stages.skipped.insert(EntryStage::Scout);
        for zone in &mut recipe.management.build_zones {
            if zone.serves == BuildZoneUse::Conviction {
                zone.width_a.e8 = 25_000_000;
            }
        }
    })?;
    let mut book = ScenarioBook::create();
    let initial = book_fixture::card_of(&create(&registry, &mut book)?, CardKind::SB)?;
    assert_eq!(
        initial.stages,
        [EntryStage::Confirmation, EntryStage::Conviction]
    );
    let mut input = btc_1h(
        vec![testing(TOUCH_A, 1)?],
        book_fixture::approach_and_touch(TOUCH_A, hour(2))?,
        hour(2),
    )?;
    input[0].trends = vec![confirmed_h4()];
    input[0].stfs[0].trend = Some(trend(Tf::H1, MapBias::Up, MapBiasSource::D1, Direction::Up));
    let observed = BTreeMap::new();
    let selector = RegistryCardSelector {
        current: &registry,
        previous: &registry,
        observed: &observed,
        previous_observed: &observed,
        barrier: hour(2),
        previous_barrier: Some(hour(1)),
    };
    let revised = run_step_selected(
        &mut book,
        hour(2),
        &input,
        &Extras::default(),
        &policy(),
        &[],
        &selector,
    )?;
    assert!(
        revised
            .revisions
            .iter()
            .any(|r| r.card.card_id == initial.card_id)
    );
    let current = book.read_card(initial.card_id)?.ok_or("retained")?;
    assert_eq!(current.card.stages, initial.stages);
    assert_eq!(current.card.pin.package, initial.pin.package);
    assert!(current.card.touch_id.is_some());
    let conviction = current
        .stage_plan
        .iter()
        .find(|e| e.stage == EntryStage::Conviction)
        .ok_or("conviction")?;
    let StageAnchor::BuildZone { band } = conviction.anchor else {
        return Err("band".into());
    };
    assert_eq!(band.lo, current.anchor.hi);
    assert_eq!(
        band.hi,
        current.anchor.hi.checked_add(book_fixture::px(25))?
    );
    let r0 = Money::notional(
        book_fixture::px(100),
        crypto_domain::num::Qty(crypto_domain::num::E8),
    );
    let common = ReservationPolicy::INITIAL;
    let budget = CampaignBudget::open(
        CampaignId(initial.card_id.0),
        r0,
        &current.card.stages,
        common,
    )?;
    assert_eq!(budget.stage_budget(EntryStage::Scout)?, None);
    assert_eq!(budget.stage_status(EntryStage::Scout), None);
    assert_eq!(
        budget.stage_budget(EntryStage::Confirmation)?,
        Some(r0.mul_rate(
            common.stage_share(EntryStage::Confirmation),
            Rounding::Floor
        )?)
    );
    assert_eq!(
        budget.stage_budget(EntryStage::Conviction)?,
        Some(r0.mul_rate(common.stage_share(EntryStage::Conviction), Rounding::Floor)?)
    );
    assert_eq!(budget.r0_plan(), r0);
    Ok(())
}
