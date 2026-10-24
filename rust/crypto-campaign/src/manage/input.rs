//! `manage_decide` input: every fact an R0~R19 row reads (STRATEGY §6 MGMT-00 입력 축 · MGMT-01).
//! Each field names the module that fills it; `manage_decide` only reads data, so every row is a
//! pure function of this struct (ARCHITECTURE §1-3 row "manage_decide … runtime step ⑨").
//!
//! Producers that do not exist yet are named by their ARCHITECTURE §1-3 owner and marked
//! "(not built)"; the runtime assembles the struct at step ⑨.
use std::cmp::Ordering;
use std::collections::BTreeSet;

use crypto_domain::authority::KillMode;
use crypto_domain::campaign::{BuildPhase, TEvent};
use crypto_domain::ids::CampaignId;
use crypto_domain::num::{E8, Px, Qty, Rate, Ts};
use crypto_domain::scenario::{EntryStage, ZoneBand};
use crypto_domain::shadow::ProtectionStatus;
use crypto_domain::symbol::Side;
use crypto_domain::trend::Alignment;
use crypto_domain::trigger::ThesisSignalKind;
use crypto_scenario::cards::policy::AlignmentTable;
use crypto_scenario::thesis::ThesisEmission;

use super::ManageError;
use crate::checkpoint::CheckpointDecision;
use crate::checkpoint::fingerprint::FingerprintGrade;
use crate::promotion::PromoteBlock;
use crate::pyramid::RetestLayerVerdict;
use crate::ratchet::close_stop::CloseStopVerdict;

/// Inventory and resting orders of the campaign.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PositionFacts {
    /// Campaign `build_state` (MGMT-00 빌드 축). Filled by: `crate::accounting` (campaign state).
    pub build: BuildPhase,
    /// Filled inventory after every fill booked up to `decided_at` (> 0: campaigns without a fill
    /// are managed by the card lifecycle, SC-CORE 취소 조건). Filled by: `crate::accounting`.
    pub inventory: Qty,
    /// Average entry price of the inventory. Filled by: `crate::accounting`.
    pub avg_px: Px,
    /// Instrument tick and step (`InstrumentSpec` in force). Filled by: runtime instrument history.
    pub tick: Px,
    pub step: Qty,
    /// A BUILD stage or PYRAMID order rests unfilled. Filled by: `crate::reservation` /
    /// crypto-shadow order book.
    pub resting_increase: bool,
    /// Unfilled quantity of the resting TACTICAL (reduce-only) order, `≤ inventory`. Filled by:
    /// crypto-shadow order book.
    pub tactical_resting_qty: Qty,
    /// A BUILD layer filled in this evaluation (MGMT-02 "첫 체결" row). Filled by: crypto-shadow
    /// fills via `crate::accounting`.
    pub layer_filled: bool,
}

/// R0: ledger / inventory consistency.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum AccountingStatus {
    Consistent,
    /// 원장·재고 불일치, 정합 대기. Filled by: `crate::accounting` reconcile (§9 EXEC-05).
    Reconciling,
}

/// Protection facts for R2 · R4 · R6 · R13 (MGMT-05).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProtectionFacts {
    /// `ProtectionState.status`; PENDING also while `crate::protection_debt` holds open debt.
    /// Filled by: crypto-shadow protection acks + `crate::protection_debt`.
    pub status: ProtectionStatus,
    /// Start of the current PENDING/DEGRADED stretch (`ProtectionDebt::since`); required when the
    /// status is not PROTECTED. Filled by: `crate::protection_debt`.
    pub unprotected_since: Option<Ts>,
    /// The E_rt resident stop filled at step ③ (R2). Filled by: `crypto-shadow::protection` (not
    /// built, PLAN I31 C80-03).
    pub realtime_stop_filled: bool,
    /// Current `S_close` price (none before the first structural ratchet); candidates are emitted
    /// only when they tighten it. Filled by: `ProtectionState.close_stop` (`crate::ratchet`).
    pub close_stop: Option<Px>,
    /// Pinned ε of the entry episode (`EpisodeGeom.eps`, swing ratchet `저점 − ε`). Filled by:
    /// campaign pin (card `pinned_geometry`).
    pub pinned_eps: Px,
}

/// R3: liquidation buffer (§8 RISK-05).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MarginFacts {
    /// 청산 버퍼 위반. Filled by: `crate::feasibility` re-check at mark.
    pub buffer_violated: bool,
    /// Reduce quantity that restores feasibility; `None` = infeasible by reducing (→ EXIT).
    /// Filled by: `crate::feasibility`.
    pub feasible_reduce_qty: Option<Qty>,
}

