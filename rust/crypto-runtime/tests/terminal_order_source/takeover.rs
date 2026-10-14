//! Row D acceptance on the ordinary kernel and the original SQLite ledger.
use super::*;
use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::{CampaignId, LayerId};
use crypto_domain::symbol::Side;
use crypto_runtime::kernel::{KernelConfig, state::DecisionState};

#[path = "takeover_fixture.rs"]
mod setup;

#[test]
fn orphan_takeover_preserves_original_ownership_under_kill_swap_deactivation_and_freeze()
-> Fallible<()> {
    for case in ["kill", "swap", "deactivate", "frozen"] {
        let archived = archive_state("orphan", false)?;
        let source = &archived.source;
        let mut config = synthetic_config()?;
        let known = Ts(SYNTH_START + 6 * MINUTE);
        if case == "frozen" {
            config
                .faults
                .reducer_panics
                .insert((Symbol::BTC, Ts(known.0 + MINUTE)));
        }
        let (first, later) = fixture::partial_native_order(
            &source.body().native.restore_order(),
            &archived.state.authority,
            &config,
        )?;
        let order = source
            .body()
            .native
            .restore_order()
            .record_late_fill(first.fills()[0])?
            .record_late_fill(later)?;
        let updated = order.capture_source(known)?;
        let mut state = archived.state.clone();
        let command = setup::activation(&mut state, &config, known, case)?;
        config.package_registry = state.package_registry.clone();
        if case == "kill" {
            let mut fields = state.authority.clone().into_fields();
            fields.mode = crypto_domain::authority::KillMode::Entries;
            fields.kill_epoch += 1;
            fields.available_at = known;
            fields.tripped_at = known;
            state.authority = crypto_domain::authority::AuthorityState::try_from(fields)?;
        }
        assert!(state.restore_terminal_protection_order(source, &updated, &config, known)?);
        assert!(state.has_terminal_source_pending(Symbol::BTC));
        let bars = setup::bars()?;
        let book = synthetic_book(&bars)?;
        let mut kernel = setup::kernel(&config, &book, &bars)?;
        kernel.restore_state(state, archived.chain, Some(known));
        let path = archived.dir.path().join("ledger.sqlite3");
        kernel.replace_sink(Some(Box::new(WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })));
        let mut step = bar_step(&bars[6])?;
        if let Some(command) = command {
            setup::add_activation(&mut step, command)?;
        }
        let rows = kernel.step(&step.batch, &step.payloads)?;
        if case == "frozen" {
            assert!(rows.iter().any(|r| r.kind == K::EventQuarantined));
        }
        if case == "kill" {
            assert!(!kernel.state().authority.mode.allows_new_risk());
        }
        assert_eq!(
            rows.iter()
                .filter(|r| r.kind == K::ProtectionTakenOver)
                .count(),
            1
        );
        assert!(rows.iter().all(|r| !matches!(
            r.kind,
            K::CampaignOpened | K::CapitalReserved | K::ShadowOrderCreated
        )));
        let c = &kernel.state().campaigns[&CAMPAIGN];
        assert_eq!(c.pin, source.body().campaign.pin);
        assert_eq!(c.r0_plan, source.body().campaign.r0_plan);
        assert!(c.opened_at.is_none());
        assert_eq!(c.inventory(), Qty(8_000_000));
        assert_eq!(c.claims.len(), 1);
        assert!(
            c.claims[0].margin.0 > 0,
            "booked debt participates in shared margin"
        );
        assert_eq!(
            crypto_runtime::replay::kernel_stage::account::read_account(
                kernel.state(),
                config.policies.risk.shadow_equity_init,
                Some(px(100.0))
            )?
            .open_qty,
            c.inventory()
        );
        assert_eq!(
            c.budget.r_filled(),
            Money::notional(source.body().stage.u_px, c.inventory())
        );
        assert_eq!(
            c.budget.released_reservation(ReservationId(2)),
            Some(&source.body().reservation.first_release)
        );
        assert_eq!(
            c.protection.ok_or("stop")?.realtime_stop.px,
            order.emergency_px()
        );
        assert_eq!(kernel.state().exits.len(), 1);
        assert_eq!(kernel.state().exits[0].qty, c.inventory());
        assert!(kernel.state().exits[0].intent.body.reduce_only);
        assert_eq!(kernel.state().exits[0].intent.body.package, c.pin.package);
        c.ledger.validate_against_budget(&c.budget)?;
        if case == "swap" {
            assert_eq!(
                kernel.state().package_registry.snapshot().active[0].key.id,
                "REFERENCE_B"
            );
        }
        if case == "deactivate" {
            assert!(kernel.state().package_registry.snapshot().active.is_empty());
        }
        // Preserve the protection-only owner across a whole decision wire roundtrip.
        let limits = crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits {
            max_entries: 4096,
            max_string_bytes: 65536,
            protection: crypto_shadow::protection::ProtectionSnapshotLimits {
                max_pending_minutes: 4096,
                max_line_history: 4096,
                max_filled_versions: 4096,
            },
        };
        let cut = step.batch.decision_at;
        let snapshot = kernel.state().capture_snapshot(&config, cut, limits)?;
        let mut missing_owner = snapshot.clone();
        missing_owner.protection_takeovers.clear();
        assert!(
            DecisionState::restore_snapshot_checked(missing_owner, &config, cut, limits, None)
                .is_err()
        );
        let restored = DecisionState::restore_snapshot_checked(
            serde_json::from_slice(&serde_json::to_vec(&snapshot)?)?,
            &config,
            cut,
            limits,
            None,
        )?;
        assert_eq!(restored.build_summary(), kernel.state().build_summary());
        assert!(restored.campaigns[&CAMPAIGN].opened_at.is_none());
        kernel.restore_state(restored, *kernel.chain(), Some(cut));
        let inputs = kernel.capture_input_snapshot(cut)?;
        let bytes = serde_json::to_vec(&inputs)?;
        kernel.restore_input_snapshot_checked(
            serde_json::from_slice(&bytes)?,
            cut,
            crypto_domain::snapshot::SnapshotLimits {
                max_entries: 65536,
                max_string_bytes: 65536,
            },
        )?;
        assert_eq!(
            serde_json::to_vec(&kernel.capture_input_snapshot(cut)?)?,
            bytes
        );
        // An empty barrier cannot duplicate a pending reduction.
        let empty = bars_step(Ts(known.0 + 2 * MINUTE), &[])?;
        kernel.step(&empty.batch, &empty.payloads)?;
        assert_eq!(kernel.state().exits.len(), 1);
        let next = bar_step(&bars[8])?;
        let rows = kernel.step(&next.batch, &next.payloads)?;
        let fills: Vec<_> = rows.iter().filter(|r| r.kind == K::FillObserved).collect();
        assert_eq!(fills.len(), 1);
        assert_eq!(fills[0].payload["reduce"], true);
        assert_eq!(fills[0].payload["qty_e8"], 8_000_000);
        assert_eq!(kernel.state().campaigns[&CAMPAIGN].inventory(), Qty(0));
        assert!(kernel.state().exits.is_empty());
        let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
        assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
        assert_eq!(
            TerminalOrderSource::read_at(
                &reader,
                archived.seq,
                config.run_key,
                order.intent_hash()
            )?
            .source_id(),
            source.source_id()
        );
    }
    Ok(())
}

