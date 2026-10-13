//! Getter-only observations distinguish native pending/resting orders without changing owners.
mod kernel_fixture;

use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::{ApprovalId, CampaignId, Digest32, LayerId, ReservationId};
use crypto_domain::num::{E8, Px, Qty, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{FillArm, OrderIntent, OrderIntentBody, OrderState};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::trigger::LimitPolicy;
use crypto_runtime::kernel::order_report::{MAX_ORDER_REPORT_BYTES, MAX_ORDER_REPORT_ROWS};
use crypto_runtime::kernel::state::StageOrder;
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource};
use crypto_runtime::replay::context::ContextSeries;
use crypto_shadow::limit_policy::{LimitAction, LimitTick, QuoteBasis, WorkingOrder};
use kernel_fixture::*;

#[test]
fn native_order_report_reads_pending_and_resting_inputs_without_advancing_or_copying_fills()
-> Fallible<()> {
    let config = synthetic_config()?;
    let bars = vec![
        minute_bar(SYNTH_START, 100.0, 100.5, 99.5, 100.0)?,
        minute_bar(SYNTH_START + MINUTE, 900.0, 900.5, 899.5, 900.0)?,
    ];
    let book = synthetic_book(&bars)?;
    let context = ContextSeries::default();
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: bars[1].close_time()?,
            context: &context,
        }],
        None,
    )?;
    let step = bar_step(&bars[0])?;
    kernel.step(&step.batch, &step.payloads)?;
    let at = bars[0].close_time()?;
    let mut state = kernel.state().clone();
    state.authority = clear_authority(at)?;
    let pending = native_order(&config, 1, at, 100.0)?;
    let resting = native_order(&config, 2, at, 99.0)?;
    let pending_hash = pending.order.intent_hash().to_hex();
    let resting_hash = resting.order.intent_hash().to_hex();
    state.orders.insert(pending.order.intent_hash(), pending);
    state.orders.insert(resting.order.intent_hash(), resting);
    kernel.restore_state(state, *kernel.chain(), Some(at));
    let head = *kernel.chain();
    let before = kernel.state().build_summary();
    let report = kernel.read_order_report()?;
    assert_eq!(report.total_orders, 2);
    assert_eq!(report.truncated_orders, 0);
    let pending = report
        .rows
        .iter()
        .find(|row| row.intent_hash == pending_hash)
        .ok_or("pending")?;
    assert_eq!(pending.state, OrderState::SubmitPending);
    assert_eq!(pending.resting_px_e8, None);
    assert_eq!(pending.created_at_us, at.0);
    assert_eq!(pending.time_box_end_us, at.0 + HOUR);
    assert_eq!(pending.price_bound_e8, px(100.0).0.to_string());
    let quote = pending
        .quote_inputs_at_completed_cut
        .as_ref()
        .ok_or("quote")?;
    assert_eq!(quote.basis, "LAST_1M_CLOSE");
    assert_eq!(quote.last_trade_e8, Some(px(100.0).0.to_string()));
    assert_eq!(quote.minute_close_us, Some(at.0));
    assert_eq!(quote.minute_available_at_us, Some(at.0));
    let resting = report
        .rows
        .iter()
        .find(|row| row.intent_hash == resting_hash)
        .ok_or("resting")?;
    assert_eq!(resting.state, OrderState::Working);
    assert_eq!(resting.resting_px_e8, Some(px(99.0).0.to_string()));
    assert_eq!(resting.target_qty_e8, E8.to_string());
    assert_eq!(resting.booked_qty_e8, "0");
    assert_eq!(resting.recorded_fills, 0);
    assert_eq!(
        report,
        serde_json::from_value(serde_json::to_value(&report)?)?
    );
    assert_eq!(*kernel.chain(), head);
    assert_eq!(kernel.state().build_summary(), before);
    assert_report_limit(&mut kernel, &config, at)?;
    Ok(())
}

fn assert_report_limit(kernel: &mut Kernel<'_>, config: &KernelConfig, at: Ts) -> Fallible<()> {
    let mut state = kernel.state().clone();
    for id in 3..=MAX_ORDER_REPORT_ROWS as u64 + 1 {
        let order = native_order(config, id, at, 99.0)?;
        state.orders.insert(order.order.intent_hash(), order);
    }
    kernel.restore_state(state, *kernel.chain(), Some(at));
    let before = kernel.state().build_summary();
    let head = *kernel.chain();
    let report = kernel.read_order_report()?;
    assert_eq!(report.total_orders, MAX_ORDER_REPORT_ROWS + 1);
    assert_eq!(
        report.rows.len() + report.truncated_orders,
        report.total_orders
    );
    assert!(report.rows.len() <= MAX_ORDER_REPORT_ROWS && report.truncated_orders > 0);
    assert!(report.rows_bytes <= MAX_ORDER_REPORT_BYTES);
    assert_eq!(kernel.state().build_summary(), before);
    assert_eq!(*kernel.chain(), head);
    Ok(())
}

fn native_order(config: &KernelConfig, id: u64, at: Ts, limit: f64) -> Fallible<StageOrder> {
    let intent = OrderIntent::seal(OrderIntentBody {
        package: None,
        recipe: None,
        campaign_id: CampaignId(id),
        layer_id: LayerId(id),
        symbol: Symbol::BTC,
        side: Side::Long,
        qty: Qty(E8),
        reduce_only: false,
        approval_id: Some(ApprovalId(id)),
        limit_policy: Some(LimitPolicy {
            side: Side::Long,
            post_only: true,
            peg_to_best: false,
            cap_px: px(limit),
            room_limit_px: px(limit),
            time_box_end: Ts(at.0 + HOUR),
            touch_peg: false,
        }),
        created_at: at,
    })?;
    let authority = clear_authority(at)?;
    let working = WorkingOrder::open(intent, authority.kill_epoch, px(95.0), px(95.0))?;
    let arms = [FillArm::TradeThrough, FillArm::Tob].into();
    let tick = working.evaluate_tick(
        &LimitTick {
            now: at,
            tick: Px(1),
            quote: QuoteBasis::LastTrade(px(100.0)),
            authority: &authority,
            mark_extreme: None,
            sweep_extreme: None,
            cancel: None,
            fill_arms: &arms,
        },
        |_| None,
        &config.policies.fill,
    )?;
    assert!(matches!(
        tick.action,
        LimitAction::PostOnlyRejected { .. } | LimitAction::Post { .. }
    ));
    Ok(StageOrder {
        margin_source: None,
        terminal_source_id: None,
        order: tick.order,
        approval_intent_hash: Digest32([5; 32]),
        consumed_fills: 0,
        campaign_id: CampaignId(id),
        symbol: Symbol::BTC,
        kind: LayerKind::Build(EntryStage::Confirmation),
        retest_zone: None,
        layer_id: LayerId(id),
        reservation_id: ReservationId(id),
        u_px: px(4.0),
        sweep_extreme: px(95.0),
        pending_cancel: false,
        posted_at: at,
    })
}
