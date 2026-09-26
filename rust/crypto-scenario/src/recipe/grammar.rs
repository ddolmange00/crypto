//! The SC-CORE / MGMT tables a package is checked against (STRATEGY §5 SC-CORE "하위 변형" and
//! "진입 단계 × 카드", "논지 = 짝 발화"; §6 MGMT-00). A recipe picks events from these sets
//! (possibly fewer — tightening); it cannot add an event the card's table does not qualify.
use crypto_domain::level::LevelEventKind;
use crypto_domain::scenario::{CardKind, CardVariant, EntryStage};
use crypto_domain::trigger::TriggerEventKind;

use super::package::{ConditionTf, Predicate};

/// `(predicate, timeframe)` that qualifies `stage` for `variant` (SC-CORE 진입 단계 × 카드).
/// Empty for SX-C / RB-C (disabled by default, D-31).
pub fn stage_qualifiers(
    variant: CardVariant,
    stage: EntryStage,
) -> &'static [(Predicate, ConditionTf)] {
    use CardVariant as V;
    use ConditionTf as F;
    use Predicate as P;
    use TriggerEventKind as T;
    const SWING: (Predicate, ConditionTf) = (P::Trigger(T::NewSwingConfirmed), F::Stf);
    const REJECTION_CONFIRM: &[(Predicate, ConditionTf)] = &[
        (P::LevelEvent(LevelEventKind::LevelHeld), F::Stf),
        (P::LevelEvent(LevelEventKind::BreakFail), F::Stf),
    ];
    const ACCEPTANCE_CONFIRM: &[(Predicate, ConditionTf)] =
        &[(P::LevelEvent(LevelEventKind::Accept), F::Stf)];
    match (variant, stage) {
        (V::SxC | V::RbC, _) => &[],
        // SB-R / SB-F: 5m R(bar) ∨ 1m SWEEP_RECLAIM.
        (V::SbR | V::SbF, EntryStage::Scout) => &[
            (P::Trigger(T::Reject), F::M5),
            (P::Trigger(T::SweepReclaim), F::M1),
        ],
        // RF-R / RF-F: 5m REJECT mirror ∨ 1m SWEEP_RETURN.
        (V::RfR | V::RfF, EntryStage::Scout) => &[
            (P::Trigger(T::Reject), F::M5),
            (P::Trigger(T::SweepReturn), F::M1),
        ],
        // SB-S / RF-U: BROKEN_PROV 중 5m 되찾기 / 복귀 (PB-CORE RECLAIM).
        (V::SbS | V::RfU, EntryStage::Scout) => &[(P::Trigger(T::Reclaim), F::M5)],
        // RB-R / SX-A: 15m CLOSE_BREAK (+ departure_ok) → retest band resting.
        (V::RbR | V::SxA, EntryStage::Scout) => &[(P::Trigger(T::CloseBreak), F::M15)],
        (V::SbR | V::SbS | V::SbF | V::RfR | V::RfU | V::RfF, EntryStage::Confirmation) => {
            REJECTION_CONFIRM
        }
        (V::RbR | V::SxA, EntryStage::Confirmation) => ACCEPTANCE_CONFIRM,
        (_, EntryStage::Conviction) => &[SWING],
    }
}

/// Level events whose confirmation on the pinned geometry is the card's thesis death (SC-CORE
/// 논지 = 짝 발화 table): SB = 하향 ACCEPT_against ∨ RETEST_REJECT; RB = (ACCEPT 전) sTF HELD ∨
/// BREAK_FAIL, (ACCEPT 후) ACCEPT_against ∨ RETEST_REJECT; SX·RF = 미러.
pub fn pair_fire_predicates(kind: CardKind) -> &'static [Predicate] {
    use LevelEventKind as L;
    use Predicate as P;
    use TriggerEventKind as T;
    match kind {
        CardKind::SB => &[P::LevelEvent(L::Accept), P::Trigger(T::RetestReject)],
        CardKind::RF => &[P::LevelEvent(L::Accept), P::Trigger(T::RetestHold)],
        CardKind::RB => &[
            P::LevelEvent(L::LevelHeld),
            P::LevelEvent(L::BreakFail),
            P::LevelEvent(L::Accept),
            P::Trigger(T::RetestReject),
        ],
        CardKind::SX => &[
            P::LevelEvent(L::LevelHeld),
            P::LevelEvent(L::BreakFail),
            P::LevelEvent(L::Accept),
            P::Trigger(T::RetestHold),
        ],
    }
}

/// MGMT-00 CONTINUATION_PROOF: sTF 새 HL(k_trail) (= NEW_SWING_CONFIRMED) · T ACCEPT · RETEST_HOLD ·
/// PULLBACK_RESUME (RETEST_REJECT is the short mirror of RETEST_HOLD).
pub const CONTINUATION_PROOFS: &[Predicate] = &[
    Predicate::Trigger(TriggerEventKind::NewSwingConfirmed),
    Predicate::LevelEvent(LevelEventKind::Accept),
    Predicate::Trigger(TriggerEventKind::RetestHold),
    Predicate::Trigger(TriggerEventKind::RetestReject),
    Predicate::Trigger(TriggerEventKind::PullbackResume),
];
