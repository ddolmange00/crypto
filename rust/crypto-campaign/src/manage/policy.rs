//! Management policy (STRATEGY §12 PARAM-00 `mgmt.*` rows read by MGMT-01 · MGMT-02 · MGMT-04,
//! `prot.unverified_alert`; D-38 · 절제 ⑦ ⑫ ⑮ ⑰). `mgmt.runner_fraction` (절제 ⑤ ⑬) is declared
//! once, in `crypto_scenario::cards::ScenarioPolicy` (the card's target plan reads it at creation
//! and scenario cannot depend on campaign); management receives the campaign's pinned table as
//! `TargetFacts::runner_fraction`. Every value is `# unverified initial`; the
//! source of each value is the §12 "근거" column (or the canon row) quoted on the field. The runtime
//! loads the values from `config/v3` (config_hash, ablation arms are config variants of this
//! struct); kernel code never hard-codes a threshold outside it.
use crypto_domain::num::{Dur, E8, Rate};
use crypto_scenario::cards::policy::AlignmentTable;

use super::ManageError;

/// `Rate` of `units` hundredths (`0.25` = `hundredths(25)`).
const fn hundredths(units: i64) -> Rate {
    Rate(units * 1_000_000)
}

/// `mgmt.near_reject` (MGMT-02 T1_NEAR_REJECT; 절제 ⑫ = off).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NearRejectPolicy {
    /// 켬 `# unverified initial` (v3.1 설계 edge안). The master switch (ablation ⑫ = off).
    pub enabled: bool,
    /// Per alignment column while [`Self::enabled`] (D-92, engine v64, `# unverified initial`):
    /// WITH off → the trend runner is not cut before T1 (no measurement of this exit's realized R
    /// exists; PRINCIPLES §2-1 "근거 없는 조기 익절" out of the default); NEUTRAL · AGAINST on —
    /// reactive trades guarding a rejection bar at T1 (Osler 2003 *J. Finance*, take-profit orders
    /// cluster at S/R). All on = the ≤ v63 arm ([`MgmtPolicy::before_v64`]).
    pub by_alignment: AlignmentTable<bool>,
    /// CLV ≤ 0.3 `# unverified initial` (v3.1 설계 edge안).
    pub clv_max: Rate,
    /// Sell floor `c − 0.25·A_pin` `# unverified initial` (v3.1 설계 edge안).
    pub floor_a: Rate,
    /// Arm distance `T까지 ≤ n_arm·A_pin` with n_arm 1.5 `# unverified initial` (= §12
    /// `lsm.n_arm`, ENTRY-13; MGMT-02 reuses the LSM arm multiple — keep the two equal).
    pub arm_a: Rate,
}

/// Runner share realized on a T BREAK_FAIL (MGMT-02 BREAK_FAIL row).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BreakFailRealize {
    /// WITH "러너 절반 실현" = 0.5 `# unverified initial` (MGMT-02 cell; no §12 row).
    pub with: Rate,
    /// NEUTRAL "러너 전량 실현" = 1.0 `# unverified initial` (MGMT-02 cell; no §12 row).
    pub neutral: Rate,
}

/// What R7 does on a higher-TF opposite structure CONFIRMED with the zone intact.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HtfReversalAction {
    /// Policy path (D-38, T133): THESIS_DEGRADE latch, no exit.
    Degrade,
    /// Ablation arm ⑰ only: EXIT with the `HTF_REVERSAL` exit reason.
    Exit,
}

/// `mgmt.runner_rule` (MGMT-02 REJECT row; D-25; 절제 ⑦). The lower-TF trail alternative of ⑦
/// needs lower-TF swings (D-14 conflict, arm only) and is not modelled here.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RunnerRule {
    /// 규칙 C (D-25 기본): keep iff `직전 k_trail HL − ε ≥ 평단 + c_rt`, `S := max(S, S_cand)`.
    C,
    /// ⑦ A 원안: keep with `S := max(S, 직전 HL − ε)`; no HL → runner EXIT.
    A,
    /// ⑦ B 사건형 BE: keep with `S := max(S, 평단 + c_rt)`.
    B,
}

/// Timeframe of the R13 ratchet swings once T was reached (hypothesis row 102,
/// `mgmt.runner_trail_tf`; registered 2026-09-30 before any result of it). `Stf` = canon D-2 ·
/// D-14 (the scenario-TF k_trail swing is the only ratchet ruler). `M15` = after the management
/// target was reached (TACTICAL realized or T touched), 15m k_trail swings on the favourable side
/// of the average also feed R13 (the same no-retreat ratchet, `S_close` then `E_rt = S_close −
/// emergency_m·A_pin`): it tests the runner giveback of session_20260930_entry_diag (stop-moved
/// EMERGENCY exits MFE 3.3R → exit 0.7R).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RunnerTrailTf {
    Stf,
    M15,
}

