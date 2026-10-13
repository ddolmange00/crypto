use super::*;
use crypto_campaign::accounting::{CampaignLedger, FillTarget, LedgerFill, Liquidity};
use crypto_campaign::reservation::LegReservation;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::ids::{ApprovalId, CardId};
use crypto_domain::num::{E8, Rate};
use crypto_domain::shadow::{
    OrderIntent, OrderIntentBody, ProtectionState, ShadowFill, ShadowFillFields,
};
use crypto_runtime::kernel::state::StageOrder;
use crypto_shadow::costs::{Liquidity as FeeLiquidity, compute_fill_fee};
use crypto_shadow::limit_policy::{LimitTick, QuoteBasis, WorkingOrder};
use std::collections::BTreeMap;

pub fn bars() -> Fallible<Vec<crypto_domain::bar::Bar>> {
    (0..10)
        .map(|i| minute_bar(SYNTH_START + i * MINUTE, 100.0, 100.5, 99.5, 100.0))
        .collect()
}

pub fn kernel<'a>(
    config: &'a KernelConfig,
    book: &'a crypto_runtime::dump::book::BarBook,
    bars: &[crypto_domain::bar::Bar],
) -> Fallible<Kernel<'a>> {
    let mut kernel = Kernel::create(
        config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book,
            history_start: Ts(SYNTH_START),
            last_close: bars.last().ok_or("bars")?.close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    for bar in &bars[..6] {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    Ok(kernel)
}

fn reserve(state: &mut DecisionState, id: CampaignId, side: Side, qty: Qty) -> Fallible<Digest32> {
    let hash = Digest32([17; 32]);
    let request = CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: id,
        layer_id: LayerId(1),
        symbol: Symbol::BTC,
        side,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction: ReservationPolicy::INITIAL.stage_share(EntryStage::Confirmation),
        limit_px: px(100.0),
        emergency_px: px(if side == Side::Long { 97.0 } else { 103.0 }),
        intent_hash: hash,
        requested_at: Ts(SYNTH_START),
    })?;
    state
        .campaigns
        .get_mut(&id)
        .ok_or("campaign")?
        .budget
        .reserve_stage(
            EntryStage::Confirmation,
            &request,
            LegReservation {
                reservation_id: ReservationId(1),
                layer_id: LayerId(1),
                qty,
                u_px: px(3.0),
                leg_cost: Money(0),
            },
        )?;
    Ok(hash)
}

pub fn add_campaign(
    state: &mut DecisionState,
    config: &KernelConfig,
    id: CampaignId,
    side: Side,
    qty: Qty,
) -> Fallible<()> {
    let mut c = state.campaigns[&CAMPAIGN].clone();
    c.campaign_id = id;
    c.card_id = CardId(id.0);
    c.pin.card_id = c.card_id;
    c.side = side;
    let mut card = c.card.into_fields();
    card.card_id = c.card_id;
    card.side = side;
    if side == Side::Short {
        card.kind = crypto_domain::scenario::CardKind::SX;
        card.variant = crypto_domain::scenario::CardVariant::SxA;
        card.thesis_px = px(102.0);
        card.emergency_px = px(103.0);
    }
    c.card = crypto_domain::scenario::ScenarioCard::try_from(card)?;
    c.ledger = CampaignLedger::open(id, side, config.policies.scenario.fees);
    c.budget = CampaignBudget::open(
        id,
        c.r0_plan,
        &[EntryStage::Confirmation],
        ReservationPolicy::INITIAL,
    )?;
    let mut protection = c.protection.ok_or("protection")?.into_fields();
    protection.campaign_id = id;
    protection.side = side;
    protection.realtime_stop.px = px(if side == Side::Long { 97.0 } else { 103.0 });
    c.protection = Some(ProtectionState::try_from(protection)?);
    c.protection_book = Some(crypto_shadow::protection::ProtectionBook::open(
        id,
        Ts(SYNTH_START),
        protection.realtime_stop,
    )?);
    if qty.0 == 0 {
        c.opened_at = None;
        c.protection = None;
        c.protection_book = None;
        c.stages_filled.clear();
    }
    state.campaigns.insert(id, c);
    if qty.0 > 0 {
        let hash = reserve(state, id, side, qty)?;
        let c = state.campaigns.get_mut(&id).ok_or("campaign")?;
        c.budget.record_fill(ReservationId(1), qty, px(3.0))?;
        let fill = ShadowFill::try_from(ShadowFillFields {
            intent_hash: hash,
            qty,
            px: px(100.0),
            arm: FillArm::TradeThrough,
            fee: compute_fill_fee(px(100.0), qty, FeeLiquidity::Maker, &config.policies.fees)?,
            filled_at: Ts(SYNTH_START),
            late: false,
        })?;
        c.ledger.record_fill(LedgerFill {
            fill: &fill,
            target: FillTarget::Increase {
                layer_id: LayerId(1),
                kind: LayerKind::Build(EntryStage::Confirmation),
                u_px: px(3.0),
            },
            liquidity: Liquidity::Maker,
            decision_mid: None,
        })?;
        c.ledger.validate_against_budget(&c.budget)?;
        state.debt.record_entry_fill(id, qty, Ts(SYNTH_START))?;
        state.debt.record_protection_ack(id, qty, Ts(SYNTH_START))?;
    }
    Ok(())
}

