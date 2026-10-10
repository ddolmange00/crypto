//! Campaign holds must never halt P0 authority or protection of accounted inventory.
#[path = "held/historical_stop.rs"]
mod historical_stop;
use super::*;
use crypto_campaign::accounting::{FillTarget, LedgerFill, Liquidity};
use crypto_campaign::reservation::LegReservation;
use crypto_domain::authority::{
    KillMode, OperatorCommand, OperatorCommandFields, OperatorCommandKind,
};
use crypto_domain::bar::Bar;
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields, Multipliers};
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::{CampaignId, CardId, encode_u64_id};
use crypto_domain::num::E8;
use crypto_domain::shadow::{ProtectionState, ShadowFill, ShadowFillFields};
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
use crypto_domain::symbol::Venue;
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, StepPayloads, build_envelope};
use crypto_runtime::kernel::state::CampaignState;
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_runtime::replay::kernel_run::TapeStep;
use crypto_shadow::costs::{Liquidity as ShadowLiquidity, compute_fill_fee};
use crypto_shadow::protection::ProtectionBook;
use std::path::Path;

const OTHER: CampaignId = CampaignId(17);
const HOLD_AT: Ts = Ts(KNOWN + MINUTE);

fn eth_campaign(config: &KernelConfig) -> Fallible<CampaignState> {
    let mut seed = initial_state(config, false)?;
    let mut c = seed.campaigns.remove(&CAMPAIGN).ok_or("campaign")?;
    c.campaign_id = OTHER;
    c.card_id = CardId(OTHER.0);
    c.symbol = Symbol::ETH;
    c.pin.card_id = c.card_id;
    let mut card = c.card.into_fields();
    card.card_id = c.card_id;
    card.symbol = c.symbol;
    c.card = crypto_domain::scenario::ScenarioCard::try_from(card)?;
    let qty = Qty(base_order().qty);
    let u = px(3.0);
    c.budget = CampaignBudget::open(
        OTHER,
        c.r0_plan,
        &[EntryStage::Confirmation],
        ReservationPolicy::INITIAL,
    )?;
    let request = CapitalRequest::try_from(CapitalRequestFields {
        campaign_id: OTHER,
        layer_id: LayerId(1),
        symbol: c.symbol,
        side: c.side,
        risk_fraction: Rate(1_000_000),
        multipliers: Multipliers {
            alignment: Rate(E8),
            rank: Rate(E8),
        },
        stage_fraction: ReservationPolicy::INITIAL.stage_share(EntryStage::Confirmation),
        limit_px: px(100.0),
        emergency_px: px(97.0),
        intent_hash: Digest32([17; 32]),
        requested_at: Ts(SYNTH_START),
    })?;
    c.budget.reserve_stage(
        EntryStage::Confirmation,
        &request,
        LegReservation {
            reservation_id: ReservationId(1),
            layer_id: LayerId(1),
            qty,
            u_px: u,
            leg_cost: Money(0),
        },
    )?;
    c.budget.record_fill(ReservationId(1), qty, u)?;
    c.ledger = CampaignLedger::open(OTHER, c.side, config.policies.scenario.fees);
    let fee = compute_fill_fee(
        px(100.0),
        qty,
        ShadowLiquidity::Maker,
        &config.policies.fees,
    )?;
    let fill = ShadowFill::try_from(ShadowFillFields {
        intent_hash: request.intent_hash,
        qty,
        px: px(100.0),
        fee,
        arm: FillArm::TradeThrough,
        filled_at: Ts(SYNTH_START),
        late: false,
    })?;
    c.ledger.record_fill(LedgerFill {
        fill: &fill,
        target: FillTarget::Increase {
            layer_id: LayerId(1),
            kind: LayerKind::Build(EntryStage::Confirmation),
            u_px: u,
        },
        liquidity: Liquidity::Maker,
        decision_mid: None,
    })?;
    let mut protection = c.protection.ok_or("protection")?.into_fields();
    protection.campaign_id = OTHER;
    c.protection = Some(ProtectionState::try_from(protection)?);
    c.protection_book = Some(ProtectionBook::open(
        OTHER,
        Ts(SYNTH_START),
        c.protection.ok_or("protection")?.realtime_stop,
    )?);
    c.ledger.validate_against_budget(&c.budget)?;
    Ok(c)
}

