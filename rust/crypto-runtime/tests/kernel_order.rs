//! Kernel step order and recovery counterexamples (PLAN I32 C80-07; ARCHITECTURE §5-5 · §6-3 ·
//! §6-4; STRATEGY §6 MGMT-05 평가 순서 · §9 EXEC-05; T10 T27 T93 T127 T130).
//!
//! Synthetic cases run a one-symbol kernel over hand-built minutes with a campaign placed through
//! `Kernel::restore_state` (the recovery `apply` target); kill/recovery cases use F-1 normal producers.
#[allow(dead_code)]
mod first_trade_fixture;
mod kernel_fixture;
mod kernel_order_fixture;

use std::collections::BTreeSet;

use crypto_campaign::ratchet::PendingRealtimeStop;
use crypto_domain::ids::{LayerId, ReservationId};
use crypto_domain::num::{Qty, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{OrderIntent, OrderIntentBody};
use crypto_domain::symbol::{Side, Symbol};
use crypto_runtime::chain::{DurableTransition, HashChain};
use crypto_runtime::kernel::state::DecisionState;
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use kernel_fixture::*;

/// Chained transitions per barrier.
type StepTransitions = Vec<(Ts, Vec<DurableTransition>)>;

/// Steps `bars` (one barrier per minute) on a kernel restored at `state`; the chained transitions
/// per barrier and the final chain head.
fn run_synthetic(
    config: &KernelConfig,
    bars: &[crypto_domain::bar::Bar],
    state: DecisionState,
) -> Fallible<(StepTransitions, String)> {
    let book = synthetic_book(bars)?;
    let last_close = bars.last().ok_or("bars")?.close_time()?;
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
    let mut out = Vec::new();
    for bar in bars {
        let step = bar_step(bar)?;
        let chained = kernel.step(&step.batch, &step.payloads)?;
        out.push((step.batch.decision_at, chained));
    }
    Ok((out, kernel.chain().head().to_hex()))
}

/// One flat hour at 100 whose last minute dips to `last_low` and closes at `last_close`.
fn hour_bars(last_low: f64, last_close: f64) -> Fallible<Vec<crypto_domain::bar::Bar>> {
    (0..60)
        .map(|i| {
            let open = SYNTH_START + i * MINUTE;
            if i == 59 {
                minute_bar(open, 100.2, 100.3, last_low, last_close)
            } else {
                minute_bar(open, 100.2, 100.4, 100.1, 100.2)
            }
        })
        .collect()
}

fn last_kinds(run: &[(Ts, Vec<DurableTransition>)]) -> Vec<String> {
    run.last().map(|(_, t)| kinds(t)).unwrap_or_default()
}

fn has_manage_rule(transitions: &[DurableTransition], rule: &str) -> bool {
    transitions.iter().any(|t| {
        format!("{:?}", t.kind) == "ManageIntent" && t.payload["rule"].as_str() == Some(rule)
    })
}

#[test]
fn t130_same_boundary_stop_breach_and_close_rule_protection_fills_first_and_r6_is_a_no_op()
-> Fallible<()> {
    let config = synthetic_config()?;
    let campaign = |e_rt| LongCampaign {
        entry: 100.2,
        qty: 1_000_000,
        e_rt,
        s_close: Some(101.0),
        first_minute: SYNTH_START,
    };
    // Control: the close rule alone (no E_rt breach) exits by R6 at the hour close.
    let bars = hour_bars(99.5, 100.0)?;
    let (control, _) = run_synthetic(
        &config,
        &bars,
        long_campaign_state(&config, &campaign(95.0))?,
    )?;
    let (_, at_close) = control.last().ok_or("steps")?;
    assert!(
        has_manage_rule(at_close, "R6"),
        "control: R6 fires at the sTF close"
    );
    // T130: the same boundary also breaches E_rt → ③ fills first, the campaign is flat, no R6.
    let bars = hour_bars(98.5, 100.0)?;
    let state = long_campaign_state(&config, &campaign(99.0))?;
    let (run, head) = run_synthetic(&config, &bars, state.clone())?;
    let kinds_at_close = last_kinds(&run);
    let (_, at_close) = run.last().ok_or("steps")?;
    assert!(kinds_at_close.contains(&"ProtectionTriggered".to_string()));
    assert!(kinds_at_close.contains(&"CampaignClosed".to_string()));
    assert!(
        !has_manage_rule(at_close, "R6"),
        "R6 meets zero inventory: no decision"
    );
    let closed = at_close
        .iter()
        .find(|t| format!("{:?}", t.kind) == "CampaignClosed")
        .ok_or("closed")?;
    assert_eq!(closed.payload["exit"], "EMERGENCY");
    let (_, again) = run_synthetic(&config, &bars, state)?;
    assert_eq!(head, again, "replay hash equal");
    Ok(())
}

/// D-62 ①: the same boundary breach with `S_close` 101.00 above the 100.20 entry closes as
/// `TRAIL_STOP` under the engine v61 label rule (the v59 arm of the test above keeps `EMERGENCY`).
#[test]
fn d62_profit_side_e_rt_fill_closes_as_trail_stop() -> Fallible<()> {
    let mut config = synthetic_config()?;
    config.policies.scenario.trail_stop_reason = true;
    let campaign = LongCampaign {
        entry: 100.2,
        qty: 1_000_000,
        e_rt: 99.0,
        s_close: Some(101.0),
        first_minute: SYNTH_START,
    };
    let bars = hour_bars(98.5, 100.0)?;
    let state = long_campaign_state(&config, &campaign)?;
    let (run, _) = run_synthetic(&config, &bars, state)?;
    let (_, at_close) = run.last().ok_or("steps")?;
    let closed = at_close
        .iter()
        .find(|t| format!("{:?}", t.kind) == "CampaignClosed")
        .ok_or("closed")?;
    assert_eq!(closed.payload["exit"], "TRAIL_STOP");
    Ok(())
}

#[test]
fn a_pending_realtime_stop_due_at_the_boundary_protects_that_boundary_and_not_earlier()
-> Fallible<()> {
    let config = synthetic_config()?;
    let bars: Vec<_> = (0..5)
        .map(|i| {
            let open = SYNTH_START + i * MINUTE;
            let low = if i == 4 { 99.3 } else { 99.8 };
            minute_bar(open, 100.0, 100.2, low, 100.0)
        })
        .collect::<Fallible<_>>()?;
    let boundary = Ts(SYNTH_START + 5 * MINUTE);
    let with_pending = |effective_from: Ts| -> Fallible<DecisionState> {
        let mut state = long_campaign_state(
            &config,
            &LongCampaign {
                entry: 100.0,
                qty: 1_000_000,
                e_rt: 99.0,
                s_close: None,
                first_minute: SYNTH_START,
            },
        )?;
        let campaign = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
        campaign.pending_stop = Some(PendingRealtimeStop {
            px: px(99.5),
            expected_version: 1,
            effective_from,
        });
        Ok(state)
    };
    let (due, _) = run_synthetic(&config, &bars, with_pending(boundary)?)?;
    let at_boundary = last_kinds(&due);
    let moved = at_boundary.iter().position(|k| k == "ProtectionMoved");
    let triggered = at_boundary.iter().position(|k| k == "ProtectionTriggered");
    assert!(
        moved.is_some() && triggered.is_some() && moved < triggered,
        "{at_boundary:?}"
    );
    let (late, _) = run_synthetic(&config, &bars, with_pending(Ts(boundary.0 + MINUTE))?)?;
    assert!(!last_kinds(&late).contains(&"ProtectionTriggered".to_string()));
    Ok(())
}

#[test]
fn t10_a_fill_and_a_stop_breach_in_one_minute_book_the_fill_then_the_stop_in_the_same_step()
-> Fallible<()> {
    let config = synthetic_config()?;
    let mut state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: 1_000_000,
            e_rt: 99.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    // Turn the campaign back into a working one: no inventory, one resting CONFIRMATION order.
    let campaign = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    campaign.budget = crypto_campaign::reservation::CampaignBudget::open(
        CAMPAIGN,
        campaign.r0_plan,
        &[EntryStage::Confirmation],
        crypto_campaign::reservation::ReservationPolicy::INITIAL,
    )?;
    campaign.ledger = crypto_campaign::accounting::CampaignLedger::open(
        CAMPAIGN,
        Side::Long,
        config.policies.scenario.fees,
    );
    campaign.opened_at = None;
    campaign.protection = None;
    campaign.protection_book = None;
    campaign.stages_filled = BTreeSet::new();
    state.debt = Default::default();
    rest_stage_order(
        &mut state,
        &config,
        &RestingOrder {
            stage: EntryStage::Confirmation,
            layer: 1,
            reservation: 1,
            limit: 100.0,
            emergency: 99.0,
            qty: 1_000_000,
            at: SYNTH_START,
        },
    )?;
    let bars = vec![minute_bar(SYNTH_START, 100.3, 100.4, 98.8, 99.2)?];
    let (run, _) = run_synthetic(&config, &bars, state)?;
    let (_, step) = run.last().ok_or("step")?;
    let fill = step
        .iter()
        .position(|t| format!("{:?}", t.kind) == "FillObserved" && t.payload["reduce"] == false)
        .ok_or("stage fill")?;
    assert_eq!(step[fill].payload["cause"], "STAGE_ORDER_AMBIGUOUS");
    assert!(
        kinds(step).contains(&"ProtectionTriggered".to_string()),
        "{:?}",
        kinds(step)
    );
    assert!(kinds(step).contains(&"CampaignClosed".to_string()));
    Ok(())
}

#[test]
fn t127_genesis_kill_entries_opens_nothing_until_an_operator_clear_row() -> Fallible<()> {
    let fixture = kernel_order_fixture::normal_trade()?;
    let count_orders = |clear: bool| -> Fallible<usize> {
        let tape = fixture.tape(clear)?;
        let mut kernel = Kernel::create(&fixture.config, fixture.sources(), None)?;
        let mut orders = 0;
        for step in &tape.steps {
            orders += kernel
                .step(&step.batch, &step.payloads)?
                .iter()
                .filter(|t| format!("{:?}", t.kind) == "OrderIntent")
                .count();
        }
        Ok(orders)
    };
    assert_eq!(count_orders(false)?, 0, "genesis KILL_ENTRIES");
    assert!(
        count_orders(true)? > 0,
        "the same window opens orders after KILL_CLEAR"
    );
    Ok(())
}

/// First `(barrier, card, stage)` of an `OrderIntent` in `transitions`.
fn first_order(steps: &[(Ts, Vec<DurableTransition>)]) -> Option<(Ts, String, String)> {
    steps.iter().find_map(|(at, transitions)| {
        transitions
            .iter()
            .find(|t| format!("{:?}", t.kind) == "OrderIntent")
            .map(|t| {
                (
                    *at,
                    t.payload["card_id"]
                        .as_str()
                        .unwrap_or_default()
                        .to_string(),
                    t.payload["stage"].as_str().unwrap_or_default().to_string(),
                )
            })
    })
}

#[test]
fn t93_t27_recovery_rebuilds_from_checkpoint_and_ledger_refuses_lineage_breaks_and_never_enters_retroactively()
-> Fallible<()> {
    use crypto_runtime::kernel::ledger::WriterSink;
    use crypto_runtime::recovery::{
        RecoveryError, build_checkpoint_body, recover_kernel, write_checkpoint_file,
    };
    use crypto_store::ledger::Watermark;

    let fixture = kernel_order_fixture::normal_trade()?;
    let config = &fixture.config;
    let tape = fixture.tape(true)?;
    let steps = &tape.steps;
    // Reference: the uninterrupted run and its first order.
    let mut kernel = Kernel::create(config, fixture.sources(), None)?;
    let mut reference = Vec::new();
    for step in steps {
        reference.push((
            step.batch.decision_at,
            kernel.step(&step.batch, &step.payloads)?,
        ));
    }
    let (t_post, card, stage) = first_order(&reference).ok_or("the window posts an order")?;
    drop(kernel); // Reference rows suffice; release its lanes before assembling the writer run.
    assert!(
        !card.is_empty() && !stage.is_empty(),
        "the first normal order identifies its card and stage"
    );
    let crash = steps
        .iter()
        .position(|s| s.batch.decision_at.0 == t_post.0 - MINUTE)
        .ok_or("crash step")?;
    let checkpoint_step = crash / 2;
    // A run with a ledger that stops one minute before the order's barrier.
    let dir = tempfile::TempDir::new()?;
    let ledger_path = dir.path().join("ledger.sqlite3");
    {
        let sink = WriterSink {
            writer: open_ledger_writer(&ledger_path, config.run_key)?,
            watermark: Watermark::W0,
        };
        let mut kernel = Kernel::create(config, fixture.sources(), Some(Box::new(sink)))?;
        for (index, step) in steps[..=crash].iter().enumerate() {
            kernel.step(&step.batch, &step.payloads)?;
            if index == checkpoint_step {
                let at = step.batch.decision_at;
                let body = build_checkpoint_body(&kernel, config.run_key, index as u64 + 1, at)?;
                let file = write_checkpoint_file(dir.path(), "checkpoints", &body)?;
                kernel.record_checkpoint(file, at)?;
            }
        }
    }
    // T27: another run's key or an altered checkpoint is refused, never repaired.
    let mut foreign = synthetic_config()?;
    foreign.run_key = crypto_domain::fingerprint::RunKey(crypto_domain::ids::Digest32([1; 32]));
    let lineage = recover_kernel(&foreign, fixture.sources(), &tape, &ledger_path, dir.path());
    assert!(matches!(lineage, Err(RecoveryError::Lineage(_))));
    let recovered = recover_kernel(config, fixture.sources(), &tape, &ledger_path, dir.path())?;
    assert!(recovered.checkpoint.is_some());
    let reference_count: usize = reference.iter().take(crash + 1).map(|(_, t)| t.len()).sum();
    assert_eq!(
        recovered.verified as usize, reference_count,
        "whole ledger re-verified"
    );
    // T93: restart 90 minutes after the order's barrier (its box has ended); the downtime minutes
    // arrive late in the restart barrier.
    let restart_at = Ts(t_post.0 + 90 * MINUTE);
    let restart = steps
        .iter()
        .position(|s| s.batch.decision_at == restart_at)
        .ok_or("restart step")?;
    let mut late = Vec::new();
    for step in &steps[recovered.next_step..restart] {
        late.extend(late_bars(step)?);
    }
    for payload in steps[restart].payloads.values() {
        if let crypto_runtime::kernel::event::EventPayload::Bar(bar) = payload {
            late.push(bar.clone());
        }
    }
    let mut kernel = recovered.kernel;
    let mut restart_step = kernel_order_fixture::late_step(restart_at, &late)?;
    kernel_order_fixture::append_downtime_inputs(
        &mut restart_step,
        &steps[recovered.next_step..=restart],
    )?;
    let mut continued = vec![(
        restart_at,
        kernel.step(&restart_step.batch, &restart_step.payloads)?,
    )];
    for step in &steps[restart + 1..] {
        continued.push((
            step.batch.decision_at,
            kernel.step(&step.batch, &step.payloads)?,
        ));
    }
    let retro = continued.iter().flat_map(|(_, t)| t).any(|t| {
        format!("{:?}", t.kind) == "OrderIntent"
            && t.payload["card_id"] == card.as_str()
            && t.payload["stage"] == stage.as_str()
    });
    assert!(
        !retro,
        "no retroactive entry of {card} {stage} after the restart (T93)"
    );
    // T27: an altered checkpoint file no longer hashes to its pointer.
    let checkpoint_dir = dir.path().join("checkpoints");
    let file = std::fs::read_dir(&checkpoint_dir)?
        .next()
        .ok_or("checkpoint file")??
        .path();
    let mut bytes = std::fs::read(&file)?;
    bytes.push(b' ');
    std::fs::write(&file, bytes)?;
    let altered = recover_kernel(config, fixture.sources(), &tape, &ledger_path, dir.path());
    assert!(matches!(altered, Err(RecoveryError::Checkpoint { .. })));
    Ok(())
}

/// A synthetic kernel over `book` restored at `state` (no step taken).
fn synthetic_kernel<'a>(
    config: &'a KernelConfig,
    book: &'a crypto_runtime::dump::book::BarBook,
    last_close: Ts,
    state: DecisionState,
) -> Fallible<Kernel<'a>> {
    let mut kernel = Kernel::create(
        config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book,
            history_start: Ts(SYNTH_START - 24 * HOUR),
            last_close,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(state, HashChain::genesis(&config.run_key), None);
    Ok(kernel)
}

