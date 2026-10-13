//! Focused accounting-owner contracts. The CORE5 test separately exercises original compiled
//! packages -> native grant -> QUEUE partial -> cancellation -> shared-capital admission.
mod kernel_fixture;

use crypto_campaign::accounting::{
    CampaignLedger, FillTarget, LedgerFill, Liquidity, ReduceCause, ReduceScope,
};
use crypto_campaign::feasibility::{IsolatedPosition, compute_margin_claim};
use crypto_campaign::reservation::{CampaignBudget, LegReservation, ReleaseReason};
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::ids::{Digest32, LayerId, ReservationId};
use crypto_domain::num::{CashFlow, E8, Money, Qty, Rate, Ts, settle_cash_flow};
use crypto_domain::scenario::{EntryStage, ScenarioCard};
use crypto_domain::shadow::{FillArm, ShadowFill, ShadowFillFields};
use crypto_domain::symbol::{Side, Symbol};
use crypto_runtime::kernel::commitment::{
    self, GrantedMarginBook, GrantedMarginSource, MarginRefusal,
};
use crypto_runtime::kernel::state::CampaignState;
use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
use crypto_shadow::costs::{Liquidity as ShadowLiquidity, compute_fill_fee};
use crypto_shadow::protection::ProtectionSnapshotLimits;
use kernel_fixture::*;

