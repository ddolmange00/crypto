//! MGMT-02 cells applied by R11 (long; short mirror). Decisions on the cells are in
//! `super::matrix`.
use crypto_domain::campaign::{ExitReason, ManageAction as A, ManageRule, RunnerPortion};
use crypto_domain::num::{E8, Px, stop_outward};
use crypto_domain::symbol::Side;
use crypto_domain::trend::Alignment;

use super::ManageError;
use super::decision::{Draft, IncreaseKind, ManageReason as Why, OrderStyle, PyramidPath};
use super::input::RetestLayer;
use super::matrix::{
    MatrixCell, compute_accept_stop, compute_near_reject_price, compute_runner_qty, compute_share,
    compute_swing_stop, compute_tactical_price, compute_tactical_qty, compute_tp1_cap_price,
    compute_uncrossed_reduce_price, is_rule_c_keep, is_tighter, select_tp1_price,
};
use super::policy::RunnerRule;
use super::rows::{RowResult, Scan};
use crate::pyramid::RetestLayerVerdict;

pub(super) fn apply_cell(scan: &Scan, cell: MatrixCell) -> RowResult {
    use MatrixCell as C;
    let why = Why::T(scan.input.target.event);
    let draft = match cell {
        C::RestTactical => apply_rest_tactical(scan)?,
        C::NearReject => apply_near_reject(scan)?,
        C::TacticalFill if scan.column == Alignment::Against => scan.exit(
            ManageRule::R11,
            why,
            ExitReason::T1Full,
            OrderStyle::Marketable,
        ),
        C::TacticalFill => {
            let qty = scan.input.target.tactical_filled_qty;
            scan.reduce(why, ExitReason::TacticalTp, qty, OrderStyle::FillRecord)
        }
        C::RejectRunner => apply_rule_c(scan)?,
        C::CloseBreakHold => Draft::new(ManageRule::R11, why, &[A::Hold, A::AddBlock]),
        C::Accept => apply_accept(scan)?,
        C::RetestBar => match scan.input.target.pyramid_retest {
            Some(RetestLayer {
                verdict: RetestLayerVerdict::Fail,
                layer_qty,
            }) => {
                let exit = ExitReason::PyramidRetestFail;
                scan.reduce(why, exit, layer_qty, OrderStyle::Marketable)
            }
            _ => Draft::hold(ManageRule::R11, why),
        },
        C::BreakFail => apply_break_fail(scan)?,
        C::AlreadyFull | C::RetestBeforePromote | C::Leave => Draft::hold(ManageRule::R11, why),
        C::Unsupported | C::AwaitingTactical => return Ok(None),
    };
    Ok(Some(draft))
}

fn apply_rest_tactical(scan: &Scan) -> Result<Draft, ManageError> {
    let input = scan.input;
    let position = &input.position;
    let target = &input.target;
    let qty = compute_tactical_qty(
        position.inventory,
        scan.column,
        position.step,
        &target.runner_fraction,
    )?;
    let tactical_px = compute_tactical_price(
        input.side,
        target.zone,
        target.a_pin_f64,
        position.tick,
        scan.policy,
    )?;
    // D-95: the TACTICAL rests no farther than `avg ± tp1_cap_r·R` (a far T1 left 1.5R+ moves
    // without any take-profit, 2026-10-21 replay).
    let cap_px = match (scan.policy.tp1_cap_r, target.r_unit_px) {
        (Some(cap_r), Some(r_unit)) if r_unit.0 > 0 => Some(compute_tp1_cap_price(
            input.side,
            position.avg_px,
            r_unit,
            cap_r,
            position.tick,
        )?),
        _ => None,
    };
    let tactical_px = select_tp1_price(input.side, tactical_px, cap_px);
    // 2026-10-19: never through the market (M-6 rule, `compute_uncrossed_reduce_price`).
    let limit_px = compute_uncrossed_reduce_price(input.side, tactical_px, target.best_opposite);
    let why = Why::T(target.event);
    Ok(scan.reduce(
        why,
        ExitReason::TacticalTp,
        qty,
        OrderStyle::PostOnly { limit_px },
    ))
}

fn apply_near_reject(scan: &Scan) -> Result<Draft, ManageError> {
    let input = scan.input;
    let target = &input.target;
    let why = Why::T(target.event);
    let Some(bar) = target.stf_bar else {
        return Ok(Draft::hold(ManageRule::R11, why));
    };
    // D-92: off in the WITH column from engine v64 (the trend runner is not cut before T1).
    let near_reject = &scan.policy.near_reject;
    if !near_reject.enabled || !near_reject.by_alignment.read(scan.column) {
        return Ok(Draft::hold(ManageRule::R11, why));
    }
    let qty = if scan.column == Alignment::Against {
        input.position.inventory
    } else {
        input.position.tactical_resting_qty
    };
    let limit_px = compute_near_reject_price(
        input.side,
        bar.close,
        target.best_opposite,
        target.a_pin_f64,
        input.position.tick,
        scan.policy,
    )?;
    let style = OrderStyle::PostOnly { limit_px };
    Ok(scan.reduce(why, ExitReason::T1NearReject, qty, style))
}