fn symbol_bar(symbol: Symbol, minute: i64, low: f64) -> Fallible<Bar> {
    let mut fields =
        minute_bar(SYNTH_START + minute * MINUTE, 100.0, 100.5, low, 100.0)?.into_fields();
    fields.series_id.symbol = symbol;
    Ok(Bar::try_from(fields)?)
}

fn symbol_book(symbol: Symbol, bars: &[Bar]) -> Fallible<BarBook> {
    let mut book = BarBook::new(Venue::BinanceUm, symbol)?;
    for bar in bars {
        book.apply_minute(bar.clone())?;
    }
    book.materialize_through(bars.last().ok_or("bars")?.close_time()?)?;
    Ok(book)
}

fn step(at: Ts, bars: &[Bar], command: Option<(i64, OperatorCommandKind)>) -> Fallible<TapeStep> {
    let mut payloads = StepPayloads::new();
    let mut events = Vec::new();
    let mut facts = bars
        .iter()
        .cloned()
        .map(EventPayload::Bar)
        .collect::<Vec<_>>();
    if let Some((seq, kind)) = command {
        facts.push(EventPayload::Operator(OperatorCommand::try_from(
            OperatorCommandFields {
                seq,
                nonce: format!("i43-hold-{seq}"),
                command: kind,
                reason: "hold safety test".into(),
                requested_by: "synthetic operator".into(),
                requested_at_us: at,
            },
        )?));
    }
    for (index, payload) in facts.into_iter().enumerate() {
        let symbol = match &payload {
            EventPayload::Bar(bar) => Some(bar.series_id.symbol),
            _ => None,
        };
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol,
                source_event_time: None,
                available_at: at,
                ingest_seq: Some(index as u64),
                provenance: Provenance::ADirect,
            },
            &payload,
        )?;
        payloads.insert(envelope.event_id, payload);
        events.push(envelope);
    }
    Ok(TapeStep {
        execution: None,
        batch: StepBatch::try_from(StepBatchFields {
            decision_at: at,
            boundary: at,
            events,
            barrier: BarrierClosed::try_from(BarrierClosedFields {
                boundary: at,
                present_mask: bars.iter().map(|b| b.series_id.symbol).collect(),
                closed_at: at,
            })?,
        })?,
        payloads,
    })
}

