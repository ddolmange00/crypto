//! Rows R0~R19 of MGMT-01 in table order (the MGMT-02 cells R11 applies are in `super::cells`).
use std::collections::BTreeSet;

use crypto_domain::authority::KillMode;
use crypto_domain::campaign::{
    BuildPhase, CheckpointOutcome, ExitReason, ManageAction as A, ManageRule, TEvent,
};
use crypto_domain::num::Qty;
use crypto_domain::shadow::ProtectionStatus;
use crypto_domain::trend::Alignment;
use crypto_domain::trigger::ThesisSignalKind;

use super::ManageError;
use super::decision::{
    Draft, IncreaseBlock, IncreaseKind, ManageDecision, ManageReason as Why, OrderStyle,
    PyramidPath, ReduceOrder,
};
use super::input::{AccountingStatus, ManageInput};
use super::matrix::{
    MatrixCell, compute_runner_qty, compute_swing_stop, evaluate_matrix_cell, is_tighter,
};
use super::policy::{HtfReversalAction, MgmtPolicy};
use crate::checkpoint::CheckpointDecision;
use crate::thesis_health::{
    ContinuationCause, DegradeCause, EmergencyCause, HardCause, ThesisHealthReport,
};

pub(super) type RowResult = Result<Option<Draft>, ManageError>;
type Row = fn(&mut Scan) -> RowResult;

/// One evaluation's scan state: the increase gates collected by R7 · R10 (and the standing
/// THESIS_DEGRADE facts), the matrix column after the R7 latch, the MGMT-02 cell.
pub(super) struct Scan<'a> {
    pub(super) input: &'a ManageInput,
    pub(super) policy: &'a MgmtPolicy,
    pub(super) health: &'a ThesisHealthReport,
    pub(super) column: Alignment,
    pub(super) cell: Option<MatrixCell>,
    pub(super) blocks: BTreeSet<IncreaseBlock>,
    pub(super) first_gate: Option<(ManageRule, Why)>,
    pub(super) set_htf_latch: bool,
}

impl<'a> Scan<'a> {
    pub fn new(
        input: &'a ManageInput,
        policy: &'a MgmtPolicy,
        health: &'a ThesisHealthReport,
    ) -> Scan<'a> {
        let mut blocks = BTreeSet::new();
        if input.thesis.htf_latch {
            blocks.insert(IncreaseBlock::HtfReversalLatch);
        }
        for cause in &health.degrade {
            match cause {
                DegradeCause::AnchorRisk => {
                    blocks.insert(IncreaseBlock::AnchorRisk);
                }
                DegradeCause::HtfOppositeStructure => {}
                _ => {
                    blocks.insert(IncreaseBlock::ThesisDegrade);
                }
            }
        }
        let column = if input.thesis.htf_latch {
            Alignment::Against
        } else {
            input.target.alignment
        };
        Scan {
            input,
            policy,
            health,
            column,
            cell: None,
            blocks,
            first_gate: None,
            set_htf_latch: false,
        }
    }

    /// First matching row of R0~R19 (R19 always matches).
    pub fn decide(mut self) -> Result<ManageDecision, ManageError> {
        const ROWS: [Row; 19] = [
            row_r0, row_r1, row_r2, row_r3, row_r4, row_r5, row_r6, row_r7, row_r8, row_r9,
            row_r10, row_r11, row_r12, row_r13, row_r14, row_r15, row_r16, row_r17, row_r18,
        ];
        let mut found = None;
        for row in ROWS {
            if let Some(draft) = row(&mut self)? {
                found = Some(draft);
                break;
            }
        }
        let draft = found.unwrap_or_else(|| self.hold_or_gate(ManageRule::R19, Why::Hold));
        draft.finish(self.input, self.blocks, self.set_htf_latch)
    }

    pub(super) fn exit(
        &self,
        rule: ManageRule,
        why: Why,
        exit: ExitReason,
        style: OrderStyle,
    ) -> Draft {
        Draft::exit(rule, why, exit, style, self.input)
    }

    pub(super) fn reduce(&self, why: Why, exit: ExitReason, qty: Qty, style: OrderStyle) -> Draft {
        let order = ReduceOrder { qty, style };
        Draft::reduce(ManageRule::R11, why, exit, order, self.input)
    }

    /// R7 / R10 "해당 행이 없으면 HOLD": the first gate row reports the hold.
    fn hold_or_gate(&self, rule: ManageRule, why: Why) -> Draft {
        match self.first_gate {
            Some((gate_rule, gate_why)) => Draft::hold(gate_rule, gate_why),
            None => Draft::hold(rule, why),
        }
    }

    /// PROMOTE only on an eligible `evaluate_promotion` verdict, with no increase block, never in
    /// the AGAINST column, and with a runner left in manage's own inventory view (MGMT-06).
    pub(super) fn can_promote(&self) -> Result<bool, ManageError> {
        let eligible = self
            .input
            .advance
            .promotion
            .as_ref()
            .is_some_and(BTreeSet::is_empty);
        Ok(self.input.permissions.promote
            && eligible
            && self.blocks.is_empty()
            && self.column != Alignment::Against
            && compute_runner_qty(self.input)?.0 > 0)
    }

    fn open_gate(&mut self, rule: ManageRule, why: Why) {
        self.first_gate.get_or_insert((rule, why));
    }
}