#[test]
fn opposite_inventory_has_one_net_exit_no_wrong_side_reduce_and_one_durable_hold() -> Fallible<()> {
    for net_intent_already_spent in [false, true] {
        opposite_inventory_case(net_intent_already_spent)?;
    }
    Ok(())
}

fn opposite_inventory_case(net_intent_already_spent: bool) -> Fallible<()> {
    let config = synthetic_config()?;
    let mut bars = setup::bars()?;
    if net_intent_already_spent {
        bars[6] = minute_bar(SYNTH_START + 6 * MINUTE, 100.0, 103.5, 96.5, 100.0)?;
    }
    let book = synthetic_book(&bars)?;
    let mut kernel = setup::kernel(&config, &book, &bars)?;
    let mut state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: 5_000_000,
            e_rt: 97.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    setup::add_campaign(
        &mut state,
        &config,
        CampaignId(17),
        Side::Short,
        Qty(3_000_000),
    )?;
    // Restore already-admitted reductions that the single net exit must supersede.
    let old_intent = |id: CampaignId| -> Fallible<crypto_domain::shadow::OrderIntent> {
        let c = &state.campaigns[&id];
        Ok(crypto_domain::shadow::OrderIntent::seal(
            crypto_domain::shadow::OrderIntentBody {
                recipe: c.pin.entry_recipe.clone(),
                package: c.pin.package.clone(),
                campaign_id: id,
                layer_id: LayerId(0),
                symbol: c.symbol,
                side: c.side,
                qty: c.inventory(),
                reduce_only: true,
                approval_id: None,
                limit_policy: None,
                created_at: Ts(SYNTH_START + 5 * MINUTE),
            },
        )?)
    };
    let old_exit = old_intent(CAMPAIGN)?;
    let old_tactical = old_intent(CampaignId(17))?;
    state.spent.record_spent(old_exit.intent_hash);
    state.spent.record_spent(old_tactical.intent_hash);
    state
        .exits
        .push(crypto_runtime::kernel::state::PendingExit {
            qty: old_exit.body.qty,
            intent: old_exit,
            campaign_id: CAMPAIGN,
            symbol: Symbol::BTC,
            reason: Some(crypto_domain::campaign::ExitReason::Emergency),
        });
    state.tactical.insert(
        CampaignId(17),
        crypto_runtime::kernel::state::TacticalOrder {
            qty: old_tactical.body.qty,
            intent: old_tactical,
            campaign_id: CampaignId(17),
            symbol: Symbol::BTC,
            limit_px: px(100.0),
            posted_at: Ts(SYNTH_START + 5 * MINUTE),
        },
    );
    if net_intent_already_spent {
        let c = &state.campaigns[&CAMPAIGN];
        let intent =
            crypto_domain::shadow::OrderIntent::seal(crypto_domain::shadow::OrderIntentBody {
                recipe: c.pin.entry_recipe.clone(),
                package: c.pin.package.clone(),
                campaign_id: CAMPAIGN,
                layer_id: LayerId(0),
                symbol: c.symbol,
                side: c.side,
                qty: Qty(2_000_000),
                reduce_only: true,
                approval_id: None,
                limit_policy: None,
                created_at: Ts(SYNTH_START + 7 * MINUTE),
            })?;
        state.spent.record_spent(intent.intent_hash);
    }
    let dir = tempfile::Builder::new()
        .prefix("crypto_i43_net_")
        .tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    // This fixture starts its ledger at the restored boundary; no invented historical fills.
    kernel.restore_state(
        state,
        crypto_runtime::chain::HashChain::genesis(&config.run_key),
        Some(Ts(SYNTH_START + 6 * MINUTE)),
    );
    kernel.replace_sink(Some(Box::new(WriterSink {
        writer: open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    })));
    let first = bar_step(&bars[6])?;
    let rows = kernel.step(&first.batch, &first.payloads)?;
    verify_accounting_boundary(&kernel, &path)?;
    let superseded_key = ("effect".into(), "OPPOSITE_NET_EXIT_SUPERSEDED".into());
    assert_eq!(
        kernel.funnel().stage_reasons().get(&superseded_key),
        Some(&2)
    );
    assert!(kernel.state().tactical.is_empty());
    assert_eq!(
        rows.iter()
            .filter(|r| r.kind == K::ProtectionNetHeld)
            .count(),
        1
    );
    assert_eq!(
        rows.iter()
            .filter(|r| r.kind == K::ProtectionNetExit)
            .count(),
        usize::from(!net_intent_already_spent)
    );
    let rows = if net_intent_already_spent {
        assert!(kernel.state().exits.is_empty());
        assert!(rows.iter().any(|r| r.kind == K::ProtectionTriggered));
        rows
    } else {
        assert!(rows.iter().all(|r| r.kind != K::ProtectionTriggered));
        assert_eq!(kernel.state().exits.len(), 1);
        assert_eq!(kernel.state().exits[0].campaign_id, CAMPAIGN);
        assert_eq!(kernel.state().exits[0].qty, Qty(2_000_000));
        assert_eq!(kernel.state().exits[0].intent.body.qty, Qty(2_000_000));
        assert!(kernel.state().exits[0].intent.body.reduce_only);
        let next = bar_step(&bars[7])?;
        kernel.step(&next.batch, &next.payloads)?
    };
    let fills: Vec<_> = rows.iter().filter(|r| r.kind == K::FillObserved).collect();
    assert_eq!(fills.len(), 1);
    assert_eq!(fills[0].payload["qty_e8"], 2_000_000);
    assert_eq!(fills[0].payload["side"], serde_json::to_value(Side::Long)?);
    assert_eq!(
        kernel.state().campaigns[&CAMPAIGN].inventory(),
        Qty(3_000_000)
    );
    assert_eq!(
        kernel.state().campaigns[&CampaignId(17)].inventory(),
        Qty(3_000_000)
    );
    let boundary = verify_accounting_boundary(&kernel, &path)?;
    assert_eq!(boundary.opposite_inventory.len(), 2);
    for held in &boundary.opposite_inventory {
        let c = &kernel.state().campaigns[&held.campaign_id];
        assert_eq!(held.inventory_e8, 3_000_000);
        assert_eq!(held.pin, c.pin);
        assert_eq!(held.open_basis_e16, c.ledger.open_basis()?.0.to_string());
        assert_eq!(held.cost_spent_e16, c.budget.cost_spent().0.to_string());
        assert_eq!(held.funding_e16, c.ledger.funding_paid()?.0.to_string());
    }
    let next = bar_step(&bars[8])?;
    assert!(
        kernel
            .step(&next.batch, &next.payloads)?
            .iter()
            .all(|r| !matches!(
                r.kind,
                K::FillObserved | K::ProtectionNetHeld | K::ProtectionNetExit
            ))
    );
    assert!(kernel.state().has_terminal_source_pending(Symbol::BTC));
    assert_eq!(
        kernel.funnel().stage_reasons().get(&superseded_key),
        Some(&2)
    );
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    assert_eq!(
        reader
            .rows_after(0)
            .collect::<Result<Vec<_>, _>>()?
            .iter()
            .filter(|r| r.kind == K::ProtectionNetHeld)
            .count(),
        1
    );
    Ok(())
}