#[test]
fn native_t97_keeps_original_grant_and_books_amended_partial_cancel_and_cold_source() -> Fallible<()>
{
    use crypto_campaign::feasibility::compute_liq_buffer;
    use crypto_domain::capability::{Capability, CapabilityState};
    use crypto_domain::envelope::Provenance;
    use crypto_domain::ids::ApprovalId;
    use crypto_domain::shadow::{OrderIntent, OrderIntentBody, OrderState};
    use crypto_domain::step::StepBatch;
    use crypto_domain::symbol::Venue;
    use crypto_domain::trigger::LimitPolicy;
    use crypto_runtime::chain::HashChain;
    use crypto_runtime::kernel::event::{
        BookFact, BookSource, EnvelopeFacts, EventPayload, TradeFact, build_envelope,
    };
    use crypto_runtime::kernel::ledger::WriterSink;
    use crypto_runtime::kernel::state::{DecisionState, StageOrder};
    use crypto_runtime::kernel::terminal_source::TerminalOrderSource;
    use crypto_runtime::kernel::{Kernel, SymbolSource};
    use crypto_runtime::replay::context::EMPTY_CONTEXT;
    use crypto_shadow::arms::{AggTrade, BookLevel, BookSnapshot, TradeBar};
    use crypto_shadow::fills::{BarFacts, evaluate_order_bar};
    use crypto_shadow::limit_policy::{
        CancelCause, LimitAction, LimitTick, QuoteBasis, SweepReplan, WorkingOrder,
    };
    use crypto_store::ledger::{LedgerPolicy, LedgerReader, Watermark};
    use std::collections::BTreeSet;

    let (config, mut campaign) = owner()?;
    let original_r0 = campaign.r0_plan;
    // This branch has no prior fill. It preserves the known native reserve producer, not an
    // invented amendment of the helper's previously filled synthetic owner.
    campaign.opened_at = None;
    campaign.protection = None;
    campaign.protection_book = None;
    campaign.pending_stop = None;
    campaign.stop_lines.clear();
    let source = reserve(&mut campaign, EntryStage::Scout, 1, 1, 2)?;
    let authority = clear_authority(Ts(SYNTH_START))?;
    let arms = BTreeSet::from([FillArm::Queue]);
    let quote = BookSnapshot {
        bids: vec![BookLevel {
            px: px(100.0),
            qty: Qty(E8 / 100),
        }],
        asks: vec![BookLevel {
            px: px(100.5),
            qty: Qty(E8),
        }],
    };
    let intent = OrderIntent::seal(OrderIntentBody {
        package: campaign.pin.package.clone(),
        recipe: campaign.pin.entry_recipe.clone(),
        campaign_id: campaign.campaign_id,
        layer_id: source.layer_id,
        symbol: campaign.symbol,
        side: campaign.side,
        qty: source.target_qty,
        reduce_only: false,
        approval_id: Some(ApprovalId(1)),
        limit_policy: Some(LimitPolicy {
            side: campaign.side,
            post_only: true,
            peg_to_best: false,
            cap_px: source.limit_px,
            room_limit_px: px(110.0),
            time_box_end: Ts(SYNTH_START + HOUR),
            touch_peg: false,
        }),
        created_at: Ts(SYNTH_START),
    })?;
    let tick = LimitTick {
        now: Ts(SYNTH_START),
        tick: config.tick,
        quote: QuoteBasis::Book(&quote),
        authority: &authority,
        mark_extreme: None,
        sweep_extreme: None,
        cancel: None,
        fill_arms: &arms,
    };
    let posted = WorkingOrder::open(intent, authority.kill_epoch, source.emergency_px, px(98.0))?
        .evaluate_tick(&tick, |_| None, &config.policies.fill)?
        .order;
    assert_eq!(posted.state(), OrderState::Working);
    let quiet = minute_bar(SYNTH_START, 100.2, 100.3, 100.1, 100.2)?;
    let trade_bar = |bar: &crypto_domain::bar::Bar| TradeBar {
        open_time: bar.open_time,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
    };
    let waiting = evaluate_order_bar(
        &posted,
        &BarFacts {
            bar: trade_bar(&quiet),
            trades: Some(&[]),
            fill_arms: &arms,
            mark: None,
            stop_line: source.emergency_px,
        },
        &config.policies.fees,
    )?
    .order;
    assert_eq!(waiting.booked(), Qty(0));
    let original = StageOrder {
        margin_source: Some(source),
        terminal_source_id: None,
        order: waiting,
        approval_intent_hash: source.approval_intent_hash,
        consumed_fills: 0,
        campaign_id: campaign.campaign_id,
        symbol: campaign.symbol,
        kind: source.kind,
        retest_zone: None,
        layer_id: source.layer_id,
        reservation_id: source.reservation_id,
        u_px: source.u_px,
        sweep_extreme: px(97.0),
        pending_cancel: false,
        posted_at: Ts(SYNTH_START),
    };
    let replan = SweepReplan {
        emergency_px: px(96.0),
        qty: Qty(E8 / 2),
        room_limit_px: px(110.0),
    };
    let terms = commitment::assess_sweep_terms(
        &campaign,
        &original,
        commitment::SweepCertification {
            replan,
            u_px: px(4.0),
            sweep_basis: px(97.0),
            at: quiet.close_time()?,
            joint_position: IsolatedPosition {
                side: campaign.side,
                qty: replan.qty,
                cost: Money::notional(source.limit_px, replan.qty),
            },
            joint_emergency: replan.emergency_px,
            liquidation_buffer: compute_liq_buffer(
                &config.policies.risk,
                px(0.0),
                campaign.geometry.a_f64,
            )?,
        },
        &config,
    )?;
    let replaced = original.order.evaluate_tick(
        &LimitTick {
            now: quiet.close_time()?,
            sweep_extreme: Some(px(97.0)),
            ..tick
        },
        |_| Some(replan),
        &config.policies.fill,
    )?;
    assert!(matches!(
        replaced.action,
        LimitAction::ReplaceOnSweep { .. }
    ));
    commitment::record_sweep_terms(&mut campaign, &original, &replaced, terms, &config)?;
    assert_eq!(
        campaign.margin_sources.as_ref().ok_or("book")?.sources[&source.reservation_id],
        source
    );
    assert_eq!(
        campaign
            .margin_sources
            .as_ref()
            .ok_or("book")?
            .execution_terms
            .len(),
        1
    );
    assert_eq!(campaign.claims.len(), 1);
    assert_eq!(
        campaign.claims[0].margin,
        Money::notional(px(50.0), replan.qty)
    );

    let fill_bar = minute_bar(SYNTH_START + MINUTE, 100.2, 100.3, 99.9, 100.1)?;
    let prints = [AggTrade {
        agg_id: 1,
        px: source.limit_px,
        qty: Qty(11 * E8 / 100),
        buyer_is_maker: true,
        event_time: Ts(SYNTH_START + MINUTE + MINUTE / 2),
    }];
    let partial = evaluate_order_bar(
        &replaced.order,
        &BarFacts {
            bar: trade_bar(&fill_bar),
            trades: Some(&prints),
            fill_arms: &arms,
            mark: None,
            stop_line: replan.emergency_px,
        },
        &config.policies.fees,
    )?
    .order;
    assert_eq!(partial.state(), OrderState::Partial);
    assert_eq!(partial.booked(), Qty(E8 / 10));
    assert_eq!(partial.fills().len(), 1);
    // The native producer already evaluated fill_bar. Its original receipt is consumed on the
    // next genuine minute, never by replaying that bar against the advanced order cursor.
    let consuming_bar = minute_bar(SYNTH_START + 2 * MINUTE, 100.2, 100.3, 100.1, 100.2)?;
    let terminal_bar = minute_bar(SYNTH_START + 3 * MINUTE, 100.2, 100.3, 100.1, 100.2)?;
    let book = synthetic_book(&[
        quiet,
        fill_bar.clone(),
        consuming_bar.clone(),
        terminal_bar.clone(),
    ])?;
    let mut state = DecisionState::genesis(config.genesis_at);
    state.authority = authority.clone();
    state.spent.record_spent(source.approval_intent_hash);
    state.campaigns.insert(campaign.campaign_id, campaign);
    let mut unfilled_state = state.clone();
    let mut unfilled_order = original.clone();
    unfilled_order.order = replaced.order.clone();
    unfilled_order.u_px = terms.u_px;
    unfilled_state
        .orders
        .insert(unfilled_order.order.intent_hash(), unfilled_order);
    let mut filled_order = original.clone();
    filled_order.order = partial.clone();
    filled_order.u_px = terms.u_px;
    state
        .orders
        .insert(partial.intent_hash(), filled_order.clone());
    let dir = tempfile::TempDir::new()?;
    let ledger_path = dir.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close: terminal_bar.close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&ledger_path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    let mut step = bar_step(&consuming_bar)?;
    // The prior genuine through remains recorded. Keep the next QUEUE window available with
    // actual individual source facts: a contiguous buy-aggressor print cannot consume our bid.
    // Missing prints would correctly fall back to the conservative full trade-through target.
    let trade_at = Ts(consuming_bar.close_time()?.0 - 2);
    let book_at = Ts(consuming_bar.close_time()?.0 - 1);
    let market = [
        (
            EventPayload::Trade(TradeFact {
                agg_trade_id: prints[0].agg_id + 1,
                price: consuming_bar.close,
                qty: Qty(1),
                buyer_is_maker: false,
                trade_time: trade_at,
                source_event_time: trade_at,
                received_at: trade_at,
                baseline: true,
                sync: CapabilityState::Ready,
            }),
            trade_at,
            1,
        ),
        (
            EventPayload::Book(BookFact {
                source: BookSource::TopOnly,
                update_id: 1,
                previous_update_id: None,
                baseline: true,
                sync: CapabilityState::Ready,
                source_event_time: book_at,
                received_at: book_at,
                book: quote.clone(),
            }),
            book_at,
            2,
        ),
    ];
    let mut fields = step.batch.into_fields();
    for (payload, received, seq) in market {
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: Some(Symbol::BTC),
                source_event_time: Some(received),
                available_at: received,
                ingest_seq: Some(seq),
                provenance: Provenance::ADirect,
            },
            &payload,
        )?;
        step.payloads.insert(envelope.event_id, payload);
        fields.events.push(envelope);
    }
    step.batch = StepBatch::try_from(fields)?;
    let transitions = kernel.step(&step.batch, &step.payloads)?;
    for capability in [Capability::BookTicker, Capability::Trade] {
        assert_eq!(
            kernel.state().capabilities[&(Some(Symbol::BTC), capability)],
            CapabilityState::Ready
        );
    }
    let consumed = &transitions
        .iter()
        .find(|t| {
            t.payload["schema"] == "crypto.v3.ConsumedOrderInputs.v1"
                && t.payload["purpose"] == "CLOSED_MINUTE"
        })
        .ok_or("native consuming minute market evidence")?
        .payload;
    assert_eq!(
        consumed["inputs"]["trades"]
            .as_array()
            .ok_or("individual prints")?
            .len(),
        1
    );
    assert_eq!(
        consumed["inputs"]["trades"][0]["fact"]["Trade"]["agg_trade_id"],
        prints[0].agg_id + 1
    );
    assert_eq!(
        transitions
            .iter()
            .filter(|t| format!("{:?}", t.kind) == "FillObserved")
            .count(),
        1
    );
    let c = kernel.state().campaigns.get(&CAMPAIGN).ok_or("consumer")?;
    assert_eq!(c.inventory(), Qty(E8 / 10));
    assert_eq!(
        c.opened_at,
        Some(fill_bar.close_time()?),
        "later consumption preserves the original first-fill receipt time"
    );
    assert_eq!(
        c.ledger.layer(source.layer_id).ok_or("actual layer")?.u_px,
        terms.u_px
    );
    assert_eq!(c.budget.r0_plan(), original_r0);
    assert_eq!(commitment::refusal(c), None);
    assert!(!commitment::may_replan(c, &filled_order));
    assert!(
        !commitment::may_replan(c, &original),
        "a different unfilled stage cannot widen E after the campaign's first fill"
    );
    let blocked = partial.evaluate_tick(
        &LimitTick {
            now: consuming_bar.close_time()?,
            sweep_extreme: Some(px(95.0)),
            authority: &kernel.state().authority,
            quote: QuoteBasis::Book(&quote),
            ..tick
        },
        |_| {
            if commitment::may_replan(c, &filled_order) {
                Some(replan)
            } else {
                None
            }
        },
        &config.policies.fill,
    )?;
    assert_eq!(
        blocked.action,
        LimitAction::Cancel(CancelCause::SweepGateFailed)
    );
    assert_eq!(blocked.order.emergency_px(), replan.emergency_px);
    assert_eq!(filled_order.u_px, terms.u_px);
    let at = consuming_bar.close_time()?;
    let snapshot = kernel.state().capture_snapshot(&config, at, limits())?;
    let cold = DecisionState::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&snapshot)?)?,
        &config,
        at,
        limits(),
        None,
    )?;
    assert_eq!(cold.build_summary(), kernel.state().build_summary());
    let mut changed = snapshot.clone();
    changed.campaigns[0]
        .margin_sources
        .as_mut()
        .ok_or("snapshot book")?
        .execution_terms
        .get_mut(&source.reservation_id)
        .ok_or("certificate")?
        .u_px = source.u_px;
    assert!(DecisionState::restore_snapshot_checked(changed, &config, at, limits(), None).is_err());
    let before_terminal = total(c)?;
    let step = bar_step(&terminal_bar)?;
    let transitions = kernel.step(&step.batch, &step.payloads)?;
    let archived: TerminalOrderSource = serde_json::from_value(
        transitions
            .iter()
            .find(|t| format!("{:?}", t.kind) == "ShadowOrderSourceArchived")
            .ok_or("native terminal archive")?
            .payload
            .clone(),
    )?;
    assert_eq!(archived.body().stage.margin_source, Some(source));
    assert_eq!(archived.body().stage.execution_terms, Some(terms));
    let c = kernel
        .state()
        .campaigns
        .get(&CAMPAIGN)
        .ok_or("terminal consumer")?;
    assert!(
        c.budget
            .read_released_source(source.reservation_id)
            .is_some()
    );
    assert_eq!(c.inventory(), Qty(E8 / 10));
    assert!(total(c)? < before_terminal);
    assert_eq!(
        c.claims.len(),
        1,
        "only actual held exposure survives terminal cancellation"
    );
    assert_eq!(commitment::refusal(c), None);
    let at = terminal_bar.close_time()?;
    let cold = DecisionState::restore_snapshot_checked(
        kernel.state().capture_snapshot(&config, at, limits())?,
        &config,
        at,
        limits(),
        None,
    )?;
    assert_eq!(cold.build_summary(), kernel.state().build_summary());
    let original_native = &archived.body().native;
    assert!(
        archived
            .restore_recorded_stage_order(original_native, c, config.run_key, at)?
            .is_none()
    );
    drop(kernel);
    let reader = LedgerReader::open(&ledger_path, &LedgerPolicy::default())?;
    reader.verify()?;
    let mut archive_seq = None;
    for row in reader.rows_after(0) {
        let row = row?;
        if row.kind == crypto_domain::transition::DurableTransitionKind::ShadowOrderSourceArchived {
            assert!(
                archive_seq.replace(row.seq).is_none(),
                "one native terminal archive"
            );
        }
    }
    let persisted = TerminalOrderSource::read_at(
        &reader,
        archive_seq.ok_or("persisted archive")?,
        config.run_key,
        partial.intent_hash(),
    )?;
    assert_eq!(persisted.source_id(), archived.source_id());
    assert_eq!(persisted.body().stage.margin_source, Some(source));
    assert_eq!(persisted.body().stage.execution_terms, Some(terms));

    // The same genuine native producer also supplied the original receipt that can arrive after
    // a never-filled cancellation. The consumer only sees its authenticated archive/extension;
    // orphan assembly must retain amended u/E/target and never guess the original L*.
    let orphan_bar = minute_bar(SYNTH_START + MINUTE, 100.2, 100.3, 100.1, 100.2)?;
    let restored_bar = minute_bar(SYNTH_START + 3 * MINUTE, 100.2, 100.3, 100.1, 100.2)?;
    let orphan_book = synthetic_book(&[
        orphan_bar.clone(),
        consuming_bar.clone(),
        restored_bar.clone(),
    ])?;
    let mut orphan_kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &orphan_book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close: restored_bar.close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    orphan_kernel.restore_state(unfilled_state, HashChain::genesis(&config.run_key), None);
    let step = bar_step(&orphan_bar)?;
    orphan_kernel.step(&step.batch, &step.payloads)?;
    let step = bar_step(&consuming_bar)?;
    let transitions = orphan_kernel.step(&step.batch, &step.payloads)?;
    let source_archive: TerminalOrderSource = serde_json::from_value(
        transitions
            .iter()
            .find(|t| format!("{:?}", t.kind) == "ShadowOrderSourceArchived")
            .ok_or("never-filled native terminal archive")?
            .payload
            .clone(),
    )?;
    assert_eq!(source_archive.body().stage.consumed_fills, 0);
    assert_eq!(source_archive.body().stage.execution_terms, Some(terms));
    assert!(
        !orphan_kernel.state().campaigns.contains_key(&CAMPAIGN),
        "actual never-filled owner removal"
    );
    let at = consuming_bar.close_time()?;
    let native_late = source_archive
        .body()
        .native
        .restore_order()
        .record_late_fill(partial.fills()[0])?
        .capture_source(at)?;
    let mut recovery = orphan_kernel.state().clone();
    assert!(recovery.restore_terminal_protection_order(
        &source_archive,
        &native_late,
        &config,
        at
    )?);
    let orphan = recovery.campaigns.get(&CAMPAIGN).ok_or("restored orphan")?;
    assert_eq!(
        orphan.margin_sources.as_ref().ok_or("orphan book")?.sources[&source.reservation_id],
        source
    );
    assert_eq!(
        orphan
            .margin_sources
            .as_ref()
            .ok_or("orphan book")?
            .execution_terms[&source.reservation_id],
        terms
    );
    assert_eq!(
        recovery.orders[&native_late.fields().intent.intent_hash].u_px,
        terms.u_px
    );
    assert_eq!(orphan.r0_plan, original_r0);
    orphan_kernel.restore_state(recovery, *orphan_kernel.chain(), Some(at));
    let step = bar_step(&restored_bar)?;
    let rows = orphan_kernel.step(&step.batch, &step.payloads)?;
    let fills: Vec<_> = rows
        .iter()
        .filter(|row| {
            row.kind == crypto_domain::transition::DurableTransitionKind::FillObserved
                && row.payload["reduce"] == false
        })
        .collect();
    assert_eq!(fills.len(), 1);
    let receipt: crypto_runtime::kernel::payload::FillPayload =
        serde_json::from_value(fills[0].payload.clone())?;
    assert_eq!(receipt.cause, "PROTECTION_ONLY_NATIVE");
    assert_eq!(receipt.filled_at_us, fill_bar.close_time()?.0);
    let recorded = receipt
        .accounting
        .ok_or("orphan native fill accounting")?
        .fill;
    assert_eq!(recorded, partial.fills()[0]);
    assert_eq!(
        native_late.fields().fills.as_slice(),
        std::slice::from_ref(&recorded)
    );
    assert!(rows.iter().all(|row| !matches!(
        row.kind,
        crypto_domain::transition::DurableTransitionKind::CampaignOpened
            | crypto_domain::transition::DurableTransitionKind::CapitalReserved
            | crypto_domain::transition::DurableTransitionKind::ShadowOrderCreated
    )));
    let orphan = orphan_kernel
        .state()
        .campaigns
        .get(&CAMPAIGN)
        .ok_or("protected orphan")?;
    assert_eq!(orphan.inventory(), Qty(E8 / 10));
    // A never-opened terminal orphan reconciles actual receipts under protection ownership;
    // it cannot reopen the strategy campaign. The native receipt above owns the fill time.
    assert_eq!(orphan.opened_at, None);
    assert_eq!(
        orphan
            .ledger
            .layer(source.layer_id)
            .ok_or("orphan layer")?
            .u_px,
        terms.u_px
    );
    assert_eq!(
        orphan
            .protection
            .ok_or("orphan protection")?
            .realtime_stop
            .px,
        terms.emergency_px
    );
    assert_eq!(commitment::refusal(orphan), None);
    Ok(())
}

