//! Event window, kill duty and the risk-increase gate of management (STRATEGY §4 STATE-05; §6 MGMT-01
//! R1 · R10 and the "kill 래치에서 관리가 하는 일" table; MGMT-07 이벤트; §8 RISK-00 5 · RISK-06;
//! T85 T86 T88). Pure.
//!
//! - Event window = scheduled macro releases only, as `crypto_scenario::tags::MacroWindow`
//!   `[start, end)` (the D-30 minutes and the calendar are the runtime's input, as for the book).
//!   There is no funding-settlement window: settlements are cost only (T86).
//! - Inside a window, or under `KILL_ENTRIES` / `KILL_FLATTEN`, or with a PROTECT_ONLY fingerprint,
//!   risk increase is 0: BUILD and PYRAMID are refused. EXIT, EMERGENCY, REDUCE, TACTICAL, CANCEL,
//!   ADJUST_PROTECTION (ratchet), REARM, RECONCILE, REPLAN and HOLD run normally (I12, T85).
//! - Kill duty: `KILL_ENTRIES` cancels increase orders and keeps holdings and management (R10);
//!   `KILL_FLATTEN` cancels every order and reduce-only exits every campaign, reason `KILL_FLATTEN`
//!   (R1). Neither is ever released here — the latch clears only through the operator `KILL_CLEAR`
//!   applied by `crypto-runtime::control` (RISK-00 5, T88).
//!
//! Blocks use the decision list's vocabulary `crate::manage::IncreaseBlock` (this module fills its
//! `EventWindow`, `KillEntries`, `KillFlatten`, `ProtectOnly` subset).
//!
//! Decisions (canon silent):
//! - `KILL_FLATTEN` blocks increase as `IncreaseBlock::KillFlatten` (RISK-00 5: KILL_FLATTEN =
//!   KILL_ENTRIES + reduce-only EXIT; the EXIT duty itself is [`KillDuty::Flatten`], R1), so the
//!   two kill modes stay distinguishable in the record.
//! - PROMOTE is not a risk increase by itself (no order); whether R10 blocks the R14 row is the
//!   decision list's (MGMT-01 R10 "증가 행(R14·R15·R16)만 차단"). [`is_risk_increasing`] answers
//!   for effects only.
use std::collections::BTreeSet;

use crypto_domain::authority::KillMode;
use crypto_domain::campaign::{ExitReason, ManageAction, ManageRule};
use crypto_domain::num::Ts;
use crypto_scenario::tags::{MacroWindow, is_in_event_window};

use super::fingerprint::FingerprintGrade;
use crate::manage::IncreaseBlock;

/// Inputs of the risk-increase gate at one decision.
#[derive(Debug, Clone, Copy)]
pub struct IncreaseGateInputs<'a> {
    pub macro_windows: &'a [MacroWindow],
    pub at: Ts,
    pub authority: KillMode,
    pub fingerprint: &'a FingerprintGrade,
}

/// Every reason risk increase is refused now (empty = allowed).
pub fn evaluate_increase_blocks(inputs: &IncreaseGateInputs<'_>) -> BTreeSet<IncreaseBlock> {
    let mut blocks = BTreeSet::new();
    if is_in_event_window(inputs.macro_windows, inputs.at) {
        blocks.insert(IncreaseBlock::EventWindow);
    }
    if !inputs.authority.allows_new_risk() {
        blocks.insert(match inputs.authority {
            KillMode::Flatten => IncreaseBlock::KillFlatten,
            _ => IncreaseBlock::KillEntries,
        });
    }
    if !inputs.fingerprint.allows_risk_increase() {
        blocks.insert(IncreaseBlock::ProtectOnly);
    }
    blocks
}

pub fn is_risk_increase_allowed(inputs: &IncreaseGateInputs<'_>) -> bool {
    evaluate_increase_blocks(inputs).is_empty()
}

/// Effects that add risk: BUILD and PYRAMID orders.
pub fn is_risk_increasing(action: ManageAction) -> bool {
    matches!(action, ManageAction::Build | ManageAction::Pyramid)
}

/// Whether `action` may run now: risk-reducing and protective actions always may (I12).
pub fn is_action_allowed(action: ManageAction, inputs: &IncreaseGateInputs<'_>) -> bool {
    !is_risk_increasing(action) || is_risk_increase_allowed(inputs)
}

/// What the kill latch obliges management to do (MGMT-01 kill 표).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum KillDuty {
    None,
    /// R10: cancel increase orders, keep holdings; management, reduce, ratchet, TACTICAL normal.
    CancelIncreaseOrders,
    /// R1: cancel every order → reduce-only EXIT of every campaign; latch held.
    Flatten,
}

impl KillDuty {
    pub fn manage_rule(self) -> Option<ManageRule> {
        match self {
            KillDuty::None => None,
            KillDuty::CancelIncreaseOrders => Some(ManageRule::R10),
            KillDuty::Flatten => Some(ManageRule::R1),
        }
    }

    pub fn exit_reason(self) -> Option<ExitReason> {
        match self {
            KillDuty::Flatten => Some(ExitReason::KillFlatten),
            _ => None,
        }
    }
}

pub fn evaluate_kill_duty(authority: KillMode) -> KillDuty {
    match authority {
        KillMode::Clear => KillDuty::None,
        KillMode::Entries => KillDuty::CancelIncreaseOrders,
        KillMode::Flatten => KillDuty::Flatten,
    }
}