fn row_r0(scan: &mut Scan) -> RowResult {
    if scan.input.accounting == AccountingStatus::Consistent {
        return Ok(None);
    }
    scan.blocks.insert(IncreaseBlock::Accounting);
    Ok(Some(Draft::new(
        ManageRule::R0,
        Why::Accounting,
        &[A::Reconcile],
    )))
}

fn row_r1(scan: &mut Scan) -> RowResult {
    let fires = scan.health.hard.contains(&HardCause::KillFlatten);
    if fires {
        scan.blocks.insert(IncreaseBlock::KillFlatten);
    }
    Ok(fires.then(|| {
        let exit = ExitReason::KillFlatten;
        scan.exit(
            ManageRule::R1,
            Why::KillFlatten,
            exit,
            OrderStyle::Marketable,
        )
    }))
}

fn row_r2(scan: &mut Scan) -> RowResult {
    let fires = scan
        .health
        .emergency
        .contains(&EmergencyCause::RealtimeStopFilled);
    Ok(fires.then(|| {
        let exit = ExitReason::Emergency;
        scan.exit(ManageRule::R2, Why::Emergency, exit, OrderStyle::FillRecord)
    }))
}

fn row_r3(scan: &mut Scan) -> RowResult {
    if !scan
        .health
        .emergency
        .contains(&EmergencyCause::LiquidationBuffer)
    {
        return Ok(None);
    }
    let exit = ExitReason::Margin;
    let draft = match scan.input.margin.feasible_reduce_qty {
        Some(qty) if qty.0 > 0 => {
            let order = ReduceOrder {
                qty,
                style: OrderStyle::Marketable,
            };
            Draft::reduce(ManageRule::R3, Why::Margin, exit, order, scan.input)
        }
        _ => scan.exit(ManageRule::R3, Why::Margin, exit, OrderStyle::Marketable),
    };
    Ok(Some(draft))
}

fn row_r4(scan: &mut Scan) -> RowResult {
    if scan.input.protection.status == ProtectionStatus::Protected {
        return Ok(None);
    }
    if scan
        .health
        .emergency
        .contains(&EmergencyCause::ProtectionTimeout)
    {
        let exit = ExitReason::Emergency;
        return Ok(Some(scan.exit(
            ManageRule::R4,
            Why::Emergency,
            exit,
            OrderStyle::Marketable,
        )));
    }
    scan.blocks.insert(IncreaseBlock::ProtectionDebt);
    Ok(Some(Draft::new(
        ManageRule::R4,
        Why::ProtectionDebt,
        &[A::Rearm],
    )))
}

