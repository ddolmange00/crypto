//! Protection-only ownership and the common one-way fail-safe (I43 D).
use crypto_domain::campaign::CampaignPin;
use crypto_domain::ids::CampaignId;
use crypto_domain::num::{Money, Qty, Ts};
use crypto_domain::shadow::StopLine;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_shadow::effect_gate::{calculate_reduce_limit, has_opposite_inventory};
use serde::{Deserialize, Serialize};

use super::state::DecisionState;
use super::{KernelError, StepWork};

pub const PENDING_REASON: &str = "TERMINAL_SOURCE_PENDING";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PendingTerminalSource {
    pub symbol: Symbol,
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ProtectionTakeover {
    pub pin: CampaignPin,
    pub r0_plan: Money,
    pub last_stop: StopLine,
    pub taken_at: Ts,
    pub reason: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProtectionTakeoverPayload {
    pub campaign_id: CampaignId,
    pub takeover: ProtectionTakeover,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProtectionNetHoldPayload {
    pub symbol: Symbol,
    pub reason: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProtectionNetExitPayload {
    pub intent: crypto_domain::shadow::OrderIntent,
    pub qty: Qty,
}

pub(crate) fn record_takeover(
    state: &mut DecisionState,
    id: CampaignId,
    at: Ts,
    reason: &str,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    update_protection_claim(state, id)?;
    if state.protection_takeovers.contains_key(&id) {
        return Ok(());
    }
    let c = &state.campaigns[&id];
    let Some(protection) = c.protection else {
        return Err(KernelError::Protection(
            "takeover requires original protection".into(),
        ));
    };
    let takeover = ProtectionTakeover {
        pin: c.pin.clone(),
        r0_plan: c.r0_plan,
        last_stop: protection.realtime_stop,
        taken_at: at,
        reason: reason.into(),
    };
    work.push(
        K::ProtectionTakenOver,
        at,
        &ProtectionTakeoverPayload {
            campaign_id: id,
            takeover: takeover.clone(),
        },
    )?;
    state.protection_takeovers.insert(id, takeover);
    Ok(())
}

pub(crate) fn update_protection_claim(
    state: &mut DecisionState,
    id: CampaignId,
) -> Result<(), KernelError> {
    let c = state
        .campaigns
        .get_mut(&id)
        .ok_or_else(|| KernelError::Campaign("protection claim campaign unavailable".into()))?;
    crate::kernel::commitment::refresh(c)
}

pub(crate) fn reduce_limit(state: &DecisionState, id: CampaignId) -> Qty {
    let Some(c) = state.campaigns.get(&id) else {
        return Qty(0);
    };
    calculate_reduce_limit(
        state
            .campaigns
            .values()
            .map(|c| (c.symbol, c.side, c.inventory())),
        c.symbol,
        c.side,
        c.inventory(),
    )
}

pub(crate) fn reduce_limit_at(state: &DecisionState, id: CampaignId, at: Ts) -> Qty {
    let eligible = state
        .campaigns
        .get(&id)
        .and_then(|c| {
            c.ledger
                .protection_quantities()
                .range(..=at)
                .next_back()
                .map(|(_, qty)| *qty)
        })
        .unwrap_or(Qty(0));
    reduce_limit(state, id).min(eligible)
}

pub(crate) fn has_opposite(state: &DecisionState, id: CampaignId) -> bool {
    let c = &state.campaigns[&id];
    has_opposite_inventory(
        state
            .campaigns
            .values()
            .map(|c| (c.symbol, c.side, c.inventory())),
        c.symbol,
        c.side,
    )
}

/// The first owner in canonical campaign order with reducible net exposure owns the ONE exit.
pub(crate) fn net_owner(state: &DecisionState, symbol: Symbol) -> Option<CampaignId> {
    state
        .campaigns
        .values()
        .filter(|c| c.symbol == symbol)
        .find(|c| reduce_limit(state, c.campaign_id).0 > 0)
        .map(|c| c.campaign_id)
}

pub(crate) fn record_opposite_holds(
    state: &mut DecisionState,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let symbols: std::collections::BTreeSet<_> = state
        .campaigns
        .values()
        .filter(|c| c.inventory().0 > 0 && has_opposite(state, c.campaign_id))
        .map(|c| c.symbol)
        .collect();
    // A hold lasts only while its cause does: once the symbol no longer carries booked inventory on
    // both sides it is released. Before, it stayed for the rest of the run and froze the symbol
    // through `has_terminal_source_pending`. Offsetting inventories that the net exit cannot reduce
    // keep the hold, as before.
    let released: Vec<Symbol> = state
        .opposite_holds
        .iter()
        .copied()
        .filter(|symbol| !symbols.contains(symbol))
        .collect();
    for symbol in released {
        state.opposite_holds.remove(&symbol);
        *work
            .drops
            .entry(("effect".into(), "OPPOSITE_HOLD_RELEASED".into()))
            .or_default() += 1;
    }
    for symbol in symbols {
        let first_hold = state.opposite_holds.insert(symbol);
        if first_hold {
            work.push(
                K::ProtectionNetHeld,
                at,
                &ProtectionNetHoldPayload {
                    symbol,
                    reason: "OPPOSITE_BOOKED_INVENTORY".into(),
                },
            )?;
        }
        // Already admitted per-campaign reductions must not race the single net exit.
        let owner = net_owner(state, symbol);
        let limit = owner.map(|id| reduce_limit(state, id));
        let before = state.tactical.len() + state.exits.len();
        state.tactical.retain(|_, order| order.symbol != symbol);
        let mut retained = false;
        state.exits.retain(|exit| {
            if exit.symbol != symbol {
                return true;
            }
            if !first_hold
                && !retained
                && Some(exit.campaign_id) == owner
                && Some(exit.qty) == limit
                && exit.intent.body.qty == exit.qty
            {
                retained = true;
                true
            } else {
                false
            }
        });
        let superseded = before - state.tactical.len() - state.exits.len();
        if superseded > 0 {
            *work
                .drops
                .entry(("effect".into(), "OPPOSITE_NET_EXIT_SUPERSEDED".into()))
                .or_default() += superseded as u64;
        }
    }
    Ok(())
}
