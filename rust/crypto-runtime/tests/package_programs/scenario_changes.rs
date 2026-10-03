//! Actual native map/LSM/book and restored approved order -> request -> revision -> campaign.
//! Injected map/trend and recovered order; not normal-history first-entry acceptance.
use super::super::{Fallible, kernel_fixture};
use super::first_fill::fixture::{
    actual_card_track_and_target, bars, config, restore_order, source, warm_book,
};
use super::management::registry_with_recipe_change;
use crypto_domain::ids::{LevelId, Revision};
use crypto_domain::level::Grade;
use crypto_domain::num::Ts;
use crypto_domain::scenario::{CardKind, RevisionCause};
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_domain::trend::{Alignment, Direction, MapBias, MapBiasSource};
use crypto_runtime::dump::lsm::InjectedZone;
use crypto_runtime::kernel::Kernel;
use kernel_fixture::{CAMPAIGN, HOUR, MINUTE, SYNTH_START, px};

mod ledger;

struct RevisionFixture {
    config: crypto_runtime::kernel::KernelConfig,
    bars: Vec<crypto_domain::bar::Bar>,
    book: crypto_runtime::dump::book::BarBook,
    card: crypto_domain::scenario::ScenarioCard,
    target: Option<crypto_runtime::kernel::state::TargetPin>,
}

