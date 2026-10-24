//! Management facts wired in PLAN I33 C90-02 (STRATEGY §6 MGMT-01 R3 · R10 · R12 · MGMT-03 3-② ·
//! MGMT-07): on the synthetic one-symbol kernel of `kernel_fixture` — HOLD_CHECKPOINT fires at
//! the horizon and REDUCEs to the runner fraction once; the margin re-check at mark EXITs a
//! campaign whose isolated liquidation lies inside `E_rt − B`; a barrier without a mark minute
//! blocks increases (the resting BUILD order is cancelled, nothing exits); a confirmed
//! PULLBACK_RESUME is remembered as a continuation proof.
mod kernel_fixture;

use std::collections::BTreeSet;

use crypto_campaign::reservation::{CampaignBudget, ReservationPolicy};
use crypto_domain::bar::Bar;
use crypto_domain::ids::ReservationId;
use crypto_domain::num::{E8, Qty, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::symbol::Symbol;
use crypto_runtime::chain::{DurableTransition, HashChain};
use crypto_runtime::kernel::state::DecisionState;
use crypto_runtime::kernel::{Kernel, KernelConfig, SymbolSource};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_scenario::cards::policy::StfTable;
use kernel_fixture::*;

type StepTransitions = Vec<(Ts, Vec<DurableTransition>)>;

/// Steps `bars` (one barrier per minute, plus `empty_barriers` without a bar) on a kernel
/// restored at `state`; the chained transitions per barrier and the final state.
fn run_synthetic(
    config: &KernelConfig,
    bars: &[Bar],
    empty_barriers: &[Ts],
    state: DecisionState,
) -> Fallible<(StepTransitions, DecisionState)> {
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
    let mut steps: Vec<_> = bars.iter().map(bar_step).collect::<Result<Vec<_>, _>>()?;
    for at in empty_barriers {
        steps.push(bars_step(*at, &[])?);
    }
    steps.sort_by_key(|step| step.batch.decision_at);
    let mut out = Vec::new();
    for step in &steps {
        let chained = kernel.step(&step.batch, &step.payloads)?;
        out.push((step.batch.decision_at, chained));
    }
    Ok((out, kernel.state().clone()))
}

/// Flat hours at 100.2 (high 100.4, low 100.1) from `SYNTH_START`.
fn flat_bars(minutes: i64) -> Fallible<Vec<Bar>> {
    (0..minutes)
        .map(|i| minute_bar(SYNTH_START + i * MINUTE, 100.2, 100.4, 100.1, 100.2))
        .collect()
}

fn manage_intents(run: &StepTransitions) -> Vec<(Ts, serde_json::Value)> {
    run.iter()
        .flat_map(|(at, transitions)| {
            transitions
                .iter()
                .filter(|t| format!("{:?}", t.kind) == "ManageIntent")
                .map(move |t| (*at, t.payload.clone()))
        })
        .collect()
}

fn held_long(config: &KernelConfig, qty: i64) -> Fallible<DecisionState> {
    long_campaign_state(
        config,
        &LongCampaign {
            entry: 100.0,
            qty,
            e_rt: 98.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )
}

#[test]
fn hold_checkpoint_fires_at_the_horizon_and_reduces_to_the_runner_fraction_once() -> Fallible<()> {
    let mut config = synthetic_config()?;
    // `mgmt.horizon_bars` scaled to two 1H bars so the fixture stays short (the policy struct is
    // the only place the number lives, PARAM-00).
    config.policies.checkpoint.horizon_bars = StfTable {
        m15: 2,
        h1: 2,
        h4: 2,
    };
    let mut state = held_long(&config, 10 * E8)?;
    pin_passed_target(&mut state, 100.0)?;
    let (run, after) = run_synthetic(&config, &flat_bars(4 * 60)?, &[], state)?;
    let intents = manage_intents(&run);
    let r12: Vec<_> = intents
        .iter()
        .filter(|(_, payload)| payload["rule"] == "R12")
        .collect();
    // Second close: the horizon fires, room_now is negative (T below the mark), R_E PnL > 0 and
    // REDUCE is unused → keep 75 % (WITH runner, D-92 engine v64; v63: 60 %). Third close: the
    // next due (elapsed + horizon/2) fires again, HOLD is still impossible and REDUCE was used →
    // EXIT (MGMT-07 "REDUCE는 캠페인당 1회").
    assert_eq!(r12.len(), 2, "REDUCE then EXIT: {intents:?}");
    let (at, payload) = r12[0];
    assert_eq!(*at, Ts(SYNTH_START + 2 * HOUR), "the second 1H close");
    assert_eq!(payload["reason"], "Checkpoint");
    assert_eq!(payload["reduce_e8"], 25 * E8 / 10);
    assert_eq!(payload["exit"], serde_json::json!({"CHECKPOINT": "REDUCE"}));
    let (at, payload) = r12[1];
    assert_eq!(*at, Ts(SYNTH_START + 3 * HOUR), "the third 1H close");
    assert_eq!(payload["exit"], serde_json::json!({"CHECKPOINT": "EXIT"}));
    assert_eq!(payload["reduce_e8"], 75 * E8 / 10, "the kept runner exits");
    assert!(
        intents.iter().all(|(_, p)| p["rule"] == "R12"),
        "{intents:?}"
    );
    assert!(
        after.campaigns.get(&CAMPAIGN).is_none_or(|c| !c.is_open()),
        "closed by the CHECKPOINT EXIT fill"
    );
    Ok(())
}

#[test]
fn margin_recheck_at_mark_exits_when_liquidation_lies_inside_the_emergency_buffer() -> Fallible<()>
{
    let config = synthetic_config()?;
    let mut state = held_long(&config, E8)?;
    // Liquidation at 100× leverage sits ≈ 0.6 % below the average, inside `E_rt − B` (98 − B).
    state
        .campaigns
        .get_mut(&CAMPAIGN)
        .ok_or("campaign")?
        .mgmt
        .leverage = 100;
    let (run, after) = run_synthetic(&config, &flat_bars(3)?, &[], state)?;
    let intents = manage_intents(&run);
    let (_, first) = intents.first().ok_or("a management decision")?;
    assert_eq!(first["rule"], "R3", "{intents:?}");
    assert_eq!(first["exit"], "MARGIN");
    assert!(
        after.campaigns.get(&CAMPAIGN).is_none_or(|c| !c.is_open()),
        "reduce-only exit closed the campaign"
    );
    Ok(())
}

#[test]
fn a_barrier_without_a_mark_minute_blocks_increases_and_cancels_the_resting_build_order()
-> Fallible<()> {
    let config = synthetic_config()?;
    let mut state = held_long(&config, 1_000_000)?;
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
        emergency: 98.0,
        qty: 1_000_000,
        at: SYNTH_START,
    };
    let u_px = reserve_order_stage(&mut budget, &filled)?;
    budget.record_fill(ReservationId(1), Qty(1_000_000), u_px)?;
    campaign.budget = budget;
    campaign.planned = stages.to_vec();
    campaign.stages_filled = BTreeSet::from([EntryStage::Confirmation]);
    campaign.next_reservation = 2;
    // Posted at +2m so it still rests when the +3m barrier is managed (the synthetic kernel has
    // no card, so every working order is TTL-cancelled at its first tick, after management).
    rest_stage_order(
        &mut state,
        &config,
        &RestingOrder {
            stage: EntryStage::Conviction,
            layer: 2,
            reservation: 2,
            limit: 99.0,
            emergency: 97.5,
            at: SYNTH_START + 2 * MINUTE,
            ..filled
        },
    )?;
    // Two minutes with bars (closing +1m, +2m), then a barrier at +3m whose minute delivered no
    // bar (no mark).
    let (run, after) = run_synthetic(
        &config,
        &flat_bars(2)?,
        &[Ts(SYNTH_START + 3 * MINUTE)],
        state,
    )?;
    let intents = manage_intents(&run);
    // This primitive fixture deliberately has no package owner. Its two priced minutes
    // already block optional increases; the subsequent missing-mark barrier keeps its own reason.
    assert_eq!(intents.len(), 3, "{intents:?}");
    for (index, (at, payload)) in intents[..2].iter().enumerate() {
        assert_eq!(*at, Ts(SYNTH_START + (index as i64 + 1) * MINUTE));
        assert_eq!(payload["rule"], "R10");
        assert_eq!(payload["reason"], "Blocked(UnknownUnsupported)");
        assert!(
            !payload["actions"]
                .as_array()
                .ok_or("actions")?
                .iter()
                .any(|a| a == "EXIT" || a == "REDUCE")
        );
    }
    let (at, payload) = &intents[2];
    assert_eq!(
        *at,
        Ts(SYNTH_START + 3 * MINUTE),
        "the barrier without a mark minute"
    );
    assert_eq!(payload["rule"], "R10");
    assert_eq!(payload["reason"], "Blocked(MarkUnavailable)");
    let actions = payload["actions"].as_array().ok_or("actions")?;
    assert!(actions.iter().any(|a| a == "CANCEL"), "{actions:?}");
    assert!(
        !actions.iter().any(|a| a == "EXIT" || a == "REDUCE"),
        "{actions:?}"
    );
    let campaign = after.campaigns.get(&CAMPAIGN).ok_or("campaign")?;
    assert!(
        campaign.is_open(),
        "R10 blocks increases only; nothing exits"
    );
    assert_eq!(campaign.inventory(), Qty(1_000_000));
    Ok(())
}

/// Hourly path (open → close, high, low) of a long: impulse top 103 (3rd hour), correction with the
/// internal lower high 102.1 (7th), the higher low 100.85 (9th, confirmed at the 11th close, still
/// below the LH), then the first close through the LH at the 12th (every pivot has its `k_trail = 2`
/// clearance, so the resume close and the swing confirmation fall on different closes).
const PULLBACK_HOURS: [(f64, f64, f64, f64); 12] = [
    (100.0, 101.0, 101.0, 100.0),
    (101.0, 102.0, 102.0, 101.0),
    (102.0, 102.9, 103.0, 102.0),
    (102.9, 101.5, 102.95, 101.5),
    (101.5, 100.9, 101.6, 100.7),
    (100.9, 101.7, 101.8, 100.9),
    (101.7, 102.0, 102.1, 101.6),
    (102.0, 101.2, 102.05, 101.1),
    (101.2, 100.9, 101.3, 100.85),
    (100.9, 101.4, 101.5, 100.9),
    (101.4, 101.9, 102.0, 101.3),
    (101.9, 102.4, 102.45, 101.8),
];

/// Minute bars tracing `PULLBACK_HOURS`: the hour's open moves linearly to its close, the extreme
/// minute (30th) carries the hour's high and low.
fn pullback_bars() -> Fallible<Vec<Bar>> {
    let mut bars = Vec::new();
    for (hour, (open, close, high, low)) in PULLBACK_HOURS.iter().enumerate() {
        for minute in 0..60 {
            let t = minute as f64 / 59.0;
            let px_open = open + (close - open) * t;
            let px_close = open + (close - open) * ((minute + 1) as f64 / 60.0).min(1.0);
            let (h, l) = if minute == 30 {
                (*high, *low)
            } else {
                (px_open.max(px_close), px_open.min(px_close))
            };
            bars.push(minute_bar(
                SYNTH_START + (hour as i64 * 60 + minute) * MINUTE,
                px_open,
                h.max(px_open.max(px_close)),
                l.min(px_open.min(px_close)),
                px_close,
            )?);
        }
    }
    Ok(bars)
}

#[test]
fn a_confirmed_pullback_resume_is_remembered_as_a_continuation_proof() -> Fallible<()> {
    let config = synthetic_config()?;
    let state = held_long(&config, E8)?;
    let (_, after) = run_synthetic(&config, &pullback_bars()?, &[], state)?;
    let campaign = after.campaigns.get(&CAMPAIGN).ok_or("campaign")?;
    // The higher low confirms at the 11th close (a NEW_SWING proof); the resume close is the 12th:
    // a proof there can only be PULLBACK_RESUME.
    assert_eq!(
        campaign.mgmt.last_proof_at,
        Some(Ts(SYNTH_START + 12 * HOUR)),
        "PULLBACK_RESUME at the first close through the internal LH (the 12th hour)"
    );
    Ok(())
}
