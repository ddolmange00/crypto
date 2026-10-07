//! Input admission before fills. Existing capability and P1 order writers own evidence.
use super::event::{CapabilityFact, StepInputs};
use super::state::DecisionState;
use super::symbol::SymbolLane;
use super::{KernelConfig, KernelError, StepWork};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind as K;
use serde::Serialize;

pub(super) fn apply_market_inputs(
    state: &mut DecisionState,
    lanes: &mut [SymbolLane<'_>],
    config: &KernelConfig,
    inputs: &StepInputs,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let symbols: Vec<_> = lanes.iter().map(SymbolLane::symbol).collect();
    for lane in lanes {
        let symbol = lane.symbol();
        lane.driver
            .market
            .retain_at(at, &config.policies.market_input);
        for (scope, fact) in &inputs.capabilities {
            if scope.is_none_or(|s| s == symbol) {
                lane.driver
                    .market
                    .apply_capability(fact.capability, fact.state);
            }
        }
        for event in inputs
            .market
            .iter()
            .filter(|e| e.envelope.symbol == Some(symbol))
        {
            let mut checked = event.clone();
            checked.valid &= event.envelope.venue == config.venue;
            lane.driver
                .market
                .apply(&checked, at, &config.policies.market_input);
            record_states(state, lane, at, work)?;
        }
        // A delayed batch can itself contain receipts outside the hot retention window.
        lane.driver
            .market
            .retain_at(at, &config.policies.market_input);
        lane.driver
            .market
            .expire_at(at, &config.policies.market_input);
        record_states(state, lane, at, work)?;
    }
    for event in inputs
        .market
        .iter()
        .filter(|e| e.envelope.symbol.is_none_or(|s| !symbols.contains(&s)))
    {
        super::authority::apply_capabilities(
            state,
            &[(
                event.envelope.symbol,
                CapabilityFact {
                    capability: event.fact.capability(),
                    state: CapabilityState::Degraded,
                },
            )],
            at,
            work,
        )?;
    }
    Ok(())
}

fn record_states(
    state: &mut DecisionState,
    lane: &SymbolLane<'_>,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    for (cap, status) in lane.driver.market.states() {
        let key = (Some(lane.symbol()), cap);
        state
            .capabilities
            .entry(key)
            .or_insert(CapabilityState::Missing);
        super::authority::apply_capabilities(
            state,
            &[(
                key.0,
                CapabilityFact {
                    capability: cap,
                    state: status,
                },
            )],
            at,
            work,
        )?;
        if (cap == Capability::Trade || Some(cap) == lane.driver.market.selected_book_capability())
            && status != CapabilityState::Ready
        {
            for order in state
                .orders
                .values_mut()
                .filter(|o| o.symbol == lane.symbol())
            {
                order.order.invalidate_queue();
            }
        }
    }
    Ok(())
}

/// One bounded R7 decision slice, only when an order actually reads it. Large legal
/// windows go through the existing ledger CAS writer, never a raw event archive.
pub(super) fn record_order_inputs(
    work: &mut StepWork,
    at: Ts,
    intent: Digest32,
    purpose: &str,
    evidence: &crate::replay::market_input::MarketEvidence,
) -> Result<(), KernelError> {
    if evidence.states.is_empty() {
        return Ok(());
    }
    #[derive(Serialize)]
    struct Consumed<'a> {
        schema: &'static str,
        intent_hash: String,
        purpose: &'a str,
        input_digest: Digest32,
        inputs: &'a crate::replay::market_input::MarketEvidence,
    }
    work.push(
        K::ShadowOrderAmended,
        at,
        &Consumed {
            schema: "crypto.v3.ConsumedOrderInputs.v1",
            intent_hash: intent.to_hex(),
            purpose,
            input_digest: evidence.digest()?,
            inputs: evidence,
        },
    )
}
