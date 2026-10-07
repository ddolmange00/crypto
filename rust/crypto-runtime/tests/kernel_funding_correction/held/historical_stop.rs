use super::*;
use crypto_runtime::kernel::event::{MarkFact, MarkOhlc};

#[test]
fn historical_stop_books_known_inventory_or_defers_to_current_emergency_when_source_missing()
-> Fallible<()> {
    for missing_source in [false, true] {
        with_hold(|kernel, config, path, hash| {
            let tick = config.specs.get(&Symbol::BTC).ok_or("BTC spec")?.tick;
            assert!(
                tick.0 > config.tick.0,
                "venue tick differs from map geometry tick"
            );
            let original_source = kernel.state().funding_sources[&Symbol::BTC].clone();
            let mut state = kernel.state().clone();
            let c = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
            // Retaining known history does not release C's existing hold or finalize past funding.
            c.ledger = initial_state(config, false)?.campaigns[&CAMPAIGN]
                .ledger
                .clone();
            c.ledger.record_funding_source(&original_source)?;
            let native = state.orders[&hash].order.fills()[0];
            c.ledger.record_fill(LedgerFill {
                fill: &native,
                target: FillTarget::Increase {
                    layer_id: LayerId(2),
                    kind: LayerKind::Build(EntryStage::Conviction),
                    u_px: px(3.0),
                },
                liquidity: Liquidity::Maker,
                decision_mid: None,
            })?;
            let original_entries = c.ledger.funding_entries().to_vec();
            c.protection_book = Some(ProtectionBook::open(
                CAMPAIGN,
                Ts(SYNTH_START + MINUTE),
                c.protection.ok_or("protection")?.realtime_stop,
            )?);
            if missing_source {
                state.funding_history = Default::default();
            }
            // Isolate a late stop receipt before any current exit is admitted.
            state.exits.clear();
            kernel.restore_state(state, *kernel.chain(), Some(HOLD_AT));
            let mut next = step(
                Ts(HOLD_AT.0 + MINUTE),
                &[symbol_bar(Symbol::BTC, 7, 99.5)?],
                Some((1, OperatorCommandKind::KillEntries)),
            )?;
            // A late official mark does not re-close an already processed trade-bar boundary.
            let payload = EventPayload::Mark(MarkFact {
                open_time: Ts(SYNTH_START + MINUTE),
                ws: None,
                sampled: None,
                official: Some((
                    MarkOhlc {
                        open: px(100.0),
                        high: px(100.5),
                        low: px(96.5),
                        close: px(100.0),
                    },
                    next.batch.decision_at,
                )),
                last: None,
            });
            let envelope = build_envelope(
                EnvelopeFacts {
                    venue: Venue::BinanceUm,
                    symbol: Some(Symbol::BTC),
                    source_event_time: Some(Ts(SYNTH_START + 2 * MINUTE)),
                    available_at: next.batch.decision_at,
                    ingest_seq: Some(2),
                    provenance: Provenance::ADirect,
                },
                &payload,
            )?;
            next.payloads.insert(envelope.event_id, payload);
            let mut batch = next.batch.into_fields();
            batch.events.push(envelope);
            next.batch = StepBatch::try_from(batch)?;
            let rows = kernel.step(&next.batch, &next.payloads)?;
            assert_eq!(kernel.state().authority.mode, KillMode::Entries);
            assert!(
                rows.iter()
                    .all(|r| !matches!(r.kind, K::FundingCorrected | K::FundingReconciliationHeld))
            );
            if !missing_source {
                let fill = rows
                    .iter()
                    .find(|r| {
                        r.kind == K::FillObserved
                            && r.payload["campaign_id"] == encode_u64_id(CAMPAIGN.0)
                    })
                    .ok_or("known historical stop")?;
                assert_eq!(fill.payload["reduce"], true);
                assert_eq!(fill.payload["filled_at_us"], SYNTH_START + 2 * MINUTE);
                assert_eq!(fill.payload["qty_e8"], base_order().qty);
                let fill_px = fill.payload["px_e8"]
                    .as_i64()
                    .ok_or("historical stop price")?;
                assert_eq!(
                    fill_px % tick.0,
                    0,
                    "historical protection fills on venue grid"
                );
                assert_eq!(kernel.state().campaigns[&CAMPAIGN].inventory(), native.qty);
                assert_eq!(
                    kernel.state().campaigns[&CAMPAIGN].ledger.funding_entries(),
                    original_entries
                );
                assert!(
                    kernel.state().campaigns[&CAMPAIGN]
                        .ledger
                        .funding_corrections()
                        .is_empty()
                );
                assert_eq!(kernel.state().orders[&hash].consumed_fills, 1);
                return verify_ledger(kernel, path);
            }
            assert!(rows.iter().all(|r| r.kind != K::FillObserved));
            assert_eq!(
                kernel.state().campaigns[&CAMPAIGN].inventory(),
                Qty(base_order().qty + native.qty.0)
            );
            let exit = kernel
                .state()
                .exits
                .iter()
                .find(|exit| exit.campaign_id == CAMPAIGN)
                .ok_or("current emergency reduce")?;
            assert!(exit.intent.body.reduce_only);
            assert_eq!(exit.qty, Qty(base_order().qty + native.qty.0));
            let admitted_at = exit.intent.body.created_at;
            assert_eq!(admitted_at, next.batch.decision_at);
            let fill_bar = symbol_bar(Symbol::BTC, 8, 99.5)?;
            assert_eq!(fill_bar.open_time, admitted_at);
            let current = step(
                Ts(HOLD_AT.0 + 2 * MINUTE),
                std::slice::from_ref(&fill_bar),
                None,
            )?;
            let rows = kernel.step(&current.batch, &current.payloads)?;
            assert!(rows.iter().all(|r| r.kind != K::FundingCorrected));
            let fill = rows
                .iter()
                .find(|r| {
                    r.kind == K::FillObserved
                        && r.payload["campaign_id"] == encode_u64_id(CAMPAIGN.0)
                })
                .ok_or("known current reduce")?;
            assert_eq!(fill.payload["reduce"], true);
            // protection::apply_exit_fills admits only bar.open >= intent.created_at;
            // shadow::evaluate_exit_fill uses that next bar's open, not the reporting close.
            assert_eq!(fill.payload["filled_at_us"], fill_bar.open_time.0);
            assert!(fill_bar.open_time < current.batch.decision_at);
            // This short fixture has no ATR yet: the existing slip policy uses one venue tick.
            assert_eq!(fill.payload["px_e8"], fill_bar.open.0 - tick.0);
            let fill_px = fill.payload["px_e8"].as_i64().ok_or("current exit price")?;
            assert_eq!(fill_px % tick.0, 0, "current reduce fills on venue grid");
            assert_eq!(fill.payload["qty_e8"], base_order().qty + native.qty.0);
            assert_eq!(kernel.state().campaigns[&CAMPAIGN].inventory(), Qty(0));
            assert_eq!(
                kernel.state().campaigns[&CAMPAIGN].ledger.funding_entries(),
                original_entries
            );
            assert_eq!(kernel.state().orders[&hash].consumed_fills, 1);
            assert!(
                kernel.state().campaigns[&CAMPAIGN]
                    .ledger
                    .funding_corrections()
                    .is_empty()
            );
            verify_ledger(kernel, path)
        })?;
    }
    Ok(())
}
