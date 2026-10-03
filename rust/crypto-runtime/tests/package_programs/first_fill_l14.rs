//! Actual RB card and already approved SCOUT order: first fill at the L14 close.
//! Synthetic map/trend inputs qualify this recovery boundary, not normal entry readiness.
use super::super::{Fallible, kernel_fixture};
use super::first_fill::fixture::{
    actual_card_and_fill_track_for, config, restore_stage_order, source, warm_book,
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
fn actual_first_fill_on_l14_break_fail_exits_through_the_common_thesis_path() -> Fallible<()> {
    let mut config = config()?;
    config.package_registry = registry_with_regime(
        "B",
        true,
        config.config_hash,
        None,
        Some(Expression::Fact(Fact::Always(true))),
    )?;
    let anchor = &mut config
        .injections
        .get_mut(&(Symbol::BTC, Tf::H1))
        .ok_or("injection")?
        .zones[0];
    anchor.lo = px(100.2);
    anchor.hi = px(101.0);
    let mut bars = (0..245)
        .map(|i| {
            let close = if i < 120 { 100.0 } else { 101.2 };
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
    bars[239] =
        kernel_fixture::minute_bar(SYNTH_START + 239 * MINUTE, 101.2, 101.25, 100.5, 100.5)?;
    let book = warm_book(&bars)?;
    let (card, live, events) = actual_card_and_fill_track_for(
        &config,
        &book,
        &bars[..240],
        CardKind::RB,
        Ts(SYNTH_START + 3 * HOUR),
    )?;
    let geometry = card.pinned_geometry.ok_or("actual RB geometry")?;
    assert!(card.stages.contains(&EntryStage::Scout));
    assert!(px(101.0) > card.thesis_px);
    assert!(px(100.5) > card.emergency_px);
    assert!(px(100.5) <= geometry.mid);
    assert_eq!(live.state.phase, LsmPhase::Testing);
    let actual_fail = events
        .iter()
        .find(|event| {
            event.kind == LevelEventKind::BreakFail && event.episode_id == live.state.episode_id
        })
        .ok_or("actual first-fill L14 BREAK_FAIL")?;
    assert_eq!(actual_fail.bar_ref.close_time, Ts(SYNTH_START + 4 * HOUR));
    let actual_break = events
        .iter()
        .find(|event| {
            event.kind == LevelEventKind::CloseBreak
                && event.episode_id.0.checked_add(1) == Some(actual_fail.episode_id.0)
                && event.touch_id == actual_fail.touch_id
        })
        .ok_or("actual preceding CLOSE_BREAK")?;
    let initial = crypto_scenario::thesis::create_pinned_thesis(CAMPAIGN, &card, &live)?;
    let read_bar = |event: &crypto_domain::level::LevelEvent| {
        book.read_closed(Tf::H1, event.bar_ref.open_time, event.bar_ref.close_time)
            .and_then(|bars| bars.last())
            .ok_or("actual witness bar")
    };
    let bar = read_bar(actual_fail)?;
    let break_bar = read_bar(actual_break)?;
    let native = live.state.geom.as_ref().ok_or("native L14 geometry")?;
    crypto_scenario::thesis::apply_first_fill_break_fail(
        &initial,
        &crypto_scenario::thesis::FirstFillBreakFailProof {
            event: actual_fail, close_break: actual_break, bar, break_bar,
            live_geom: native, filled_at: actual_fail.bar_ref.close_time,
        },
        &config.policies.thesis,
    ).map_err(|error| format!("actual first-fill proof refused: {error}; current={bar:?}, preceding={break_bar:?}, native={native:?}, event={actual_fail:?}, prior={actual_break:?}, pinned={initial:?}"))?;
    let mut kernel = Kernel::create(
        &config,
        vec![source(&book, bars.last().ok_or("bars")?.close_time()?)],
        None,
    )?;
    for bar in &bars[..180] {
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
        at: SYNTH_START + 3 * HOUR,
    };
    let hash = restore_stage_order(&mut state, &config, &card, "B", &order)?;
    kernel.restore_state(state, *kernel.chain(), Some(Ts(order.at)));
    let mut fills = 0;
    let mut opened = 0;
    let mut reduced = 0;
    let mut death_receipt = None;
    let mut pending_exit = None;
    for bar in &bars[180..] {
        let step = kernel_fixture::bar_step(bar)?;
        let offset = bar.close_time()?.0 - actual_fail.bar_ref.close_time.0;
        let rows = if [2 * MINUTE, 3 * MINUTE].contains(&offset) {
            // Missing Tape bars postpone the existing reduce; re-reading death must not post it twice.
            let mut fields = step.batch.into_fields();
            fields.events.clear();
            let mut barrier = fields.barrier.into_fields();
            barrier.present_mask.clear();
            fields.barrier = crypto_domain::step::BarrierClosed::try_from(barrier)?;
            let batch = crypto_domain::step::StepBatch::try_from(fields)?;
            let rows = kernel.step(&batch, &crypto_runtime::kernel::event::StepPayloads::new())?;
            assert_eq!(kernel.state().exits.len(), 1);
            assert_eq!(
                Some(kernel.state().exits[0].intent.intent_hash),
                pending_exit
            );
            assert_eq!(
                kernel.state().campaigns[&CAMPAIGN].inventory().0,
                100_000_000
            );
            rows
        } else {
            kernel.step(&step.batch, &step.payloads)?
        };
        fills += rows
            .iter()
            .filter(|r| r.kind == K::FillObserved && r.payload["intent_hash"] == hash.to_hex())
            .count();
        opened += rows.iter().filter(|r| r.kind == K::CampaignOpened).count();
        reduced += rows
            .iter()
            .filter(|r| r.kind == K::FillObserved && r.payload["reduce"] == true)
            .count();
        if bar.close_time()? == actual_fail.bar_ref.close_time {
            death_receipt = rows
                .into_iter()
                .find(|r| {
                    r.kind == K::PackageEvaluated
                        && r.payload["schema"] == "crypto.v3.package_management.v3"
                })
                .map(|r| r.payload);
            let c = &kernel.state().campaigns[&CAMPAIGN];
            assert_eq!(c.opened_at, Some(actual_fail.bar_ref.close_time));
            assert!(c.protection.is_some_and(|p| p.reduce_only));
            assert!(
                c.thesis.as_ref().ok_or("first-fill thesis")?.dead,
                "actual L14 first-fill thesis={:?}, receipt={death_receipt:?}",
                c.thesis
            );
            assert_eq!(c.mgmt.package_close_break, Some(*actual_break));
            // Existing R4 re-arms first-fill protection before R5 can submit the exit.
            assert!(kernel.state().exits.is_empty());
        }
        if bar.close_time()? == Ts(actual_fail.bar_ref.close_time.0 + MINUTE) {
            assert_eq!(kernel.state().exits.len(), 1);
            pending_exit = Some(kernel.state().exits[0].intent.intent_hash);
            assert!(
                kernel
                    .state()
                    .exits
                    .iter()
                    .any(|exit| exit.campaign_id == CAMPAIGN
                        && exit.reason == Some(ExitReason::Thesis(ThesisDeath::BreakFail))
                        && exit.intent.body.reduce_only
                        && exit.qty.0 == 100_000_000)
            );
        }
    }
    let receipt = death_receipt.ok_or("first-fill L14 receipt")?;
    assert_eq!(receipt["axes"]["hard"]["truth"], "TRUE");
    assert_eq!(receipt["permissions"]["build"], false);
    assert_eq!(
        receipt["frame"]["thesis"]["emissions"][0]["event"],
        serde_json::to_value(actual_fail)?
    );
    assert_eq!(fills, 1);
    assert_eq!(opened, 1);
    assert_eq!(reduced, 1);
    let c = &kernel.state().campaigns[&CAMPAIGN];
    assert_eq!(c.closed, Some(ExitReason::Thesis(ThesisDeath::BreakFail)));
    assert_eq!(c.inventory().0, 0);
    assert!(kernel.state().orders.is_empty());
    assert!(kernel.state().exits.is_empty());
    assert!(kernel.state().pending_fill_facts.is_empty());
    Ok(())
}