fn long_at_100() -> LongCampaign {
    LongCampaign {
        entry: 100.0,
        qty: 1_000_000,
        e_rt: 99.0,
        s_close: None,
        first_minute: SYNTH_START,
    }
}

/// The campaign of [`long_at_100`] planning CONFIRMATION (filled) and CONVICTION (resting at 98,
/// below the market), with a reduce-only exit of the whole inventory admitted at the last step.
fn long_with_resting_conviction_and_exit(config: &KernelConfig) -> Fallible<DecisionState> {
    use crypto_campaign::reservation::{CampaignBudget, ReservationPolicy};
    use crypto_domain::campaign::ExitReason;
    use crypto_runtime::kernel::state::PendingExit;
    let mut state = long_campaign_state(config, &long_at_100())?;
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
    Ok(state)
}

#[test]
fn s0_a_closing_campaign_cancels_its_working_orders_so_a_later_minute_never_fills_them()
-> Fallible<()> {
    let config = synthetic_config()?;
    let state = long_with_resting_conviction_and_exit(&config)?;
    // One barrier, two minutes: the first fills the exit (flat → closed), the second trades
    // through the resting CONVICTION order.
    let bars = vec![
        minute_bar(SYNTH_START, 100.2, 100.3, 100.1, 100.2)?,
        minute_bar(SYNTH_START + MINUTE, 100.0, 100.1, 97.5, 97.8)?,
    ];
    let at = bars[1].close_time()?;
    let book = synthetic_book(&bars)?;
    let mut kernel = synthetic_kernel(&config, &book, at, state)?;
    let step = bars_step(at, &bars)?;
    let chained = kernel.step(&step.batch, &step.payloads)?;
    assert!(chained.iter().any(|t| {
        format!("{:?}", t.kind) == "ShadowOrderCanceled"
            && t.payload["cause"] == "CAMPAIGN_CLOSED:T1RejectRunner"
    }));
    assert!(kinds(&chained).contains(&"CampaignClosed".to_string()));
    assert!(
        !chained
            .iter()
            .any(|t| format!("{:?}", t.kind) == "FillObserved" && t.payload["reduce"] == false),
        "no stage fill after the close: {:?}",
        kinds(&chained)
    );
    let campaign = kernel.state().campaigns.get(&CAMPAIGN).ok_or("campaign")?;
    assert_eq!(campaign.inventory(), Qty(0));
    assert!(!campaign.is_open());
    assert!(kernel.state().orders.is_empty());
    Ok(())
}

