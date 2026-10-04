//! Native shadow producer -> recovered original order -> actual Kernel step and accounting.
//! Synthetic market bars and a restored approved order; not normal-history entry acceptance.
mod kernel_fixture;

use crypto_campaign::reservation::{CampaignBudget, ReleaseReason, ReservationPolicy};
use crypto_domain::num::{Money, Qty, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::FillArm;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_shadow::arms::TradeBar;
use crypto_shadow::fills::{BarFacts, evaluate_order_bar};
use kernel_fixture::{
    CAMPAIGN, Fallible, LongCampaign, MINUTE, RestingOrder, SYNTH_START, minute_bar, px,
};
use std::collections::BTreeSet;

#[test]
fn native_fill_already_in_the_order_is_booked_before_terminal_removal_once() -> Fallible<()> {
    for case in [
        "open",
        "released",
        "frozen",
        "wrong-grant",
        "future",
        "backlog",
        "historical-stop",
        "historical-stop-frozen",
        "historical-stop-new-line",
        "historical-stop-new-line-frozen",
        "historical-dust",
        "historical-dust-frozen",
        "historical-dust-new-line",
        "historical-dust-new-line-frozen",
        "funding",
        "cursor",
    ] {
        let released = case == "released";
        let historical = case.starts_with("historical-");
        let dust = case.starts_with("historical-dust");
        let newer_line = case.contains("new-line");
        let frozen = case.ends_with("frozen");
        let mut config = kernel_fixture::synthetic_config()?;
        if dust {
            let mut fields = config
                .specs
                .get(&Symbol::BTC)
                .ok_or("spec")?
                .clone()
                .into_fields();
            fields.step = Qty(10_000_000);
            config.specs.insert(
                Symbol::BTC,
                crypto_domain::instrument::InstrumentSpec::try_from(fields)?,
            );
        }
        if frozen {
            config
                .faults
                .reducer_panics
                .insert((Symbol::BTC, Ts(SYNTH_START + 4 * MINUTE)));
        }
        let bars = (0..6)
            .map(|i| {
                minute_bar(
                    SYNTH_START + i * MINUTE,
                    100.0,
                    100.5,
                    if historical && i == 1 { 96.5 } else { 99.5 },
                    100.0,
                )
            })
            .collect::<Fallible<Vec<_>>>()?;
        let book = kernel_fixture::synthetic_book(&bars)?;
        let mut kernel = Kernel::create(
            &config,
            vec![SymbolSource {
                symbol: Symbol::BTC,
                book: &book,
                history_start: Ts(SYNTH_START),
                last_close: bars.last().ok_or("bars")?.close_time()?,
                context: &EMPTY_CONTEXT,
            }],
            None,
        )?;
        for bar in &bars[..3] {
            let step = kernel_fixture::bar_step(bar)?;
            kernel.step(&step.batch, &step.payloads)?;
        }
        let mut state = kernel_fixture::long_campaign_state(
            &config,
            &LongCampaign {
                entry: 100.0,
                qty: if dust { 10_000_000 } else { 100_000_000 },
                e_rt: 97.0,
                s_close: None,
                first_minute: if historical {
                    SYNTH_START
                } else {
                    SYNTH_START + 3 * MINUTE
                },
            },
        )?;
        let base = RestingOrder {
            stage: EntryStage::Confirmation,
            layer: 1,
            reservation: 1,
            limit: 100.0,
            emergency: 97.0,
            qty: if dust { 10_000_000 } else { 100_000_000 },
            at: SYNTH_START,
        };
        let mut budget = CampaignBudget::open(
            CAMPAIGN,
            Money(100 * 100_000_000_i128.pow(2)),
            &[EntryStage::Confirmation, EntryStage::Conviction],
            ReservationPolicy::INITIAL,
        )?;
        let u = kernel_fixture::reserve_order_stage(&mut budget, &base)?;
        budget.record_fill(crypto_domain::ids::ReservationId(1), Qty(base.qty), u)?;
        state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?.budget = budget;
        let hash = kernel_fixture::rest_stage_order(
            &mut state,
            &config,
            &RestingOrder {
                stage: EntryStage::Conviction,
                layer: 2,
                reservation: 2,
                qty: if dust { 90_000_000 } else { 10_000_000 },
                at: SYNTH_START + 2 * MINUTE,
                ..base
            },
        )?;
        let order = state.orders.get_mut(&hash).ok_or("native order")?;
        let bar = &bars[if case == "future" { 4 } else { 2 }];
        let arms = BTreeSet::from([FillArm::TradeThrough]);
        let outcome = evaluate_order_bar(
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
                fill_arms: &arms,
                mark: None,
                stop_line: px(97.0),
            },
            &config.policies.fees,
        )?;
        let fill = outcome.booked.ok_or("actual native fill")?;
        assert_eq!(fill.qty, Qty(if dust { 90_000_000 } else { 10_000_000 }));
        order.order = outcome.order;
        assert_ne!(order.approval_intent_hash, order.order.intent_hash());
        if dust {
            book_prior_dust_reduction(&mut state, &config, hash, &fill)?;
        }
        let original_pin = state.campaigns[&CAMPAIGN].pin.clone();
        let original_release = if released {
            Some(
                state
                    .campaigns
                    .get_mut(&CAMPAIGN)
                    .ok_or("campaign")?
                    .budget
                    .release(
                        crypto_domain::ids::ReservationId(2),
                        ReleaseReason::Cancelled,
                    )?,
            )
        } else {
            None
        };
        match case {
            "wrong-grant" => {
                state.orders.get_mut(&hash).ok_or("order")?.reservation_id =
                    crypto_domain::ids::ReservationId(1)
            }
            "cursor" => state.orders.get_mut(&hash).ok_or("order")?.consumed_fills = 1,
            "funding" => {
                state
                    .funding_settled
                    .insert(Symbol::BTC, Ts(SYNTH_START + 4 * MINUTE));
            }
            name if name == "backlog" || name.starts_with("historical-") => {
                let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
                c.protection_book = Some(crypto_shadow::protection::ProtectionBook::open(
                    CAMPAIGN,
                    Ts(SYNTH_START + MINUTE),
                    c.protection.ok_or("protection")?.realtime_stop,
                )?);
            }
            _ => {}
        }
        if newer_line {
            let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
            let next = c
                .protection
                .ok_or("protection")?
                .ratchet_realtime_stop(px(98.0), 1)?;
            c.stop_lines.push(crypto_shadow::protection::StopLineAt {
                effective_from: Ts(SYNTH_START + 4 * MINUTE),
                line: next.realtime_stop,
            });
            c.protection = Some(next);
        }
        kernel.restore_state(state, *kernel.chain(), Some(bars[3].open_time));
        let fees_before = kernel.state().campaigns[&CAMPAIGN].ledger.fees_paid();
        let cost_before = kernel.state().campaigns[&CAMPAIGN].budget.cost_spent();
        let before = kernel.state().build_summary();
        let chain = *kernel.chain();
        let step = kernel_fixture::bar_step(&bars[3])?;
        let result = kernel.step(&step.batch, &step.payloads);
        if case == "funding" {
            let rows = result?;
            let hold = &kernel.state().funding_holds[&CAMPAIGN];
            assert!(hold.reason.contains("settled funding"));
            assert_eq!(
                kernel.state().campaigns[&CAMPAIGN].ledger.fees_paid(),
                fees_before.checked_add(fill.fee)?
            );
            assert_eq!(
                kernel.state().campaigns[&CAMPAIGN].budget.cost_spent(),
                cost_before.checked_add(fill.fee)?
            );
            assert_eq!(kernel.state().orders[&hash].consumed_fills, 1);
            assert_eq!(
                kernel.state().campaigns[&CAMPAIGN].inventory(),
                Qty(base.qty + fill.qty.0)
            );
            assert_eq!(kernel.state().exits.len(), 1);
            assert_eq!(
                rows.iter()
                    .filter(|r| r.kind == K::FundingReconciliationHeld)
                    .count(),
                1
            );
            let next = kernel_fixture::bars_step(Ts(step.batch.decision_at.0 + MINUTE), &[])?;
            assert!(
                kernel
                    .step(&next.batch, &next.payloads)?
                    .iter()
                    .all(|r| r.kind != K::FundingReconciliationHeld)
            );
            assert_eq!(kernel.state().orders[&hash].consumed_fills, 1);
            continue;
        }
        if !matches!(case, "open" | "released" | "frozen" | "backlog") && !historical {
            let error = match result {
                Err(error) => error.to_string(),
                Ok(_) => return Err(format!("{case}: invalid native receipt accepted").into()),
            };
            let reason = match case {
                "wrong-grant" => "original reservation",
                "future" => "future",
                "cursor" => "cumulative layer quantity",
                _ => unreachable!(),
            };
            assert!(error.contains(reason), "{case}: {error}");
            assert_eq!(kernel.state().build_summary(), before, "{case}");
            assert_eq!(*kernel.chain(), chain, "{case}");
            continue;
        }
        let rows = result?;
        if frozen {
            assert!(rows.iter().any(|r| r.kind == K::EventQuarantined));
        }
        let c = &kernel.state().campaigns[&CAMPAIGN];
        if dust {
            assert_eq!(c.inventory(), Qty(10_000_000));
            assert_eq!(
                c.ledger
                    .layer(crypto_domain::ids::LayerId(1))
                    .ok_or("old layer")?
                    .open_qty,
                Qty(1_000_000)
            );
            assert_eq!(c.pin, original_pin);
            assert_eq!(kernel.state().exits.len(), 1);
            assert_eq!(kernel.state().exits[0].qty, c.inventory());
            let signal = rows
                .iter()
                .find(|r| r.kind == K::ProtectionTriggered)
                .ok_or("sub-step breach")?;
            assert!(signal.payload["fill_e8"].is_null(), "no invented past fill");
            assert_eq!(
                signal.payload["realtime_stop_e8"],
                px(97.0).0,
                "{case}: historical line"
            );
            assert_eq!(
                signal.payload["realtime_version"], 1,
                "{case}: historical version"
            );
            assert_eq!(
                c.protection.ok_or("protection")?.realtime_stop.px,
                px(if newer_line { 98.0 } else { 97.0 })
            );
            assert!(rows.iter().all(|r| r.kind != K::FillObserved));
            let next = kernel_fixture::bar_step(&bars[4])?;
            kernel.step(&next.batch, &next.payloads)?;
            assert_eq!(kernel.state().campaigns[&CAMPAIGN].inventory(), Qty(0));
            assert_eq!(
                kernel.state().campaigns[&CAMPAIGN].closed,
                Some(crypto_domain::campaign::ExitReason::Emergency)
            );
            continue;
        }
        if historical {
            assert_eq!(
                c.inventory(),
                fill.qty,
                "later entry must not sell at past stop price"
            );
            assert_eq!(c.pin, original_pin);
            assert_eq!(
                c.ledger
                    .layer(crypto_domain::ids::LayerId(1))
                    .ok_or("old layer")?
                    .open_qty,
                Qty(0)
            );
            assert_eq!(
                c.ledger
                    .layer(crypto_domain::ids::LayerId(2))
                    .ok_or("new layer")?
                    .open_qty,
                fill.qty
            );
            assert_eq!(c.protection.ok_or("protection")?.realtime_stop.version, 2);
            assert_eq!(
                c.protection.ok_or("protection")?.realtime_stop.px,
                px(if newer_line { 98.0 } else { 97.0 })
            );
            assert!(kernel.state().debt.debt(CAMPAIGN)?.is_none());
            assert_eq!(kernel.state().exits.len(), 1);
            assert_eq!(kernel.state().exits[0].qty, fill.qty);
            assert_eq!(
                kernel.state().exits[0].reason,
                Some(crypto_domain::campaign::ExitReason::Emergency)
            );
            let stop = rows
                .iter()
                .find(|r| r.kind == K::ProtectionTriggered)
                .ok_or("historical stop")?;
            assert_eq!(stop.payload["minute_open_us"], SYNTH_START + MINUTE);
            assert_eq!(
                stop.payload["realtime_stop_e8"],
                px(97.0).0,
                "{case}: historical line"
            );
            assert_eq!(
                stop.payload["realtime_version"], 1,
                "{case}: historical version"
            );
            let next = kernel_fixture::bar_step(&bars[4])?;
            let rows = kernel.step(&next.batch, &next.payloads)?;
            let c = &kernel.state().campaigns[&CAMPAIGN];
            assert_eq!(c.inventory(), Qty(0));
            assert_eq!(
                c.closed,
                Some(crypto_domain::campaign::ExitReason::Emergency)
            );
            c.ledger.validate_against_budget(&c.budget)?;
            assert!(rows.iter().all(|r| r.kind != K::FillObserved || r.payload["intent_hash"] != hash.to_hex()));
            continue;
        }
        assert_eq!(c.inventory(), Qty(110_000_000), "released={released}");
        assert_eq!(c.pin, original_pin);
        assert_eq!(c.ledger.fees_paid(), fees_before.checked_add(fill.fee)?);
        assert_eq!(c.budget.cost_spent(), cost_before.checked_add(fill.fee)?);
        c.ledger.validate_against_budget(&c.budget)?;
        assert!(!kernel.state().orders.contains_key(&hash));
        assert_eq!(
            rows.iter()
                .filter(|r| r.kind == K::FillObserved && r.payload["intent_hash"] == hash.to_hex())
                .count(),
            1
        );
        if let Some(original) = original_release {
            assert_eq!(
                c.budget
                    .released_reservation(crypto_domain::ids::ReservationId(2)),
                Some(&original)
            );
        }
        assert!(
            kernel.state().debt.debt(CAMPAIGN)?.is_none(),
            "case={case}, debt={:?}, protection={:?}, rows={rows:?}",
            kernel.state().debt.debt(CAMPAIGN)?,
            c.protection
        );
        let next = kernel_fixture::bar_step(&bars[4])?;
        let risk = c.budget.r_filled();
        let rows = kernel.step(&next.batch, &next.payloads)?;
        assert!(
            rows.iter()
                .all(|r| r.kind != K::FillObserved || r.payload["intent_hash"] != hash.to_hex())
        );
        let c = &kernel.state().campaigns[&CAMPAIGN];
        // D hands a terminal native suffix to mandatory protection-only reduction, including
        // an optional freeze. Cumulative original entry quantity/risk never gets booked twice.
        assert_eq!(c.inventory(), Qty(0));
        assert_eq!(
            c.ledger
                .layer(crypto_domain::ids::LayerId(2))
                .ok_or("layer")?
                .filled_qty,
            fill.qty
        );
        assert_eq!(c.budget.r_filled(), risk);
    }
    Ok(())
}

