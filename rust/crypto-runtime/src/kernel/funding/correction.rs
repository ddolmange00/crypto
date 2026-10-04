//! Economic-time fill reconciliation. Never reselect a rate/price or independently round a delta.
use crypto_domain::campaign::CampaignPin;
use crypto_domain::funding::FundingSource;
use crypto_domain::ids::{CampaignId, Digest32};
use crypto_domain::num::Ts;
use crypto_domain::shadow::ShadowFill;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use serde::{Deserialize, Serialize};

use super::funding_error;
use crate::kernel::state::DecisionState;
use crate::kernel::{KernelError, StepWork};

/// Known reductions still book inventory, realized PnL and fees; funding stays deferred until
/// D's verified original interval is reconciled by `release` in a regular staged step.
/// The hold freezes unresolved accounting, not authority or protection of known inventory.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingHold {
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub intent_hash: Digest32,
    pub economic_at: Ts,
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingCorrectionPayload {
    pub schema: String,
    pub source_id: Digest32,
    pub campaign_id: CampaignId,
    pub pin: CampaignPin,
    pub fill: ShadowFill,
    pub settlement_at: Ts,
    pub original_amount_e16: String,
    pub previous_inventory_e8: i64,
    pub inventory_e8: i64,
    pub previous_amount_e16: String,
    pub corrected_amount_e16: String,
    pub delta_e16: String,
    pub paid_cost_delta_e16: String,
}

/// Record the first hold only, within the same staged step as unrelated protection/authority.
pub(crate) fn record_hold(
    state: &mut DecisionState,
    hold: FundingHold,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    if let std::collections::btree_map::Entry::Vacant(entry) =
        state.funding_holds.entry(hold.campaign_id)
    {
        work.push(K::FundingReconciliationHeld, at, &hold)?;
        entry.insert(hold);
    }
    Ok(())
}

pub(crate) fn assess_inventory_change(
    state: &mut DecisionState,
    campaign_id: CampaignId,
    fill: &ShadowFill,
    at: Ts,
    work: &mut StepWork,
) -> Result<Option<Vec<FundingSource>>, KernelError> {
    if state.funding_holds.contains_key(&campaign_id)
        && state
            .last_decision_at
            .is_some_and(|last| fill.filled_at >= last)
        && state.campaigns.get(&campaign_id).is_some_and(|c| {
            c.ledger
                .inventory_history_floor()
                .is_none_or(|floor| fill.filled_at >= floor)
        })
    {
        return Ok(Some(Vec::new()));
    }
    match prepare_inventory_change(state, campaign_id, fill, at) {
        Ok(sources) => {
            // New increases are frozen; verified native takeover defers its funding. A known reduce must book,
            // including when its bar opens before a settlement selected in this same step.
            if state.funding_holds.contains_key(&campaign_id) {
                return Ok(Some(Vec::new()));
            }
            Ok(Some(sources))
        }
        Err(KernelError::FundingHold(hold)) => {
            record_hold(state, *hold, at, work)?;
            Ok(None)
        }
        Err(error) => Err(error),
    }
}

pub(crate) fn prepare_inventory_change(
    state: &DecisionState,
    campaign_id: CampaignId,
    fill: &ShadowFill,
    at: Ts,
) -> Result<Vec<FundingSource>, KernelError> {
    let c = state
        .campaigns
        .get(&campaign_id)
        .ok_or_else(|| funding_error("campaign unavailable"))?;
    let hold = |reason: &str| {
        KernelError::FundingHold(Box::new(FundingHold {
            campaign_id,
            symbol: c.symbol,
            intent_hash: fill.intent_hash,
            economic_at: fill.filled_at,
            reason: reason.to_string(),
        }))
    };
    if c.ledger
        .inventory_history_floor()
        .is_some_and(|floor| fill.filled_at < floor)
    {
        return Err(hold(
            "inventory history below preserved floor; persisted interval required",
        ));
    }
    let Some(through) = state
        .funding_settled
        .get(&c.symbol)
        .filter(|last| **last > fill.filled_at)
    else {
        return Ok(Vec::new());
    };
    let sources = state
        .funding_history
        .read_after(c.symbol, fill.filled_at, *through)
        .ok_or_else(|| {
            hold("original sources required for settled funding; interval unavailable")
        })?;
    for source in &sources {
        if source.decided_at > at
            || state
                .funding_sources
                .get(&c.symbol)
                .is_none_or(|latest| latest.run_key != source.run_key)
        {
            return Err(hold(
                "original funding source knowledge boundary unavailable",
            ));
        }
        if source.mark.is_none() {
            return Err(hold(
                "original funding mark unavailable; later quotes cannot replace it",
            ));
        }
    }
    Ok(sources)
}

/// Called after inventory booking, within the same staged step. A newly closed campaign also
/// receives only the correction delta; its first close has already transferred the prior total.
pub(crate) fn apply_inventory_corrections(
    state: &mut DecisionState,
    campaign_id: CampaignId,
    fill: &ShadowFill,
    sources: &[FundingSource],
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let c = state
        .campaigns
        .get_mut(&campaign_id)
        .ok_or_else(|| funding_error("campaign unavailable"))?;
    for source in sources {
        let Some(delta) = c
            .ledger
            .correct_funding_source(source)
            .map_err(funding_error)?
        else {
            continue;
        };
        let paid_delta = c
            .budget
            .reconcile_funding_cost(source.source_id, delta.corrected_amount)
            .map_err(funding_error)?;
        if paid_delta != delta.paid_cost_delta {
            return Err(funding_error(
                "original paid funding budget differs from ledger",
            ));
        }
        if c.closed.is_some() {
            state.funding_closed = state
                .funding_closed
                .checked_add(delta.delta)
                .map_err(funding_error)?;
        }
        work.push(
            K::FundingCorrected,
            at,
            &FundingCorrectionPayload {
                schema: "crypto.v3.kernel.funding_correction.v1".into(),
                source_id: source.source_id,
                campaign_id,
                pin: c.pin.clone(),
                fill: *fill,
                settlement_at: delta.at,
                original_amount_e16: delta.original_amount.0.to_string(),
                previous_inventory_e8: delta.previous_inventory.0,
                inventory_e8: delta.inventory.0,
                previous_amount_e16: delta.previous_amount.0.to_string(),
                corrected_amount_e16: delta.corrected_amount.0.to_string(),
                delta_e16: delta.delta.0.to_string(),
                paid_cost_delta_e16: delta.paid_cost_delta.0.to_string(),
            },
        )?;
    }
    Ok(())
}