fn owner() -> Fallible<(crypto_runtime::kernel::KernelConfig, CampaignState)> {
    let config = synthetic_config()?;
    let state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: E8,
            e_rt: 98.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    let mut c = state.campaigns[&CAMPAIGN].clone();
    c.planned = vec![EntryStage::Scout, EntryStage::Confirmation];
    let mut card = c.card.clone().into_fields();
    card.stages = c.planned.clone();
    c.card = ScenarioCard::try_from(card)?;
    c.budget = CampaignBudget::open(CAMPAIGN, c.r0_plan, &c.planned, config.policies.reservation)?;
    c.ledger = CampaignLedger::open(CAMPAIGN, Side::Long, config.policies.scenario.fees);
    c.stages_filled.clear();
    c.mgmt.leverage = 10;
    c.margin_sources = Some(GrantedMarginBook::new(config.policies.margin_source_limit)?);
    c.claims.clear();
    Ok((config, c))
}

fn reserve(
    c: &mut CampaignState,
    stage: EntryStage,
    id: u64,
    layer: u64,
    leverage: u32,
) -> Fallible<GrantedMarginSource> {
    let policy = crypto_campaign::reservation::ReservationPolicy::INITIAL;
    let intent = Digest32([id as u8; 32]);
    let target = Qty(E8);
    let request = CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: c.campaign_id,
        layer_id: LayerId(layer),
        symbol: Symbol::BTC,
        side: c.side,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction: policy.stage_share(stage),
        limit_px: px(100.0),
        emergency_px: px(98.0),
        intent_hash: intent,
        requested_at: Ts(SYNTH_START),
    })?;
    let claim = compute_margin_claim(
        &IsolatedPosition {
            side: c.side,
            qty: target,
            cost: Money::notional(request.limit_px, target),
        },
        leverage,
        request.emergency_px,
        c.ledger.fee_schedule(),
    )?;
    c.budget.reserve_stage(
        stage,
        &request,
        LegReservation {
            reservation_id: ReservationId(id),
            layer_id: LayerId(layer),
            qty: target,
            u_px: px(2.0),
            leg_cost: claim.expected_fees,
        },
    )?;
    let source = GrantedMarginSource {
        reservation_id: ReservationId(id),
        layer_id: LayerId(layer),
        approval_intent_hash: intent,
        kind: LayerKind::Build(stage),
        target_qty: target,
        limit_px: request.limit_px,
        emergency_px: request.emergency_px,
        u_px: px(2.0),
        leverage,
        margin: claim.margin,
        expected_fees: claim.expected_fees,
    };
    c.margin_sources
        .as_mut()
        .ok_or("source owner")?
        .register(source)?;
    c.next_reservation = c.next_reservation.max(id + 1);
    commitment::refresh(c)?;
    Ok(source)
}

