use super::*;
use crypto_campaign::accounting::CampaignLedger;
use crypto_domain::ids::{Digest32, RecipeId, RecipeVersion, ReservationId};
use crypto_domain::strategy::PackageKey;
use crypto_domain::strategy_activation::PackagePin;
use crypto_runtime::kernel::state::DecisionState;

pub fn bars(closing: bool) -> Fallible<Vec<crypto_domain::bar::Bar>> {
    (0..6)
        .map(|i| {
            minute_bar(
                SYNTH_START + i * MINUTE,
                100.0,
                100.5,
                if closing && i == 3 { 96.5 } else { 99.5 },
                100.0,
            )
        })
        .collect()
}

pub fn original_state(
    config: &crypto_runtime::kernel::KernelConfig,
    case: &str,
) -> Fallible<(DecisionState, Digest32)> {
    let orphan = case == "orphan";
    let mut state = long_campaign_state(
        config,
        &LongCampaign {
            entry: 100.0,
            qty: 100_000_000,
            e_rt: 97.0,
            s_close: None,
            first_minute: SYNTH_START + 3 * MINUTE,
        },
    )?;
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        Money(100 * 100_000_000_i128.pow(2)),
        &[EntryStage::Confirmation, EntryStage::Conviction],
        ReservationPolicy::INITIAL,
    )?;
    let base = RestingOrder {
        stage: EntryStage::Confirmation,
        layer: 1,
        reservation: 1,
        limit: 100.0,
        emergency: 97.0,
        qty: 100_000_000,
        at: SYNTH_START,
    };
    if !orphan {
        let u = reserve_order_stage(&mut budget, &base)?;
        budget.record_fill(ReservationId(1), Qty(base.qty), u)?;
    }
    let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    c.budget = budget;
    c.planned = vec![EntryStage::Confirmation, EntryStage::Conviction];
    let mut card = c.card.clone().into_fields();
    card.stages = c.planned.clone();
    c.card = crypto_domain::scenario::ScenarioCard::try_from(card)?;
    if orphan {
        c.opened_at = None;
        c.protection = None;
        c.protection_book = None;
        c.ledger = CampaignLedger::open(CAMPAIGN, c.side, config.policies.scenario.fees);
        c.stages_filled.clear();
        state.debt = crypto_campaign::protection_debt::ProtectionDebtBook::new();
    }
    if orphan || case == "pinned" || case == "partial-pinned" {
        bind_original_package(&mut state)?;
    }
    let hash = rest_stage_order(
        &mut state,
        config,
        &RestingOrder {
            stage: EntryStage::Conviction,
            layer: 2,
            reservation: 2,
            qty: if case.starts_with("partial") {
                8_000_000
            } else {
                10_000_000
            },
            limit: if matches!(case, "orphan" | "closed" | "cancelled" | "expired") {
                98.0
            } else {
                100.0
            },
            at: SYNTH_START
                + match case {
                    "closed" => 4,
                    "expired" => -56,
                    _ => 2,
                } * MINUTE,
            ..base
        },
    )?;
    Ok((state, hash))
}

fn bind_original_package(state: &mut DecisionState) -> Fallible<()> {
    // Preserve a genuinely frozen older owner across the new engine; no new activation.
    let key = PackageKey {
        id: "REFERENCE_A".into(),
        version: "0.30.0".into(),
    };
    let dir = repo_root().join("strategies/packages/REFERENCE_A/0.30.0");
    let bundle = crypto_scenario::bundle::load_frozen_bundle(
        &std::fs::read(dir.join("bundle.spkir.json"))?,
        &crypto_domain::strategy::AvailablePrimitives::v3_initial("crypto-runtime.kernel.v38"),
        &crypto_scenario::recipe::CampaignCommonBounds::INITIAL,
        &crypto_scenario::cards::policy::ScenarioPolicy::for_engine("crypto-runtime.kernel.v38"),
    )?;
    let ir = bundle.ir();
    let pin = PackagePin {
        key,
        content_hash: bundle.manifest().content_hash,
        ir_hash: bundle.manifest().ir_hash,
        ir_schema: ir.schema.clone(),
        engine_version: ir.engine_version.clone(),
        primitive_versions: ir.declaration.compatibility.primitives.clone(),
        common_policy_hash: ir.common_policy_hash,
        policy_fingerprint: Digest32([3; 32]),
        config_hash: Digest32([0; 32]),
        registry_generation: 0,
    };
    let owner = RecipeVersion {
        recipe_id: RecipeId("A".into()),
        version: "1.0.0".into(),
    };
    let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    c.pin.package = Some(Box::new(pin.clone()));
    c.pin.entry_recipe = Some(owner.clone());
    c.pin.recipe_versions = vec![owner.clone()];
    let mut fields = c.card.clone().into_fields();
    fields.pin.package = Some(Box::new(pin));
    fields.pin.recipe_versions = vec![owner.clone()];
    fields.allowed_recipes = vec![owner.recipe_id];
    c.card = crypto_domain::scenario::ScenarioCard::try_from(fields)?;
    Ok(())
}

pub fn native_fill(
    state: &mut DecisionState,
    hash: Digest32,
    bar: &crypto_domain::bar::Bar,
    config: &crypto_runtime::kernel::KernelConfig,
) -> Fallible<()> {
    let order = state.orders.get_mut(&hash).ok_or("order")?;
    order.order = evaluate_order_bar(
        &order.order,
        &BarFacts {
            bar: TradeBar {
                open_time: bar.open_time,
                open: bar.open,
                high: bar.high,
                low: bar.low,
                close: bar.close,
            },
            trades: None,
            fill_arms: &BTreeSet::from([FillArm::TradeThrough]),
            mark: None,
            stop_line: px(97.0),
        },
        &config.policies.fees,
    )?
    .order;
    Ok(())
}