pub fn add_working(
    state: &mut DecisionState,
    config: &KernelConfig,
    id: CampaignId,
    side: Side,
) -> Fallible<Digest32> {
    let qty = Qty(3_000_000);
    let approval = reserve(state, id, side, qty)?;
    let c = &state.campaigns[&id];
    let at = Ts(SYNTH_START + 5 * MINUTE);
    let emergency = px(if side == Side::Long { 97.0 } else { 103.0 });
    let intent = OrderIntent::seal(OrderIntentBody {
        recipe: c.pin.entry_recipe.clone(),
        package: c.pin.package.clone(),
        campaign_id: id,
        layer_id: LayerId(1),
        symbol: c.symbol,
        side,
        qty,
        reduce_only: false,
        approval_id: Some(ApprovalId(17)),
        created_at: at,
        limit_policy: Some(crypto_domain::trigger::LimitPolicy {
            side,
            post_only: true,
            peg_to_best: false,
            cap_px: px(100.0),
            room_limit_px: px(100.0),
            time_box_end: Ts(SYNTH_START + HOUR),
            touch_peg: false,
        }),
    })?;
    let order = WorkingOrder::open(
        intent.clone(),
        state.authority.kill_epoch,
        emergency,
        emergency,
    )?
    .evaluate_tick(
        &LimitTick {
            now: at,
            tick: config.tick,
            quote: QuoteBasis::LastTrade(px(if side == Side::Long { 100.5 } else { 99.5 })),
            authority: &state.authority,
            mark_extreme: None,
            sweep_extreme: None,
            cancel: None,
            fill_arms: &BTreeSet::from([FillArm::TradeThrough]),
        },
        |_| None,
        &config.policies.fill,
    )?
    .order;
    assert_eq!(order.resting_px(), Some(px(100.0)));
    state.orders.insert(
        intent.intent_hash,
        StageOrder {
            margin_source: None,
            terminal_source_id: None,
            order,
            approval_intent_hash: approval,
            consumed_fills: 0,
            campaign_id: id,
            symbol: Symbol::BTC,
            kind: LayerKind::Build(EntryStage::Confirmation),
            retest_zone: None,
            layer_id: LayerId(1),
            reservation_id: ReservationId(1),
            u_px: px(3.0),
            sweep_extreme: emergency,
            pending_cancel: false,
            posted_at: at,
        },
    );
    Ok(intent.intent_hash)
}

