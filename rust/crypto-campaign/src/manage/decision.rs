//! `manage_decide` output: the MGMT-01 decision bundle plus the facts the effect layer needs
//! (reason column, increase blockers, order style and price, protection candidate, latch).
use std::collections::BTreeSet;

use crypto_domain::campaign::{
    DecisionBundle, ExitCause, ExitReason, ManageAction, ManageIntentFields, ManageRule, TEvent,
};
use crypto_domain::num::{Px, Qty};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::ProtectionStatus;

use super::ManageError;
use super::input::ManageInput;

/// Why increases are blocked in this evaluation (R0 · R4 · R7 · R9 · R10 · R18).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum IncreaseBlock {
    /// R0 RECONCILE.
    Accounting,
    /// R4 protection PENDING/DEGRADED under the re-arm window.
    ProtectionDebt,
    /// R10 KILL_ENTRIES.
    KillEntries,
    /// KILL_FLATTEN (= KILL_ENTRIES + reduce-only EXIT, RISK-00 5): the increase block recorded by
    /// the checkpoint gate; the decision list exits first under R1.
    KillFlatten,
    /// R10 DATA_GAP.
    DataGap,
    /// R10 `MARK_UNAVAILABLE`.
    MarkUnavailable,
    /// R10 이벤트 창.
    EventWindow,
    /// R10 저장 워터마크 W4.
    StorageW4,
    /// R10 `UNKNOWN_UNSUPPORTED` (a "—" cell of MGMT-02, or an inconsistent T fact).
    UnknownUnsupported,
    /// R10 awaiting the first observation — the package axes before the first card-sTF close
    /// after the fill, or T TOUCH before its resting TACTICAL filled. Blocked as
    /// `UNKNOWN_UNSUPPORTED`, counted apart so the funnel keeps that reason for real gaps
    /// (2026-10-14 pre-shadow review M-3).
    AwaitingObservation,
    /// R10 fingerprint PROTECT_ONLY.
    ProtectOnly,
    /// R7 latch (event now or standing).
    HtfReversalLatch,
    /// Anchor RISK state (R9 · MGMT-00 THESIS_DEGRADE).
    AnchorRisk,
    /// Other THESIS_DEGRADE causes (R18).
    ThesisDegrade,
}

/// MGMT-01 reason column.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum ManageReason {
    Accounting,
    KillFlatten,
    Emergency,
    Margin,
    ProtectionDebt,
    Thesis,
    StructureStop,
    HtfReversalDegrade,
    /// Ablation ⑰ only.
    HtfReversal,
    ScoutUnconfirmed,
    Risk,
    /// R10 해당 사유.
    Blocked(IncreaseBlock),
    /// R11 `T_*`.
    T(TEvent),
    Checkpoint,
    Ratchet,
    Promote,
    Pyramid,
    Build,
    Replan,
    Degrade,
    /// R19 (reason "—").
    Hold,
}

/// How a reduce / exit reaches the book.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OrderStyle {
    /// Post-only resting reduce-only limit (TACTICAL, T1_NEAR_REJECT); the quantity is the
    /// desired resting quantity (cancel/replace of an existing resting order), not an increment.
    PostOnly { limit_px: Px },
    /// Marketable reduce-only.
    Marketable,
    /// A fill already happened (resting TACTICAL TOUCH, E_rt stop); the decision records it.
    FillRecord,
}

/// Quantity and style of the reduce / exit of the bundle.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ReduceOrder {
    pub qty: Qty,
    pub style: OrderStyle,
}

/// PYRAMID path (MGMT-03 3-① · 3-②).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum PyramidPath {
    /// ① T ACCEPT → flipped-zone resting.
    AcceptRetest,
    /// ② PULLBACK_RESUME.
    PullbackResume,
}

/// The increase the bundle asks capital for (→ CapitalRequest, re-approved by `approval`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IncreaseKind {
    Pyramid(PyramidPath),
    Build(EntryStage),
}

/// One evaluation's decision (MGMT-01: one bundle).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ManageDecision {
    pub bundle: DecisionBundle,
    pub reason: ManageReason,
    pub increase_blocks: BTreeSet<IncreaseBlock>,
    /// R7 fired on the policy path: write `Campaign.htf_reversal_latch = true`.
    pub set_htf_latch: bool,
    pub order: Option<ReduceOrder>,
    /// `S_close` candidate for `crate::ratchet` (no-retreat and CAS stay there).
    pub close_stop_candidate: Option<Px>,
    pub increase: Option<IncreaseKind>,
}

impl ManageDecision {
    /// Actions in effect order: cancels before exits / reduces before protection, re-plan and
    /// increases (T99 "증가 취소가 먼저"). This is the `ManageAction` declaration order.
    pub fn ordered_actions(&self) -> Vec<ManageAction> {
        self.bundle.actions.iter().copied().collect()
    }
}