#[test]
fn pending_source_freezes_both_sides_of_working_increases_but_preserves_protection() -> Fallible<()>
{
    for side in [Side::Long, Side::Short] {
        let config = synthetic_config()?;
        let bars = setup::bars()?;
        let book = synthetic_book(&bars)?;
        let mut kernel = setup::kernel(&config, &book, &bars)?;
        let mut state = long_campaign_state(
            &config,
            &LongCampaign {
                entry: 100.0,
                qty: 5_000_000,
                e_rt: 97.0,
                s_close: None,
                first_minute: SYNTH_START,
            },
        )?;
        let other = CampaignId(17);
        setup::add_campaign(&mut state, &config, other, side, Qty(0))?;
        let hash = setup::add_working(&mut state, &config, other, side)?;
        state.terminal_pending.insert(
            Digest32([88; 32]),
            crypto_runtime::kernel::takeover::PendingTerminalSource {
                symbol: Symbol::BTC,
                reason: "RESTORE_PENDING".into(),
            },
        );
        let original_order = state.orders[&hash].order.clone();
        let dir = tempfile::Builder::new()
            .prefix("crypto_i43_gate_")
            .tempdir()?;
        let path = dir.path().join("ledger.sqlite3");
        kernel.restore_state(
            state,
            crypto_runtime::chain::HashChain::genesis(&config.run_key),
            Some(Ts(SYNTH_START + 6 * MINUTE)),
        );
        kernel.replace_sink(Some(Box::new(WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })));
        let breach = minute_bar(SYNTH_START + 6 * MINUTE, 100.0, 101.0, 96.5, 100.0)?;
        let step = bar_step(&breach)?;
        let rows = kernel.step(&step.batch, &step.payloads)?;
        assert_eq!(kernel.state().campaigns[&CAMPAIGN].inventory(), Qty(0));
        assert_eq!(kernel.state().orders[&hash].order, original_order);
        assert!(
            rows.iter()
                .filter(|r| r.kind == K::FillObserved)
                .all(|r| r.payload["reduce"] == true)
        );
        assert!(
            kernel
                .funnel()
                .stage_reasons()
                .get(&("trigger".into(), "TERMINAL_SOURCE_PENDING".into()))
                .copied()
                .unwrap_or(0)
                > 0
        );
        let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
        assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    }
    Ok(())
}

