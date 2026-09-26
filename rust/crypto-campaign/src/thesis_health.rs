//! Thesis health 4 layers (STRATEGY §6 MGMT-00; ARCHITECTURE §1-3 `thesis_health` → manage;
//! PLAN I30 C70-01).
//!
//! [`assess_thesis_health`] reads a [`ManageInput`] and reports every cause of every layer
//! (`EMERGENCY_FAIL / HARD_INVALIDATION / THESIS_DEGRADE / CONTINUATION_PROOF`). Layers co-exist
//! (a degraded campaign can show a continuation proof); the action is chosen by `manage_decide`
//! (MGMT-01 first-match), never here.
//!
//! Thesis signals come from `crypto_scenario::thesis` (the pinned-geometry reading on
//! `crypto_map::lsm::lsm_pinned_step`, ARCHITECTURE §1-3); this module only classifies them.
//!
//! Decisions (canon silent):
//! - **Anchor RISK is a state** from RISK to RISK_CLEARED or the pair fire (`PinnedThesis::
//!   risk_active`): L05 "거부형 보유분 = RISK(증가 주문 취소, 신규 0)" holds for every bar of the break,
//!   not only the RISK bar.
//! - The higher-TF opposite structure is a THESIS_DEGRADE cause both on its event and while the
//!   R7 latch stands (MGMT-00 row, D-38).
use std::collections::BTreeSet;

use crypto_domain::authority::KillMode;
use crypto_domain::campaign::{TEvent, ThesisDeath, ThesisHealth};
use crypto_domain::shadow::ProtectionStatus;

use crate::checkpoint::CheckpointDecision;
use crate::manage::{ManageError, ManageInput, MgmtPolicy};
use crate::ratchet::close_stop::CloseStopVerdict;

/// EMERGENCY_FAIL predicates (MGMT-00 row 1).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum EmergencyCause {
    /// mark 1m high/low through E_rt: the resident stop filled (R2).
    RealtimeStopFilled,
    /// 청산 버퍼 위반 (R3).
    LiquidationBuffer,
    /// 보호 PENDING/DEGRADED ≥ `protection_rearm_window` (R4).
    ProtectionTimeout,
}

/// HARD_INVALIDATION predicates (MGMT-00 row 2).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum HardCause {
    KillFlatten,
    /// §5 D-2 짝 발화 on the pinned geometry (R5).
    PairFire(ThesisDeath),
    /// sTF close beyond `S_close` (R6, `CloseStopVerdict::Breached`).
    StructureStop,
    ScoutUnconfirmed,
    CheckpointExit,
}

/// THESIS_DEGRADE predicates (MGMT-00 row 3).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum DegradeCause {
    /// 앵커 RISK (one opposite BEYOND close on the entry zone).
    AnchorRisk,
    FlowWeakened,
    AlignmentDowngraded,
    RoomRecheckFailed,
    /// 상위 TF 반대 구조 CONFIRMED (event or standing R7 latch, D-38).
    HtfOppositeStructure,
}

/// CONTINUATION_PROOF predicates (MGMT-00 row 4).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum ContinuationCause {
    /// sTF 새 HL / LH (k_trail).
    NewTrailSwing,
    TargetAccept,
    RetestHold,
    PullbackResume,
}

/// Every cause of every layer in one evaluation.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct ThesisHealthReport {
    pub emergency: BTreeSet<EmergencyCause>,
    pub hard: BTreeSet<HardCause>,
    pub degrade: BTreeSet<DegradeCause>,
    pub continuation: BTreeSet<ContinuationCause>,
}

impl ThesisHealthReport {
    /// Layers with at least one cause.
    pub fn layers(&self) -> BTreeSet<ThesisHealth> {
        let mut layers = BTreeSet::new();
        let pairs = [
            (!self.emergency.is_empty(), ThesisHealth::EmergencyFail),
            (!self.hard.is_empty(), ThesisHealth::HardInvalidation),
            (!self.degrade.is_empty(), ThesisHealth::ThesisDegrade),
            (
                !self.continuation.is_empty(),
                ThesisHealth::ContinuationProof,
            ),
        ];
        for (present, layer) in pairs {
            if present {
                layers.insert(layer);
            }
        }
        layers
    }