/// A row's bundle before the scan-wide additions.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(super) struct Draft {
    pub rule: ManageRule,
    pub reason: ManageReason,
    pub actions: BTreeSet<ManageAction>,
    pub exit: Option<ExitReason>,
    pub order: Option<ReduceOrder>,
    pub close_stop_candidate: Option<Px>,
    pub increase: Option<IncreaseKind>,
}

impl Draft {
    pub fn new(rule: ManageRule, reason: ManageReason, actions: &[ManageAction]) -> Draft {
        Draft {
            rule,
            reason,
            actions: actions.iter().copied().collect(),
            exit: None,
            order: None,
            close_stop_candidate: None,
            increase: None,
        }
    }

    pub fn hold(rule: ManageRule, reason: ManageReason) -> Draft {
        Draft::new(rule, reason, &[ManageAction::Hold])
    }

    /// Whole-inventory exit.
    pub fn exit(
        rule: ManageRule,
        reason: ManageReason,
        exit: ExitReason,
        style: OrderStyle,
        input: &ManageInput,
    ) -> Draft {
        let mut draft = Draft::new(rule, reason, &[ManageAction::Exit]);
        draft.exit = Some(exit);
        draft.order = Some(ReduceOrder {
            qty: input.position.inventory,
            style,
        });
        draft
    }

    /// Partial reduce; a marketable reduce of the whole inventory is an exit. `qty == 0` holds.
    pub fn reduce(
        rule: ManageRule,
        reason: ManageReason,
        exit: ExitReason,
        order: ReduceOrder,
        input: &ManageInput,
    ) -> Draft {
        if order.qty.0 <= 0 {
            return Draft::hold(rule, reason);
        }
        if order.style == OrderStyle::Marketable && order.qty >= input.position.inventory {
            return Draft::exit(rule, reason, exit, OrderStyle::Marketable, input);
        }
        let mut draft = Draft::new(rule, reason, &[ManageAction::Reduce]);
        draft.exit = Some(exit);
        draft.order = Some(order);
        draft
    }

    pub fn has(&self, action: ManageAction) -> bool {
        self.actions.contains(&action)
    }

    /// Adds the scan-wide cancels and ADD_BLOCK marker and seals the bundle (domain checks).
    pub fn finish(
        mut self,
        input: &ManageInput,
        increase_blocks: BTreeSet<IncreaseBlock>,
        set_htf_latch: bool,
    ) -> Result<ManageDecision, ManageError> {
        let position = &input.position;
        let exits = self.has(ManageAction::Exit);
        let any_resting = position.resting_increase || position.tactical_resting_qty.0 > 0;
        let cancel_for_exit = exits && any_resting;
        // Blocks that only hold NEW increases and leave the resting planned ones (D-53 cancels
        // the ladder legs only on card invalid · mark E · TRIGGERED · TTL · kill):
        // - AwaitingObservation: the first sTF close after the fill is not seen yet;
        // - ProtectionDebt while the protection is being armed at this very decision (the first
        //   fill armed E_rt PENDING and this step's R4 REARM confirms it). A PENDING older than
        //   this decision is real debt and still cancels.
        // 2026-10-21 replay: the arming-step R4 cancelled legs 2·3 one minute after leg 1 filled
        // (16 of 17 filled ladders kept leg 1 only; funnel `cancel:INCREASE:BLOCK:ProtectionDebt`).
        let arming_now = input.protection.status != ProtectionStatus::Protected
            && input.protection.unprotected_since == Some(input.decided_at);
        let cancel_for_block = position.resting_increase
            && increase_blocks.iter().any(|block| match block {
                IncreaseBlock::AwaitingObservation => false,
                IncreaseBlock::ProtectionDebt => !arming_now,
                _ => true,
            });
        if cancel_for_exit || cancel_for_block {
            self.actions.insert(ManageAction::Cancel);
        }
        if !increase_blocks.is_empty() && !exits {
            self.actions.insert(ManageAction::AddBlock);
        }
        let reduce_qty = match (self.has(ManageAction::Reduce), self.order) {
            (true, Some(order)) => Some(order.qty),
            _ => None,
        };
        let bundle = DecisionBundle::try_from(ManageIntentFields {
            campaign_id: input.campaign_id,
            rule: self.rule,
            actions: self.actions,
            exit: self.exit.map(|reason| ExitCause {
                reason,
                late: false,
            }),
            reduce_qty,
            decided_at: input.decided_at,
        })?;
        Ok(ManageDecision {
            bundle,
            reason: self.reason,
            increase_blocks,
            set_htf_latch,
            order: self.order,
            close_stop_candidate: self.close_stop_candidate,
            increase: self.increase,
        })
    }
}