fn fill(
    c: &mut CampaignState,
    config: &crypto_runtime::kernel::KernelConfig,
    source: GrantedMarginSource,
    qty: Qty,
    price: f64,
    at: Ts,
) -> Fallible<()> {
    let fill = ShadowFill::try_from(ShadowFillFields {
        intent_hash: source.approval_intent_hash,
        qty,
        px: px(price),
        fee: compute_fill_fee(
            px(price),
            qty,
            ShadowLiquidity::Maker,
            &config.policies.fees,
        )?,
        arm: FillArm::Queue,
        filled_at: at,
        late: false,
    })?;
    c.ledger.record_fill(LedgerFill {
        fill: &fill,
        target: FillTarget::Increase {
            layer_id: source.layer_id,
            kind: source.kind,
            u_px: source.u_px,
        },
        liquidity: Liquidity::Maker,
        decision_mid: None,
    })?;
    if c.budget
        .read_released_source(source.reservation_id)
        .is_some()
    {
        let layer = c.ledger.layer(source.layer_id).ok_or("actual layer")?;
        c.budget.reconcile_released_fill(
            source.reservation_id,
            source.approval_intent_hash,
            layer.filled_qty,
            layer.filled_risk,
        )?;
    } else {
        c.budget
            .record_fill(source.reservation_id, qty, source.u_px)?;
    }
    c.budget.record_cost(fill.fee)?;
    commitment::refresh(c)?;
    Ok(())
}

