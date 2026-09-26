//! `S_close` breach (MGMT-01 R6 input) and the EXIT inner order (STRATEGY §6 MGMT-05 `S_close` 발동
//! "sTF 확정 종가 1봉이 선 너머" · 평가 순서 · MGMT-00 "관리 TF = 시나리오 TF(D-14)"; §9 EXEC-00 3
//! "EXIT 내부 순서" · EXEC-04; T31 T32 T130). Pure.
//!
//! - Only a confirmed bar of the card's sTF can breach `S_close`; 15m/5m/1m closes never do (T31,
//!   D-14 — lower timeframes are execution precision and the `E_rt` judge only).
//! - When the same 1m boundary brings an `E_rt` breach and an sTF close beyond `S_close`, protection
//!   (kernel step ③) fills first; the R6 evaluation then sees no inventory and is a no-op
//!   ([`CloseStopVerdict::NoInventory`], T130).
//! - EXIT inner order: cancel increase orders → reduce-only exit → re-arm protection for what
//!   remains (EXEC-00 3; T32 "증가 주문 먼저 취소"). KILL_FLATTEN cancels every order first (R1).
//!
//! Decisions (canon silent):
//! - "너머" is strict: a close exactly on `S_close` holds.
//! - Re-arm is emitted only when inventory remains after the exit leg (a REDUCE); a full EXIT leaves
//!   nothing to protect.
use crypto_domain::num::{Px, Qty};
use crypto_domain::shadow::StopLine;
use crypto_domain::symbol::Side;
use crypto_domain::time::Tf;

/// R6 reading of one confirmed bar.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CloseStopVerdict {
    /// The bar is not of the card's sTF: it never judges `S_close` (T31).
    NotStfBar,
    /// No `S_close` yet (initial death is the SC-CORE 2-bar pair rule, R5).
    NoLine,
    Held,
    /// Close beyond `S_close` with inventory: R6 → cancel increases → EXIT `STRUCTURE_STOP`.
    Breached,
    /// Close beyond `S_close` but the inventory is already 0 (protection filled first, T130).
    NoInventory,
}

/// R6 input: does this confirmed bar close beyond `S_close`?
pub fn evaluate_close_stop(
    side: Side,
    close_stop: Option<StopLine>,
    bar_tf: Tf,
    card_stf: Tf,
    close: Px,
    inventory: Qty,
) -> CloseStopVerdict {
    if bar_tf != card_stf {
        return CloseStopVerdict::NotStfBar;
    }
    let Some(line) = close_stop else {
        return CloseStopVerdict::NoLine;
    };
    let beyond = match side {
        Side::Long => close < line.px,
        Side::Short => close > line.px,
    };
    match (beyond, inventory.0 > 0) {
        (false, _) => CloseStopVerdict::Held,
        (true, true) => CloseStopVerdict::Breached,
        (true, false) => CloseStopVerdict::NoInventory,
    }
}

/// Which orders an exit cancels first.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum CancelScope {
    /// Risk-increasing orders (BUILD, PYRAMID): every thesis / structure / checkpoint exit.
    IncreaseOnly,
    /// Every open order, resting TACTICAL included (R1 KILL_FLATTEN).
    All,
}

/// One step of the EXIT inner order.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum ExitStep {
    Cancel(CancelScope),
    ReduceOnlyExit,
    RearmProtection,
}

/// EXIT inner order (EXEC-00 3): cancel → reduce-only exit → re-arm if `remaining` > 0.
pub fn build_exit_steps(scope: CancelScope, remaining: Qty) -> Vec<ExitStep> {
    let mut steps = vec![ExitStep::Cancel(scope), ExitStep::ReduceOnlyExit];
    if remaining.0 > 0 {
        steps.push(ExitStep::RearmProtection);
    }
    steps
}
