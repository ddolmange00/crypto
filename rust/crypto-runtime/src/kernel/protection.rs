//! Before step ③ and step ③ (ARCHITECTURE §5-5; STRATEGY §6 MGMT-05 평가 순서 · §9 EXEC-00 3 · 4 ·
//! EXEC-04; T10 T129 T130).
//!
//! [`apply_minute_fills`]: for the minute that closed at `decision_at`, per symbol in rank order —
//! every working stage order's bar (`crypto_shadow::fills::evaluate_order_bar`; mark of the same
//! minute and the campaign's `E_rt` for `ORDER_AMBIGUOUS`, T10), then the reduce-only exits
//! admitted at the previous step (`evaluate_exit_fill`, the bar's open ∓ slip, clamped to the
//! inventory), then the resting TACTICAL orders (trade-through at the limit, maker, clamped).
//! [`apply_pending_stops`]: every pending `E_rt` with `effective_from ≤ decision_at`
//! (`crypto_campaign::ratchet::apply_realtime_stop`) → `ProtectionMoved`.
//! [`evaluate_protection`]: step ③ per campaign with inventory (`protection_eval`); a stop fill
//! books a protection-stop reduce (`ProtectionTriggered` + `FillObserved`) and a flat campaign
//! closes with `EMERGENCY` (MGMT-01 R2). A close rule of the same boundary then meets zero
//! inventory at the effect gate and is a no-op (T130).
//!
//! Decisions (canon silent):
//! - **Late bars** (the minutes of a downtime delivered after a restart, `Bar.late`) never fill a
//!   working increase order (EXEC-05 소급 진입 0, T93); exits, TACTICAL and protection read them
//!   (소급 위험 축소 즉시).
//! - **Queue arm in replay**: the lake has no aggTrades, so the queue arm is not valid for any bar
//!   and the booked fill is the trade-through arm's (the canon's conservative arm); every arm is
//!   allowed by the route (`fill_arms`), TOB is never booked (EXEC-03).
//! - **TACTICAL fill model**: a resting reduce-only post-only limit fills its whole resting
//!   quantity when a bar trades through the limit (sell: `high > limit`), at the limit, maker fee;
//!   no queue model for reduces (conservative: a touch does not fill).
//! - **Exit slip** = `exec.slip` of the symbol's cost inputs (`risk_geometry::estimate_slip` on
//!   `ATR_1m`), the same pessimistic arm the protection fill uses; without an ATR the slip is one
//!   tick.
use std::collections::BTreeSet;

use crypto_campaign::accounting::{Liquidity, ReduceCause};
use crypto_campaign::ratchet::{RealtimeApply, apply_realtime_stop};
use crypto_domain::bar::Bar;
use crypto_domain::campaign::ExitReason;
use crypto_domain::ids::{CampaignId, Digest32};
use crypto_domain::num::{Px, Qty, Ts};
use crypto_domain::shadow::{FillArm, ShadowFill, ShadowFillFields};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_scenario::risk_geometry::{SlipInputs, estimate_slip};
use crypto_shadow::arms::{TradeBar, is_traded_through};
use crypto_shadow::costs::{Liquidity as ShadowLiquidity, compute_fill_fee};
use crypto_shadow::fills::{BarFacts, evaluate_exit_fill, evaluate_order_bar};
use crypto_shadow::protection::{
    BacklogEviction, MarkBar, ProtectionFill, ProtectionInput, StopLineAt, protection_eval,
};

use super::campaign::booking::{
    book_reduce_fill, book_stage_fill, build_protection_payload, close_campaign,
};
use super::event::StepInputs;
use super::payload::EvictionPayload;
use super::state::{CampaignState, CampaignStepFacts, DecisionState};
use super::symbol::SymbolLane;
use super::{KernelConfig, KernelError, StepWork};

fn protection_error(detail: impl ToString) -> KernelError {
    KernelError::Protection(detail.to_string())
}

