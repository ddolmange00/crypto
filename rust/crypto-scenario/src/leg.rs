//! Leg lifecycle reducer (PORT-SEMANTICS of Arm A `entry/lifecycle.py::reduce_leg` and
//! `can_publish_setup_terminal` at `legacy_git_sha` 75116beb; golden primitive
//! `tests/v3/golden/primitive/leg_lifecycle/`, consumer I27, checks C50-06 · C50-09; T06 · T18 ·
//! T20). No IO.
//!
//! Semantics the golden fixes (all exact):
//! - an event id already seen is a no-op, checked before ownership, revision and time
//!   (`lifecycle.py:165-166`, T06);
//! - the event must belong to the leg (scenario id and leg id);
//! - the revision advances by exactly one; event revision ≥ 1; the event time never regresses
//!   (equal time is allowed);
//! - INVALIDATED / EXPIRED from any invalidatable state (CANCELLED included: the manage lane's rung
//!   retirement), a late fill after RISK_DENIED / CANCELLED / REJECTED / INVALIDATED / EXPIRED is
//!   PROTECTIVE_RECONCILE_REQUIRED, every other pair follows the transition table; anything else is
//!   an illegal transition (no re-arm after a terminal, T18/T20);
//! - the setup watcher may publish a terminal while the state is invalidatable and not CANCELLED.
//!
//! Decisions (canon silent):
//! - **Two tables, one reducer.** The golden note says v3 splits the pre-trigger state (card stage,
//!   `crypto-scenario::book`) from the order state machine (`crypto-shadow::fills`, EXEC-04). The
//!   transition table is kept as two functions ([`transition_pre_trigger`] up to APPROVED,
//!   [`transition_order`] from SUBMISSION_PENDING) so the order half can move to crypto-shadow
//!   unchanged; the golden sequences cross both halves, so the reducer composes them here.
//! - **Ids are trimmed and must be non-empty** (Arm A `_text`), checked with `revision ≥ 1` before
//!   the reducer runs, as Arm A's `EntryEvent.__post_init__` did.
use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};