/// Management numbers of MGMT-01 · MGMT-02 · MGMT-04.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MgmtPolicy {
    /// `mgmt.tp_offset` +0.10 × A_pin into T (TACTICAL resting at `T_near + 0.10·A_pin`)
    /// `# unverified initial` (D-26; 절제 ⑮ −0.10 arm = negative value). Signed: positive = inside
    /// T, negative = before T.
    pub tp_offset_a: Rate,
    /// ⑮ `+0.25·폭` arm: TACTICAL at `T_near + w·(T.hi − T.lo)` instead of the A_pin offset.
    /// `None` = the A_pin offset (§12 기본).
    pub tp_offset_width: Option<Rate>,
    /// `mgmt.runner_rule` C `# unverified initial` (D-25; 절제 ⑦).
    pub runner_rule: RunnerRule,
    pub near_reject: NearRejectPolicy,
    pub break_fail_realize: BreakFailRealize,
    /// R4 re-arm window: protection PENDING/DEGRADED < 5 min re-arms, ≥ 5 min exits
    /// `# unverified initial` (§12 `prot.unverified_alert` 5 분, SAF-06; MGMT-00 EMERGENCY_FAIL).
    pub protection_rearm_window: Dur,
    /// `HtfReversalAction::Degrade` (D-38 계약; ⑰ = `Exit`).
    pub htf_reversal: HtfReversalAction,
    /// `mgmt.runner_trail_tf` ([`RunnerTrailTf`]; read by the kernel's R13 swing facts).
    pub runner_trail_tf: RunnerTrailTf,
    /// D-95 `mgmt.tp1_cap_r` 1.5 `# unverified initial`: the TACTICAL rests no farther than
    /// `avg ± tp1_cap_r·R` (R = |avg − card E|) when the planned T1 is farther. `None` = T1 only
    /// (≤ v63 arms).
    pub tp1_cap_r: Option<Rate>,
    /// D-95 `mgmt.tp1_share` 0.5: TACTICAL share of WITH and NEUTRAL campaigns (runner =
    /// `1 − share`; AGAINST keeps its T1-in-full column). `None` = the card's `runner_fraction`.
    pub tp1_share: Option<Rate>,
    /// D-95 `mgmt.profit_lock_step_r` 1.0 `# unverified initial`: once the TACTICAL filled, E_rt
    /// goes to break-even (avg ± c_rt) and then one step of this many R for each further step of
    /// favourable excursion beyond the TP1 price. `None` = no profit lock (D-62 ③ arms).
    pub profit_lock_step_r: Option<Rate>,
}

impl MgmtPolicy {
    /// The §12 initial values.
    pub const fn v3_initial() -> Self {
        Self {
            tp_offset_a: hundredths(10),
            tp_offset_width: None,
            runner_rule: RunnerRule::C,
            near_reject: NearRejectPolicy {
                enabled: true,
                by_alignment: AlignmentTable {
                    with: false,
                    neutral: true,
                    against: true,
                },
                clv_max: hundredths(30),
                floor_a: hundredths(25),
                arm_a: hundredths(150),
            },
            break_fail_realize: BreakFailRealize {
                with: hundredths(50),
                neutral: hundredths(100),
            },
            protection_rearm_window: Dur(5 * Dur::MINUTE.0),
            htf_reversal: HtfReversalAction::Degrade,
            runner_trail_tf: RunnerTrailTf::Stf,
            // D-95 (정민님 2026-10-21): TP1 = min(T1, 1.5R), half, then break-even and 1R steps.
            tp1_cap_r: Some(hundredths(150)),
            tp1_share: Some(hundredths(50)),
            profit_lock_step_r: Some(hundredths(100)),
        }
    }

    /// The ≤ v63 arm: T1 near-reject early take-profit in every alignment column (D-92 off).
    pub const fn before_v64() -> Self {
        let mut policy = Self::v3_initial();
        policy.near_reject.by_alignment = AlignmentTable {
            with: true,
            neutral: true,
            against: true,
        };
        policy.tp1_cap_r = None;
        policy.tp1_share = None;
        policy.profit_lock_step_r = None;
        policy
    }

    /// Fractions in `[0, 1]`, distances `≥ 0`, arm and window `> 0` (NUMERIC 경계).
    pub fn validate(&self) -> Result<(), ManageError> {
        let unit = |rate: Rate| (0..=E8).contains(&rate.0);
        let fractions = [
            self.near_reject.clv_max,
            self.break_fail_realize.with,
            self.break_fail_realize.neutral,
        ];
        let ok = fractions.into_iter().all(unit)
            && self.break_fail_realize.with.0 > 0
            && self.break_fail_realize.neutral.0 > 0
            && self.near_reject.floor_a.0 >= 0
            && self.near_reject.arm_a.0 > 0
            && self.protection_rearm_window.0 > 0
            && self
                .tp_offset_width
                .is_none_or(|width| width.0 > 0 && width.0 <= E8)
            && self.tp1_cap_r.is_none_or(|r| r.0 > 0)
            && self.tp1_share.is_none_or(|share| share.0 > 0 && share.0 <= E8)
            && self.profit_lock_step_r.is_none_or(|r| r.0 > 0);
        if ok { Ok(()) } else { Err(ManageError::Policy) }
    }
}