fn reduce(c: &mut CampaignState, qty: Qty, scope: ReduceScope, at: Ts) -> Fallible<()> {
    let fill = ShadowFill::try_from(ShadowFillFields {
        intent_hash: Digest32([91; 32]),
        qty,
        px: px(101.0),
        fee: settle_cash_flow(
            Money::notional(px(101.0), qty),
            c.ledger.fee_schedule().taker,
            CashFlow::Pay,
        )?,
        arm: FillArm::TradeThrough,
        filled_at: at,
        late: false,
    })?;
    c.budget.record_cost(fill.fee)?;
    c.ledger.record_fill(LedgerFill {
        fill: &fill,
        target: FillTarget::Reduce {
            scope,
            cause: ReduceCause::Voluntary,
        },
        liquidity: Liquidity::Taker,
        decision_mid: None,
    })?;
    commitment::refresh(c)?;
    Ok(())
}

fn total(c: &CampaignState) -> Fallible<Money> {
    Ok(c.claims
        .iter()
        .try_fold(Money(0), |n, claim| n.checked_add(claim.total()?))?)
}

#[test]
fn release_only_unused_margin_and_late_fill_preserves_first_release_and_original_leverage()
-> Fallible<()> {
    let (config, mut c) = owner()?;
    let original = reserve(&mut c, EntryStage::Scout, 1, 1, 5)?;
    fill(
        &mut c,
        &config,
        original,
        Qty(E8 / 10),
        99.0,
        Ts(SYNTH_START),
    )?;
    // An open reservation includes all unfilled target quantity, including cancel-pending.
    assert_eq!(c.claims.len(), 2);
    assert!(total(&c)? > Money(Money::notional(px(90.0), Qty(E8)).0 / 5));
    let before = total(&c)?;
    c.budget
        .release(original.reservation_id, ReleaseReason::Cancelled)?;
    let first_release = c
        .budget
        .read_released_source(original.reservation_id)
        .ok_or("release")?
        .first_release;
    commitment::refresh(&mut c)?;
    assert_eq!(c.claims.len(), 1);
    assert_eq!(
        c.claims[0].margin,
        Money(Money::notional(px(99.0), Qty(E8 / 10)).0 / 5)
    );
    assert!(total(&c)? < before);
    // A later real receipt updates current settlement, never rewrites the release/R0.
    let r0 = c.r0_plan;
    fill(
        &mut c,
        &config,
        original,
        Qty(E8 / 10),
        100.0,
        Ts(SYNTH_START + MINUTE),
    )?;
    assert_eq!(
        c.budget
            .read_released_source(original.reservation_id)
            .ok_or("late settlement")?
            .first_release,
        first_release
    );
    assert_eq!(
        c.margin_sources.as_ref().ok_or("source")?.sources[&original.reservation_id],
        original
    );
    assert_eq!(c.r0_plan, r0);
    assert_eq!(
        c.claims[0].margin,
        Money(Money::notional(px(99.5), Qty(E8 / 5)).0 / 5)
    );
    c.ledger.validate_against_budget(&c.budget)?;
    Ok(())
}

