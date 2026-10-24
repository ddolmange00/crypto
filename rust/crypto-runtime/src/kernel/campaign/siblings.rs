//! D-86 ⑤ ⑥ joint liquidation line of waiting siblings (STRATEGY D-86; design
//! `session_20261020_v64_entry_profit_design.md` §1 C1 1-3 · 1-4). With several campaigns of one
//! `(symbol, side)`, the position the account would hold is the side's inventory plus every
//! working increase leg that can still fill; it must liquidate beyond the outermost emergency
//! line at the leverage it is held at. No new calculator: `crypto_campaign::feasibility`
//! (`evaluate_feasibility`, `liq_feasible`, `resolve_outermost_emergency`) is called on the joint.
//!
//! Decisions (canon silent):
//! - The leverage a joint of two or more campaigns is checked at is the highest granted L* among
//!   its legs: the isolated position's effective leverage `C / Σ(C_i / L_i)` never exceeds it, and
//!   the liquidation price moves toward the entry as L rises (feasibility is monotone in L), so
//!   feasibility at it implies feasibility at the actual one. A joint of one campaign keeps the v63
//!   approval check (some L ≥ 1 feasible, [`evaluate_feasibility`]).
//! - A working leg can still fill unless its order is terminal or CANCEL_PENDING (no bar opening at
//!   or after a cancel request fills it) or its campaign is closed or under a protection
//!   takeover (`protection::select_live_orders` never fills those). It is costed at its resting
//!   price (its granted limit before it rests) with its current emergency line.
//! - An input that cannot be read (no original margin source, an unprotected inventory, an
//!   arithmetic failure) reads as not feasible: a risk-increasing order never relies on an
//!   unchecked joint.
use std::collections::BTreeSet;

use crypto_campaign::feasibility::{
    FeasibilityInput, FeasibilityVerdict, IsolatedPosition, MaintenanceTerms, compute_liq_buffer,
    evaluate_feasibility, liq_feasible, resolve_outermost_emergency,
};
use crypto_domain::ids::{CampaignId, Digest32};
use crypto_domain::num::{Money, Px, Qty, Ts};
use crypto_domain::shadow::OrderState;
use crypto_domain::symbol::{Side, Symbol};

use crate::kernel::KernelConfig;
use crate::kernel::state::{DecisionState, StageOrder};

/// An input of the joint could not be read (module docs: reads as not feasible).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Unreadable;

/// One leg of a side's joint position: inventory, a working leg's unfilled remainder, or a
/// candidate stage.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct JointLeg {
    pub campaign_id: CampaignId,
    pub qty: Qty,
    /// `q·P` (inventory: the open cost basis).
    pub cost: Money,
    /// `E_rt` of an inventory, the emergency line of a working leg or candidate.
    pub emergency: Px,
    /// Granted L* (inventory: the campaign's highest granted leverage).
    pub leverage: u32,
}

/// The working leg of `order` that can still fill, `Ok(None)` when it cannot fill or has nothing
/// left, `Err` when it cannot be read (module docs).
pub fn read_working_leg(
    state: &DecisionState,
    order: &StageOrder,
) -> Result<Option<JointLeg>, Unreadable> {
    let fillable = !order.order.is_terminal()
        && order.order.state() != OrderState::CancelPending
        && !state.protection_takeovers.contains_key(&order.campaign_id)
        && state
            .campaigns
            .get(&order.campaign_id)
            .is_some_and(|c| c.is_open());
    if !fillable {
        return Ok(None);
    }
    let remaining = order
        .order
        .target()
        .checked_sub(order.order.booked())
        .map_err(|_| Unreadable)?;
    if remaining.0 <= 0 {
        return Ok(None);
    }
    let source = order.margin_source.ok_or(Unreadable)?;
    let px = order.order.resting_px().unwrap_or(source.limit_px);
    Ok(Some(JointLeg {
        campaign_id: order.campaign_id,
        qty: remaining,
        cost: Money::notional(px, remaining),
        emergency: order.order.emergency_px(),
        leverage: source.leverage,
    }))
}

/// Inventory legs of the `(symbol, side)` campaigns holding a position, in campaign order.
pub fn read_inventory_legs(
    state: &DecisionState,
    symbol: Symbol,
    side: Side,
) -> Result<Vec<JointLeg>, Unreadable> {
    let mut legs = Vec::new();
    for c in state
        .campaigns
        .values()
        .filter(|c| c.symbol == symbol && c.side == side && c.inventory().0 > 0)
    {
        legs.push(JointLeg {
            campaign_id: c.campaign_id,
            qty: c.inventory(),
            cost: c.ledger.open_basis().map_err(|_| Unreadable)?,
            emergency: c.protection.ok_or(Unreadable)?.realtime_stop.px,
            leverage: c.mgmt.leverage,
        });
    }
    Ok(legs)
}