#[test]
fn actual_promote_and_replan_requests_update_management_revision_and_p2_with_original_entry_pin_intact()
-> Fallible<()> {
    for (has_second_target, promote) in [(false, false), (true, false), (true, true)] {
        let RevisionFixture {
            config,
            bars,
            book,
            card,
            target,
        } = build_revision_fixture(has_second_target, promote)?;
        let mut kernel = Kernel::create(
            &config,
            vec![source(&book, bars.last().ok_or("bars")?.close_time()?)],
            None,
        )?;
        for bar in &bars[..120] {
            let step = kernel_fixture::bar_step(bar)?;
            kernel.step(&step.batch, &step.payloads)?;
        }
        let mut state = kernel.state().clone();
        restore_order(&mut state, &config, &card)?;
        state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?.target =
            Some(target.ok_or("actual approved target pin")?);
        let original = state.campaigns[&CAMPAIGN].clone();
        kernel.restore_state(state, *kernel.chain(), Some(Ts(SYNTH_START + 2 * HOUR)));
        let mut accepted = Vec::new();
        let mut receipts = Vec::new();
        let mut refusals = Vec::new();
        let mut trace = Vec::new();
        let mut cancel_basis = None;
        let mut cancel_rows = Vec::new();
        let mut cancel_pending_seen = false;
        for bar in &bars[120..] {
            if has_second_target && bar.open_time == Ts(SYNTH_START + 359 * MINUTE) {
                let mut state = kernel.state().clone();
                let basis = restore_conviction_before_revision(&mut state, &config, promote)?;
                kernel.restore_state(state, *kernel.chain(), Some(bar.open_time));
                cancel_basis = Some(basis);
            }
            let step = kernel_fixture::bar_step(bar)?;
            let rows = kernel.step(&step.batch, &step.payloads)?;
            if let Some((hash, reservation, inventory, filled_risk)) = cancel_basis {
                let c = &kernel.state().campaigns[&CAMPAIGN];
                if bar.close_time()? == Ts(SYNTH_START + 6 * HOUR) {
                    let order = kernel.state().orders.get(&hash).ok_or("cancel pending")?;
                    assert!(order.pending_cancel);
                    assert_eq!(
                        order.order.state(),
                        crypto_domain::shadow::OrderState::CancelPending
                    );
                    assert_eq!(
                        order.order.closing().ok_or("cancel request")?.requested_at,
                        bar.close_time()?
                    );
                    assert_eq!(order.order.booked(), reservation.filled_qty);
                    assert_eq!(order.order.target(), crypto_domain::num::Qty(10_000_000));
                    assert_eq!(order.order.intent().body.package, original.pin.package);
                    assert_eq!(
                        c.budget
                            .open_reservations()
                            .find(|r| r.reservation_id == reservation.reservation_id),
                        Some(&reservation)
                    );
                    assert_eq!(c.inventory(), inventory);
                    assert_eq!(c.budget.r_filled(), filled_risk);
                    assert!(kernel.state().debt.debt(CAMPAIGN)?.is_none());
                    cancel_pending_seen = true;
                } else if bar.close_time()? == Ts(SYNTH_START + 6 * HOUR + MINUTE) {
                    assert!(!kernel.state().orders.contains_key(&hash));
                    assert!(
                        c.budget
                            .open_reservations()
                            .all(|r| r.reservation_id != reservation.reservation_id)
                    );
                    assert_eq!(
                        c.budget
                            .stage_status(crypto_domain::scenario::EntryStage::Conviction),
                        Some(crypto_campaign::reservation::StageStatus::Closed(
                            if promote {
                                crypto_campaign::reservation::ReleaseReason::Completed
                            } else {
                                crypto_campaign::reservation::ReleaseReason::Cancelled
                            }
                        ))
                    );
                    assert_eq!(c.inventory(), inventory);
                    assert_eq!(c.budget.r_filled(), filled_risk);
                    assert!(kernel.state().debt.debt(CAMPAIGN)?.is_none());
                }
            }
            for row in rows {
                assert!(
                    row.kind != K::FillObserved
                        || cancel_basis.is_none_or(
                            |(hash, _, _, _)| row.payload["intent_hash"] != hash.to_hex()
                        ),
                    "the already booked partial fill is not booked again after restore/cancel"
                );
                if row.kind == K::ShadowOrderCanceled
                    && cancel_basis
                        .is_some_and(|(hash, _, _, _)| row.payload["intent_hash"] == hash.to_hex())
                {
                    cancel_rows.push(row.clone());
                }
                if matches!(
                    row.kind,
                    K::FillObserved
                        | K::CampaignOpened
                        | K::CampaignClosed
                        | K::ManageIntent
                        | K::ShadowOrderCanceled
                        | K::ProtectionTriggered
                ) {
                    trace.push(serde_json::json!({
                        "at": bar.close_time()?.0 - SYNTH_START,
                        "kind": row.kind,
                        "rule": row.payload.get("rule"),
                        "actions": row.payload.get("actions"),
                        "reason": row.payload.get("reason"),
                        "qty": row.payload.get("qty_e8"),
                        "schema": row.payload.get("schema"),
                    }));
                }
                if matches!(row.kind, K::ScenarioRevised | K::ScenarioPromoted)
                    && row.payload["cause"].get("CHANGE_REQUEST").is_some()
                {
                    accepted.push(row);
                } else if row.kind == K::ManageIntent {
                    if row.payload.get("scenario_change_request").is_some() {
                        receipts.push(row.clone());
                    }
                    if row.payload.get("scenario_change_refusal").is_some() {
                        refusals.push(row.payload.clone());
                    }
                }
            }
        }
        if !has_second_target {
            assert!(
                accepted.is_empty(),
                "missing BLUE_SKY leg never synthesizes a target"
            );
            assert!(
                !receipts.is_empty(),
                "actual ACCEPT must reach the request pass"
            );
            assert!(refusals.iter().any(|r| {
                r["scenario_change_refusal"]
                    .as_str()
                    .is_some_and(|s| s.contains("BLUE_SKY needs the last confirmed sTF leg"))
            }));
            let c = &kernel.state().campaigns[&CAMPAIGN];
            assert_eq!(c.pin, original.pin);
            assert_eq!(c.target, original.target);
            assert!(
                c.protection
                    .is_some_and(|p| p.close_stop.is_some_and(|s| s.px > px(103.0)))
            );
            assert!(c.mgmt.scenario_change_refusal.is_some());
            continue;
        }
        assert!(
            !accepted.is_empty(),
            "actual REPLAN must reach the writer; receipts={receipts:?} refusals={refusals:?} trace={trace:?} inventory={:?} closed={:?} target={:?}",
            kernel.state().campaigns[&CAMPAIGN].inventory(),
            kernel.state().campaigns[&CAMPAIGN].closed,
            kernel.state().campaigns[&CAMPAIGN].target,
        );
        let c = &kernel.state().campaigns[&CAMPAIGN];
        assert_eq!(
            accepted.len(),
            1,
            "one ACCEPT answers in one management revision"
        );
        assert_eq!(c.pin, original.pin);
        assert_eq!(c.r0_plan, original.r0_plan);
        assert_eq!(
            serde_json::to_value(c.geometry)?,
            serde_json::to_value(original.geometry)?
        );
        assert_eq!(
            (c.card.thesis_px, c.card.emergency_px),
            (card.thesis_px, card.emergency_px)
        );
        assert!(c.current_management_scenario_revision > c.pin.card_revision);
        assert_eq!(c.target.ok_or("new target")?.view_id.level_id.0, 13);
        assert!(
            cancel_pending_seen,
            "actual revision must request cancellation without early reservation release"
        );
        assert_eq!(
            cancel_rows.len(),
            1,
            "terminal cancellation is recorded exactly once"
        );
        assert_eq!(
            cancel_rows[0].payload["booked_e8"],
            if promote { 4_000_000 } else { 0 }
        );
        assert_eq!(c.mgmt.promotions.len(), usize::from(promote));
        if promote {
            assert_eq!(c.mgmt.alignment, Some(Alignment::With));
            assert!(accepted.iter().any(|r| r.kind == K::ScenarioPromoted));
            let request = &receipts[0].payload["scenario_change_request"];
            assert_eq!(request["action"], "PROMOTE");
            assert_eq!(
                request["requested_policy_delta"]["target_view"]["level_id"],
                crypto_domain::ids::encode_u64_id(13)
            );
            let floor: crypto_domain::num::Px = serde_json::from_value(
                request["requested_policy_delta"]["close_stop_floor"].clone(),
            )?;
            assert!(
                c.protection
                    .is_some_and(|p| p.close_stop.is_some_and(|s| s.px >= floor))
            );
        }
        let answered = receipts
            .iter()
            .filter_map(|r| r.payload.get("scenario_change_revision"))
            .cloned()
            .map(serde_json::from_value::<Revision>)
            .collect::<Result<Vec<_>, _>>()?;
        for revision in &accepted {
            assert_eq!(
                revision.payload["to"].as_u64().ok_or("to")?,
                revision.payload["from"].as_u64().ok_or("from")? + 1
            );
            let cause: RevisionCause = serde_json::from_value(revision.payload["cause"].clone())?;
            assert!(
                matches!(cause,RevisionCause::ChangeRequest{campaign_id,..} if campaign_id == CAMPAIGN)
            );
            assert!(answered.contains(&Revision(
                revision.payload["to"].as_u64().ok_or("revision to")?
            )));
        }
        let temp = tempfile::Builder::new()
            .prefix("crypto_i43_revision_")
            .tempdir()?;
        let path = temp.path().join("ledger.sqlite3");
        let mut writer = kernel_fixture::open_ledger_writer(&path, config.run_key)?;
        let row = &accepted[0];
        writer.append(
            &[row.to_record(), cancel_rows[0].to_record()],
            crypto_store::ledger::Watermark::W1,
        )?;
        drop(writer);
        let reader = crypto_store::ledger::LedgerReader::open(
            &path,
            &crypto_store::ledger::LedgerPolicy::default(),
        )?;
        reader.verify()?;
        let saved = reader.rows_after(0).next().ok_or("saved revision")??;
        assert_eq!(
            crypto_store::ledger::lane_of(saved.kind),
            crypto_store::ledger::LedgerLane::P2
        );
        assert_eq!(
            serde_json::from_str::<serde_json::Value>(&saved.payload)?,
            row.payload
        );
        let saved_cancel = reader
            .rows_after(saved.seq)
            .next()
            .ok_or("saved cancel")??;
        assert_eq!(
            crypto_store::ledger::lane_of(saved_cancel.kind),
            crypto_store::ledger::LedgerLane::P1
        );
        assert_eq!(
            serde_json::from_str::<serde_json::Value>(&saved_cancel.payload)?,
            cancel_rows[0].payload
        );
    }
    Ok(())
}