/// MGMT-00 THESIS_DEGRADE facts other than anchor RISK and the higher-TF structure.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct DegradeFacts {
    /// flow·OI·펀딩 약화 (RF3/RF4/RF6 CONFLICTING for the side). Filled by: crypto-scenario
    /// `evidence` providers.
    pub flow_weakened: bool,
    /// 정렬 강등 (current sTF alignment below the management alignment). Filled by:
    /// crypto-map `alignment`.
    pub alignment_downgraded: bool,
    /// room 재검사 실패. Filled by: crypto-scenario `room_gate` re-run.
    pub room_recheck_failed: bool,
}

/// MGMT-00 CONTINUATION_PROOF facts.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct ContinuationFacts {
    /// sTF swing (HL long / LH short) confirmed with `mgmt.k_trail` in this evaluation (R13,
    /// `NEW_SWING_CONFIRMED`). Filled by: crypto-scenario trigger grammar.
    pub new_trail_swing: Option<Px>,
    /// Latest confirmed k_trail swing on the favourable side of the average (rule C `S_cand`,
    /// BREAK_FAIL trail). Filled by: crypto-scenario trigger grammar / `crate::ratchet`.
    pub latest_trail_swing: Option<Px>,
    /// `PULLBACK_RESUME` confirmed in this evaluation (R15). Filled by: crypto-scenario trigger
    /// grammar.
    pub pullback_resume: bool,
}

/// Thesis facts (MGMT-00 HARD_INVALIDATION · THESIS_DEGRADE · CONTINUATION_PROOF).
#[derive(Debug, Clone, PartialEq)]
pub struct ThesisFacts {
    /// Pinned-geometry thesis signals of this evaluation, each with its pinned LevelEvent and the
    /// `THESIS{…}` detail of a pair fire (R5 · R9). Filled by:
    /// `crypto_scenario::thesis::apply_thesis_bar` → `ThesisStep::signals`. (`ThesisStep::checkpoint`,
    /// BREAK_VOID on the pinned level, is not read here: it enters `checkpoint` below through
    /// `CheckpointFacts::break_void`, L13 · T55.)
    pub signals: Vec<ThesisEmission>,
    /// Anchor RISK standing after this evaluation's thesis step (RISK seen, no RISK_CLEARED / pair
    /// fire yet). Filled by: `PinnedThesis::risk_active` returned by `apply_thesis_bar`.
    pub anchor_risk_active: bool,
    /// R6 reading of this evaluation's confirmed bar against `S_close`. Filled by:
    /// `crate::ratchet::close_stop::evaluate_close_stop`.
    pub close_stop_verdict: CloseStopVerdict,
    /// `TTL ∧ ¬TRIGGERED ∧ 재고 있음` at this sTF close (R8). Filled by: crypto-scenario `ttl`.
    pub scout_unconfirmed: bool,
    /// Higher-TF `opposite_structure_confirmed` (1H card = 4H, 4H card = D1) with the zone
    /// intact, in this evaluation (R7, STATE-02). Filled by: crypto-map `trend`.
    pub htf_opposite_confirmed: bool,
    /// Campaign R7 latch (`Campaign.htf_reversal_latch`). Filled by: campaign state.
    pub htf_latch: bool,
    pub degrade: DegradeFacts,
    pub continuation: ContinuationFacts,
}

/// R10 increase blockers other than kill (MGMT-01 R10 · MGMT-05 · MGMT-07 · §3 OBS-07).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct GateFacts {
    /// Missing/invalid pinned management consumer; R10 UNKNOWN_UNSUPPORTED, protection continues.
    pub package_unavailable: bool,
    /// `package_unavailable` only because the required axes have not seen the first card-sTF
    /// close after the fill: R10 `AWAITING_OBSERVATION` instead (M-3). Filled by: runtime.
    pub package_awaiting: bool,
    /// Validated package soft/add or hard/emergency axes may only restrict increases.
    pub package_add_blocked: bool,
    /// DATA_GAP (capability MISSING for the symbol). Filled by: runtime capability mask.
    pub data_gap: bool,
    /// `MARK_UNAVAILABLE` (MGMT-05 four mark sources missing). Filled by: crypto-shadow mark chain.
    pub mark_unavailable: bool,
    /// Scheduled macro window (MGMT-07, D-30). Filled by: `crate::checkpoint` event window.
    pub event_window: bool,
    /// Storage watermark W4 (§3 OBS-07). Filled by: crypto-store maintenance census.
    pub storage_w4: bool,
}