/// Working legs of the `(symbol, side)` that can still fill, in order key order, except the
/// orders in `skip` (selected earlier in the same pass).
pub fn read_working_legs(
    state: &DecisionState,
    symbol: Symbol,
    side: Side,
    skip: &BTreeSet<Digest32>,
) -> Result<Vec<JointLeg>, Unreadable> {
    let mut legs = Vec::new();
    for (key, order) in &state.orders {
        if order.symbol != symbol || order.order.side() != side || skip.contains(key) {
            continue;
        }
        if let Some(leg) = read_working_leg(state, order)? {
            legs.push(leg);
        }
    }
    Ok(legs)
}

/// `(position, outermost E, highest L*, distinct campaigns)` of `legs`; `None` = empty or invalid.
fn build_joint(side: Side, legs: &[JointLeg]) -> Option<(IsolatedPosition, Px, u32, usize)> {
    let mut position = IsolatedPosition {
        side,
        qty: Qty(0),
        cost: Money(0),
    };
    for leg in legs {
        if leg.qty.0 <= 0 || leg.cost.0 <= 0 {
            return None;
        }
        position.qty = position.qty.checked_add(leg.qty).ok()?;
        position.cost = position.cost.checked_add(leg.cost).ok()?;
    }
    let lines: Vec<Px> = legs.iter().map(|leg| leg.emergency).collect();
    let emergency = resolve_outermost_emergency(side, &lines)?;
    let leverage = legs.iter().map(|leg| leg.leverage).max()?;
    let campaigns = legs
        .iter()
        .map(|leg| leg.campaign_id)
        .collect::<BTreeSet<_>>()
        .len();
    Some((position, emergency, leverage, campaigns))
}

/// D-86 ⑤ allocation joint line (`entry::approve` `build_joint_check`): `legs` (held inventory,
/// every working leg that can still fill, the admitted and the candidate stages of the side) pass
/// [`evaluate_feasibility`] at the outermost E with the candidate's `stress_slip` and `A_s`, and,
/// when they span two or more campaigns, its L* is at least the highest granted L* of the legs
/// (module docs).
pub fn is_side_joint_admissible(
    config: &KernelConfig,
    symbol: Symbol,
    side: Side,
    legs: &[JointLeg],
    (stress_slip, a_s): (Px, f64),
) -> bool {
    let (Some((position, emergency, leverage, campaigns)), Some(spec)) =
        (build_joint(side, legs), config.specs.get(&symbol))
    else {
        return false;
    };
    match evaluate_feasibility(&FeasibilityInput {
        position,
        emergency,
        stress_slip,
        a_s,
        fees: config.policies.scenario.fees,
        spec,
        table: &config.mmr,
        policy: &config.policies.risk,
    }) {
        Ok(FeasibilityVerdict::Feasible(grant)) => campaigns < 2 || grant.leverage >= leverage,
        _ => false,
    }
}

/// `legs` as one isolated position liquidates beyond their outermost emergency line by `buffer`
/// at their highest leverage, within the modelled notional tier (module docs).
pub fn is_joint_liq_feasible(
    config: &KernelConfig,
    symbol: Symbol,
    side: Side,
    legs: &[JointLeg],
    buffer: Px,
) -> bool {
    let (Some((position, emergency, leverage, _)), Some(spec)) =
        (build_joint(side, legs), config.specs.get(&symbol))
    else {
        return false;
    };
    if leverage == 0 || position.cost > config.mmr.max_notional {
        return false;
    }
    liq_feasible(
        &position,
        leverage,
        &MaintenanceTerms::from(spec),
        emergency,
        buffer,
    )
    .unwrap_or(false)
}