pub fn activation(
    state: &mut DecisionState,
    config: &KernelConfig,
    known: Ts,
    case: &str,
) -> Fallible<Option<crypto_domain::strategy_activation::PackageActivation>> {
    if !matches!(case, "swap" | "deactivate") {
        return Ok(None);
    }
    use crypto_domain::{strategy::AvailablePrimitives, strategy_activation::*};
    use crypto_runtime::strategy_registry::*;
    let catalog = crypto_runtime::bundle_cli::load_bundle_catalog(&repo_root().join("strategies"))?;
    let binding = |id: &str| -> Fallible<ActivePackage> {
        let (key, bundle) = catalog
            .iter()
            .find(|(key, bundle)| {
                key.id == id
                    && bundle.ir().engine_version
                        == crypto_runtime::replay::kernel_run::KERNEL_ENGINE_VERSION
            })
            .ok_or("latest bundle")?;
        Ok(ActivePackage {
            key: key.clone(),
            content_hash: bundle.manifest().content_hash,
            ir_hash: bundle.manifest().ir_hash,
            priority: 1,
            symbols: BTreeSet::from([Symbol::BTC]),
            scenario_tfs: BTreeSet::from([crypto_domain::time::Tf::H1]),
        })
    };
    let initial = binding("REFERENCE_A")?;
    let next = if case == "swap" {
        vec![binding("REFERENCE_B")?]
    } else {
        Vec::new()
    };
    let declaration: bootstrap::RegistryDeclaration = toml::from_str(&std::fs::read_to_string(
        repo_root().join("config/v3/strategy_registry.v1.toml"),
    )?)?;
    state.package_registry = PackageRegistry::create(
        catalog,
        RegistryContext {
            available: AvailablePrimitives::v3_initial(
                crypto_runtime::replay::kernel_run::KERNEL_ENGINE_VERSION,
            ),
            common_policy_hash: canonical_digest(
                "crypto.v3.BundleCommonPolicy.v1",
                &(
                    config.policies.scenario,
                    crypto_scenario::recipe::CampaignCommonBounds::INITIAL,
                ),
            )?,
            policy_fingerprint: Digest32([3; 32]),
            config_hash: config.config_hash,
            symbols: BTreeSet::from([Symbol::BTC]),
            scenario_tfs: BTreeSet::from([crypto_domain::time::Tf::H1]),
            capabilities: BTreeMap::from([(
                (
                    Some(Symbol::BTC),
                    crypto_domain::capability::Capability::Ohlcv1m,
                ),
                crypto_domain::capability::CapabilityState::Ready,
            )]),
            purpose: AdmissionPurpose::FrameworkQualification,
        },
        declaration.limits,
        RegistrySnapshot {
            generation: 0,
            active: vec![initial],
        },
    )?;
    Ok(Some(PackageActivation {
        schema: ACTIVATION_SCHEMA.into(),
        command_id: "D-swap".into(),
        nonce: "D-swap".into(),
        requested_at: Ts(known.0 + MINUTE),
        expected_generation: 0,
        expected_kill_epoch: state.authority.kill_epoch,
        active: next,
    }))
}

pub fn add_activation(
    step: &mut crypto_runtime::replay::kernel_run::TapeStep,
    command: crypto_domain::strategy_activation::PackageActivation,
) -> Fallible<()> {
    use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, build_envelope};
    let payload = EventPayload::PackageActivation(command);
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: crypto_domain::symbol::Venue::BinanceUm,
            symbol: None,
            source_event_time: None,
            available_at: step.batch.decision_at,
            ingest_seq: None,
            provenance: crypto_domain::envelope::Provenance::ADirect,
        },
        &payload,
    )?;
    step.payloads.insert(envelope.event_id, payload);
    let mut batch = step.batch.clone().into_fields();
    batch.events.push(envelope);
    step.batch = crypto_domain::step::StepBatch::try_from(batch)?;
    Ok(())
}