/// Management target T facts (MGMT-02).
#[derive(Debug, Clone, PartialEq)]
pub struct TargetFacts {
    /// T event of this evaluation on T (T1, T_k after extension). `NEAR_REJECT` is set by the
    /// producer with [`crate::manage::evaluate_near_reject`]. Filled by: crypto-map LSM events on
    /// the management card's view.
    pub event: TEvent,
    /// Management runner alignment (entry alignment; WITH after PROMOTE). The R7 latch overrides
    /// it with the AGAINST column. Filled by: current management scenario revision.
    pub alignment: Alignment,
    /// `mgmt.runner_fraction` table (MGMT-02 열 머리, MGMT-04; 절제 ⑤ ⑬), each in `[0, 1]`:
    /// TACTICAL = `1 − runner_fraction[column]`. Filled by: the campaign's pinned
    /// `crypto_scenario::cards::ScenarioPolicy::runner_fraction` (the single declaration).
    pub runner_fraction: AlignmentTable<Rate>,
    /// D-95 R unit `|avg − card E|` (the campaign's per-unit distance to its emergency line).
    /// Filled by: runtime from the campaign's average and card `emergency_px`. `None` = no TP1
    /// cap (tests and arms without D-95).
    pub r_unit_px: Option<Px>,
    /// T zone on the sTF view. Filled by: management card target view.
    pub zone: ZoneBand,
    /// ε of the T view (`T.lo − ε`). Filled by: management card target view geometry.
    pub eps: Px,
    /// `A_pin` of the campaign (statistic). Filled by: campaign pin.
    pub a_pin_f64: f64,
    /// Other zones accepted by the same bar (MGMT-02 한 봉 다중 관통). Filled by: runtime — the
    /// next blocking views ACCEPTED at the same close and left by it (crypto-map LSM events).
    pub also_accepted: Vec<ZoneBand>,
    /// Confirmed sTF bar of this evaluation (near-reject sell floor). Filled by: crypto-data.
    pub stf_bar: Option<StfBar>,
    /// Best opposite quote for a post-only sell (long: best ask; short: best bid); `None` = BOOK
    /// missing (fixed price). Filled by: crypto-data book.
    pub best_opposite: Option<Px>,
    /// Quantity the resting TACTICAL filled with this TOUCH. Filled by: crypto-shadow fills.
    pub tactical_filled_qty: Qty,
    /// Round-trip cost per unit `c_rt` in price (rule C `평단 + c_rt`). Filled by: crypto-scenario
    /// `risk_geometry` cost terms.
    pub round_trip_cost_px: Px,
    /// The filled PYRAMID ① layer on the retest bar after ACCEPT; `None` = no such layer.
    pub pyramid_retest: Option<RetestLayer>,
    /// `event` is the APPROACH the runtime reads for a MGMT-04 BLUE_SKY virtual target (no LSM
    /// track): it rests the TACTICAL and nothing else — R11 keeps the resting increases a real T
    /// event recalls (it comes the minute after the ACCEPT that posted the PYRAMID ① layer;
    /// 2026-10-14 L-3). Filled by: runtime.
    pub synthetic_approach: bool,
}

/// Confirmed sTF bar prices.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StfBar {
    pub high: Px,
    pub low: Px,
    pub close: Px,
}

/// A filled PYRAMID ① layer at the retest bar after ACCEPT (MGMT-02, MGMT-03 3-①).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RetestLayer {
    /// Filled by: `crate::pyramid::evaluate_retest_layer`.
    pub verdict: RetestLayerVerdict,
    /// Filled quantity of the layer (the `PYRAMID_RETEST_FAIL` exit size). Filled by:
    /// `crate::accounting`.
    pub layer_qty: Qty,
}

/// Increase / advance facts (R14~R17).
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct AdvanceFacts {
    /// MGMT-06 PROMOTE verdict: every failed condition (`Some(empty)` = eligible; `None` = not
    /// evaluated this step = no PROMOTE). Filled by: `crate::promotion::evaluate_promotion` (runner
    /// > 0, entry NEUTRAL, not already promoted, never AGAINST, T1 ACCEPT + WITH now, no R7 latch).
    pub promotion: Option<BTreeSet<PromoteBlock>>,
    /// PYRAMID ① (T ACCEPT path) eligible. Filled by: `crate::pyramid` `pyramid_check`.
    pub pyramid_accept_eligible: bool,
    /// PYRAMID ② (PULLBACK_RESUME path) eligible. Filled by: `crate::pyramid` `pyramid_check`.
    pub pyramid_pullback_eligible: bool,
    /// Next BUILD stage qualified (§5 E-1). Filled by: crypto-scenario card stage qualification.
    pub build_stage: Option<EntryStage>,
    /// New blocking view between the entry band and T (R17). Filled by: crypto-map views.
    pub new_blocking_inside: bool,
}