#[test]
fn s0_a_pending_realtime_stop_of_a_closed_campaign_is_dropped_not_applied() -> Fallible<()> {
    let config = synthetic_config()?;
    let mut state = long_campaign_state(&config, &long_at_100())?;
    let campaign = state.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    campaign.closed = Some(crypto_domain::campaign::ExitReason::Emergency);
    campaign.pending_stop = Some(PendingRealtimeStop {
        px: px(99.5),
        expected_version: 1,
        effective_from: Ts(SYNTH_START + MINUTE),
    });
    let bars = vec![minute_bar(SYNTH_START, 100.2, 100.3, 100.1, 100.2)?];
    let (run, _) = run_synthetic(&config, &bars, state)?;
    assert!(
        !last_kinds(&run).contains(&"ProtectionMoved".to_string()),
        "{:?}",
        last_kinds(&run)
    );
    Ok(())
}

/// A mark event of the minute opening at `open_us`, available at `at`.
fn mark_event(
    open_us: i64,
    at: Ts,
) -> Fallible<(
    crypto_domain::envelope::EventEnvelope,
    crypto_runtime::kernel::event::EventPayload,
)> {
    use crypto_runtime::kernel::event::{
        EnvelopeFacts, EventPayload, MarkFact, MarkOhlc, build_envelope,
    };
    let ohlc = MarkOhlc {
        open: px(100.2),
        high: px(100.3),
        low: px(100.1),
        close: px(100.2),
    };
    let mark = EventPayload::Mark(MarkFact {
        open_time: Ts(open_us),
        ws: Some(ohlc),
        sampled: None,
        official: None,
        last: None,
    });
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: crypto_domain::symbol::Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: None,
            available_at: at,
            ingest_seq: Some(9),
            provenance: crypto_domain::envelope::Provenance::ADirect,
        },
        &mark,
    )?;
    Ok((envelope, mark))
}

