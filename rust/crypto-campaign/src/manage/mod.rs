//! Campaign management decision (STRATEGY §6 MGMT-01 결정 목록 R0~R19 · MGMT-02 T 사건 × 정렬
//! 매트릭스; ARCHITECTURE §1-3 `manage_decide` (first-match, 결정 묶음 1개) → runtime step ⑨;
//! PLAN I30 C70-01 · C70-02). No IO.
//!
//! [`manage_decide`] is a pure, total function of [`ManageInput`] and [`MgmtPolicy`]: the rows are
//! evaluated in table order, the first matching row decides, R19 HOLD always matches, and the
//! result is one [`ManageDecision`] whose `bundle` is the domain `DecisionBundle` (checked by its
//! constructor). Priority string (MGMT-01): 회계·권한·보호 이상 → EMERGENCY → HARD_INVALIDATION →
//! 미체결 증가 주문 정리 → 감축 → 보호 조정 → 승격/재계획 → 신규/추가.
//!
//! R7 (policy path) and R10 are gates, not stops: they cancel resting increases, block the
//! increase rows R14~R16 (and the increases inside the ACCEPT cell) and let every lower row
//! decide; when no lower row fires, the first gate row reports the HOLD. D-38: R7 never exits on
//! the policy path; the EXIT variant exists only as `HtfReversalAction::Exit` (ablation ⑰,
//! config-only). Pair fire (R5) is the only thesis death; label changes (`continuation_weakened`,
//! flow, alignment, room) are THESIS_DEGRADE (R18 HOLD + ADD_BLOCK), never an exit.
//!
//! Decisions (canon silent):
//! - **The bundle's `rule` is the deciding row**; the gates passed on the way are
//!   `ManageDecision::increase_blocks` (a gate row is the rule only when nothing below fires).
//! - **Rows below R7 are all still evaluated** (R8 SCOUT_UNCONFIRMED and R9 included, the canon
//!   lists R11~R13 · R17 as examples of "감축·보호·재계획"): skipping an R8 exit because R7 latched
//!   would keep a position the canon closes.
//! - **R7 switches the matrix column to AGAINST in the same evaluation** ("다음 T 사건부터" read as
//!   every T event evaluated after the latch is written, including a T event of the same step:
//!   runner 0 is the conservative side).
//! - **THESIS_DEGRADE blocks increases before R14~R16** although R18 sits below them: MGMT-00 gives
//!   THESIS_DEGRADE the action "증가 취소, 신규 0", which the row order alone would contradict. R18
//!   then fires exactly for "THESIS_DEGRADE 단독". Anchor RISK is a standing state (L05); R9 fires on
//!   the RISK event itself.
//! - **Cancels**: every EXIT cancels all resting orders (increase and TACTICAL) first; every bundle
//!   with an increase block cancels resting increases (R0 "증가 0", R4 "재무장, 증가 0" included: a
//!   resting BUILD fill would add risk while unprotected). Effect order = `ManageAction` declaration
//!   order, Cancel before Exit / Reduce (T99). `ADD_BLOCK` marks every non-exit bundle with an
//!   increase block.
//! - **PROTECT_ONLY** (fingerprint engine/schema/policy mismatch, "증가 0") is an R10 reason.
//! - **SCOUT_ONLY · BUILDING cancel resting BUILD before R11** only for a T event at the target, not
//!   for the "첫 체결" re-rest (that would cancel the staged CONFIRMATION right after SCOUT fills).
//! - **Protection candidates** (`close_stop_candidate`) are emitted only when they tighten the
//!   current `S_close`; `crate::ratchet` applies no-retreat, E_rt and the CAS.
use crypto_domain::error::ContractError;
use crypto_domain::num::NumError;

mod cells;
mod decision;
mod input;
mod matrix;
mod policy;
mod rows;

pub use decision::{
    IncreaseBlock, IncreaseKind, ManageDecision, ManageReason, OrderStyle, PyramidPath, ReduceOrder,
};
pub use input::{
    AccountingStatus, AdvanceFacts, ContinuationFacts, DegradeFacts, GateFacts, ManageInput,
    MarginFacts, PositionFacts, ProtectionFacts, RetestLayer, StfBar, TargetFacts, ThesisFacts,
};
pub use matrix::{
    MatrixCell, compute_near_reject_price, compute_tactical_price, compute_uncrossed_reduce_price,
    evaluate_matrix_cell, evaluate_near_reject, orient_t_event,
};
pub use policy::{
    BreakFailRealize, HtfReversalAction, MgmtPolicy, NearRejectPolicy, RunnerRule, RunnerTrailTf,
};

use crate::thesis_health::assess_thesis_health;

/// Misuse of `manage_decide` (inconsistent facts or policy), never a trading state.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ManageError {
    #[error("manage input: {rule}")]
    Input { rule: &'static str },
    #[error("management policy value out of range")]
    Policy,
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Contract(#[from] ContractError),
}

/// MGMT-01: first-match over R0~R19, one decision bundle per evaluation.
pub fn manage_decide(
    input: &ManageInput,
    policy: &MgmtPolicy,
) -> Result<ManageDecision, ManageError> {
    policy.validate()?;
    input.validate()?;
    let health = assess_thesis_health(input, policy)?;
    rows::Scan::new(input, policy, &health).decide()
}