#[test]
fn actual_reduce_uses_native_layer_basis_and_each_original_leverage() -> Fallible<()> {
    let (config, mut c) = owner()?;
    let a = reserve(&mut c, EntryStage::Scout, 1, 1, 2)?;
    fill(&mut c, &config, a, Qty(E8), 100.0, Ts(SYNTH_START))?;
    c.budget
        .release(a.reservation_id, ReleaseReason::Completed)?;
    let b = reserve(&mut c, EntryStage::Confirmation, 2, 2, 10)?;
    fill(&mut c, &config, b, Qty(E8), 99.0, Ts(SYNTH_START + MINUTE))?;
    c.budget
        .release(b.reservation_id, ReleaseReason::Completed)?;
    commitment::refresh(&mut c)?;
    assert_eq!(c.claims[0].margin, Money::notional(px(50.0), Qty(E8)));
    assert_eq!(c.claims[1].margin, Money::notional(px(9.9), Qty(E8)));
    // The actual ledger removes only the earlier entry cohort at Through(t0).
    reduce(
        &mut c,
        Qty(E8 / 2),
        ReduceScope::Through(Ts(SYNTH_START)),
        Ts(SYNTH_START + 2 * MINUTE),
    )?;
    assert_eq!(
        c.ledger.layer(a.layer_id).ok_or("A layer")?.open_qty,
        Qty(E8 / 2)
    );
    assert_eq!(
        c.ledger.layer(b.layer_id).ok_or("B layer")?.open_qty,
        Qty(E8)
    );
    assert_eq!(c.claims[0].margin, Money::notional(px(25.0), Qty(E8)));
    assert_eq!(c.claims[1].margin, Money::notional(px(9.9), Qty(E8)));
    c.ledger.validate_against_budget(&c.budget)?;
    Ok(())
}