#[test]
fn s0_a_bar_or_mark_not_closed_by_decision_at_is_refused_and_the_kernel_stays() -> Fallible<()> {
    use crypto_runtime::kernel::KernelError;
    let config = synthetic_config()?;
    let bars = vec![
        minute_bar(SYNTH_START, 100.2, 100.3, 100.1, 100.2)?,
        minute_bar(SYNTH_START + MINUTE, 100.2, 100.3, 100.1, 100.2)?,
    ];
    let first_close = bars[0].close_time()?;
    let book = synthetic_book(&bars)?;
    let genesis = DecisionState::genesis(Ts(SYNTH_START));
    let mut kernel = synthetic_kernel(&config, &book, bars[1].close_time()?, genesis)?;
    // The second minute (closing one minute later) delivered in the first minute's barrier.
    let early = bars_step(first_close, &bars)?;
    let refused = kernel.step(&early.batch, &early.payloads);
    assert!(matches!(refused, Err(KernelError::Batch(_))), "{refused:?}");
    // A mark minute that closes after the barrier.
    let mut marked = bar_step(&bars[0])?;
    let (envelope, mark) = mark_event(SYNTH_START + MINUTE, first_close)?;
    let mut events = marked.batch.events.clone();
    events.push(envelope.clone());
    marked.payloads.insert(envelope.event_id, mark);
    let batch = crypto_domain::step::StepBatch::try_from(crypto_domain::step::StepBatchFields {
        decision_at: marked.batch.decision_at,
        boundary: marked.batch.boundary,
        events,
        barrier: marked.batch.barrier.clone(),
    })?;
    let refused = kernel.step(&batch, &marked.payloads);
    assert!(matches!(refused, Err(KernelError::Batch(_))), "{refused:?}");
    assert_eq!(kernel.chain().count(), 0, "nothing committed");
    // The barrier as it should be steps normally.
    let proper = bar_step(&bars[0])?;
    kernel.step(&proper.batch, &proper.payloads)?;
    Ok(())
}