/// Restored approved order; the PROMOTE case also restores a booked partial fill and its
/// accounting/coverage. This verifies runtime cancellation of recovered partial inventory,
/// not a newly delivered post-terminal fill or normal-history entry approval.
fn restore_conviction_before_revision(
    state: &mut crypto_runtime::kernel::state::DecisionState,
    config: &crypto_runtime::kernel::KernelConfig,
    partial: bool,
) -> Fallible<(
    crypto_domain::ids::Digest32,
    crypto_campaign::reservation::Reservation,
    crypto_domain::num::Qty,
    crypto_domain::num::Money,
)> {
    use crypto_campaign::accounting::{FillTarget, LedgerFill, Liquidity};
    use crypto_domain::num::{Dur, Qty};
    use crypto_domain::scenario::EntryStage;
    use crypto_domain::shadow::{FillArm, ShadowFill, ShadowFillFields};
    let emergency = state.campaigns[&CAMPAIGN].card.emergency_px.0 as f64 / 100_000_000.0;
    let hash = kernel_fixture::rest_stage_order(
        state,
        config,
        &kernel_fixture::RestingOrder {
            stage: EntryStage::Conviction,
            layer: 2,
            reservation: 2,
            limit: 105.8,
            emergency,
            qty: 10_000_000,
            at: SYNTH_START + 358 * MINUTE,
        },
    )?;
    if partial {
        let order = state.orders.get_mut(&hash).ok_or("restored order")?;
        let fill = ShadowFill::try_from(ShadowFillFields {
            intent_hash: hash,
            qty: Qty(4_000_000),
            px: px(105.8),
            fee: crypto_shadow::costs::compute_fill_fee(
                px(105.8),
                Qty(4_000_000),
                crypto_shadow::costs::Liquidity::Maker,
                &config.policies.fees,
            )?,
            arm: FillArm::TradeThrough,
            filled_at: order.posted_at.checked_add(Dur::MINUTE)?,
            late: false,
        })?;
        order.order = order.order.record_late_fill(fill)?;
        order.consumed_fills = order.order.fills().len();
        let c = state
            .campaigns
            .get_mut(&CAMPAIGN)
            .ok_or("restored campaign")?;
        c.ledger.record_fill(LedgerFill {
            fill: &fill,
            target: FillTarget::Increase {
                layer_id: order.layer_id,
                kind: order.kind,
                u_px: order.u_px,
            },
            liquidity: Liquidity::Maker,
            decision_mid: None,
        })?;
        c.budget
            .record_fill(order.reservation_id, fill.qty, order.u_px)?;
        c.budget.record_cost(fill.fee)?;
        c.stages_filled.insert(EntryStage::Conviction);
        state
            .debt
            .record_entry_fill(CAMPAIGN, fill.qty, fill.filled_at)?;
        state
            .debt
            .record_protection_ack(CAMPAIGN, c.inventory(), fill.filled_at)?;
    }
    let c = &state.campaigns[&CAMPAIGN];
    let reservation = *c
        .budget
        .open_reservations()
        .find(|r| r.layer_id == crypto_domain::ids::LayerId(2))
        .ok_or("restored reservation")?;
    Ok((hash, reservation, c.inventory(), c.budget.r_filled()))
}