fn with_hold(
    test: impl FnOnce(&mut Kernel<'_>, &KernelConfig, &Path, Digest32) -> Fallible<()>,
) -> Fallible<()> {
    let mut config = synthetic_config()?;
    let eth_spec =
        crypto_runtime::perf::campaign::build_spec(Venue::BinanceUm, Symbol::ETH, &config.mmr)?;
    config.specs.insert(Symbol::ETH, eth_spec);
    let btc = (0..10)
        .map(|i| symbol_bar(Symbol::BTC, i, 99.5))
        .collect::<Fallible<Vec<_>>>()?;
    let eth = (0..10)
        .map(|i| symbol_bar(Symbol::ETH, i, 99.5))
        .collect::<Fallible<Vec<_>>>()?;
    let btc_book = symbol_book(Symbol::BTC, &btc)?;
    let eth_book = symbol_book(Symbol::ETH, &eth)?;
    let mut context = context();
    context.funding.push(FundingPoint {
        funding_time: Ts(KNOWN + 2 * MINUTE),
        admitted_at: Ts(KNOWN + 2 * MINUTE),
        interval: Dur::HOUR,
        rate: Rate(10_000),
    });
    let dir = tempfile::Builder::new()
        .prefix("crypto_i43_hold_")
        .tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut state = initial_state(&config, false)?;
    state.campaigns.insert(OTHER, eth_campaign(&config)?);
    state
        .debt
        .record_entry_fill(OTHER, Qty(base_order().qty), Ts(SYNTH_START))?;
    state
        .debt
        .record_protection_ack(OTHER, Qty(base_order().qty), Ts(SYNTH_START))?;
    let mut kernel = Kernel::create(
        &config,
        vec![
            SymbolSource {
                symbol: Symbol::BTC,
                book: &btc_book,
                history_start: Ts(SYNTH_START),
                last_close: Ts(KNOWN + 4 * MINUTE),
                context: &context,
            },
            SymbolSource {
                symbol: Symbol::ETH,
                book: &eth_book,
                history_start: Ts(SYNTH_START),
                last_close: Ts(KNOWN + 4 * MINUTE),
                context: &EMPTY_CONTEXT,
            },
        ],
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    for i in 0..6 {
        let step = step(
            btc[i].close_time()?,
            &[btc[i].clone(), eth[i].clone()],
            None,
        )?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    let mut state = kernel.state().clone();
    let hash = rest_stage_order(
        &mut state,
        &config,
        &RestingOrder {
            stage: EntryStage::Conviction,
            layer: 2,
            reservation: 2,
            qty: 10_000_000,
            at: SYNTH_START + MINUTE,
            ..base_order()
        },
    )?;
    let qty = Qty(3_000_000);
    let fee = compute_fill_fee(
        px(100.0),
        qty,
        ShadowLiquidity::Maker,
        &config.policies.fees,
    )?;
    let fill = ShadowFill::try_from(ShadowFillFields {
        intent_hash: hash,
        qty,
        px: px(100.0),
        fee,
        arm: FillArm::TradeThrough,
        filled_at: Ts(SETTLEMENT - MINUTE),
        late: true,
    })?;
    let order = state.orders.get_mut(&hash).ok_or("order")?;
    order.order = order.order.record_late_fill(fill)?;
    state
        .campaigns
        .get_mut(&CAMPAIGN)
        .ok_or("campaign")?
        .ledger
        .retain_inventory_from(Ts(SETTLEMENT))?;
    kernel.restore_state(state, *kernel.chain(), Some(Ts(KNOWN)));
    let held = step(HOLD_AT, &[btc[6].clone(), eth[6].clone()], None)?;
    let rows = kernel.step(&held.batch, &held.payloads)?;
    assert_eq!(
        rows.iter()
            .filter(|r| r.kind == K::FundingReconciliationHeld)
            .count(),
        1
    );
    assert_eq!(kernel.state().funding_holds.len(), 1);
    assert_eq!(kernel.state().orders[&hash].consumed_fills, 1);
    test(&mut kernel, &config, &path, hash)
}

fn verify_ledger(kernel: &Kernel<'_>, path: &Path) -> Fallible<()> {
    verify_accounting_boundary(kernel, path)?;
    let reader = LedgerReader::open(path, &LedgerPolicy::default())?;
    let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        rows.iter()
            .filter(|r| r.kind == K::FundingReconciliationHeld)
            .count(),
        1
    );
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    Ok(())
}

#[test]
fn held_btc_allows_eth_protective_stop_on_the_next_barrier() -> Fallible<()> {
    with_hold(|kernel, _, path, hash| {
        let btc_ledger = kernel.state().campaigns[&CAMPAIGN].ledger.clone();
        let next = step(
            Ts(HOLD_AT.0 + MINUTE),
            &[
                symbol_bar(Symbol::BTC, 7, 99.5)?,
                symbol_bar(Symbol::ETH, 7, 96.5)?,
            ],
            None,
        )?;
        let rows = kernel.step(&next.batch, &next.payloads)?;
        assert!(rows.iter().any(|r| r.kind == K::ProtectionTriggered
            && r.payload["campaign_id"] == encode_u64_id(OTHER.0)));
        assert!(rows.iter().any(|r| r.kind == K::FillObserved
            && r.payload["campaign_id"] == encode_u64_id(OTHER.0)
            && r.payload["reduce"] == true));
        assert_eq!(kernel.state().campaigns[&OTHER].inventory(), Qty(0));
        assert!(kernel.state().campaigns[&OTHER].closed.is_some());
        let btc = &kernel.state().campaigns[&CAMPAIGN].ledger;
        assert_eq!(btc.open_qty(), Qty(0));
        assert!(btc.fees_paid() > btc_ledger.fees_paid());
        assert_eq!(btc.funding_entries(), btc_ledger.funding_entries());
        assert_eq!(btc.funding_corrections(), btc_ledger.funding_corrections());
        assert_eq!(kernel.state().orders[&hash].consumed_fills, 1);
        verify_ledger(kernel, path)
    })
}

#[test]
fn operator_kill_and_clear_allow_held_known_inventory_reduces_and_stop_tightening() -> Fallible<()>
{
    for stop in [false, true] {
        with_hold(|kernel, _, path, hash| {
            let original_stop = kernel.state().campaigns[&CAMPAIGN]
                .protection
                .ok_or("protection")?
                .realtime_stop;
            let known = kernel.state().campaigns[&CAMPAIGN].inventory();
            let mut state = kernel.state().clone();
            // Exercise current stop protection with no already-admitted market exit.
            if stop {
                state.exits.clear();
            }
            let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
            let before = c.ledger.clone();
            let cost_before = c.budget.cost_spent();
            c.pending_stop = Some(crypto_campaign::ratchet::PendingRealtimeStop {
                px: px(98.0),
                expected_version: original_stop.version,
                effective_from: Ts(HOLD_AT.0 + MINUTE),
            });
            if !stop {
                let qty = Qty(known.0 * 2);
                let intent = OrderIntent::seal(OrderIntentBody {
                    recipe: c.pin.entry_recipe.clone(),
                    package: c.pin.package.clone(),
                    campaign_id: CAMPAIGN,
                    layer_id: LayerId(0),
                    symbol: c.symbol,
                    side: c.side,
                    qty,
                    reduce_only: true,
                    approval_id: None,
                    limit_policy: None,
                    created_at: HOLD_AT,
                })?;
                state.exits.push(PendingExit {
                    intent,
                    campaign_id: CAMPAIGN,
                    symbol: Symbol::BTC,
                    qty,
                    reason: None,
                });
            }
            kernel.restore_state(state, *kernel.chain(), Some(HOLD_AT));
            let next = step(
                Ts(HOLD_AT.0 + MINUTE),
                &[symbol_bar(Symbol::BTC, 7, if stop { 97.5 } else { 99.5 })?],
                Some((1, OperatorCommandKind::KillEntries)),
            )?;
            let rows = kernel.step(&next.batch, &next.payloads)?;
            assert_eq!(kernel.state().authority.mode, KillMode::Entries);
            assert_eq!(kernel.state().last_inbox_seq, Some(1));
            assert!(rows.iter().any(|r| r.kind == K::AuthorityChanged));
            assert!(rows.iter().any(|r| r.kind == K::ProtectionMoved));
            let fill = rows
                .iter()
                .find(|r| {
                    r.kind == K::FillObserved
                        && r.payload["campaign_id"] == encode_u64_id(CAMPAIGN.0)
                })
                .ok_or("known reduce")?;
            assert_eq!(fill.payload["qty_e8"], known.0);
            assert_eq!(fill.payload["reduce"], true);
            let c = &kernel.state().campaigns[&CAMPAIGN];
            // The same step selects S: market reduce is at bar open, resting stop at close.
            assert_eq!(
                kernel.state().funding_settled[&Symbol::BTC],
                next.batch.decision_at
            );
            assert_eq!(
                fill.payload["filled_at_us"],
                if stop {
                    next.batch.decision_at.0
                } else {
                    HOLD_AT.0
                }
            );
            assert_eq!(c.ledger.funding_entries(), before.funding_entries());
            assert_eq!(c.ledger.funding_corrections(), before.funding_corrections());
            assert!(
                rows.iter()
                    .all(|r| !matches!(r.kind, K::FundingCorrected | K::FundingReconciliationHeld))
            );
            let fee = Money(fill.payload["fee_e16"].as_str().ok_or("fee")?.parse()?);
            assert!(fee.0 > 0);
            assert_eq!(c.ledger.fees_paid(), before.fees_paid().checked_add(fee)?);
            assert_eq!(c.budget.cost_spent(), cost_before.checked_add(fee)?);
            let fill_px = fill.payload["px_e8"].as_i64().ok_or("fill price")?;
            let realized = Money(i128::from(fill_px - px(100.0).0) * i128::from(known.0));
            assert_eq!(
                c.ledger.realized()?,
                before.realized()?.checked_add(realized)?
            );
            assert_eq!(c.inventory(), Qty(0));
            assert_eq!(c.protection.ok_or("protection")?.realtime_stop.px, px(98.0));
            assert!(
                c.closed.is_none(),
                "unresolved terminal accounting stays held"
            );
            assert_eq!(kernel.state().orders[&hash].consumed_fills, 1);
            let hold = kernel.state().funding_holds[&CAMPAIGN].clone();
            let clear = step(
                Ts(HOLD_AT.0 + 2 * MINUTE),
                &[],
                Some((2, OperatorCommandKind::KillClear)),
            )?;
            assert!(
                kernel
                    .step(&clear.batch, &clear.payloads)?
                    .iter()
                    .any(|r| r.kind == K::AuthorityChanged)
            );
            assert_eq!(kernel.state().authority.mode, KillMode::Clear);
            assert_eq!(kernel.state().last_inbox_seq, Some(2));
            assert_eq!(
                kernel.state().funding_holds[&CAMPAIGN],
                hold,
                "P0 cannot release funding reconciliation"
            );
            verify_ledger(kernel, path)
        })?;
    }
    Ok(())
}

#[test]
fn held_symbol_rejects_increases_reduces_known_suffix_and_records_hold_once() -> Fallible<()> {
    with_hold(|kernel, _, path, hash| {
        let ledger = kernel.state().campaigns[&CAMPAIGN].ledger.clone();
        let budget = kernel.state().campaigns[&CAMPAIGN].budget.clone();
        let source = kernel.state().orders[&hash].order.capture_source(HOLD_AT)?;
        for minute in 7..10 {
            let next = step(
                Ts(SYNTH_START + (minute + 1) * MINUTE),
                &[symbol_bar(Symbol::BTC, minute, 99.5)?],
                None,
            )?;
            let rows = kernel.step(&next.batch, &next.payloads)?;
            assert!(rows.iter().all(|r| !matches!(
                r.kind,
                K::FundingReconciliationHeld
                    | K::FundingCorrected
                    | K::CampaignClosed
                    | K::ShadowOrderSourceArchived
                    | K::CapitalReleased
                    | K::ShadowOrderCreated
            )));
            let fills: Vec<_> = rows.iter().filter(|r| r.kind == K::FillObserved).collect();
            assert_eq!(fills.len(), usize::from(minute == 7));
            if let Some(fill) = fills.first() {
                assert_eq!(fill.payload["reduce"], true);
                assert_eq!(fill.payload["qty_e8"], ledger.open_qty().0);
            }
            let c = &kernel.state().campaigns[&CAMPAIGN];
            assert_eq!(c.inventory(), Qty(0));
            assert_eq!(c.ledger.funding_entries(), ledger.funding_entries());
            assert_eq!(c.ledger.funding_corrections(), ledger.funding_corrections());
            assert_eq!(c.budget.r_filled(), budget.r_filled());
            assert_eq!(kernel.state().orders[&hash].consumed_fills, 1);
            assert_eq!(
                kernel.state().orders[&hash].order.fills(),
                source.fields().fills
            );
        }
        assert!(
            kernel
                .funnel()
                .stage_reasons()
                .get(&("trigger".into(), "TERMINAL_SOURCE_PENDING".into()))
                .copied()
                .unwrap_or(0)
                > 0
        );
        verify_ledger(kernel, path)
    })
}