    /// Most severe layer (declaration order of `ThesisHealth` = severity).
    pub fn dominant(&self) -> Option<ThesisHealth> {
        self.layers().into_iter().next()
    }

    /// The pair-fire death of this evaluation, if any.
    pub fn pair_fire(&self) -> Option<ThesisDeath> {
        self.hard.iter().find_map(|cause| match cause {
            HardCause::PairFire(death) => Some(*death),
            _ => None,
        })
    }
}

fn assess_emergency(
    input: &ManageInput,
    policy: &MgmtPolicy,
) -> Result<BTreeSet<EmergencyCause>, ManageError> {
    let mut causes = BTreeSet::new();
    if input.protection.realtime_stop_filled {
        causes.insert(EmergencyCause::RealtimeStopFilled);
    }
    if input.margin.buffer_violated {
        causes.insert(EmergencyCause::LiquidationBuffer);
    }
    if let (ProtectionStatus::Pending | ProtectionStatus::Degraded, Some(since)) =
        (input.protection.status, input.protection.unprotected_since)
        && input.decided_at.duration_since(since)? >= policy.protection_rearm_window
    {
        causes.insert(EmergencyCause::ProtectionTimeout);
    }
    Ok(causes)
}

fn assess_hard(input: &ManageInput) -> Result<BTreeSet<HardCause>, ManageError> {
    let thesis = &input.thesis;
    let mut causes = BTreeSet::new();
    if input.kill == KillMode::Flatten {
        causes.insert(HardCause::KillFlatten);
    }
    if let Some(death) = thesis.signals.iter().find_map(|emission| emission.death) {
        causes.insert(HardCause::PairFire(death));
    }
    if thesis.close_stop_verdict == CloseStopVerdict::Breached {
        causes.insert(HardCause::StructureStop);
    }
    if thesis.scout_unconfirmed {
        causes.insert(HardCause::ScoutUnconfirmed);
    }
    if matches!(input.checkpoint, CheckpointDecision::Exit { .. }) {
        causes.insert(HardCause::CheckpointExit);
    }
    Ok(causes)
}

fn assess_degrade(input: &ManageInput) -> BTreeSet<DegradeCause> {
    let thesis = &input.thesis;
    let pairs = [
        (thesis.anchor_risk_active, DegradeCause::AnchorRisk),
        (thesis.degrade.flow_weakened, DegradeCause::FlowWeakened),
        (
            thesis.degrade.alignment_downgraded,
            DegradeCause::AlignmentDowngraded,
        ),
        (
            thesis.degrade.room_recheck_failed,
            DegradeCause::RoomRecheckFailed,
        ),
        (
            thesis.htf_opposite_confirmed || thesis.htf_latch,
            DegradeCause::HtfOppositeStructure,
        ),
    ];
    pairs
        .into_iter()
        .filter_map(|(present, cause)| present.then_some(cause))
        .collect()
}

fn assess_continuation(input: &ManageInput) -> BTreeSet<ContinuationCause> {
    let continuation = &input.thesis.continuation;
    let pairs = [
        (
            continuation.new_trail_swing.is_some(),
            ContinuationCause::NewTrailSwing,
        ),
        (
            input.target.event == TEvent::Accept,
            ContinuationCause::TargetAccept,
        ),
        (
            input.target.event == TEvent::RetestHold,
            ContinuationCause::RetestHold,
        ),
        (
            continuation.pullback_resume,
            ContinuationCause::PullbackResume,
        ),
    ];
    pairs
        .into_iter()
        .filter_map(|(present, cause)| present.then_some(cause))
        .collect()
}

/// The four MGMT-00 layers of one evaluation.
pub fn assess_thesis_health(
    input: &ManageInput,
    policy: &MgmtPolicy,
) -> Result<ThesisHealthReport, ManageError> {
    Ok(ThesisHealthReport {
        emergency: assess_emergency(input, policy)?,
        hard: assess_hard(input)?,
        degrade: assess_degrade(input),
        continuation: assess_continuation(input),
    })
}