#[test]
fn native_layer_owner_rejects_mixed_stage_receipt_without_releasing_existing_debt() -> Fallible<()>
{
    let (config, mut c) = owner()?;
    let a = reserve(&mut c, EntryStage::Scout, 1, 1, 2)?;
    fill(&mut c, &config, a, Qty(E8 / 2), 100.0, Ts(SYNTH_START))?;
    c.budget
        .release(a.reservation_id, ReleaseReason::Completed)?;
    let b = reserve(&mut c, EntryStage::Confirmation, 2, 1, 10)?;
    // Real budget reservations can name the same layer, but the native ledger refuses a
    // second stage owner. No fabricated same-kind settlement bypasses that native gate.
    let claims_before = c.claims.clone();
    let ledger_before = c.ledger.capture_snapshot();
    let fill = ShadowFill::try_from(ShadowFillFields {
        intent_hash: b.approval_intent_hash,
        qty: Qty(E8 / 2),
        px: px(99.0),
        fee: compute_fill_fee(
            px(99.0),
            Qty(E8 / 2),
            ShadowLiquidity::Maker,
            &config.policies.fees,
        )?,
        arm: FillArm::Queue,
        filled_at: Ts(SYNTH_START + MINUTE),
        late: false,
    })?;
    assert!(matches!(c.ledger.record_fill(LedgerFill {
        fill: &fill, target: FillTarget::Increase { layer_id: b.layer_id, kind: LayerKind::Build(EntryStage::Confirmation), u_px: b.u_px },
        liquidity: Liquidity::Maker, decision_mid: None,
    }), Err(crypto_campaign::accounting::AccountingError::LayerTermsChanged(id)) if id == b.layer_id));
    assert_eq!(c.ledger.capture_snapshot(), ledger_before);
    assert_eq!(c.claims, claims_before);
    assert!(commitment::refusal(&c).is_none());
    Ok(())
}

