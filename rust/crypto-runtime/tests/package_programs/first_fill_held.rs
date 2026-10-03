//! Actual RB SCOUT first fill at the L06 HELD close, through common protection/thesis exit.
//! Synthetic history/map/trend and a recovered order do not certify normal entry readiness.
use super::super::{Fallible, kernel_fixture};
use super::first_fill::fixture::{
    actual_card_and_fill_track_for, config, restore_stage_order, source, warm_book_with_range,
};
use super::management::registry_with_regime;
use crypto_domain::campaign::{ExitReason, ThesisDeath};
use crypto_domain::level::{LevelEventKind, LsmPhase};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{CardKind, EntryStage};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::Kernel;
use crypto_scenario::bundle::expression::{Expression, Fact};
use kernel_fixture::{CAMPAIGN, HOUR, MINUTE, SYNTH_START, px};

#[test]
fn actual_first_fill_on_held_exits_once_with_actual_touch_lineage() -> Fallible<()> {
    let mut config = config()?;
    config.package_registry = registry_with_regime(
        "B",
        true,
        config.config_hash,
        None,
        Some(Expression::Fact(Fact::Always(true))),
    )?;
    let zone = &mut config
        .injections
        .get_mut(&(Symbol::BTC, Tf::H1))
        .ok_or("zone")?
        .zones[0];
    zone.lo = px(100.2);
    zone.hi = px(101.0);
    // The wider warm-history ATR must still satisfy B's unchanged package room floor.
    let zones = &mut config
        .injections
        .get_mut(&(Symbol::BTC, Tf::H1))
        .ok_or("zones")?
        .zones;
    zones[1].lo = px(108.0);
    zones[1].hi = px(109.0);
    zones[2].lo = px(112.0);
    zones[2].hi = px(113.0);
    let mut bars = (0..184)
        .map(|i| {
            let close = if i <= 60 {
                100.0
            } else if i < 120 {
                100.7
            } else {
                101.2
            };
            kernel_fixture::minute_bar(
                SYNTH_START + i * MINUTE,
                close,
                close + 0.05,
                close - 0.05,
                close,
            )
        })
        .collect::<Fallible<Vec<_>>>()?;
    bars[60] = kernel_fixture::minute_bar(SYNTH_START + HOUR, 100.0, 100.3, 99.95, 100.0)?;
    let card_at = Ts(SYNTH_START + 2 * HOUR);
    let card = {
        let book = warm_book_with_range(&bars, 100.8, 99.2)?;
        actual_card_and_fill_track_for(&config, &book, &bars[..120], CardKind::RB, card_at)?.0
    };
    let geometry = card.pinned_geometry.ok_or("geometry")?;
    assert!(card.stages.contains(&EntryStage::Scout));
    assert!(
        card.emergency_px < geometry.lo,
        "no HELD witness above emergency: {card:?}"
    );
    let held_close = (card.emergency_px.0 + geometry.lo.0) as f64 / 200_000_000.0;
    bars[179] = kernel_fixture::minute_bar(
        SYNTH_START + 179 * MINUTE,
        101.2,
        101.25,
        held_close,
        held_close,
    )?;
    let book = warm_book_with_range(&bars, 100.8, 99.2)?;
    let (_, live, events) =
        actual_card_and_fill_track_for(&config, &book, &bars[..180], CardKind::RB, card_at)?;
    assert_eq!(live.state.phase, LsmPhase::Held);
    let held = events
        .iter()
        .find(|e| {
            e.kind == LevelEventKind::LevelHeld
                && e.bar_ref.close_time == Ts(SYNTH_START + 3 * HOUR)
        })
        .ok_or("actual HELD")?;
    let touch = events
        .iter()
        .find(|e| {
            e.kind == LevelEventKind::Touch
                && e.episode_id == held.episode_id
                && e.touch_id == held.touch_id
        })
        .ok_or("actual TOUCH")?;
    assert!(touch.available_at < held.available_at);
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
    let order = kernel_fixture::RestingOrder {
        stage: EntryStage::Scout,
        layer: 1,
        reservation: 1,
        limit: 101.0,
        emergency: card.emergency_px.0 as f64 / 100_000_000.0,
        qty: 100_000_000,
        at: card_at.0,
    };
    assert!(px(order.limit) > card.thesis_px);
    let hash = restore_stage_order(&mut state, &config, &card, "B", &order)?;
    kernel.restore_state(state, *kernel.chain(), Some(card_at));
    let (mut fills, mut opened, mut reduced) = (0, 0, 0);
    let mut receipt = None;
    for bar in &bars[120..] {
        let step = kernel_fixture::bar_step(bar)?;
        let rows = kernel.step(&step.batch, &step.payloads)?;
        fills += rows
            .iter()
            .filter(|r| r.kind == K::FillObserved && r.payload["intent_hash"] == hash.to_hex())
            .count();
        opened += rows.iter().filter(|r| r.kind == K::CampaignOpened).count();
        reduced += rows
            .iter()
            .filter(|r| r.kind == K::FillObserved && r.payload["reduce"] == true)
            .count();
        if bar.close_time()? == held.bar_ref.close_time {
            receipt = rows
                .into_iter()
                .find(|r| {
                    r.kind == K::PackageEvaluated
                        && r.payload["schema"] == "crypto.v3.package_management.v3"
                })
                .map(|r| r.payload);
            let c = &kernel.state().campaigns[&CAMPAIGN];
            assert_eq!(c.opened_at, Some(held.bar_ref.close_time));
            assert_eq!(c.inventory().0, 100_000_000);
            assert_eq!(c.card.pin.package, card.pin.package);
            assert!(c.protection.is_some_and(|p| p.reduce_only));
            assert!(
                c.thesis.as_ref().ok_or("thesis")?.dead,
                "same-close HELD missed: thesis={:?} receipt={receipt:?}",
                c.thesis
            );
            assert_eq!(c.mgmt.package_pinned_touch, Some(*touch));
            assert!(kernel.state().exits.is_empty());
        }
        if bar.close_time()? == Ts(held.bar_ref.close_time.0 + MINUTE) {
            assert_eq!(kernel.state().exits.len(), 1);
            let exit = &kernel.state().exits[0];
            assert_eq!(exit.reason, Some(ExitReason::Thesis(ThesisDeath::PairHeld)));
            assert!(exit.intent.body.reduce_only);
            assert_eq!(exit.qty.0, 100_000_000);
        }
    }
    let receipt = receipt.ok_or("HELD management receipt")?;
    assert_eq!(receipt["axes"]["hard"]["truth"], "TRUE");
    assert_eq!(receipt["permissions"]["build"], false);
    assert_eq!(
        receipt["frame"]["thesis"]["emissions"][0]["event"],
        serde_json::to_value(held)?
    );
    assert_eq!((fills, opened, reduced), (1, 1, 1));
    let c = &kernel.state().campaigns[&CAMPAIGN];
    assert_eq!(c.closed, Some(ExitReason::Thesis(ThesisDeath::PairHeld)));
    assert_eq!(c.inventory().0, 0);
    assert!(kernel.state().orders.is_empty());
    assert!(kernel.state().exits.is_empty());
    assert!(kernel.state().pending_fill_facts.is_empty());
    Ok(())
}