use crypto_domain::num::Ts;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum LegState {
    Waiting,
    Approaching,
    Armed,
    IntentEmitted,
    RiskDenied,
    Approved,
    SubmissionPending,
    Working,
    PartiallyFilled,
    Filled,
    CancelPending,
    Cancelled,
    Rejected,
    Invalidated,
    Expired,
    ProtectiveReconcileRequired,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum LegEventKind {
    Approached,
    Armed,
    IntentEmitted,
    RiskDenied,
    RiskApproved,
    SubmissionPending,
    OrderWorking,
    PartialFill,
    Filled,
    CancelRequested,
    Cancelled,
    Rejected,
    Invalidated,
    Expired,
    LateFill,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LegEvent {
    pub event_id: String,
    pub scenario_id: String,
    pub leg_id: String,
    pub kind: LegEventKind,
    pub revision: u64,
    pub occurred_at: Ts,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LegRuntime {
    pub scenario_id: String,
    pub leg_id: String,
    pub state: LegState,
    pub revision: u64,
    pub last_occurred_at: Ts,
    pub seen_event_ids: BTreeSet<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum LegError {
    #[error("{field} must be non-empty")]
    EmptyId { field: &'static str },
    #[error("event revision must be positive")]
    NonPositiveRevision,
    #[error("event does not belong to leg runtime")]
    ForeignEvent,
    #[error("event revision must advance by exactly one")]
    RevisionNotNext,
    #[error("event time cannot regress")]
    TimeRegressed,
    #[error("illegal leg transition: {from:?}+{event:?}")]
    IllegalTransition { from: LegState, event: LegEventKind },
}

/// States from which INVALIDATED / EXPIRED are accepted (`lifecycle.py` `_INVALIDATABLE`).
const INVALIDATABLE: [LegState; 10] = [
    LegState::Waiting,
    LegState::Approaching,
    LegState::Armed,
    LegState::IntentEmitted,
    LegState::Approved,
    LegState::SubmissionPending,
    LegState::Working,
    LegState::PartiallyFilled,
    LegState::CancelPending,
    LegState::Cancelled,
];

/// States in which a late fill needs a protective reconcile (`_LATE_FILL_STATES`).
const LATE_FILL: [LegState; 5] = [
    LegState::RiskDenied,
    LegState::Cancelled,
    LegState::Rejected,
    LegState::Invalidated,
    LegState::Expired,
];

/// Pre-trigger half of the table (card stage up to risk approval).
pub fn transition_pre_trigger(from: LegState, event: LegEventKind) -> Option<LegState> {
    use LegEventKind as E;
    use LegState as S;
    match (from, event) {
        (S::Waiting, E::Approached) => Some(S::Approaching),
        (S::Approaching, E::Armed) => Some(S::Armed),
        (S::Armed, E::IntentEmitted) => Some(S::IntentEmitted),
        (S::Waiting | S::Approaching | S::Armed | S::IntentEmitted, E::RiskDenied) => {
            Some(S::RiskDenied)
        }
        (S::IntentEmitted, E::RiskApproved) => Some(S::Approved),
        (S::Approved, E::SubmissionPending) => Some(S::SubmissionPending),
        _ => None,
    }
}

/// Order half of the table (EXEC-04 order state machine). A partial fill keeps CANCEL_PENDING (the
/// issued cancel is not revoked); a fill wins the cancel race.
pub fn transition_order(from: LegState, event: LegEventKind) -> Option<LegState> {
    use LegEventKind as E;
    use LegState as S;
    match (from, event) {
        (S::SubmissionPending, E::OrderWorking) => Some(S::Working),
        (S::SubmissionPending | S::Working | S::PartiallyFilled, E::PartialFill) => {
            Some(S::PartiallyFilled)
        }
        (S::SubmissionPending | S::Working | S::PartiallyFilled | S::CancelPending, E::Filled) => {
            Some(S::Filled)
        }
        (S::SubmissionPending, E::Rejected) => Some(S::Rejected),
        (S::Working | S::PartiallyFilled, E::CancelRequested) => Some(S::CancelPending),
        (S::CancelPending, E::Cancelled) => Some(S::Cancelled),
        (S::CancelPending, E::PartialFill) => Some(S::CancelPending),
        _ => None,
    }
}

/// Whether the watch lane may still publish setup invalidation/expiry in `state`.
pub fn can_publish_setup_terminal(state: LegState) -> bool {
    INVALIDATABLE.contains(&state) && state != LegState::Cancelled
}

fn validate_event(event: &LegEvent) -> Result<(), LegError> {
    for (field, text) in [
        ("event_id", &event.event_id),
        ("scenario_id", &event.scenario_id),
        ("leg_id", &event.leg_id),
    ] {
        if text.trim().is_empty() {
            return Err(LegError::EmptyId { field });
        }
    }
    if event.revision == 0 {
        return Err(LegError::NonPositiveRevision);
    }
    Ok(())
}

fn next_state(from: LegState, event: LegEventKind) -> Option<LegState> {
    match event {
        LegEventKind::Invalidated if INVALIDATABLE.contains(&from) => Some(LegState::Invalidated),
        LegEventKind::Expired if INVALIDATABLE.contains(&from) => Some(LegState::Expired),
        LegEventKind::LateFill if LATE_FILL.contains(&from) => {
            Some(LegState::ProtectiveReconcileRequired)
        }
        _ => transition_pre_trigger(from, event).or_else(|| transition_order(from, event)),
    }
}

/// Applies `event` to `runtime` (Arm A `reduce_leg`).
pub fn apply_leg_event(runtime: &LegRuntime, event: &LegEvent) -> Result<LegRuntime, LegError> {
    validate_event(event)?;
    let event_id = event.event_id.trim();
    if runtime.seen_event_ids.contains(event_id) {
        return Ok(runtime.clone());
    }
    if event.scenario_id.trim() != runtime.scenario_id || event.leg_id.trim() != runtime.leg_id {
        return Err(LegError::ForeignEvent);
    }
    if runtime.revision.checked_add(1) != Some(event.revision) {
        return Err(LegError::RevisionNotNext);
    }
    if event.occurred_at < runtime.last_occurred_at {
        return Err(LegError::TimeRegressed);
    }
    let state = next_state(runtime.state, event.kind).ok_or(LegError::IllegalTransition {
        from: runtime.state,
        event: event.kind,
    })?;
    let mut seen_event_ids = runtime.seen_event_ids.clone();
    seen_event_ids.insert(event_id.to_string());
    Ok(LegRuntime {
        scenario_id: runtime.scenario_id.clone(),
        leg_id: runtime.leg_id.clone(),
        state,
        revision: event.revision,
        last_occurred_at: event.occurred_at,
        seen_event_ids,
    })
}
