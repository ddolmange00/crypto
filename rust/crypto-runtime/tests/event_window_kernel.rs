//! T85 in the kernel (STRATEGY STATE-05 · D-30 · MGMT-07 · EXEC-00 취소 조건; PLAN I38-c C90-18): a scheduled macro
//! window cancels the campaign's working increase order at the next tick, while a reduce-only exit in the same window
//! still fills (risk reduction is never blocked, I12). Synthetic one-symbol kernel restored at a filled, protected long
//! with a resting CONVICTION order below the market (`kernel_fixture`), the calendar built in memory.
mod kernel_fixture;

use crypto_campaign::reservation::{CampaignBudget, ReservationPolicy};
use crypto_domain::campaign::ExitReason;
use crypto_domain::ids::{Digest32, LayerId, ReservationId};
use crypto_domain::num::{Qty, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{OrderIntent, OrderIntentBody};
use crypto_domain::symbol::{Side, Symbol};
use crypto_runtime::chain::{DurableTransition, HashChain};
use crypto_runtime::kernel::state::{DecisionState, PendingExit};
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_runtime::replay::context::macro_ctx::{LoadedCalendar, MacroContext};
use crypto_scenario::macro_ctx::{MacroEventKind, ScheduledMacroEvent};
use kernel_fixture::*;

/// A CPI release whose D-30 window [R − 5 min, R + 15 min) holds the step at `at`.
fn calendar_around(at: Ts) -> MacroContext {
    let release = Ts(at.0 + 2 * MINUTE);
    MacroContext {
        calendar: Some(LoadedCalendar {
            events: vec![ScheduledMacroEvent {
                release_at: release,
                kind: MacroEventKind::Cpi,
                available_at: Ts(release.0 - 24 * HOUR),
            }],
            coverage: (Ts(SYNTH_START - 24 * HOUR), Ts(SYNTH_START + 24 * HOUR)),
            digest: Digest32([0; 32]),
        }),
        daily: None,
        surprise: None,
        data_axes: Default::default(),
    }
}

/// The long of `long_campaign_state` planning CONFIRMATION (filled) and CONVICTION (resting at 98).
fn long_with_resting_conviction(config: &KernelConfig) -> Fallible<DecisionState> {
    let spec = LongCampaign {
        entry: 100.0,
        qty: 1_000_000,
        e_rt: 99.0,
        s_close: None,
        first_minute: SYNTH_START,
    };
    let mut state = long_campaign_state(config, &spec)?;
    let campaign = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    let stages = [EntryStage::Confirmation, EntryStage::Conviction];
    let mut budget = CampaignBudget::open(
        CAMPAIGN,
        campaign.r0_plan,
        &stages,
        ReservationPolicy::INITIAL,
    )?;
    let filled = RestingOrder {
        stage: EntryStage::Confirmation,
        layer: 1,
        reservation: 1,
        limit: 100.0,
        emergency: 99.0,
        qty: 1_000_000,
        at: SYNTH_START,
    };
    let u_px = reserve_order_stage(&mut budget, &filled)?;
    budget.record_fill(ReservationId(1), Qty(1_000_000), u_px)?;
    campaign.budget = budget;
    campaign.planned = stages.to_vec();
    let conviction = RestingOrder {
        stage: EntryStage::Conviction,
        layer: 2,
        reservation: 2,
        limit: 98.0,
        emergency: 97.0,
        ..filled
    };
    rest_stage_order(&mut state, config, &conviction)?;
    Ok(state)
}

/// Barriers after the campaign's first minute, one per minute (prices stay above the resting 98): the chained
/// transitions of every barrier, the funnel report and the orders still held.
fn run_minutes(
    config: &KernelConfig,
    state: DecisionState,
    minutes: i64,
) -> Fallible<(Vec<DurableTransition>, String, usize)> {
    let bars = (1..=minutes)
        .map(|k| minute_bar(SYNTH_START + k * MINUTE, 100.2, 100.4, 100.1, 100.3))
        .collect::<Result<Vec<_>, _>>()?;
    let last_close = bars.last().ok_or("bars")?.close_time()?;
    let book = synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    let mut chained = Vec::new();
    for bar in &bars {
        let step = bar_step(bar)?;
        chained.extend(kernel.step(&step.batch, &step.payloads)?);
    }
    let report = serde_json::to_string(&kernel.funnel().build_report(None))?;
    Ok((chained, report, kernel.state().orders.len()))
}

/// The close of the first barrier (the window is built around it).
fn first_close() -> Fallible<Ts> {
    Ok(minute_bar(SYNTH_START + MINUTE, 100.0, 100.0, 100.0, 100.0)?.close_time()?)
}

fn is_event_window_cancel(t: &DurableTransition) -> bool {
    format!("{:?}", t.kind) == "ManageIntent"
        && t.payload["rule"] == "R10"
        && t.payload["reason"] == "Blocked(EventWindow)"
        && t.payload["actions"]
            .as_array()
            .is_some_and(|a| a.iter().any(|x| x == "CANCEL"))
}

/// Inside a window management's R10 row blocks increase and CANCELs the working CONVICTION order (MGMT-01 R10 ·
/// MGMT-07 "창이 시작되면 걸려 있던 증가 주문을 취소"); the order closes after its fill race (EXEC-04). Outside the
/// window no R10 event-window row fires (the synthetic book holds no card, so that order ends by `Ttl` instead).
#[test]
fn t85_a_window_cancels_the_working_increase_order() -> Fallible<()> {
    let quiet = synthetic_config()?;
    let (chained, report, _) = run_minutes(&quiet, long_with_resting_conviction(&quiet)?, 2)?;
    assert!(!chained.iter().any(is_event_window_cancel));
    assert!(
        !report.contains("EventWindow") && !report.contains("MacroWindow"),
        "{report}"
    );

    let mut windowed = synthetic_config()?;
    windowed.macro_ctx = calendar_around(first_close()?);
    let (chained, _, working) =
        run_minutes(&windowed, long_with_resting_conviction(&windowed)?, 2)?;
    assert!(
        chained.iter().any(is_event_window_cancel),
        "{:?}",
        kinds(&chained)
    );
    assert!(kinds(&chained).contains(&"ShadowOrderCanceled".to_string()));
    assert_eq!(
        working, 0,
        "the window cancelled the working increase order"
    );
    Ok(())
}

#[test]
fn t85_a_reduce_only_exit_inside_the_window_still_fills() -> Fallible<()> {
    let mut config = synthetic_config()?;
    config.macro_ctx = calendar_around(first_close()?);
    let mut state = long_with_resting_conviction(&config)?;
    let exit = OrderIntent::seal(OrderIntentBody {
        recipe: None,
        package: None,
        campaign_id: CAMPAIGN,
        layer_id: LayerId(0),
        symbol: Symbol::BTC,
        side: Side::Long,
        qty: Qty(1_000_000),
        reduce_only: true,
        approval_id: None,
        limit_policy: None,
        created_at: Ts(SYNTH_START),
    })?;
    state.exits.push(PendingExit {
        intent: exit,
        campaign_id: CAMPAIGN,
        symbol: Symbol::BTC,
        qty: Qty(1_000_000),
        reason: Some(ExitReason::T1RejectRunner),
    });
    let (chained, _, _) = run_minutes(&config, state, 1)?;
    assert!(
        chained
            .iter()
            .any(|t| format!("{:?}", t.kind) == "FillObserved" && t.payload["reduce"] == true),
        "the reduce-only exit fills inside the window: {:?}",
        kinds(&chained)
    );
    assert!(kinds(&chained).contains(&"CampaignClosed".to_string()));
    Ok(())
}

/// 2026-10-19 pre-build review: a control-only position cut (`TapeStep::apply` on a live
/// `Quotes` cut → `apply_position_step(Some(batch), ..)`) passes no lanes. Before, every resting
/// BUILD order read its card as missing and was cancelled as an elapsed TTL there; now it keeps
/// resting until the next market step (where the synthetic book, holding no card, still ends it by
/// `Ttl`).
#[test]
fn a_control_only_position_cut_leaves_a_resting_build_order_working() -> Fallible<()> {
    let config = synthetic_config()?;
    let bars = [minute_bar(SYNTH_START + MINUTE, 100.2, 100.4, 100.1, 100.3)?];
    let book = synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close: bars[0].close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(
        long_with_resting_conviction(&config)?,
        HashChain::genesis(&config.run_key),
        None,
    );
    let at = Ts(SYNTH_START + MINUTE + 30_000_000);
    let cut = quotes_cut_step(at)?;
    let rows = kernel.apply_position_step(at, Some((&cut.batch, &cut.payloads)), &[], &[])?;
    assert!(
        !kinds(&rows).contains(&"ShadowOrderCanceled".to_string()),
        "{:?}",
        kinds(&rows)
    );
    let working: Vec<_> = kernel
        .state()
        .orders
        .values()
        .filter(|o| o.kind == crypto_domain::campaign::LayerKind::Build(EntryStage::Conviction))
        .collect();
    assert_eq!(working.len(), 1);
    assert!(!working[0].pending_cancel && !working[0].order.is_terminal());
    Ok(())
}