pub fn partial_native_order(
    original: &crypto_shadow::limit_policy::WorkingOrder,
    authority: &crypto_domain::authority::AuthorityState,
    config: &crypto_runtime::kernel::KernelConfig,
) -> Fallible<(
    crypto_shadow::limit_policy::WorkingOrder,
    crypto_domain::shadow::ShadowFill,
)> {
    use crypto_shadow::arms::{AggTrade, BookLevel, BookSnapshot};
    use crypto_shadow::limit_policy::{LimitTick, QuoteBasis, UpstreamCancel, WorkingOrder};
    let created = original.intent().body.created_at;
    let price = original.resting_px().ok_or("native resting price")?;
    let arms = BTreeSet::from([FillArm::Tob, FillArm::TradeThrough, FillArm::Queue]);
    let book = BookSnapshot {
        bids: vec![BookLevel {
            px: price,
            qty: Qty(1_000_000),
        }],
        asks: vec![BookLevel {
            px: crypto_domain::num::Px(price.0 + px(0.5).0),
            qty: Qty(100_000_000),
        }],
    };
    let tick = LimitTick {
        now: created,
        tick: px(0.01),
        quote: QuoteBasis::Book(&book),
        authority,
        mark_extreme: None,
        sweep_extreme: None,
        cancel: None,
        fill_arms: &arms,
    };
    let posted = WorkingOrder::open(
        original.intent().clone(),
        authority.kill_epoch,
        original.emergency_px(),
        original.emergency_px(),
    )?
    .evaluate_tick(&tick, |_| None, &config.policies.fill)?
    .order;
    let trade = AggTrade {
        agg_id: 1,
        px: price,
        qty: Qty(4_000_000),
        buyer_is_maker: true,
        event_time: Ts(created.0 + MINUTE / 2),
    };
    let first = queue_bar(&posted, created, &[trade], &arms, config)?.order;
    assert_eq!(first.booked(), Qty(3_000_000));
    let closing = first
        .evaluate_tick(
            &LimitTick {
                now: Ts(created.0 + MINUTE + MINUTE / 2),
                cancel: Some(UpstreamCancel::Exit),
                ..tick
            },
            |_| None,
            &config.policies.fill,
        )?
        .order;
    let canceled = queue_bar(&closing, Ts(created.0 + MINUTE), &[], &arms, config)?.order;
    assert_eq!(canceled.state(), OrderState::Canceled);
    let late_trade = AggTrade {
        agg_id: 2,
        qty: Qty(5_000_000),
        event_time: Ts(created.0 + MINUTE + MINUTE / 4),
        ..trade
    };
    let native_late = queue_bar(
        &closing,
        Ts(created.0 + MINUTE),
        &[late_trade],
        &arms,
        config,
    )?
    .booked
    .ok_or("native late receipt")?;
    Ok((canceled, native_late))
}

fn queue_bar(
    order: &crypto_shadow::limit_policy::WorkingOrder,
    at: Ts,
    trades: &[crypto_shadow::arms::AggTrade],
    arms: &BTreeSet<FillArm>,
    config: &crypto_runtime::kernel::KernelConfig,
) -> Fallible<crypto_shadow::fills::OrderBarOutcome> {
    let price = order.resting_px().ok_or("queue resting price")?;
    Ok(evaluate_order_bar(
        order,
        &BarFacts {
            bar: TradeBar {
                open_time: at,
                open: price,
                high: crypto_domain::num::Px(price.0 + px(0.5).0),
                low: crypto_domain::num::Px(price.0 - px(0.5).0),
                close: price,
            },
            trades: Some(trades),
            fill_arms: arms,
            mark: None,
            stop_line: px(97.0),
        },
        &config.policies.fees,
    )?)
}

pub fn expired_native_order(
    original: &crypto_shadow::limit_policy::WorkingOrder,
    authority: &crypto_domain::authority::AuthorityState,
    config: &crypto_runtime::kernel::KernelConfig,
    bar: &crypto_domain::bar::Bar,
) -> Fallible<crypto_shadow::limit_policy::WorkingOrder> {
    use crypto_shadow::limit_policy::{LimitTick, QuoteBasis};
    let arms = BTreeSet::from([FillArm::TradeThrough]);
    let expired = original
        .evaluate_tick(
            &LimitTick {
                now: bar.open_time,
                tick: px(0.01),
                quote: QuoteBasis::LastTrade(px(100.0)),
                authority,
                mark_extreme: None,
                sweep_extreme: None,
                cancel: None,
                fill_arms: &arms,
            },
            |_| None,
            &config.policies.fill,
        )?
        .order;
    let outcome = evaluate_order_bar(
        &expired,
        &BarFacts {
            bar: TradeBar {
                open_time: bar.open_time,
                open: bar.open,
                high: bar.high,
                low: bar.low,
                close: bar.close,
            },
            trades: None,
            fill_arms: &arms,
            mark: None,
            stop_line: px(97.0),
        },
        &config.policies.fees,
    )?;
    assert_eq!(outcome.order.state(), OrderState::Expired);
    Ok(outcome.order)
}