fn row_r5(scan: &mut Scan) -> RowResult {
    Ok(scan.health.pair_fire().map(|death| {
        let exit = ExitReason::Thesis(death);
        scan.exit(ManageRule::R5, Why::Thesis, exit, OrderStyle::Marketable)
    }))
}

fn row_r6(scan: &mut Scan) -> RowResult {
    let fires = scan.health.hard.contains(&HardCause::StructureStop);
    Ok(fires.then(|| {
        let exit = ExitReason::StructureStop;
        scan.exit(
            ManageRule::R6,
            Why::StructureStop,
            exit,
            OrderStyle::Marketable,
        )
    }))
}

/// R7 fires on the event (the standing latch is a THESIS_DEGRADE block, `Scan::new`).
fn row_r7(scan: &mut Scan) -> RowResult {
    let thesis = &scan.input.thesis;
    if !thesis.htf_opposite_confirmed || thesis.htf_latch {
        return Ok(None);
    }
    if scan.policy.htf_reversal == HtfReversalAction::Exit {
        let exit = ExitReason::HtfReversal;
        return Ok(Some(scan.exit(
            ManageRule::R7,
            Why::HtfReversal,
            exit,
            OrderStyle::Marketable,
        )));
    }
    scan.set_htf_latch = true;
    scan.column = Alignment::Against;
    scan.blocks.insert(IncreaseBlock::HtfReversalLatch);
    scan.open_gate(ManageRule::R7, Why::HtfReversalDegrade);
    Ok(None)
}

fn row_r8(scan: &mut Scan) -> RowResult {
    let fires = scan.health.hard.contains(&HardCause::ScoutUnconfirmed);
    Ok(fires.then(|| {
        let exit = ExitReason::ScoutUnconfirmed;
        scan.exit(
            ManageRule::R8,
            Why::ScoutUnconfirmed,
            exit,
            OrderStyle::Marketable,
        )
    }))
}

fn row_r9(scan: &mut Scan) -> RowResult {
    let thesis = &scan.input.thesis;
    let risk_now = thesis.anchor_risk_active
        && thesis
            .signals
            .iter()
            .any(|emission| emission.signal.kind == ThesisSignalKind::Risk);
    if !risk_now {
        return Ok(None);
    }
    scan.blocks.insert(IncreaseBlock::AnchorRisk);
    Ok(Some(Draft::hold(ManageRule::R9, Why::Risk)))
}

/// R10 reasons in the canon's listing order.
fn read_r10_blocks(scan: &Scan) -> Vec<IncreaseBlock> {
    let input = scan.input;
    let gates = &input.gates;
    let pairs = [
        (input.kill == KillMode::Entries, IncreaseBlock::KillEntries),
        (input.kill == KillMode::Flatten, IncreaseBlock::KillFlatten),
        (gates.data_gap, IncreaseBlock::DataGap),
        (gates.mark_unavailable, IncreaseBlock::MarkUnavailable),
        (gates.event_window, IncreaseBlock::EventWindow),
        (gates.storage_w4, IncreaseBlock::StorageW4),
        (gates.package_add_blocked, IncreaseBlock::ThesisDegrade),
        (
            (gates.package_unavailable && !gates.package_awaiting)
                || scan.cell == Some(MatrixCell::Unsupported),
            IncreaseBlock::UnknownUnsupported,
        ),
        (
            (gates.package_unavailable && gates.package_awaiting)
                || scan.cell == Some(MatrixCell::AwaitingTactical),
            IncreaseBlock::AwaitingObservation,
        ),
        (
            !input.fingerprint.allows_risk_increase(),
            IncreaseBlock::ProtectOnly,
        ),
    ];
    pairs
        .into_iter()
        .filter_map(|(present, block)| present.then_some(block))
        .collect()
}

fn row_r10(scan: &mut Scan) -> RowResult {
    scan.cell = evaluate_matrix_cell(scan.input, scan.column);
    let reasons = read_r10_blocks(scan);
    if let Some(first) = reasons.first() {
        scan.open_gate(ManageRule::R10, Why::Blocked(*first));
        scan.blocks.extend(reasons);
    }
    Ok(None)
}