/// The long already holds inventory; the short side of the same symbol still has a resting
/// increase (both levels were ARMED, SC-CORE 「위·아래 레벨 동시 ARMED」).
fn long_with_resting_short(
    config: &KernelConfig,
    kernel: &mut Kernel<'_>,
    stale_hold: bool,
) -> Fallible<(Option<Digest32>, tempfile::TempDir)> {
    let mut state = long_campaign_state(
        config,
        &LongCampaign {
            entry: 100.0,
            qty: 5_000_000,
            e_rt: 97.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    setup::add_campaign(&mut state, config, CampaignId(17), Side::Short, Qty(0))?;
    let hash = if stale_hold {
        // The short side is already flat (its stop or the net exit closed it); the hold remains.
        state.opposite_holds.insert(Symbol::BTC);
        assert!(state.has_terminal_source_pending(Symbol::BTC));
        None
    } else {
        // The fixture order carries no granted margin source; the short campaign (cloned from
        // the long) must not claim one either, or its removal is refused as a changed source.
        state
            .campaigns
            .get_mut(&CampaignId(17))
            .ok_or("campaign")?
            .margin_sources = None;
        Some(setup::add_working(
            &mut state,
            config,
            CampaignId(17),
            Side::Short,
        )?)
    };
    let dir = tempfile::Builder::new()
        .prefix("crypto_m1_opposite_")
        .tempdir()?;
    kernel.restore_state(
        state,
        crypto_runtime::chain::HashChain::genesis(&config.run_key),
        Some(Ts(SYNTH_START + 6 * MINUTE)),
    );
    kernel.replace_sink(Some(Box::new(WriterSink {
        writer: open_ledger_writer(&dir.path().join("ledger.sqlite3"), config.run_key)?,
        watermark: Watermark::W0,
    })));
    Ok((hash, dir))
}

/// 2026-10-14 pre-shadow review M-1: on a one-way account the first fill occupies the symbol.
/// The other side's resting increase neither fills (same minute) nor keeps working (order tick);
/// no opposite inventory, no hold, no frozen symbol.
#[test]
fn resting_increase_of_the_other_side_never_books_opposite_inventory() -> Fallible<()> {
    let config = synthetic_config()?;
    let bars = setup::bars()?;
    let book = synthetic_book(&bars)?;
    let mut kernel = setup::kernel(&config, &book, &bars)?;
    let (hash, _dir) = long_with_resting_short(&config, &mut kernel, false)?;
    let hash = hash.ok_or("working order")?;
    // High 100.5 trades through the short's 100.0 resting price.
    let step = bar_step(&bars[6])?;
    let rows = kernel.step(&step.batch, &step.payloads)?;
    assert!(
        rows.iter()
            .filter(|r| r.kind == K::FillObserved)
            .all(|r| r.payload["reduce"] == true)
    );
    let reasons = kernel.funnel().stage_reasons();
    assert_eq!(
        reasons.get(&("fill".into(), "OPPOSITE_INVENTORY_NO_FILL".into())),
        Some(&1)
    );
    assert_eq!(
        reasons.get(&(
            "fill".into(),
            "ORDER_CANCEL:Upstream(OppositeInventory)".into()
        )),
        Some(&1)
    );
    assert_eq!(
        kernel.state().orders[&hash].order.state(),
        OrderState::CancelPending
    );
    // The next bar opens at the cancel request: it cannot fill the order and closes it.
    let next = bar_step(&bars[7])?;
    let rows = kernel.step(&next.batch, &next.payloads)?;
    assert!(
        rows.iter()
            .filter(|r| r.kind == K::FillObserved)
            .all(|r| r.payload["reduce"] == true)
    );
    assert!(rows.iter().any(|r| r.kind == K::ShadowOrderCanceled));
    assert!(!kernel.state().orders.contains_key(&hash));
    // The flat short campaign leaves as an orphan once its only order is gone.
    assert!(
        kernel
            .state()
            .campaigns
            .get(&CampaignId(17))
            .is_none_or(|c| c.inventory() == Qty(0))
    );
    assert!(rows.iter().all(|r| r.kind != K::ProtectionNetHeld));
    assert!(kernel.state().opposite_holds.is_empty());
    assert!(!kernel.state().has_terminal_source_pending(Symbol::BTC));
    Ok(())
}

/// M-1: a hold lasts only while booked inventory sits on both sides. Before, it stayed for the
/// rest of the run, forced the remaining side out through the net exit and froze the symbol.
#[test]
fn opposite_hold_is_released_once_one_side_is_flat() -> Fallible<()> {
    let config = synthetic_config()?;
    let bars = setup::bars()?;
    let book = synthetic_book(&bars)?;
    let mut kernel = setup::kernel(&config, &book, &bars)?;
    let (_, _dir) = long_with_resting_short(&config, &mut kernel, true)?;
    let step = bar_step(&bars[6])?;
    let rows = kernel.step(&step.batch, &step.payloads)?;
    assert!(kernel.state().opposite_holds.is_empty());
    assert!(!kernel.state().has_terminal_source_pending(Symbol::BTC));
    assert_eq!(
        kernel
            .funnel()
            .stage_reasons()
            .get(&("effect".into(), "OPPOSITE_HOLD_RELEASED".into())),
        Some(&1)
    );
    assert!(
        rows.iter()
            .all(|r| !matches!(r.kind, K::ProtectionNetHeld | K::ProtectionNetExit))
    );
    Ok(())
}