/// MGMT-02 REJECT runner rule: keep the runner with the rule's stop (raise S when it tightens),
/// else exit the runner marketable.
fn apply_rule_c(scan: &Scan) -> Result<Draft, ManageError> {
    let input = scan.input;
    let why = Why::T(input.target.event);
    let runner = compute_runner_qty(input)?;
    if runner.0 <= 0 {
        return Ok(Draft::hold(ManageRule::R11, why));
    }
    match compute_runner_keep_stop(scan)? {
        Some(stop) if is_tighter(input.side, stop, input.protection.close_stop) => {
            let mut draft = Draft::new(ManageRule::R11, why, &[A::AdjustProtection]);
            draft.close_stop_candidate = Some(stop);
            Ok(draft)
        }
        Some(_) => Ok(Draft::hold(ManageRule::R11, why)),
        None => {
            let exit = ExitReason::T1RejectRunner;
            Ok(scan.reduce(why, exit, runner, OrderStyle::Marketable))
        }
    }
}

/// The stop that keeps the runner under `mgmt.runner_rule`; `None` = runner EXIT. C (D-25):
/// `S_cand = latest k_trail swing ∓ ε` kept iff it clears `avg ± c_rt`; A: `S_cand` whenever a
/// swing exists; B: `avg ± c_rt` (tick outward).
fn compute_runner_keep_stop(scan: &Scan) -> Result<Option<Px>, ManageError> {
    let input = scan.input;
    let side = input.side;
    let s_cand = match input.thesis.continuation.latest_trail_swing {
        Some(swing) => Some(compute_swing_stop(
            side,
            swing,
            input.protection.pinned_eps,
        )?),
        None => None,
    };
    let avg = input.position.avg_px;
    let c_rt = input.target.round_trip_cost_px;
    Ok(match scan.policy.runner_rule {
        RunnerRule::C => match s_cand {
            Some(stop) if is_rule_c_keep(side, stop, avg, c_rt)? => Some(stop),
            _ => None,
        },
        RunnerRule::A => s_cand,
        RunnerRule::B => {
            let break_even = match side {
                Side::Long => avg.checked_add(c_rt)?,
                Side::Short => avg.checked_sub(c_rt)?,
            };
            Some(stop_outward(break_even, input.position.tick, side)?)
        }
    })
}

fn apply_accept(scan: &Scan) -> Result<Draft, ManageError> {
    let input = scan.input;
    let mut draft = Draft::new(ManageRule::R11, Why::T(input.target.event), &[]);
    if input.permissions.replan {
        draft.actions.insert(A::Replan);
    }
    let stop = compute_accept_stop(input)?;
    if is_tighter(input.side, stop, input.protection.close_stop) {
        draft.actions.insert(A::AdjustProtection);
        draft.close_stop_candidate = Some(stop);
    }
    if input.position.tactical_resting_qty.0 > 0 {
        draft.actions.insert(A::Cancel);
    }
    if scan.blocks.is_empty() {
        let advance = &input.advance;
        if input.permissions.pyramid_accept
            && scan.column == Alignment::With
            && advance.pyramid_accept_eligible
        {
            draft.actions.insert(A::Pyramid);
            draft.increase = Some(IncreaseKind::Pyramid(PyramidPath::AcceptRetest));
        }
        if scan.can_promote()? {
            draft.actions.insert(A::Promote);
        }
    }
    if draft.actions.is_empty() {
        draft.actions.insert(A::Hold);
    }
    Ok(draft)
}

fn apply_break_fail(scan: &Scan) -> Result<Draft, ManageError> {
    let input = scan.input;
    let why = Why::T(input.target.event);
    let realize = &scan.policy.break_fail_realize;
    let share = if scan.column == Alignment::With {
        realize.with
    } else {
        realize.neutral
    };
    let portion = if share.0 >= E8 {
        RunnerPortion::All
    } else {
        RunnerPortion::Half
    };
    let qty = compute_share(compute_runner_qty(input)?, share, input.position.step)?;
    let exit = ExitReason::T1BreakFail(portion);
    let mut draft = scan.reduce(why, exit, qty, OrderStyle::Marketable);
    let swing = input.thesis.continuation.latest_trail_swing;
    if let (Alignment::With, Some(swing), false) = (scan.column, swing, draft.has(A::Exit)) {
        let stop = compute_swing_stop(input.side, swing, input.protection.pinned_eps)?;
        if is_tighter(input.side, stop, input.protection.close_stop) {
            draft.actions.insert(A::AdjustProtection);
            draft.close_stop_candidate = Some(stop);
        }
    }
    Ok(draft)
}
