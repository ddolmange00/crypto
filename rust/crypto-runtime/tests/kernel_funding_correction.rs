//! I43 C: actual native booking and delayed reductions against immutable first settlements.
#[path = "kernel_funding_correction/confirmation.rs"]
mod confirmation;
#[path = "kernel_funding_correction/held.rs"]
mod held;
mod kernel_fixture;
#[path = "kernel_funding_correction/release.rs"]
mod release;
use crypto_campaign::accounting::CampaignLedger;
use crypto_campaign::reservation::{CampaignBudget, ReservationPolicy};
use crypto_domain::ids::{Digest32, LayerId, ReservationId};
use crypto_domain::num::{Dur, Money, Qty, Rate, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{FillArm, OrderIntent, OrderIntentBody};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::chain::HashChain;
use crypto_runtime::kernel::ledger::WriterSink;
use crypto_runtime::kernel::state::{DecisionState, PendingExit};
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource};
use crypto_runtime::replay::context::{ContextSeries, FundingPoint};
use crypto_shadow::arms::TradeBar;
use crypto_shadow::fills::{BarFacts, evaluate_order_bar};
use crypto_store::ledger::{LedgerPolicy, LedgerReader, Watermark};
use kernel_fixture::*;
use std::collections::BTreeSet;

const SETTLEMENT: i64 = SYNTH_START + 4 * MINUTE;
const KNOWN: i64 = SYNTH_START + 6 * MINUTE;

fn context() -> ContextSeries {
    ContextSeries {
        funding: vec![FundingPoint {
            funding_time: Ts(SETTLEMENT),
            admitted_at: Ts(SETTLEMENT + MINUTE),
            interval: Dur::HOUR,
            rate: Rate(10_000),
        }],
        ..Default::default()
    }
}

fn base_order() -> RestingOrder {
    RestingOrder {
        stage: EntryStage::Confirmation,
        layer: 1,
        reservation: 1,
        limit: 100.0,
        emergency: 97.0,
        qty: 100_000_000,
        at: SYNTH_START,
    }
}