/// Every fact of one evaluation (MGMT-00 입력 축).
#[derive(Debug, Clone, PartialEq)]
pub struct ManageInput {
    /// Evaluated owner-bound package filters; never controls protection or reductions.
    pub permissions: crypto_scenario::bundle::management::ManagementPermissions,
    pub campaign_id: CampaignId,
    pub side: Side,
    /// Decision instant (MGMT-07 네 개의 시간 `decision_at`). Filled by: runtime step clock.
    pub decided_at: Ts,
    pub position: PositionFacts,
    pub accounting: AccountingStatus,
    /// Authority mode (§8 RISK-06). Filled by: runtime `AuthorityState` / `crate::checkpoint`.
    pub kill: KillMode,
    pub protection: ProtectionFacts,
    pub margin: MarginFacts,
    pub thesis: ThesisFacts,
    pub gates: GateFacts,
    /// Filled by: `crate::checkpoint::fingerprint::evaluate_fingerprint_grade`.
    pub fingerprint: FingerprintGrade,
    pub target: TargetFacts,
    /// R12 verdict. Filled by: `crate::checkpoint::evaluate_checkpoint` (`checkpoint_decide`).
    pub checkpoint: CheckpointDecision,
    pub advance: AdvanceFacts,
}

impl ManageInput {
    /// Contract checks on the facts (a violation is a producer bug, never a trading state).
    pub fn validate(&self) -> Result<(), ManageError> {
        let position = &self.position;
        let invalid = |rule: &'static str| Err(ManageError::Input { rule });
        if position.inventory.0 <= 0 {
            return invalid("inventory > 0 (no-fill campaigns follow the card lifecycle)");
        }
        if position.tick.0 <= 0 || position.step.0 <= 0 || position.avg_px.0 <= 0 {
            return invalid("tick, step and avg_px > 0");
        }
        if position.tactical_resting_qty.0 < 0 || position.tactical_resting_qty > position.inventory
        {
            return invalid("0 <= tactical resting qty <= inventory (reduce-only)");
        }
        if self.target.zone.lo > self.target.zone.hi || self.target.eps.0 < 0 {
            return invalid("T zone lo <= hi and eps >= 0");
        }
        let runner = self.target.runner_fraction;
        if ![runner.with, runner.neutral, runner.against]
            .iter()
            .all(|rate| (0..=E8).contains(&rate.0))
        {
            return invalid("runner fractions in [0, 1]");
        }
        let a = self.target.a_pin_f64;
        if !a.is_finite() || a.total_cmp(&0.0) != Ordering::Greater {
            return invalid("A_pin finite and > 0");
        }
        self.validate_protection()?;
        self.validate_thesis()
    }

    fn validate_protection(&self) -> Result<(), ManageError> {
        let protection = &self.protection;
        let since_ok = match (protection.status, protection.unprotected_since) {
            (ProtectionStatus::Protected, _) => true,
            (_, Some(since)) => since <= self.decided_at,
            (_, None) => false,
        };
        if !since_ok {
            return Err(ManageError::Input {
                rule: "PENDING/DEGRADED protection carries its start <= decided_at (R4)",
            });
        }
        if protection.pinned_eps.0 < 0 {
            return Err(ManageError::Input {
                rule: "pinned eps >= 0",
            });
        }
        Ok(())
    }

    fn validate_thesis(&self) -> Result<(), ManageError> {
        let thesis = &self.thesis;
        let consistent = thesis.signals.iter().all(|emission| {
            let signal = &emission.signal;
            let pair_fire = signal.kind == ThesisSignalKind::PairFired;
            signal.campaign_id == self.campaign_id
                && signal.level_event == emission.event.idempotency_key()
                && emission.death.is_some() == pair_fire
        });
        if consistent {
            Ok(())
        } else {
            Err(ManageError::Input {
                rule: "thesis emissions are this campaign's, keyed by their LevelEvent, with a death                        iff a pair fire",
            })
        }
    }
}