/// Restored actual native entry/exit receipts: after a 90% pro-rata reduction, the old cohort
/// is 0.01 BTC, below this fixture's 0.1 BTC instrument step; actual inventory is still 0.1.
fn book_prior_dust_reduction(
    state: &mut crypto_runtime::kernel::state::DecisionState,
    config: &crypto_runtime::kernel::KernelConfig,
    hash: crypto_domain::ids::Digest32,
    fill: &crypto_domain::shadow::ShadowFill,
) -> Fallible<()> {
    use crypto_campaign::accounting::{
        FillTarget, LedgerFill, Liquidity, ReduceCause, ReduceScope,
    };
    use crypto_domain::ids::{LayerId, ReservationId};
    use crypto_domain::shadow::{OrderIntent, OrderIntentBody};
    let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    c.ledger.record_fill(LedgerFill {
        fill,
        target: FillTarget::Increase {
            layer_id: LayerId(2),
            kind: crypto_domain::campaign::LayerKind::Build(EntryStage::Conviction),
            u_px: px(3.0),
        },
        liquidity: Liquidity::Maker,
        decision_mid: None,
    })?;
    c.budget.record_fill(ReservationId(2), fill.qty, px(3.0))?;
    c.budget.record_cost(fill.fee)?;
    state
        .debt
        .record_entry_fill(CAMPAIGN, fill.qty, fill.filled_at)?;
    let intent = OrderIntent::seal(OrderIntentBody {
        recipe: c.pin.entry_recipe.clone(),
        package: c.pin.package.clone(),
        campaign_id: CAMPAIGN,
        layer_id: LayerId(0),
        symbol: Symbol::BTC,
        side: c.side,
        qty: fill.qty,
        reduce_only: true,
        approval_id: None,
        limit_policy: None,
        created_at: fill.filled_at,
    })?;
    let exit = crypto_shadow::fills::evaluate_exit_fill(
        &intent,
        c.side,
        fill.qty,
        &TradeBar {
            open_time: fill.filled_at,
            open: px(100.0),
            high: px(100.5),
            low: px(99.5),
            close: px(100.0),
        },
        config.tick,
        config.tick,
        &config.policies.fees,
    )?;
    c.ledger.record_fill(LedgerFill {
        fill: &exit,
        target: FillTarget::Reduce {
            scope: ReduceScope::Campaign,
            cause: ReduceCause::Voluntary,
        },
        liquidity: Liquidity::Taker,
        decision_mid: None,
    })?;
    c.budget.record_cost(exit.fee)?;
    state
        .debt
        .record_reduce_fill(CAMPAIGN, exit.qty, exit.filled_at)?;
    state
        .debt
        .record_protection_ack(CAMPAIGN, c.inventory(), exit.filled_at)?;
    state.orders.get_mut(&hash).ok_or("order")?.consumed_fills = 1;
    Ok(())
}