fn limits() -> CampaignSnapshotLimits {
    CampaignSnapshotLimits {
        max_entries: 4096,
        max_string_bytes: 65536,
        protection: ProtectionSnapshotLimits {
            max_pending_minutes: 4096,
            max_line_history: 4096,
            max_filled_versions: 4096,
        },
    }
}

#[test]
fn source_snapshot_budget_and_original_grant_are_authenticated() -> Fallible<()> {
    let (config, mut c) = owner()?;
    let source = reserve(&mut c, EntryStage::Scout, 1, 1, 5)?;
    fill(&mut c, &config, source, Qty(E8 / 10), 99.0, Ts(SYNTH_START))?;
    let snapshot = c.capture_snapshot(Ts(SYNTH_START), limits())?;
    let restored = CampaignState::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&snapshot)?)?,
        Ts(SYNTH_START),
        &config.policies.protection,
        limits(),
    )?;
    assert_eq!(restored.margin_sources, c.margin_sources);
    assert_eq!(restored.claims, c.claims);
    let mut small = limits();
    small.max_entries = 64;
    assert!(config.policies.margin_source_limit > small.max_entries);
    CampaignState::restore_snapshot_checked(
        snapshot.clone(),
        Ts(SYNTH_START),
        &config.policies.protection,
        small,
    )?;
    let mut zero_quota = snapshot.clone();
    zero_quota
        .margin_sources
        .as_mut()
        .ok_or("snapshot source")?
        .source_limit = 0;
    assert!(
        CampaignState::restore_snapshot_checked(
            zero_quota,
            Ts(SYNTH_START),
            &config.policies.protection,
            small
        )
        .is_err()
    );
    let mut too_many = snapshot.clone();
    let book = too_many.margin_sources.as_mut().ok_or("snapshot source")?;
    for id in 2..=65 {
        book.sources.insert(
            ReservationId(id),
            GrantedMarginSource {
                reservation_id: ReservationId(id),
                ..source
            },
        );
    }
    assert!(
        CampaignState::restore_snapshot_checked(
            too_many,
            Ts(SYNTH_START),
            &config.policies.protection,
            small
        )
        .is_err()
    );
    let mut changed = snapshot.clone();
    changed
        .margin_sources
        .as_mut()
        .ok_or("snapshot source")?
        .sources
        .get_mut(&source.reservation_id)
        .ok_or("grant")?
        .leverage = 10;
    assert!(
        CampaignState::restore_snapshot_checked(
            changed,
            Ts(SYNTH_START),
            &config.policies.protection,
            limits()
        )
        .is_err()
    );
    let mut limited = GrantedMarginBook::new(1)?;
    limited.register(source)?;
    limited.register(source)?;
    assert!(
        limited
            .register(GrantedMarginSource {
                reservation_id: ReservationId(2),
                ..source
            })
            .is_err()
    );
    assert_eq!(limited.sources.len(), 1);
    Ok(())
}

#[test]
fn legacy_missing_source_preserves_debt_and_refuses_new_risk() -> Fallible<()> {
    let (config, mut c) = owner()?;
    let source = reserve(&mut c, EntryStage::Scout, 1, 1, 10)?;
    fill(
        &mut c,
        &config,
        source,
        Qty(E8 / 10),
        100.0,
        Ts(SYNTH_START),
    )?;
    c.margin_sources = None;
    let before = total(&c)?;
    commitment::refresh(&mut c)?;
    assert!(total(&c)? >= before);
    assert!(
        total(&c)?
            >= c.ledger
                .calculate_margin_claim(1, px(98.0))?
                .ok_or("native worst-case debt")?
                .total()?
    );
    assert_eq!(commitment::refusal(&c), Some(MarginRefusal::SourceMissing));
    let unchanged = c.claims.clone();
    commitment::refresh(&mut c)?;
    assert_eq!(c.claims, unchanged);
    Ok(())
}
