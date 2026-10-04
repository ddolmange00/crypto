//! One consumer for receipts retained by the native shadow producer, including recovered orders.
//! Checked removed orders of retained campaigns use this consumer as well. Closed campaigns
//! keep their closure and reconcile actual inventory only; verified orphans use the same path.
//! No raw receipt ingress, new approval, executor or retrospective increase from a late bar.
use crypto_domain::num::{Qty, Ts};

use super::campaign::booking::book_stage_fill;
use super::state::{DecisionState, StageOrder};
use super::{KernelError, StepWork};

fn receipt_error(detail: &str) -> KernelError {
    KernelError::Campaign(format!("native receipt: {detail}"))
}

/// Reconcile retained native sources before any producer tick or terminal removal, even when
/// the barrier contains no new bar. Already consumed receipts are not replayed as new fills.
pub(super) fn book_pending_native_fills(
    state: &mut DecisionState,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    record_pending_funding_holds(state, at, work)?;
    let keys: Vec<_> = state
        .orders
        .iter()
        .filter(|(_, order)| order.consumed_fills != order.order.fills().len())
        .map(|(key, _)| *key)
        .collect();
    for key in keys {
        let mut order = state
            .orders
            .get(&key)
            .cloned()
            .ok_or_else(|| receipt_error("source order vanished"))?;
        book_recorded_stage_fills(state, &mut order, false, at, work)?;
        if let Some(reason) = state.campaigns[&order.campaign_id].closed
            && !state.funding_holds.contains_key(&order.campaign_id)
        {
            super::terminal_source::archive_stage_order(
                state,
                &order,
                at,
                super::terminal_source::OrderRemoval::CampaignClosed(reason),
                work,
            )?;
            state.orders.remove(&key);
            state.terminal_pending.remove(&key);
        } else {
            state.orders.insert(key, order);
        }
    }
    Ok(())
}

/// Preflight before funding and again before native consumption, using immutable pending fills.
/// A hold defers this campaign's funding/finalization; verified inventory still gets protection.
pub(super) fn record_pending_funding_holds(
    state: &mut DecisionState,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let orders: Vec<_> = state
        .orders
        .values()
        .filter(|order| order.consumed_fills != order.order.fills().len())
        .cloned()
        .collect();
    for order in orders {
        if order.order.is_terminal()
            || state
                .campaigns
                .get(&order.campaign_id)
                .is_some_and(|c| c.closed.is_some())
        {
            state
                .terminal_pending
                .entry(order.order.intent_hash())
                .or_insert_with(|| super::takeover::PendingTerminalSource {
                    symbol: order.symbol,
                    reason: "UNCONSUMED_NATIVE_SUFFIX".into(),
                });
        }
        assess_recorded_stage_fills(state, &order, at, work)?;
    }
    Ok(())
}

/// Book only the unconsumed immutable native prefix, then advance its decision-state cursor.
/// A failure leaves the enclosing Kernel step uncommitted; cursor never advances past a failure.
pub(super) fn book_recorded_stage_fills(
    state: &mut DecisionState,
    order: &mut StageOrder,
    ambiguous: bool,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    assess_recorded_stage_fills(state, order, at, work)?;
    let from = order.consumed_fills;
    while order.consumed_fills < order.order.fills().len() {
        let fill = order.order.fills()[order.consumed_fills];
        book_stage_fill(state, order, &fill, ambiguous, at, work)?;
        order.consumed_fills += 1;
    }
    if order.consumed_fills != from {
        work.native_consumptions
            .push(super::boundary::NativeConsumption::capture(
                order, from, at,
            )?);
    }
    Ok(())
}

fn assess_recorded_stage_fills(
    state: &mut DecisionState,
    order: &StageOrder,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    validate_native_prefix(state, order, at)?;
    if state.funding_holds.contains_key(&order.campaign_id) {
        return Ok(());
    }
    for fill in &order.order.fills()[order.consumed_fills..] {
        if super::funding::correction::assess_inventory_change(
            state,
            order.campaign_id,
            fill,
            at,
            work,
        )?
        .is_none()
        {
            return Ok(());
        }
    }
    Ok(())
}

fn validate_native_prefix(
    state: &DecisionState,
    order: &StageOrder,
    at: Ts,
) -> Result<(), KernelError> {
    let fills = order.order.fills();
    let pending = fills
        .get(order.consumed_fills..)
        .ok_or_else(|| receipt_error("cursor exceeds native source"))?;
    let c = state
        .campaigns
        .get(&order.campaign_id)
        .ok_or_else(|| receipt_error("original campaign unavailable"))?;
    let body = &order.order.intent().body;
    if crypto_domain::shadow::OrderIntent::seal(body.clone())?.intent_hash
        != order.order.intent_hash()
    {
        return Err(receipt_error("native intent body changed after approval"));
    }
    if body.campaign_id != c.campaign_id
        || body.layer_id != order.layer_id
        || body.symbol != c.symbol
        || order.symbol != c.symbol
        || body.side != c.side
        || body.package != c.pin.package
        || body.recipe != c.pin.entry_recipe
        || body.reduce_only
        || body.approval_id.is_none()
    {
        return Err(receipt_error(
            "source differs from original campaign approval",
        ));
    }
    let (intent_hash, target) = c
        .budget
        .reservation_source(order.reservation_id)
        .ok_or_else(|| receipt_error("original reservation unavailable"))?;
    if intent_hash != order.approval_intent_hash || order.order.booked() > target {
        return Err(receipt_error("source differs from original reservation"));
    }
    let mut new_qty = Qty(0);
    let mut previous = order
        .consumed_fills
        .checked_sub(1)
        .map(|i| fills[i].filled_at);
    for fill in pending {
        if fill.intent_hash != order.order.intent_hash()
            || fill.filled_at < body.created_at
            || fill.filled_at > at
            || previous.is_some_and(|t| fill.filled_at <= t)
        {
            return Err(receipt_error("foreign, future or unordered native source"));
        }
        new_qty = new_qty
            .checked_add(fill.qty)
            .map_err(|e| receipt_error(&e.to_string()))?;
        previous = Some(fill.filled_at);
    }
    let consumed_qty = order
        .order
        .booked()
        .checked_sub(new_qty)
        .map_err(|e| receipt_error(&e.to_string()))?;
    let accounted_qty = c
        .ledger
        .layer(order.layer_id)
        .map_or(Qty(0), |layer| layer.filled_qty);
    if consumed_qty != accounted_qty {
        return Err(receipt_error(
            "native cursor differs from cumulative layer quantity",
        ));
    }
    Ok(())
}