fn initial_state(config: &KernelConfig, zero: bool) -> Fallible<DecisionState> {
    let mut state = long_campaign_state(
        config,
        &LongCampaign {
            entry: 100.0,
            qty: 100_000_000,
            e_rt: 97.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        Money(100 * 100_000_000_i128.pow(2)),
        &[EntryStage::Confirmation, EntryStage::Conviction],
        ReservationPolicy::INITIAL,
    )?;
    if !zero {
        let u = reserve_order_stage(&mut budget, &base_order())?;
        budget.record_fill(ReservationId(1), Qty(base_order().qty), u)?;
    }
    let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    c.budget = budget;
    c.planned = vec![EntryStage::Confirmation, EntryStage::Conviction];
    let mut card = c.card.clone().into_fields();
    card.stages = c.planned.clone();
    c.card = crypto_domain::scenario::ScenarioCard::try_from(card)?;
    if zero {
        c.ledger = CampaignLedger::open(CAMPAIGN, Side::Long, config.policies.scenario.fees);
        c.opened_at = None;
        c.protection = None;
        c.protection_book = None;
        c.stages_filled.clear();
        state.debt = crypto_campaign::protection_debt::ProtectionDebtBook::new();
    }
    Ok(state)
}

fn pending_native(
    state: &mut DecisionState,
    config: &KernelConfig,
    filled_at: i64,
) -> Fallible<Digest32> {
    let hash = rest_stage_order(
        state,
        config,
        &RestingOrder {
            stage: EntryStage::Conviction,
            layer: 2,
            reservation: 2,
            qty: 10_000_000,
            at: SYNTH_START + MINUTE,
            ..base_order()
        },
    )?;
    let order = state.orders.get_mut(&hash).ok_or("order")?;
    order.order = evaluate_order_bar(
        &order.order,
        &BarFacts {
            bar: TradeBar {
                open_time: Ts(filled_at - MINUTE),
                open: px(100.0),
                high: px(100.5),
                low: px(99.5),
                close: px(100.0),
            },
            trades: None,
            fill_arms: &BTreeSet::from([FillArm::TradeThrough]),
            mark: None,
            stop_line: px(97.0),
        },
        &config.policies.fees,
    )?
    .order;
    assert_eq!(order.order.fills().len(), 1);
    Ok(hash)
}

#[test]
fn native_before_at_after_settlement_corrects_only_prior_exposure_including_zero() -> Fallible<()> {
    for zero in [false, true] {
        for offset in [-MINUTE, 0, MINUTE] {
            let config = synthetic_config()?;
            let context = context();
            let bars = (0..8)
                .map(|i| minute_bar(SYNTH_START + i * MINUTE, 100.0, 100.5, 99.5, 100.0))
                .collect::<Fallible<Vec<_>>>()?;
            let book = synthetic_book(&bars)?;
            let dir = tempfile::Builder::new().prefix("crypto_i43_c_").tempdir()?;
            let path = dir.path().join("ledger.sqlite3");
            let mut kernel = Kernel::create(
                &config,
                vec![SymbolSource {
                    symbol: Symbol::BTC,
                    book: &book,
                    history_start: Ts(SYNTH_START),
                    last_close: Ts(KNOWN + 2 * MINUTE),
                    context: &context,
                }],
                Some(Box::new(WriterSink {
                    writer: open_ledger_writer(&path, config.run_key)?,
                    watermark: Watermark::W0,
                })),
            )?;
            kernel.restore_state(
                initial_state(&config, zero)?,
                HashChain::genesis(&config.run_key),
                None,
            );
            for bar in &bars[..6] {
                let step = bar_step(bar)?;
                kernel.step(&step.batch, &step.payloads)?;
            }
            let original_source = kernel.state().funding_sources[&Symbol::BTC].clone();
            let c = &kernel.state().campaigns[&CAMPAIGN];
            let original_entries = c.ledger.funding_entries().to_vec();
            let original_cost = c.budget.cost_spent();
            let original_paid = c.ledger.funding_paid()?;
            let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
            let originals = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
            drop(reader);
            let mut state = kernel.state().clone();
            let hash = pending_native(&mut state, &config, SETTLEMENT + offset)?;
            let fee = state.orders[&hash].order.fills()[0].fee;
            kernel.restore_state(state, *kernel.chain(), Some(Ts(KNOWN)));
            let step = bars_step(Ts(KNOWN + MINUTE), &[])?;
            let rows = kernel.step(&step.batch, &step.payloads)?;
            let boundary = verify_accounting_boundary(&kernel, &path)?;
            assert_eq!(boundary.native_consumptions.len(), 1);
            assert_eq!(
                (
                    boundary.native_consumptions[0].from,
                    boundary.native_consumptions[0].through
                ),
                (0, 1)
            );
            let corrections: Vec<_> = rows
                .iter()
                .filter(|row| row.kind == K::FundingCorrected)
                .collect();
            assert_eq!(corrections.len(), usize::from(offset < 0));
            let delta = Money(if offset < 0 { 10_000_000_000_000 } else { 0 });
            let c = &kernel.state().campaigns[&CAMPAIGN];
            assert_eq!(c.ledger.funding_paid()?, original_paid.checked_add(delta)?);
            assert_eq!(
                c.budget.cost_spent(),
                original_cost.checked_add(fee)?.checked_add(delta)?
            );
            assert_eq!(c.ledger.funding_entries(), original_entries);
            assert_eq!(
                kernel.state().funding_sources[&Symbol::BTC],
                original_source
            );
            if let Some(row) = corrections.first() {
                assert_eq!(row.payload["source_id"], original_source.source_id.to_hex());
                assert_eq!(row.payload["delta_e16"], delta.0.to_string());
            }
            c.ledger.validate_against_budget(&c.budget)?;
            c.ledger.validate_at_mark(px(100.0))?;
            let next = bars_step(Ts(KNOWN + 2 * MINUTE), &[])?;
            assert!(
                kernel
                    .step(&next.batch, &next.payloads)?
                    .iter()
                    .all(|r| r.kind != K::FundingCorrected)
            );
            assert_eq!(
                kernel.state().campaigns[&CAMPAIGN].ledger.funding_paid()?,
                original_paid.checked_add(delta)?
            );
            let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
            assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
            for row in originals {
                assert_eq!(
                    reader.read_row(row.seq)?.ok_or("original row")?.payload,
                    row.payload
                );
            }
        }
    }
    Ok(())
}

#[test]
fn delayed_stop_and_partial_reduce_refund_only_original_paid_funding() -> Fallible<()> {
    for stop in [true, false] {
        let config = synthetic_config()?;
        let context = context();
        let bars = [
            minute_bar(SYNTH_START, 100.0, 100.5, 99.5, 100.0)?,
            minute_bar(
                SYNTH_START + MINUTE,
                100.0,
                100.5,
                if stop { 96.5 } else { 99.5 },
                100.0,
            )?,
        ];
        let book = synthetic_book(&bars)?;
        let mut kernel = Kernel::create(
            &config,
            vec![SymbolSource {
                symbol: Symbol::BTC,
                book: &book,
                history_start: Ts(SYNTH_START),
                last_close: Ts(KNOWN + MINUTE),
                context: &context,
            }],
            None,
        )?;
        kernel.restore_state(
            initial_state(&config, false)?,
            HashChain::genesis(&config.run_key),
            None,
        );
        let first = bar_step(&bars[0])?;
        kernel.step(&first.batch, &first.payloads)?;
        let settle = bars_step(Ts(SETTLEMENT + MINUTE), &[])?;
        kernel.step(&settle.batch, &settle.payloads)?;
        let c = &kernel.state().campaigns[&CAMPAIGN];
        let original = c.ledger.funding_entries()[0];
        let cost = c.budget.cost_spent();
        if !stop {
            let mut state = kernel.state().clone();
            let c = &state.campaigns[&CAMPAIGN];
            let qty = Qty(40_000_000);
            let intent = OrderIntent::seal(OrderIntentBody {
                recipe: c.pin.entry_recipe.clone(),
                package: c.pin.package.clone(),
                campaign_id: CAMPAIGN,
                layer_id: LayerId(0),
                symbol: Symbol::BTC,
                side: c.side,
                qty,
                reduce_only: true,
                approval_id: None,
                limit_policy: None,
                created_at: Ts(SYNTH_START + MINUTE),
            })?;
            state.exits.push(PendingExit {
                intent,
                campaign_id: CAMPAIGN,
                symbol: Symbol::BTC,
                qty,
                reason: Some(crypto_domain::campaign::ExitReason::TacticalTp),
            });
            kernel.restore_state(state, *kernel.chain(), Some(Ts(SETTLEMENT + MINUTE)));
        }
        let late = late_bars(&bar_step(&bars[1])?)?;
        let step = bars_step(Ts(KNOWN), &late)?;
        let rows = kernel.step(&step.batch, &step.payloads)?;
        let c = &kernel.state().campaigns[&CAMPAIGN];
        let expected = Money(if stop { 0 } else { 60_000_000_000_000 });
        assert_eq!(c.ledger.funding_paid()?, expected);
        assert_eq!(c.ledger.funding_entries(), &[original]);
        assert_eq!(c.ledger.funding_corrections().len(), 1);
        let fee = rows
            .iter()
            .find(|r| r.kind == K::FillObserved)
            .ok_or("reduce")?
            .payload["fee_e16"]
            .as_str()
            .ok_or("fee")?
            .parse::<i128>()?;
        assert_eq!(
            c.budget.cost_spent(),
            cost.checked_add(Money(fee))?
                .checked_sub(original.amount)?
                .checked_add(expected)?
        );
        assert_eq!(kernel.state().funding_closed, Money(0));
        assert_eq!(c.closed.is_some(), stop);
        c.ledger.validate_at_mark(px(100.0))?;
        let repeat = bars_step(Ts(KNOWN + MINUTE), &[])?;
        assert!(
            kernel
                .step(&repeat.batch, &repeat.payloads)?
                .iter()
                .all(|r| r.kind != K::FundingCorrected)
        );
    }
    Ok(())
}

#[test]
fn expired_inventory_or_absent_original_mark_records_one_hold_without_finalization() -> Fallible<()>
{
    for missing_mark in [false, true] {
        let config = synthetic_config()?;
        let context = context();
        let bars = [minute_bar(SYNTH_START, 100.0, 100.5, 99.5, 100.0)?];
        let book = synthetic_book(&bars)?;
        let dir = tempfile::Builder::new().prefix("crypto_i43_c_").tempdir()?;
        let path = dir.path().join("ledger.sqlite3");
        let mut kernel = Kernel::create(
            &config,
            vec![SymbolSource {
                symbol: Symbol::BTC,
                book: &book,
                history_start: Ts(SYNTH_START),
                last_close: Ts(KNOWN),
                context: &context,
            }],
            Some(Box::new(WriterSink {
                writer: open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            })),
        )?;
        kernel.restore_state(
            initial_state(&config, true)?,
            HashChain::genesis(&config.run_key),
            None,
        );
        if !missing_mark {
            let step = bar_step(&bars[0])?;
            kernel.step(&step.batch, &step.payloads)?;
        }
        let settle = bars_step(Ts(SETTLEMENT + MINUTE), &[])?;
        kernel.step(&settle.batch, &settle.payloads)?;
        let mut state = kernel.state().clone();
        let hash = pending_native(&mut state, &config, SETTLEMENT - MINUTE)?;
        if !missing_mark {
            state
                .campaigns
                .get_mut(&CAMPAIGN)
                .ok_or("campaign")?
                .ledger
                .retain_inventory_from(Ts(SETTLEMENT))?;
        }
        kernel.restore_state(state, *kernel.chain(), Some(Ts(SETTLEMENT + MINUTE)));
        let before = kernel.state().campaigns[&CAMPAIGN].clone();
        let original_chain = *kernel.chain();
        let step = bars_step(Ts(KNOWN), &[])?;
        let emitted = kernel.step(&step.batch, &step.payloads)?;
        let hold = &kernel.state().funding_holds[&CAMPAIGN];
        assert!(hold.reason.contains(if missing_mark {
            "original funding mark unavailable"
        } else {
            "below preserved floor"
        }));
        assert_eq!(
            emitted
                .iter()
                .filter(|r| r.kind == K::FundingReconciliationHeld)
                .count(),
            1
        );
        let after = kernel.state().campaigns[&CAMPAIGN].clone();
        assert_eq!(after.inventory(), Qty(10_000_000));
        assert_eq!(
            after.ledger.funding_entries(),
            before.ledger.funding_entries()
        );
        assert!(after.ledger.funding_corrections().is_empty());
        assert_eq!(kernel.state().orders[&hash].consumed_fills, 1);
        assert_eq!(kernel.state().exits.len(), 1);
        assert_ne!(*kernel.chain(), original_chain);
        let recorded_hold = hold.clone();
        let repeat = bars_step(Ts(KNOWN + MINUTE), &[])?;
        assert!(
            kernel
                .step(&repeat.batch, &repeat.payloads)?
                .iter()
                .all(|r| r.kind != K::FundingReconciliationHeld)
        );
        assert_eq!(kernel.state().funding_holds[&CAMPAIGN], recorded_hold);
        assert_eq!(kernel.state().campaigns[&CAMPAIGN].ledger, after.ledger);
        assert_eq!(kernel.state().campaigns[&CAMPAIGN].budget, after.budget);
        let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
        let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
        assert_eq!(
            rows.iter()
                .filter(|row| row.kind == K::FundingReconciliationHeld)
                .count(),
            1
        );
        assert!(
            rows.iter()
                .all(|row| !matches!(row.kind, K::FundingCorrected | K::CampaignClosed))
        );
        assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    }
    Ok(())
}