fn row_r11(scan: &mut Scan) -> RowResult {
    let Some(cell) = scan.cell else {
        return Ok(None);
    };
    let Some(mut draft) = super::cells::apply_cell(scan, cell)? else {
        return Ok(None);
    };
    let input = scan.input;
    let building = matches!(
        input.position.build,
        BuildPhase::ScoutOnly | BuildPhase::Building
    );
    if input.target.event != TEvent::None
        && !input.target.synthetic_approach
        && building
        && input.position.resting_increase
    {
        draft.actions.insert(A::Cancel);
    }
    Ok(Some(draft))
}

fn row_r12(scan: &mut Scan) -> RowResult {
    let exit_reduce = ExitReason::Checkpoint(CheckpointOutcome::Reduce);
    let exit_all = ExitReason::Checkpoint(CheckpointOutcome::Exit);
    let draft = match &scan.input.checkpoint {
        CheckpointDecision::NotFired => return Ok(None),
        CheckpointDecision::Hold { .. } => Draft::hold(ManageRule::R12, Why::Checkpoint),
        CheckpointDecision::Reduce { reduce_qty, .. } => {
            let order = ReduceOrder {
                qty: *reduce_qty,
                style: OrderStyle::Marketable,
            };
            Draft::reduce(
                ManageRule::R12,
                Why::Checkpoint,
                exit_reduce,
                order,
                scan.input,
            )
        }
        CheckpointDecision::Exit { .. } => scan.exit(
            ManageRule::R12,
            Why::Checkpoint,
            exit_all,
            OrderStyle::Marketable,
        ),
    };
    Ok(Some(draft))
}

fn row_r13(scan: &mut Scan) -> RowResult {
    let input = scan.input;
    let Some(swing) = input.thesis.continuation.new_trail_swing else {
        return Ok(None);
    };
    let stop = compute_swing_stop(input.side, swing, input.protection.pinned_eps)?;
    if !is_tighter(input.side, stop, input.protection.close_stop) {
        return Ok(None);
    }
    let mut draft = Draft::new(ManageRule::R13, Why::Ratchet, &[A::AdjustProtection]);
    draft.close_stop_candidate = Some(stop);
    Ok(Some(draft))
}

fn row_r14(scan: &mut Scan) -> RowResult {
    let fires = scan.can_promote()?;
    Ok(fires.then(|| Draft::new(ManageRule::R14, Why::Promote, &[A::Promote])))
}

fn row_r15(scan: &mut Scan) -> RowResult {
    let proof = scan
        .health
        .continuation
        .contains(&ContinuationCause::PullbackResume);
    let fires = scan.input.permissions.pyramid_pullback
        && proof
        && scan.input.advance.pyramid_pullback_eligible
        && scan.blocks.is_empty()
        && scan.column == Alignment::With;
    Ok(fires.then(|| {
        let mut draft = Draft::new(ManageRule::R15, Why::Pyramid, &[A::Pyramid]);
        draft.increase = Some(IncreaseKind::Pyramid(PyramidPath::PullbackResume));
        draft
    }))
}

fn row_r16(scan: &mut Scan) -> RowResult {
    let stage = scan
        .input
        .advance
        .build_stage
        .filter(|_| scan.input.permissions.build && scan.blocks.is_empty());
    Ok(stage.map(|stage| {
        let mut draft = Draft::new(ManageRule::R16, Why::Build, &[A::Build]);
        draft.increase = Some(IncreaseKind::Build(stage));
        draft
    }))
}

fn row_r17(scan: &mut Scan) -> RowResult {
    let input = scan.input;
    let fires = input.permissions.replan
        && (input.target.event == TEvent::Expire || input.advance.new_blocking_inside);
    Ok(fires.then(|| Draft::new(ManageRule::R17, Why::Replan, &[A::Replan])))
}

fn row_r18(scan: &mut Scan) -> RowResult {
    if scan.health.degrade.is_empty() {
        return Ok(None);
    }
    Ok(Some(scan.hold_or_gate(ManageRule::R18, Why::Degrade)))
}