#[test]
fn s0_a_catch_up_book_step_reads_only_the_fills_booked_by_its_minute() {
    use crypto_domain::ids::CardId;
    use crypto_runtime::kernel::symbol::select_known_fills;
    use crypto_scenario::book::FillFact;
    let close = Ts(SYNTH_START + HOUR);
    let fill = |at: i64| FillFact {
        card_id: CardId(14),
        stage: EntryStage::Scout,
        at: Ts(at),
    };
    // A barrier delivering minutes past an H1 close: the fill of a later minute of the same step
    // is not known by the catch-up book step of that close.
    let fills = [
        fill(close.0 - MINUTE),
        fill(close.0),
        fill(close.0 + MINUTE),
    ];
    assert_eq!(
        select_known_fills(&fills, close),
        vec![fill(close.0 - MINUTE), fill(close.0)]
    );
}

#[test]
fn s1_the_checkpoint_summary_tells_apart_states_that_differ_only_in_gate_or_protection_memory()
-> Fallible<()> {
    use crypto_domain::ids::{CardId, Digest32, canonical_digest};
    use crypto_runtime::recovery::DECISION_SUMMARY_TAG;
    use crypto_scenario::book::FillFact;
    let config = synthetic_config()?;
    let base = long_campaign_state(&config, &long_at_100())?;
    let digest = |state: &DecisionState| -> Fallible<Digest32> {
        Ok(canonical_digest(
            DECISION_SUMMARY_TAG,
            &state.build_summary(),
        )?)
    };
    let reference = digest(&base)?;
    let mut variants: Vec<(&str, DecisionState)> = Vec::new();
    let mut spent = base.clone();
    spent.spent.record_spent(Digest32([9; 32]));
    variants.push(("spent intents", spent));
    let mut debt = base.clone();
    debt.debt
        .record_entry_fill(CAMPAIGN, Qty(1), Ts(SYNTH_START))?;
    variants.push(("protection debt", debt));
    let mut pending = base.clone();
    let campaign = pending.campaigns.get_mut(&CAMPAIGN).ok_or("campaign")?;
    campaign.pending_stop = Some(PendingRealtimeStop {
        px: px(99.5),
        expected_version: 1,
        effective_from: Ts(SYNTH_START + MINUTE),
    });
    variants.push(("pending E_rt", pending));
    let mut triggers = base.clone();
    let mut ledger = crypto_scenario::trigger::TriggerLedger::default();
    ledger.record_scout_armed(crypto_scenario::trigger::ScoutKey {
        card_id: CardId(14),
        episode_id: crypto_domain::ids::EpisodeId(1),
    });
    triggers.trigger_ledgers.insert(Symbol::BTC, ledger);
    variants.push(("trigger ledger", triggers));
    let mut fills = base.clone();
    let fact = FillFact {
        card_id: CardId(14),
        stage: EntryStage::Confirmation,
        at: Ts(SYNTH_START),
    };
    fills.pending_fill_facts.insert(Symbol::BTC, vec![fact]);
    variants.push(("pending fill facts", fills));
    for (name, state) in &variants {
        assert_ne!(digest(state)?, reference, "{name} is part of the summary");
    }
    Ok(())
}