/// D-86 ⑥: `order` of a `(symbol, side)` where another campaign holds inventory keeps working
/// (fills) only if the side's joint liquidates beyond its outermost E at the joint's highest L*:
/// the inventory plus, with `working = Some(skip)`, every working leg that can still fill except
/// `skip` (the order tick's greedy re-certification, [`select_sibling_cancels`]), or with `None`,
/// only this order's remainder (the fill-time check: the position a fill would actually leave).
/// The buffer is `compute_liq_buffer(slip, A_pin)` of the order's campaign; `slip` is read only
/// when needed and `None` (no deterministic slip input) is not feasible — the buffer is never
/// shrunk to stand in for a missing input. `true` when no other campaign holds inventory (nothing
/// to re-certify) or the order cannot fill.
pub fn is_sibling_joint_feasible(
    state: &DecisionState,
    config: &KernelConfig,
    order: &StageOrder,
    slip: impl FnOnce() -> Option<Px>,
    working: Option<&BTreeSet<Digest32>>,
) -> bool {
    let side = order.order.side();
    let Ok(mut legs) = read_inventory_legs(state, order.symbol, side) else {
        return false;
    };
    if !legs.iter().any(|leg| leg.campaign_id != order.campaign_id) {
        return true;
    }
    match working {
        Some(skip) => match read_working_legs(state, order.symbol, side, skip) {
            Ok(working) => legs.extend(working),
            Err(Unreadable) => return false,
        },
        None => match read_working_leg(state, order) {
            Ok(Some(leg)) => legs.push(leg),
            Ok(None) => return true,
            Err(Unreadable) => return false,
        },
    }
    let (Some(campaign), Some(slip)) = (state.campaigns.get(&order.campaign_id), slip()) else {
        return false;
    };
    let Ok(buffer) = compute_liq_buffer(&config.policies.risk, slip, campaign.geometry.a_f64)
    else {
        return false;
    };
    is_joint_liq_feasible(config, order.symbol, side, &legs, buffer)
}

/// D-86 ⑥ stress slip of the sibling gate: the traded range `high − low` of the 1m bar under
/// evaluation (at least one tick). Derived from that bar alone, so a catch-up step judges each
/// minute by its own bar and a resumed run reads the same value (no end-of-step cost statistics,
/// no spread that may be missing after a resume); `None` without the instrument spec.
pub fn compute_bar_slip(config: &KernelConfig, symbol: Symbol, high: Px, low: Px) -> Option<Px> {
    let tick = config.specs.get(&symbol)?.tick;
    let range = high.0.checked_sub(low.0)?;
    (range >= 0).then(|| Px(range.max(tick.0)))
}

/// Highest granted L* of the `(symbol, side)` joint (inventory and every working leg that can
/// still fill) when it spans two or more campaigns, `Ok(None)` for one campaign or none: the
/// leverage the D-86 joint is certified at (approval, fill, tick, touch re-peg, T97 replan).
pub fn read_side_joint_leverage(
    state: &DecisionState,
    symbol: Symbol,
    side: Side,
) -> Result<Option<u32>, Unreadable> {
    let mut legs = read_inventory_legs(state, symbol, side)?;
    legs.extend(read_working_legs(state, symbol, side, &BTreeSet::new())?);
    let campaigns = legs
        .iter()
        .map(|leg| leg.campaign_id)
        .collect::<BTreeSet<_>>()
        .len();
    Ok((campaigns >= 2)
        .then(|| legs.iter().map(|leg| leg.leverage).max())
        .flatten())
}

/// D-86 ⑥ re-certification of every working leg at the order tick, on a side where another
/// campaign holds inventory. Survivor rule: the earlier campaign keeps its legs — legs are visited
/// newest campaign first (seniority = the campaign's card creation, pinned at its first
/// reservation and checkpointed, then `campaign_id`; a waiting campaign has no open time), each
/// re-certified against the joint without the legs selected so far, and selected when it fails.
/// So the newest sibling is cancelled first, and once the joint fits every older leg is kept. A
/// filled campaign's own legs are checked only against another campaign's inventory. Deterministic
/// from the state and `slip` (replay and resume give the same selection, T73). `slip` = the
/// symbol's deterministic stress slip ([`compute_bar_slip`]); `None` selects (fail-closed).
pub fn select_sibling_cancels(
    state: &DecisionState,
    config: &KernelConfig,
    slip: impl Fn(Symbol) -> Option<Px>,
) -> BTreeSet<Digest32> {
    let mut visit: Vec<(Ts, CampaignId, Digest32)> = state
        .orders
        .iter()
        .filter(|(_, order)| !matches!(read_working_leg(state, order), Ok(None)))
        .map(|(key, order)| {
            let created = state
                .campaigns
                .get(&order.campaign_id)
                .map_or(Ts(i64::MAX), |c| c.card.created_at);
            (created, order.campaign_id, *key)
        })
        .collect();
    visit.sort_unstable_by(|a, b| b.cmp(a));
    let mut cancelled = BTreeSet::new();
    for (_, _, key) in visit {
        let Some(order) = state.orders.get(&key) else {
            continue;
        };
        if !is_sibling_joint_feasible(
            state,
            config,
            order,
            || slip(order.symbol),
            Some(&cancelled),
        ) {
            cancelled.insert(key);
        }
    }
    cancelled
}
