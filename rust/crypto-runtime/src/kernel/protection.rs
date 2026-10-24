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
//! - **Queue arm in replay**: the arms are the SCOUT route's (`SymbolLane::fill_arms`,
//!   `crypto_scenario::micro::evaluate_scout_route`): the queue arm needs BOOK and TRADE READY and the
//!   bar-only lake has no book or individual prints. Explicit PIT Book/Trade facts admit the
//!   existing queue arm, bounded to this minute and resting generation; otherwise the existing
//!   trade-through rule applies. One native fill per order per closed minute; TOB is never booked.
//! - **TACTICAL fill model**: a resting reduce-only post-only limit fills its whole resting
//!   quantity when a bar trades through the limit (sell: `high > limit`), at the limit, maker fee;
//!   no queue model for reduces (conservative: a touch does not fill).
//! - **Exit slip** = `exec.slip` of the symbol's cost inputs (`risk_geometry::estimate_slip` on
//!   `ATR_1m`), the same pessimistic arm the protection fill uses; without an ATR the slip is one
//!   tick.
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
    book_prepared_reduce_fill, book_reduce_fill, build_protection_payload, close_campaign,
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
pub(super) fn compute_exit_slip(
    lane: &SymbolLane<'_>,
    config: &KernelConfig,
    at: Ts,
) -> Result<Px, KernelError> {
    let tick = config
        .specs
        .get(&lane.symbol())
        .ok_or_else(|| protection_error("exit instrument spec unavailable"))?
        .tick;
    let mut costs = lane.costs();
    costs.spread_p95 = lane.read_market(at).spread_p95;
    let inputs = SlipInputs {
        spread_p95: costs.spread_p95,
        atr_1m: costs.atr_1m,
        atr_5m: costs.atr_5m,
    };
    Ok(match estimate_slip(inputs, config.policies.scenario.slip) {
        Ok(Some(estimate)) => estimate.slip.max(tick),
        _ => tick,
    })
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
    super::native_fills::book_pending_native_fills(state, at, work)?;
    super::takeover::record_opposite_holds(state, at, work)?;
    if !state.opposite_holds.is_empty() {
        super::campaign::StepCampaign::new(config, at, &[]).apply_effects(
            state,
            lanes,
            Vec::new(),
            Vec::new(),
            work,
        )?;
    }
    for lane in lanes.iter_mut() {
        let symbol = lane.symbol();
        let Some(bars) = inputs.bars.get(&symbol) else {
            continue;
        };
        for (_, bar) in bars {
            apply_order_bars(state, lane, config, bar, at, work)?;
            apply_exit_fills(state, lane, config, symbol, bar, at, work)?;
            apply_tactical_fills(state, config, symbol, bar, at, work)?;
            lane.driver.market.consume_through(bar.close_time()?);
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
                && !state.has_terminal_source_pending(symbol)
                && !state.protection_takeovers.contains_key(&order.campaign_id)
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
    let arms = lane.fill_arms(at)?;
    // M-1 (2026-10-14): when both sides rest on one symbol, the side the bar's path reaches first
    // fills first and the opposite-inventory guard below holds the other off. OHLC path convention:
    // a bar closing at or above its open went low first (buy limits first), else high first (sell
    // limits first); one side keeps the key order. Before, the intent-hash order picked the side.
    let buys_first = bar.close >= bar.open;
    let mut keys = select_live_orders(state, lane.symbol());
    keys.sort_by_key(|key| {
        let buy = state
            .orders
            .get(key)
            .is_some_and(|order| order.order.side() == Side::Long);
        buy != buys_first
    });
    for key in keys {
        let Some(order) = state.orders.get(&key).cloned() else {
            continue;
        };
        if bar.open_time < order.order.intent().body.created_at || bar.late {
            continue;
        }
        if order.order.state() != crypto_domain::shadow::OrderState::CancelPending
            && crypto_shadow::effect_gate::has_opposite_inventory(
                state
                    .campaigns
                    .values()
                    .map(|c| (c.symbol, c.side, c.inventory())),
                order.symbol,
                order.order.side(),
            )
        {
            // One-way account: a fill booked earlier (this minute included) occupied the symbol on
            // the other side. This order does not fill against it; the order tick of this step
            // cancels it (`UpstreamCancel::OppositeInventory`). A CANCEL_PENDING order is still
            // evaluated: no bar opening at or after its cancel request can fill it, and that bar
            // moves it to CANCELED.
            *work
                .drops
                .entry(("fill".into(), "OPPOSITE_INVENTORY_NO_FILL".into()))
                .or_default() += 1;
            continue;
        }
        if order.order.state() != crypto_domain::shadow::OrderState::CancelPending
            && !super::campaign::siblings::is_sibling_joint_feasible(
                state,
                config,
                &order,
                || {
                    super::campaign::siblings::compute_bar_slip(
                        config,
                        order.symbol,
                        bar.high,
                        bar.low,
                    )
                },
                None,
            )
        {
            // D-86 ⑥ at fill time: another campaign of this side holds inventory (booked earlier,
            // this minute included) and this leg's fill would leave the side's joint position
            // liquidating before its outermost E at the joint's highest L*, the buffer's stress
            // slip being this bar's own range (deterministic in catch-up and on resume; no input →
            // not feasible). The leg does not fill;
            // the order tick of this step re-certifies it (`SIBLING_LIQ_INFEASIBLE`). Two waiting
            // siblings reached in one minute therefore never both fill unless jointly certified.
            *work
                .drops
                .entry((
                    "fill".into(),
                    super::level_ban::SIBLING_LIQ_INFEASIBLE.into(),
                ))
                .or_default() += 1;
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
        let window = lane.driver.market.read_window(
            bar.open_time,
            bar.close_time()?,
            order.order.resting_since(),
            at,
            &config.policies.market_input,
        );
        let facts = BarFacts {
            bar: trade_bar(bar),
            trades: window.prints.as_deref(),
            fill_arms: &arms,
            mark: mark.map(|m: MarkBar| m),
            stop_line,
        };
        let outcome = evaluate_order_bar(&order.order, &facts, &config.policies.fees)
            .map_err(protection_error)?;
        super::market::record_order_inputs(work, at, key, "CLOSED_MINUTE", &window.evidence)?;
        let mut next = order.clone();
        next.order = outcome.order;
        next.sweep_extreme = match next.order.side() {
            Side::Long => next.sweep_extreme.min(bar.low),
            Side::Short => next.sweep_extreme.max(bar.high),
        };
        super::native_fills::book_recorded_stage_fills(
            state,
            &mut next,
            outcome.ambiguity.is_some(),
            at,
            work,
        )?;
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
    let slip = compute_exit_slip(lane, config, at)?;
    let tick = config
        .specs
        .get(&symbol)
        .ok_or_else(|| protection_error("exit instrument spec unavailable"))?
        .tick;
    let (due, rest): (Vec<_>, Vec<_>) = std::mem::take(&mut state.exits)
        .into_iter()
        .partition(|exit| exit.symbol == symbol && bar.open_time >= exit.intent.body.created_at);
    state.exits = rest;
    for exit in due {
        let Some(campaign) = state.campaigns.get(&exit.campaign_id) else {
            continue;
        };
        let qty = exit.qty.min(super::takeover::reduce_limit_at(
            state,
            exit.campaign_id,
            bar.open_time,
        ));
        if qty.0 <= 0 {
            continue;
        }
        let fill = evaluate_exit_fill(
            &exit.intent,
            campaign.side,
            qty,
            &trade_bar(bar),
            slip,
            tick,
            &config.policies.fees,
        )
        .map_err(protection_error)?;
        if !book_reduce_fill(
            state,
            exit.campaign_id,
            &fill,
            ReduceCause::Voluntary,
            Liquidity::Taker,
            exit.reason,
            at,
            work,
        )? {
            state.exits.push(exit);
        }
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
        let qty = order.qty.min(super::takeover::reduce_limit_at(
            state,
            campaign_id,
            bar.close_time()?,
        ));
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
        if book_reduce_fill(
            state,
            campaign_id,
            &fill,
            ReduceCause::Voluntary,
            Liquidity::Maker,
            Some(ExitReason::TacticalTp),
            at,
            work,
        )? {
            state.tactical.remove(&campaign_id);
            if let Some(campaign) = state.campaigns.get_mut(&campaign_id) {
                campaign.step_facts.tactical_filled = qty;
                // D-95: the first TP1 fill starts the break-even / 1R-step lock.
                if config.policies.management.profit_lock_step_r.is_some()
                    && campaign.mgmt.profit_lock.is_none()
                {
                    campaign.mgmt.profit_lock = Some(crate::kernel::state::ProfitLock {
                        tp1_px: order.limit_px,
                        peak_px: order.limit_px,
                    });
                }
            }
        }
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
        let slip = compute_exit_slip(lane, config, at)?;
        let ids: Vec<_> = state
            .campaigns
            .values()
            .filter(|c| c.symbol == lane.symbol() && c.inventory().0 > 0)
            .map(|c| c.campaign_id)
            .collect();
        for campaign_id in ids {
            // The common mandatory net exit owns protection of an opposite-inventory hold.
            // A zero net has no exchange-side remainder; neither campaign may buy/sell it.
            let opposite = super::takeover::has_opposite(state, campaign_id);
            if opposite {
                let symbol = state.campaigns[&campaign_id].symbol;
                if state.exits.iter().any(|exit| exit.symbol == symbol)
                    || super::takeover::net_owner(state, symbol) != Some(campaign_id)
                {
                    continue;
                }
            }
            let Some(campaign) = state.campaigns.get(&campaign_id) else {
                continue;
            };
            let (Some(protection), Some(book)) = (campaign.protection, &campaign.protection_book)
            else {
                continue;
            };
            let spec = config
                .specs
                .get(&campaign.symbol)
                .ok_or_else(|| protection_error("protection instrument spec unavailable"))?;
            let input = ProtectionInput {
                state: &protection,
                line_history: &campaign.stop_lines,
                inventory: campaign.inventory(),
                inventory_history: campaign.ledger.protection_quantities(),
                qty_step: spec.step,
                marks: &lane.marks,
                decision_at: at,
                slip,
                tick: spec.tick,
                fees: &config.policies.fees,
            };
            let eval = protection_eval(book, &input, &config.policies.protection)
                .map_err(protection_error)?;
            let prepared_stop = if let Some(mut fill) = eval.fill {
                if opposite {
                    let qty = fill.fill.qty.min(super::takeover::reduce_limit_at(
                        state,
                        campaign_id,
                        fill.fill.filled_at,
                    ));
                    if qty.0 <= 0 {
                        continue;
                    }
                    fill.fill = ShadowFill::try_from(ShadowFillFields {
                        qty,
                        fee: compute_fill_fee(
                            fill.fill.px,
                            qty,
                            ShadowLiquidity::Taker,
                            &config.policies.fees,
                        )
                        .map_err(protection_error)?,
                        ..*fill.fill
                    })?;
                }
                let Some(sources) = super::funding::correction::assess_inventory_change(
                    state,
                    campaign_id,
                    &fill.fill,
                    at,
                    work,
                )?
                else {
                    // Preserve the unbookable historical fill/book. The existing emergency gate
                    // admits a current reduce of known inventory, independently of this hold.
                    if let Some(campaign) = state.campaigns.get_mut(&campaign_id) {
                        campaign.step_facts.unfilled_protection_breach = true;
                    }
                    continue;
                };
                Some((fill, sources))
            } else {
                None
            };
            let campaign = state
                .campaigns
                .get_mut(&campaign_id)
                .ok_or_else(|| protection_error("campaign vanished"))?;
            campaign.protection_book = Some(eval.book);
            if let Some(evicted) = eval.evicted {
                record_backlog_eviction(campaign, &evicted, at, work)?;
            }
            if let Some(breach) = eval.unfilled_breach {
                campaign.step_facts.unfilled_protection_breach = true;
                let protection = campaign
                    .protection
                    .ok_or_else(|| protection_error("breach without protection"))?;
                let mut payload = build_protection_payload(campaign, &protection);
                payload.realtime_stop_e8 = breach.stop.px.0;
                payload.realtime_version = breach.stop.version;
                payload.minute_open_us = Some(breach.minute_open.0);
                payload.late = at
                    > breach
                        .minute_open
                        .checked_add(crypto_domain::num::Dur::MINUTE)
                        .map_err(protection_error)?;
                work.push(K::ProtectionTriggered, at, &payload)?;
            }
            if let Some((stop_fill, sources)) = prepared_stop {
                super::campaign::manage::package_axes::record_package_emergency(
                    state,
                    lane,
                    &stop_fill,
                    at,
                    &config.policies.protection,
                    work,
                )?;
                let trail = config.policies.scenario.trail_stop_reason;
                book_stop_fill(state, campaign_id, &stop_fill, (&sources, trail), at, work)?;
            }
        }
    }
    // Already-filled versions remain historical. Re-arm surviving closed inventory only after
    // this boundary's evaluation, so the next-boundary line cannot rewrite the current minute.
    let residuals: Vec<_> = state
        .campaigns
        .values()
        .filter(|c| c.closed.is_some() && c.inventory().0 > 0)
        .map(|c| c.campaign_id)
        .collect();
    for id in residuals {
        rearm_historical_residual(state, id, at, work)?;
    }
    Ok(())
}

/// D-62 ① exit reason of an `E_rt` stop fill and of the residual close it forces (v61 review #3):
/// `TRAIL_STOP` when `trail_stop_reason` is on and `S_close` sits beyond the average entry of the
/// open position on the profit side, else `EMERGENCY`.
pub(crate) fn read_stop_exit_reason(
    campaign: &CampaignState,
    trail_stop_reason: bool,
) -> ExitReason {
    let average = campaign.ledger.open_average().ok().flatten();
    let trailing = campaign
        .protection
        .and_then(|protection| protection.close_stop)
        .is_some_and(|line| {
            crypto_campaign::ratchet::is_close_stop_in_profit(campaign.side, line.px, average)
        });
    if trail_stop_reason && trailing {
        ExitReason::TrailStop
    } else {
        ExitReason::Emergency
    }
}

/// The `E_rt` stop fill of step ③: `ProtectionTriggered`, the protection-stop reduce, and the
/// close of a flat campaign (MGMT-01 R2): `TRAIL_STOP` when `trail_stop_reason` is on and `S_close`
/// sits beyond the average entry on the profit side (D-62 ①), else `EMERGENCY`.
pub(super) fn book_stop_fill(
    state: &mut DecisionState,
    campaign_id: CampaignId,
    stop_fill: &ProtectionFill,
    (sources, trail_stop_reason): (&[crypto_domain::funding::FundingSource], bool),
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
    let reason = read_stop_exit_reason(campaign, trail_stop_reason);
    campaign.step_facts.realtime_stop_filled = true;
    let mut payload = build_protection_payload(campaign, &protection);
    payload.realtime_stop_e8 = stop_fill.stop.px.0;
    payload.realtime_version = stop_fill.stop.version;
    payload.minute_open_us = Some(stop_fill.minute_open.0);
    payload.fill_e8 = Some(stop_fill.fill.px.0);
    payload.late = stop_fill.fill.late;
    work.push(K::ProtectionTriggered, at, &payload)?;
    book_prepared_reduce_fill(
        state,
        campaign_id,
        &stop_fill.fill,
        ReduceCause::ProtectionStop,
        Liquidity::Taker,
        Some(reason),
        sources,
        at,
        work,
    )?;
    rearm_historical_residual(state, campaign_id, at, work)?;
    if state
        .campaigns
        .get(&campaign_id)
        .is_some_and(|c| c.inventory() == Qty(0))
    {
        close_campaign(state, campaign_id, reason, at, work)?;
    }
    Ok(())
}

/// A past stop must not sell future entries at the past price. Their current residual gets a
/// new coverage version at the next boundary and a common emergency reduce in step ⑩.
fn rearm_historical_residual(
    state: &mut DecisionState,
    campaign_id: CampaignId,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let c = state
        .campaigns
        .get_mut(&campaign_id)
        .ok_or_else(|| protection_error("campaign vanished"))?;
    if c.inventory().0 == 0 {
        return Ok(());
    }
    let old = c
        .protection
        .ok_or_else(|| protection_error("residual has no protection"))?;
    if !c
        .protection_book
        .as_ref()
        .is_some_and(|book| book.filled_versions().contains(&old.realtime_stop.version))
    {
        return Ok(());
    }
    let version = old
        .realtime_stop
        .version
        .checked_add(1)
        .ok_or_else(|| protection_error("protection version overflow"))?;
    let next = crypto_domain::shadow::ProtectionState::try_from(
        crypto_domain::shadow::ProtectionStateFields {
            realtime_stop: crypto_domain::shadow::StopLine {
                px: old.realtime_stop.px,
                version,
            },
            ..*old
        },
    )?;
    if let Some(pending) = c.pending_stop.as_mut()
        && pending.expected_version == old.realtime_stop.version
    {
        pending.expected_version = version;
    }
    c.stop_lines.push(StopLineAt {
        effective_from: at
            .checked_add(crypto_domain::num::Dur::MINUTE)
            .map_err(protection_error)?,
        line: next.realtime_stop,
    });
    c.protection = Some(next);
    work.push(K::ProtectionMoved, at, &build_protection_payload(c, &next))?;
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
    campaign.record_protection_status(next.status, at);
    campaign.protection = Some(next);
    Ok(())
}