/// Shared native input for management revision, cancellation and durable-writer failure.
fn build_revision_fixture(has_second_target: bool, promote: bool) -> Fallible<RevisionFixture> {
    let mut config = config()?;
    if promote {
        // A distinct technical fixture explicitly permits NEUTRAL entries; the sealed
        // reference A and its WITH-only recipe remain unchanged.
        config.package_registry = registry_with_recipe_change(
            "A",
            true,
            config.config_hash,
            None,
            Some(crypto_scenario::bundle::expression::Expression::Fact(
                crypto_scenario::bundle::expression::Fact::Always(true),
            )),
            |recipe| {
                recipe.version = "1.0.1".into();
                recipe.scope.alignments.insert(Alignment::Neutral);
            },
        )?;
        let trend = config
            .injections
            .get_mut(&(crypto_domain::symbol::Symbol::BTC, Tf::H1))
            .and_then(|i| i.trend.as_mut())
            .ok_or("entry trend")?;
        trend.direction = Direction::Range;
        trend.map_bias = MapBias::Neutral;
        trend.map_bias_source = MapBiasSource::Range;
        trend.flow = Direction::Range;
    }
    if has_second_target {
        config
            .injections
            .get_mut(&(crypto_domain::symbol::Symbol::BTC, Tf::H1))
            .ok_or("map injection")?
            .zones
            .push(InjectedZone {
                level_id: LevelId(14),
                lo: px(112.0),
                hi: px(113.0),
                grade: Grade::Major,
                blocking: true,
            });
    }
    let mut bars = bars(178)?;
    if promote {
        // A real post-APPROACH trade exceeds the provisional origin before approval;
        // the common target producer must then use the blocking map target.
        bars[80] =
            kernel_fixture::minute_bar(SYNTH_START + 80 * MINUTE, 100.0, 102.0, 99.95, 100.0)?;
    }
    for i in 181..480 {
        let price = if i < 240 { 100.0 } else { 106.0 };
        bars.push(kernel_fixture::minute_bar(
            SYNTH_START + i * MINUTE,
            price,
            price + 0.05,
            price - 0.05,
            price,
        )?);
    }
    let book = if promote {
        warm_uptrend_book(&bars)?
    } else {
        warm_book(&bars)?
    };
    let (card, _, _, target) = actual_card_track_and_target(
        &config,
        &book,
        &bars[..=178],
        CardKind::SB,
        Ts(SYNTH_START + 2 * HOUR),
    )?;
    assert_eq!(
        card.alignment,
        if promote {
            Alignment::Neutral
        } else {
            Alignment::With
        }
    );
    Ok(RevisionFixture {
        config,
        bars,
        book,
        card,
        target,
    })
}

/// Rising, cyclic native history supplies confirmed D1/H4 structure, not a trend answer.
fn warm_uptrend_book(
    bars: &[crypto_domain::bar::Bar],
) -> Fallible<crypto_runtime::dump::book::BarBook> {
    let history = (-366 * 24 * 60..0)
        .map(|i| {
            let day = i as f64 / (24.0 * 60.0);
            let price = 100.0 + 0.1 * day + (day * std::f64::consts::TAU / 14.0).sin();
            kernel_fixture::minute_bar(
                SYNTH_START + i * MINUTE,
                price,
                price + 0.1,
                price - 0.1,
                price,
            )
        })
        .collect::<Fallible<Vec<_>>>()?;
    kernel_fixture::synthetic_book(&history.iter().chain(bars).cloned().collect::<Vec<_>>())
}
