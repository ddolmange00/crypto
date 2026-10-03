//! Held inventory and pending-order fixtures for package-boundary contracts.
pub mod catalog;
use super::{Fallible, kernel_fixture, registry, swap};
use crypto_domain::num::{Qty, Ts};
use crypto_domain::scenario::{CardKind, CardVariant, EntryStage};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use std::collections::BTreeMap;

pub fn verify_swap(partial: bool, traded_before_boundary: bool) -> Fallible<()> {
    use crypto_campaign::reservation::{CampaignBudget, ReservationPolicy};
    use crypto_domain::ids::ReservationId;
    use crypto_runtime::chain::HashChain;
    use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, build_envelope};
    use crypto_runtime::kernel::{Kernel, SymbolSource};
    use crypto_runtime::replay::context::EMPTY_CONTEXT;
    use kernel_fixture::{
        CAMPAIGN, HOUR, LongCampaign, MINUTE, RestingOrder, SYNTH_START, px, reserve_order_stage,
    };
    let mut config = kernel_fixture::synthetic_config()?;
    config.package_registry = registry(Some("REFERENCE_A"), config.config_hash)?;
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
    let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    c.pin.package = Some(Box::new(pin.clone()));
    let owner = crypto_domain::ids::RecipeVersion {
        recipe_id: crypto_domain::ids::RecipeId("A".into()),
        version: "1.0.0".into(),
    };
    c.pin.entry_recipe = Some(owner.clone());
    c.pin.recipe_versions = vec![owner.clone()];
    let mut fields = c.card.clone().into_fields();
    fields.pin.package = Some(Box::new(pin.clone()));
    fields.pin.recipe_versions = vec![owner.clone()];
    fields.allowed_recipes = vec![owner.recipe_id.clone()];
    c.card = crypto_domain::scenario::ScenarioCard::try_from(fields)?;
    let protection = c.protection;
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        c.r0_plan,
        &[EntryStage::Confirmation, EntryStage::Conviction],
        ReservationPolicy::INITIAL,
    )?;
    let filled = RestingOrder {
        stage: EntryStage::Confirmation,
        layer: 1,
        reservation: 1,
        limit: 100.0,
        emergency: 97.0,
        qty: 1_000_000,
        at: SYNTH_START,
    };
    let u = reserve_order_stage(&mut budget, &filled)?;
    budget.record_fill(ReservationId(1), Qty(1_000_000), u)?;
    c.budget = budget;
    let order = RestingOrder {
        stage: EntryStage::Conviction,
        layer: 2,
        reservation: 2,
        limit: 98.0,
        emergency: 97.0,
        ..filled
    };
    let hash = kernel_fixture::rest_stage_order(&mut state, &config, &order)?;
    assert_eq!(
        state.orders[&hash].order.intent().body.recipe,
        Some(owner.clone())
    );
    assert_eq!(
        state.orders[&hash].order.intent().body.package,
        Some(Box::new(pin.clone()))
    );
    if partial {
        use crypto_campaign::accounting::{FillTarget, LedgerFill, Liquidity};
        use crypto_domain::shadow::{FillArm, ShadowFill, ShadowFillFields};
        let fill = ShadowFill::try_from(ShadowFillFields {
            intent_hash: hash,
            qty: Qty(500_000),
            px: px(98.0),
            fee: crypto_shadow::costs::compute_fill_fee(
                px(98.0),
                Qty(500_000),
                crypto_shadow::costs::Liquidity::Maker,
                &config.policies.fees,
            )?,
            arm: FillArm::TradeThrough,
            filled_at: Ts(SYNTH_START),
            late: true,
        })?;
        let working = &mut state.orders.get_mut(&hash).ok_or("order")?.order;
        *working = working.record_late_fill(fill)?;
        state.orders.get_mut(&hash).ok_or("order")?.consumed_fills = 1;
        let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
        c.ledger.record_fill(LedgerFill {
            fill: &fill,
            target: FillTarget::Increase {
                layer_id: crypto_domain::ids::LayerId(2),
                kind: crypto_domain::campaign::LayerKind::Build(EntryStage::Conviction),
                u_px: px(1.0),
            },
            liquidity: Liquidity::Maker,
            decision_mid: None,
        })?;
        c.budget.record_fill(ReservationId(2), fill.qty, px(1.0))?;
        state
            .debt
            .record_entry_fill(CAMPAIGN, fill.qty, Ts(SYNTH_START))?;
        state
            .debt
            .record_protection_ack(CAMPAIGN, c.inventory(), Ts(SYNTH_START))?;
        assert_eq!(state.orders[&hash].order.booked(), Qty(500_000));
        assert_eq!(c.inventory(), Qty(1_500_000));
    }
    let low = if traded_before_boundary { 97.5 } else { 100.1 };
    let bar = kernel_fixture::minute_bar(SYNTH_START + MINUTE, 100.2, 100.3, low, 100.2)?;
    let at = bar.close_time()?;
    let mut step = kernel_fixture::bar_step(&bar)?;
    let payload = EventPayload::PackageActivation(swap(Some("REFERENCE_B"), at, 2)?);
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: config.venue,
            symbol: None,
            source_event_time: None,
            available_at: at,
            ingest_seq: Some(1),
            provenance: crypto_domain::envelope::Provenance::ADirect,
        },
        &payload,
    )?;
    let mut fields = step.batch.into_fields();
    fields.events.push(envelope.clone());
    step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
    step.payloads.insert(envelope.event_id, payload);
    // The cancel handshake retains the reservation until the next closed bar.
    // That bar trades through the old limit after cancellation was requested;
    // it must not add inventory or discard the previously booked partial fill.
    let after = kernel_fixture::minute_bar(SYNTH_START + 2 * MINUTE, 100.2, 100.3, 97.5, 100.2)?;
    let book = kernel_fixture::synthetic_book(&[bar.clone(), after.clone()])?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close: after.close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    let rows = kernel.step(&step.batch, &step.payloads)?;
    assert!(
        rows.iter()
            .any(|r| r.kind == crypto_domain::transition::DurableTransitionKind::PackageActivation)
    );
    if traded_before_boundary {
        assert!(rows.iter().any(|r| r.kind
            == crypto_domain::transition::DurableTransitionKind::FillObserved
            && r.payload["reduce"] == false));
    } else {
        let pending = &kernel.state().orders[&hash].order;
        assert_eq!(
            pending.state(),
            crypto_domain::shadow::OrderState::CancelPending
        );
        assert_eq!(pending.closing().ok_or("closing")?.requested_at, at);
        assert_eq!(pending.booked(), Qty(if partial { 500_000 } else { 0 }));
        assert!(
            kernel.state().campaigns[&CAMPAIGN]
                .budget
                .outstanding_risk()?
                .0
                > 0
        );
        let follow = kernel_fixture::bar_step(&after)?;
        let ended = kernel.step(&follow.batch, &follow.payloads)?;
        assert!(
            !ended
                .iter()
                .any(|r| r.kind == crypto_domain::transition::DurableTransitionKind::FillObserved)
        );
        let canceled = ended
            .iter()
            .find(|r| {
                r.kind == crypto_domain::transition::DurableTransitionKind::ShadowOrderCanceled
            })
            .ok_or("cancel receipt after handshake")?;
        assert!(
            canceled.payload["cause"]
                .as_str()
                .ok_or("cause")?
                .starts_with("PACKAGE_INELIGIBLE:")
        );
        assert_eq!(
            canceled.payload["booked_e8"],
            if partial { 500_000 } else { 0 }
        );
    }
    assert!(kernel.state().orders.is_empty());
    let c = &kernel.state().campaigns[&CAMPAIGN];
    assert_eq!(c.pin.package, Some(Box::new(pin.clone())));
    assert_eq!(c.pin.entry_recipe, Some(owner.clone()));
    let body = kernel.state().package_registry.fetch_pinned(&pin)?;
    assert_eq!(
        crypto_scenario::bundle::binding::read_management_recipe(body.ir(), &c.pin)?
            .package
            .id,
        owner.recipe_id.0
    );
    assert_eq!(
        c.inventory(),
        Qty(if traded_before_boundary {
            2_000_000
        } else if partial {
            1_500_000
        } else {
            1_000_000
        })
    );
    assert_eq!(c.protection, protection);
    assert!(c.budget.outstanding_risk()?.0 == 0);
    assert!(kernel.state().package_registry.fetch_pinned(&pin).is_ok());
    assert!(!kernel.state().package_registry.can_increase(
        &pin,
        Symbol::BTC,
        Tf::H1,
        &BTreeMap::new()
    ));
    assert_eq!(c.protection.ok_or("protected")?.realtime_stop.px, px(97.0));
    Ok(())
}
