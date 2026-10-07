//! Steps ① and ②: inbox commands → `AuthorityChanged`, capability facts →
//! `CapabilityDegraded/Recovered` (ARCHITECTURE §4-3 · §6-3; STRATEGY §8 RISK-06; T127).
//!
//! Authority reducer (the canon names the reducer's owner as `crypto-runtime::control`, with the
//! `KILL_ENTRIES` / `KILL_FLATTEN` precedence rule of `OperatorCommandKind::target_mode`):
//! - a row with `seq ≤` the last applied seq is ignored (idempotent, §4-3 "멱등");
//! - a row requested before the v3 genesis is ignored (§6-3 rule 3);
//! - `KILL_CLEAR` → CLEAR; `KILL_FLATTEN` → FLATTEN; `KILL_ENTRIES` → ENTRIES unless the mode is
//!   FLATTEN (a flatten latch is released only by `KILL_CLEAR`, RISK-06);
//! - a row that changes the mode raises `kill_epoch` by one (the single epoch writer) and writes
//!   `AuthorityChanged{inbox_seq, state}`; a row that leaves the mode unchanged records the seq
//!   only (no transition: the durable state did not change).
use crypto_domain::authority::{
    AuthorityChanged, AuthorityState, AuthorityStateFields, KillMode, OperatorCommand,
    OperatorCommandKind,
};
use crypto_domain::capability::CapabilityState;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind;

use super::event::CapabilityFact;
use super::payload::CapabilityPayload;
use super::state::DecisionState;
use super::{KernelConfig, KernelError, StepWork};

fn next_mode(current: KillMode, command: OperatorCommandKind) -> KillMode {
    match (current, command) {
        (_, OperatorCommandKind::KillClear) => KillMode::Clear,
        (_, OperatorCommandKind::KillFlatten) => KillMode::Flatten,
        (KillMode::Flatten, OperatorCommandKind::KillEntries) => KillMode::Flatten,
        (_, OperatorCommandKind::KillEntries) => KillMode::Entries,
    }
}

/// Step ① (module docs).
pub(super) fn apply_commands(
    state: &mut DecisionState,
    commands: &[OperatorCommand],
    config: &KernelConfig,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    for command in commands {
        let seq = command.seq;
        if state.last_inbox_seq.is_some_and(|last| seq <= last)
            || !command.applies_after_genesis(config.genesis_at)
        {
            continue;
        }
        state.last_inbox_seq = Some(seq);
        let mode = next_mode(state.authority.mode, command.command);
        if mode == state.authority.mode {
            continue;
        }
        let next = AuthorityState::try_from(AuthorityStateFields {
            kill_epoch: state
                .authority
                .kill_epoch
                .checked_add(1)
                .ok_or_else(|| KernelError::Batch("kill epoch exhausted".into()))?,
            mode,
            reason: command.reason.clone(),
            tripped_at: command.requested_at_us,
            available_at: at,
        })?;
        work.push(
            DurableTransitionKind::AuthorityChanged,
            at,
            &AuthorityChanged {
                inbox_seq: Some(seq),
                state: next.clone(),
            },
        )?;
        state.authority = next;
    }
    Ok(())
}

/// Commands and health share original Tape order. A later readable observation never undoes
/// an unreadable latch; only a subsequently observed explicit CLEAR can release it.
pub(super) fn apply_authority(
    state: &mut DecisionState,
    inputs: &super::event::StepInputs,
    config: &KernelConfig,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    if inputs.inbox.is_empty() {
        return apply_commands(state, &inputs.operators, config, at, work);
    }
    for (observed_at, body) in &inputs.authority {
        match body {
            super::event::EventPayload::Operator(command) => {
                apply_commands(state, std::slice::from_ref(command), config, at, work)?;
            }
            super::event::EventPayload::InboxAvailability(fact)
                if !fact.readable && state.authority.mode == KillMode::Clear =>
            {
                let epoch = state
                    .authority
                    .kill_epoch
                    .checked_add(1)
                    .ok_or_else(|| KernelError::Batch("kill epoch exhausted".into()))?;
                let next = AuthorityState::try_from(AuthorityStateFields {
                    kill_epoch: epoch,
                    mode: KillMode::Entries,
                    reason: crypto_domain::authority::INBOX_UNREADABLE_REASON.into(),
                    tripped_at: *observed_at,
                    available_at: at,
                })?;
                work.push(
                    DurableTransitionKind::AuthorityChanged,
                    at,
                    &AuthorityChanged {
                        inbox_seq: None,
                        state: next.clone(),
                    },
                )?;
                state.authority = next;
            }
            _ => {}
        }
    }
    Ok(())
}

/// Step ② : a fact that changes the recorded state writes `CapabilityDegraded` (any state other
/// than READY) or `CapabilityRecovered` (back to READY).
pub(super) fn apply_capabilities(
    state: &mut DecisionState,
    facts: &[(Option<Symbol>, CapabilityFact)],
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    for (symbol, fact) in facts {
        let key = (*symbol, fact.capability);
        let before = state
            .capabilities
            .get(&key)
            .copied()
            .unwrap_or(CapabilityState::Ready);
        if before == fact.state {
            continue;
        }
        let kind = if fact.state == CapabilityState::Ready {
            DurableTransitionKind::CapabilityRecovered
        } else {
            DurableTransitionKind::CapabilityDegraded
        };
        work.push(
            kind,
            at,
            &CapabilityPayload {
                symbol: *symbol,
                capability: fact.capability,
                state: fact.state,
            },
        )?;
        state.capabilities.insert(key, fact.state);
    }
    Ok(())
}

/// Registry requests are not kill-clear/full-exit requests and cannot mutate the authority latch.
pub(super) fn apply_package_activations(
    state: &mut DecisionState,
    commands: &[crypto_domain::strategy_activation::PackageActivation],
    genesis: Ts,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    for command in commands {
        let result = state
            .package_registry
            .apply_activation(
                command,
                at,
                genesis,
                state.authority.kill_epoch,
                &state.capabilities,
            )
            .map_err(|error| KernelError::Campaign(error.to_string()))?;
        if !result.duplicate {
            work.push(
                DurableTransitionKind::PackageActivation,
                at,
                &result.receipt,
            )?;
        }
    }
    Ok(())
}