fn trade_bar(bar: &Bar) -> TradeBar {
    TradeBar {
        open_time: bar.open_time,
        open: bar.open,
        high: bar.high,
        low: bar.low,
        close: bar.close,
    }
}

/// `exec.slip` of `lane` (module docs).
pub(super) fn compute_exit_slip(lane: &SymbolLane<'_>, config: &KernelConfig) -> Px {
    let costs = lane.costs();
    let inputs = SlipInputs {
        spread_p95: costs.spread_p95,
        atr_1m: costs.atr_1m,
        atr_5m: costs.atr_5m,
    };
    match estimate_slip(inputs, config.policies.scenario.slip) {
        Ok(Some(estimate)) => estimate.slip.max(config.tick),
        _ => config.tick,
    }
}

fn all_arms() -> BTreeSet<FillArm> {
    [FillArm::TradeThrough, FillArm::Queue, FillArm::Tob]
        .into_iter()
        .collect()
}

/// Fills of the minute that just closed (module docs).
pub(super) fn apply_minute_fills(
    state: &mut DecisionState,
    lanes: &mut [SymbolLane<'_>],
    config: &KernelConfig,
    inputs: &StepInputs,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    for campaign in state.campaigns.values_mut() {
        campaign.step_facts = CampaignStepFacts::default();
    }
    for lane in lanes.iter() {
        let symbol = lane.symbol();
        let Some(bars) = inputs.bars.get(&symbol) else {
            continue;
        };
        for (_, bar) in bars {
            apply_order_bars(state, lane, config, bar, at, work)?;
            apply_exit_fills(state, lane, config, symbol, bar, at, work)?;
            apply_tactical_fills(state, config, symbol, bar, at, work)?;
        }
    }
    Ok(())
}

/// Working stage orders of `symbol` whose campaign is open (a closed campaign's orders were
/// cancelled at its close; never fill one).
fn select_live_orders(state: &DecisionState, symbol: Symbol) -> Vec<Digest32> {
    state
        .orders
        .iter()
        .filter(|(_, order)| {
            order.symbol == symbol
                && state
                    .campaigns
                    .get(&order.campaign_id)
                    .is_some_and(|c| c.is_open())
        })
        .map(|(key, _)| *key)
        .collect()
}

fn apply_order_bars(
    state: &mut DecisionState,
    lane: &SymbolLane<'_>,
    config: &KernelConfig,
    bar: &Bar,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let arms = all_arms();
    for key in select_live_orders(state, lane.symbol()) {
        let Some(order) = state.orders.get(&key).cloned() else {
            continue;
        };
        if bar.open_time < order.order.intent().body.created_at || bar.late {
            continue;
        }
        let stop_line = state
            .campaigns
            .get(&order.campaign_id)
            .and_then(|c| c.protection.map(|p| p.realtime_stop.px))
            .unwrap_or_else(|| order.order.emergency_px());
        let mark = lane.marks.get(&bar.open_time).and_then(|minute| {
            minute
                .ws
                .or(minute.sampled)
                .or(minute.official.map(|o| o.bar))
                .or(minute.last)
        });
        let facts = BarFacts {
            bar: trade_bar(bar),
            trades: None,
            fill_arms: &arms,
            mark: mark.map(|m: MarkBar| m),
            stop_line,
        };
        let outcome = evaluate_order_bar(&order.order, &facts, &config.policies.fees)
            .map_err(protection_error)?;
        let mut next = order.clone();
        next.order = outcome.order;
        next.sweep_extreme = match next.order.side() {
            Side::Long => next.sweep_extreme.min(bar.low),
            Side::Short => next.sweep_extreme.max(bar.high),
        };
        if let Some(fill) = outcome.booked {
            book_stage_fill(state, &next, &fill, outcome.ambiguity.is_some(), at, work)?;
        }
        state.orders.insert(key, next);
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn apply_exit_fills(
    state: &mut DecisionState,
    lane: &SymbolLane<'_>,
    config: &KernelConfig,
    symbol: Symbol,
    bar: &Bar,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let slip = compute_exit_slip(lane, config);
    let (due, rest): (Vec<_>, Vec<_>) = std::mem::take(&mut state.exits)
        .into_iter()
        .partition(|exit| exit.symbol == symbol && bar.open_time >= exit.intent.body.created_at);
    state.exits = rest;
    for exit in due {
        let Some(campaign) = state.campaigns.get(&exit.campaign_id) else {
            continue;
        };
        let qty = exit.qty.min(campaign.inventory());
        if qty.0 <= 0 {
            continue;
        }
        let fill = evaluate_exit_fill(
            &exit.intent,
            campaign.side,
            qty,
            &trade_bar(bar),
            slip,
            config.tick,
            &config.policies.fees,
        )
        .map_err(protection_error)?;
        book_reduce_fill(
            state,
            exit.campaign_id,
            &fill,
            ReduceCause::Voluntary,
            Liquidity::Taker,
            exit.reason,
            at,
            work,
        )?;
    }
    Ok(())
}

fn apply_tactical_fills(
    state: &mut DecisionState,
    config: &KernelConfig,
    symbol: Symbol,
    bar: &Bar,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let ids: Vec<_> = state
        .tactical
        .iter()
        .filter(|(_, order)| order.symbol == symbol && bar.open_time >= order.posted_at)
        .map(|(id, _)| *id)
        .collect();
    for campaign_id in ids {
        let (Some(order), Some(campaign)) = (
            state.tactical.get(&campaign_id).cloned(),
            state.campaigns.get(&campaign_id),
        ) else {
            continue;
        };
        let sell_side = match campaign.side {
            Side::Long => Side::Short,
            Side::Short => Side::Long,
        };
        if !is_traded_through(sell_side, order.limit_px, &trade_bar(bar)) {
            continue;
        }
        let qty = order.qty.min(campaign.inventory());
        if qty.0 <= 0 {
            state.tactical.remove(&campaign_id);
            continue;
        }
        let fee = compute_fill_fee(
            order.limit_px,
            qty,
            ShadowLiquidity::Maker,
            &config.policies.fees,
        )
        .map_err(protection_error)?;
        let fill = ShadowFill::try_from(ShadowFillFields {
            intent_hash: order.intent.intent_hash,
            qty,
            px: order.limit_px,
            fee,
            arm: FillArm::TradeThrough,
            filled_at: bar.close_time()?,
            late: false,
        })?;
        state.tactical.remove(&campaign_id);
        if let Some(campaign) = state.campaigns.get_mut(&campaign_id) {
            campaign.step_facts.tactical_filled = qty;
        }
        book_reduce_fill(
            state,
            campaign_id,
            &fill,
            ReduceCause::Voluntary,
            Liquidity::Maker,
            Some(ExitReason::TacticalTp),
            at,
            work,
        )?;
    }
    Ok(())
}

/// Pending `E_rt` lines due at `at` (module docs).
pub(super) fn apply_pending_stops(
    state: &mut DecisionState,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    for campaign in state.campaigns.values_mut() {
        if !campaign.is_open() {
            campaign.pending_stop = None;
            continue;
        }
        let (Some(pending), Some(protection)) = (campaign.pending_stop, campaign.protection) else {
            continue;
        };
        match apply_realtime_stop(&protection, &pending, at).map_err(protection_error)? {
            RealtimeApply::NotYetEffective { .. } => continue,
            RealtimeApply::Applied(next) => {
                work.push(
                    K::ProtectionMoved,
                    at,
                    &build_protection_payload(campaign, &next),
                )?;
                campaign.stop_lines.push(StopLineAt {
                    effective_from: pending.effective_from,
                    line: next.realtime_stop,
                });
                campaign.protection = Some(next);
            }
            RealtimeApply::NoImprovement | RealtimeApply::Stale { .. } => {}
        }
        campaign.pending_stop = None;
    }
    Ok(())
}

/// Step ③ (module docs), BTC first.
pub(super) fn evaluate_protection(
    state: &mut DecisionState,
    lanes: &[SymbolLane<'_>],
    config: &KernelConfig,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    for lane in lanes {
        let slip = compute_exit_slip(lane, config);
        let ids: Vec<_> = state
            .campaigns
            .values()
            .filter(|c| c.symbol == lane.symbol() && c.is_open() && c.inventory().0 > 0)
            .map(|c| c.campaign_id)
            .collect();
        for campaign_id in ids {
            let Some(campaign) = state.campaigns.get(&campaign_id) else {
                continue;
            };
            let (Some(protection), Some(book)) = (campaign.protection, &campaign.protection_book)
            else {
                continue;
            };
            let input = ProtectionInput {
                state: &protection,
                line_history: &campaign.stop_lines,
                inventory: campaign.inventory(),
                marks: &lane.marks,
                decision_at: at,
                slip,
                tick: config.tick,
                fees: &config.policies.fees,
            };
            let eval = protection_eval(book, &input, &config.policies.protection)
                .map_err(protection_error)?;
            let campaign = state
                .campaigns
                .get_mut(&campaign_id)
                .ok_or_else(|| protection_error("campaign vanished"))?;
            campaign.protection_book = Some(eval.book);
            if let Some(evicted) = eval.evicted {
                record_backlog_eviction(campaign, &evicted, at, work)?;
            }
            if let Some(stop_fill) = eval.fill {
                book_stop_fill(state, campaign_id, &stop_fill, at, work)?;
            }
        }
    }
    Ok(())
}

/// The `E_rt` stop fill of step ③: `ProtectionTriggered`, the protection-stop reduce, and the
/// `EMERGENCY` close of a flat campaign (MGMT-01 R2).
fn book_stop_fill(
    state: &mut DecisionState,
    campaign_id: CampaignId,
    stop_fill: &ProtectionFill,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let campaign = state
        .campaigns
        .get_mut(&campaign_id)
        .ok_or_else(|| protection_error("campaign vanished"))?;
    let Some(protection) = campaign.protection else {
        return Err(protection_error("a stop fill without protection"));
    };
    campaign.step_facts.realtime_stop_filled = true;
    let mut payload = build_protection_payload(campaign, &protection);
    payload.minute_open_us = Some(stop_fill.minute_open.0);
    payload.fill_e8 = Some(stop_fill.fill.px.0);
    payload.late = stop_fill.fill.late;
    work.push(K::ProtectionTriggered, at, &payload)?;
    book_reduce_fill(
        state,
        campaign_id,
        &stop_fill.fill,
        ReduceCause::ProtectionStop,
        Liquidity::Taker,
        Some(ExitReason::Emergency),
        at,
        work,
    )?;
    if state
        .campaigns
        .get(&campaign_id)
        .is_some_and(|c| c.inventory() == Qty(0))
    {
        close_campaign(state, campaign_id, ExitReason::Emergency, at, work)?;
    }
    Ok(())
}

/// Unjudged minutes evicted from the protection backlog (`ProtectionPolicy::max_backlog_minutes`):
/// the protection turns DEGRADED — it stays so while the book has evicted minutes (the re-arm does
/// not clear it) — and the alert is the `ProtectionMoved` row with `status = DEGRADED` and the
/// evicted range (module docs of `crypto_shadow::protection`).
fn record_backlog_eviction(
    campaign: &mut CampaignState,
    evicted: &BacklogEviction,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let Some(protection) = campaign.protection else {
        return Ok(());
    };
    let next = crypto_domain::shadow::ProtectionState::try_from(
        crypto_domain::shadow::ProtectionStateFields {
            status: crypto_domain::shadow::ProtectionStatus::Degraded,
            ..*protection
        },
    )?;
    let mut payload = build_protection_payload(campaign, &next);
    payload.evicted = Some(EvictionPayload {
        first_open_us: evicted.first_open.0,
        last_open_us: evicted.last_open.0,
        minutes: evicted.minutes,
    });
    work.push(K::ProtectionMoved, at, &payload)?;
    campaign.protection = Some(next);
    Ok(())
}
