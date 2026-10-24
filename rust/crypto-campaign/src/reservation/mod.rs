//! BUILD reservations, PYRAMID limits and the no-carry-over rule (PLAN I29 C60-06; STRATEGY §6
//! MGMT-03 · §8 RISK-00 1 · 4 · §5 SC-CORE 「진입 단계 × 카드」 · 「사이징」; D-18; T08 T16 T37
//! T40 T83). No IO.
//!
//! One [`CampaignBudget`] per campaign holds the fixed plan risk `R0_plan` and the risk actually
//! filled. BUILD: each planned stage owns `R0_plan × s_stage`; the budget is reserved when that
//! stage's `CapitalRequest` is granted ([`CampaignBudget::reserve_stage`]) and whatever stays
//! unfilled is dropped when the stage completes, is SKIPPED, expires, is cancelled or killed
//! ([`CampaignBudget::release`]) — never carried to a later stage or to PYRAMID (RISK-00 1, T83).
//! PYRAMID: eligibility and the per-layer / campaign limits of MGMT-03 · RISK-00 4 are
//! [`CampaignBudget::reserve_pyramid`] (module [`pyramid_limit`]).
//!
//! Inputs computed elsewhere, passed in as values: `u(P)` per unit (`crypto-campaign::sizing`,
//! RISK-00 1 — here only `q × u` is formed), the campaign emergency loss after an add (the MGMT-03
//! campaign line; C70-04 `pyramid`), the leg cost estimate, and the PYRAMID facts (scenario room
//! gate, map maturity, protection state, authority).
//!
//! `R_filled` vs PYRAMID risk (coordinator decision 2026-09-26, SC-CORE 「사이징」 "R_filled = Σ_체결
//! q_i · u_i ≤ R0_plan // PYRAMID 한도의 기준" and "PYRAMID 뒤에도 캠페인 합산 비상선 손실 ≤ R0_plan"
//! (MGMT-03, I7)): [`CampaignBudget::r_filled`] is the BUILD-filled risk only and never exceeds
//! `R0_plan` (a BUILD fill that would push it over is refused as `FilledOverPlan`, state unchanged;
//! the excess path is T46 `PROTECTION_SLIPPAGE_EXCESS`, C60-08). PYRAMID layer risk is kept apart
//! ([`CampaignBudget::pyramid_risk`], [`CampaignBudget::pyramid_risk_total`]). The layer cap is
//! `add_risk_r × base × decay^(n−1)` — one base for both layers, as the canon's "1차 ≤
//! 0.5·R_filled, 2차 ≤ 0.25·R_filled"; engine v64 (D-91) reads the base as `R0_plan` instead of
//! `R_filled` ([`PyramidRiskBase`]) — and the post-add gate is the E_rt-based campaign emergency
//! loss ≤ `R0_plan`, not a sum of fill-time `q × u`.
//!
//! Decisions (canon silent):
//! - A stage the card did not plan has no budget (SECONDARY without SCOUT; a B/C zone with no real
//!   map anchor, T08): reserving it is refused, and its share is not redistributed (RISK-00 1
//!   "미사용 40%는 재배분하지 않는다").
//! - A stage is reserved at most once; after its release it stays closed (SC-CORE "SCOUT 무장은
//!   (card_id, episode_id)당 1회"; a new episode is a new card and a new campaign budget).
//! - D-53 SCOUT ladder ([`CampaignBudget::reserve_stage_leg`]): a laddered stage is reserved once
//!   per leg — leg 1 (index 0) opens it exactly like a one-leg stage, deeper legs only join an open
//!   leg-1 grant, each `(stage, leg)` at most once. Leg `i` is capped at `floor(stage budget ×
//!   w_i)` and the legs together at the stage budget, so the loss at E of all legs ≤ `R0_plan ×
//!   s_stage`; an unreserved or unfilled leg share is dropped, never carried (T83). The stage stays
//!   `Reserved(first open leg)` while any leg is open and closes with the reason of the last leg
//!   released. [`LadderSlot::SINGLE`] (`reserve_stage`) is the one-leg rule unchanged.
//! - A carry-over attempt is refused on either axis: a `stage_fraction` other than the planned
//!   share, or a granted risk `q × u` above `R0_plan × s_stage` (plus the D-57 carry below).
//! - D-57 ① SCOUT carry (T83 amended, the one carry the canon allows): a SCOUT grant the caller
//!   marks as cancelled by TRIGGERED or as expired by its time box (D-2 ⓐ, 2026-10-14)
//!   ([`CampaignBudget::mark_scout_carry`]) adds, at its release,
//!   the unfilled part of `floor(floor(R0_plan × s_SCOUT) × w_leg)` (one-leg SCOUT: `w = 1`) to the
//!   CONFIRMATION budget, once, only while CONFIRMATION is still `Open`; it never reaches
//!   CONVICTION or PYRAMID. A partially filled leg carries its unfilled remainder, `floor(leg share
//!   × (1 − filled_qty / leg_qty))` (lead decision 2026-10-13); a leg dropped at sizing was never
//!   granted and carries nothing. The campaign line `R_filled + outstanding + risk ≤ R0_plan` is unchanged, so
//!   the carry can never raise the campaign above `R0_plan`. Marks and carries are snapshot fields.
//! - The first PYRAMID reservation ends BUILD: stages never requested become `Forgone` (their
//!   budget is not carried over either). An add counts toward `max_adds` once it fills anything;
//!   the continuation event is consumed when the add is reserved (MGMT-03 "독립 continuation
//!   사건 1회당 1회").
//! - Campaign cost budget (T40, `campaign.cost_budget_r` κ): a new leg is refused when the costs
//!   already paid plus the leg's own cost estimate exceed `κ × R0_plan`.
//! - Rounding: every budget and cap `R0_plan × rate` rounds down (a limit never grows by
//!   rounding).
mod build;
pub mod pyramid_limit;
mod settlement;
mod snapshot;
pub use settlement::ReleasedReservationSource;
pub use snapshot::{
    CampaignBudgetSnapshot, ReservationPolicySnapshot, ReservationSettlementSnapshot,
    StageStatusSnapshot,
};

use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::CapitalRequest;
use crypto_domain::ids::{CampaignId, Digest32, LayerId, ReservationId};
use crypto_domain::num::{E8, Money, NumError, Px, Qty, Rate, Rounding};
use crypto_domain::scenario::EntryStage;
use crypto_scenario::cards::MAX_SCOUT_LEGS;

use crate::policy::StageSplit;

pub use pyramid_limit::{ContinuationKey, PyramidBlock, PyramidFacts, PyramidLeg};
use settlement::ReservationSettlement;

/// The base of the PYRAMID layer cap `add_risk_r × base × decay^(n−1)` (MGMT-03 · RISK-00 4).
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum PyramidRiskBase {
    /// Engine ≤ v63 (canon "1차 ≤ 0.5·R_filled"): the BUILD-filled risk. With the measured
    /// first-fill risk / R0 median 0.28 (v60 replay, D-77) the first layer was ≈ 0.14 · R0.
    RFilled,
    /// D-91 (engine v64, `# unverified initial`): the campaign's fixed `R0_plan` — Turtle units of
    /// one size per ½N (Faith 2007), adds only to a winner (Lefèvre 1923), trend profit from a few
    /// outliers (Clenow 2013); kept more conservative (decay 0.5, at most 2). The post-add campaign
    /// line `campaign emergency loss ≤ R0_plan` at the ratcheted `E_rt` is unchanged, so a layer
    /// can only carry what the ratchet already moved into profit.
    R0Plan,
}

/// Reservation and PYRAMID parameters (STRATEGY §12 PARAM-00; all `# unverified initial`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ReservationPolicy {
    /// `card.stage_split` (s_stage) SCOUT 0.40 / CONFIRMATION 0.35 / CONVICTION 0.25
    /// `# unverified initial` (구 PARAM-00, BT01 시드; 절제 ③). The single declaration of the key
    /// (type `crate::policy::StageSplit`); a zero share = the stage is not planned.
    pub stage_split: StageSplit,
    /// `mgmt.add_risk_r`: first PYRAMID layer risk ≤ 0.5 × [`Self::add_risk_base`]
    /// (`# unverified initial`, PARAM-00 · RISK-00 4 · MGMT-03).
    pub add_risk_r: Rate,
    /// `mgmt.add_risk_base` ([`PyramidRiskBase`]; D-91 engine v64 `R0Plan`, v63 arm `RFilled`).
    pub add_risk_base: PyramidRiskBase,
    /// Decay per further layer, `0.5^(n−1)` (`# unverified initial`, PARAM-00 `mgmt.add_risk_r`
    /// "0.5(감쇠 0.5)" · RISK-00 4).
    pub add_risk_decay: Rate,
    /// `mgmt.max_adds`: 2 (`# unverified initial`, PARAM-00 · MGMT-03 "n < 2").
    pub max_adds: u8,
    /// `campaign.cost_budget_r` κ: 0.25 × R0_plan (`# unverified initial`, PARAM-00 · MGMT-07 · T40).
    pub cost_budget_r: Rate,
}

impl ReservationPolicy {
    /// Engine v64 values (D-91: PYRAMID cap base `R0_plan`).
    pub const INITIAL: ReservationPolicy = ReservationPolicy {
        stage_split: StageSplit {
            scout: Rate(40_000_000),
            confirmation: Rate(35_000_000),
            conviction: Rate(25_000_000),
        },
        add_risk_r: Rate(50_000_000),
        add_risk_base: PyramidRiskBase::R0Plan,
        add_risk_decay: Rate(50_000_000),
        max_adds: 2,
        cost_budget_r: Rate(25_000_000),
    };

    /// The engine v58..v63 arm: PYRAMID cap base `R_filled` (D-91 off).
    pub const BEFORE_V64: ReservationPolicy = ReservationPolicy {
        add_risk_base: PyramidRiskBase::RFilled,
        ..Self::INITIAL
    };

    pub fn stage_share(&self, stage: EntryStage) -> Rate {
        self.stage_split.get(stage)
    }

    /// Shares are ≥ 0, at least one > 0, and split exactly one `R0_plan` (a zero share = the stage
    /// is not planned, T08; 절제 ③ single entry); the PYRAMID rates lie in (0, 1].
    pub fn validate(&self) -> Result<(), ReservationError> {
        let shares = [
            EntryStage::Scout,
            EntryStage::Confirmation,
            EntryStage::Conviction,
        ]
        .map(|stage| self.stage_share(stage));
        let unit = |rate: Rate| rate.0 > 0 && rate.0 <= E8;
        if !shares.iter().all(|share| share.0 >= 0) || !shares.iter().any(|share| share.0 > 0) {
            return Err(ReservationError::InvalidPolicy(
                "stage shares >= 0, at least one > 0",
            ));
        }
        if shares.iter().map(|share| i128::from(share.0)).sum::<i128>() != i128::from(E8) {
            return Err(ReservationError::InvalidPolicy("stage shares sum to 1"));
        }
        if !(unit(self.add_risk_r) && unit(self.add_risk_decay)) {
            return Err(ReservationError::InvalidPolicy(
                "0 < add_risk_r, add_risk_decay <= 1",
            ));
        }
        if self.cost_budget_r.0 <= 0 {
            return Err(ReservationError::InvalidPolicy("cost_budget_r > 0"));
        }
        Ok(())
    }
}

/// Why a reservation ended; the unfilled remainder is dropped in every case.
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, serde::Serialize, serde::Deserialize,
)]
pub enum ReleaseReason {
    /// Filled as far as it will (time box over after fills, or fully filled).
    Completed,
    /// The stage re-check at the actual limit price failed (SC-CORE, T67).
    Skipped,
    /// Time box or card TTL elapsed.
    Expired,
    /// Cancelled (card RISK, pair triggered, event window, mark through E, …).
    Cancelled,
    /// KILL_ENTRIES / KILL_FLATTEN cancels every risk-increasing order (RISK-00 5, T43).
    Killed,
}

/// Where a planned BUILD stage stands.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StageStatus {
    /// Not requested yet.
    Open,
    Reserved(ReservationId),
    Closed(ReleaseReason),
    /// Never requested and BUILD ended with the first PYRAMID.
    Forgone,
}

/// One open reservation (a BUILD stage or a PYRAMID layer).
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Reservation {
    pub reservation_id: ReservationId,
    pub layer_id: LayerId,
    pub kind: LayerKind,
    /// `q × u` granted (PYRAMID: plus the funding estimate).
    pub reserved_risk: Money,
    pub filled_qty: Qty,
    pub filled_risk: Money,
}

impl Reservation {
    /// Reserved risk not yet filled (never negative).
    pub fn unfilled_risk(&self) -> Result<Money, NumError> {
        let rest = self.reserved_risk.checked_sub(self.filled_risk)?;
        Ok(rest.max(Money(0)))
    }
}

/// A closed reservation; `unfilled_risk` is dropped, not carried over.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Released {
    pub reservation: Reservation,
    pub reason: ReleaseReason,
    pub unfilled_risk: Money,
}

/// D-53 SCOUT ladder slot of a BUILD grant: the leg index (0 = leg 1, the SCOUT price) and its
/// share of the stage budget (`card.scout_ladder`, `crypto_scenario::cards::ScoutLadder`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LadderSlot {
    pub index: u8,
    pub weight: Rate,
}

impl LadderSlot {
    /// A one-leg stage: the whole stage budget (the pre-D-53 rule, `reserve_stage`).
    pub const SINGLE: LadderSlot = LadderSlot {
        index: 0,
        weight: Rate(E8),
    };

    pub fn is_single(&self) -> bool {
        *self == Self::SINGLE
    }

    /// `index < MAX_SCOUT_LEGS`, `0 < weight ≤ 1`, and only leg 1 may own the whole budget.
    fn is_valid(&self) -> bool {
        usize::from(self.index) < MAX_SCOUT_LEGS
            && self.weight.0 > 0
            && self.weight.0 <= E8
            && (self.weight.0 < E8 || self.index == 0)
    }
}

/// A BUILD grant that is one leg of a laddered stage (D-53).
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LadderGrant {
    pub stage: EntryStage,
    pub slot: LadderSlot,
}

/// Granted leg to reserve: identifiers, quantity, `u(P)` per unit and the leg cost estimate.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LegReservation {
    pub reservation_id: ReservationId,
    pub layer_id: LayerId,
    pub qty: Qty,
    /// `u(P)` per unit from `sizing` (BUILD: against E; PYRAMID: against E_rt).
    pub u_px: Px,
    /// Expected fees and funding of this leg (T40 cost budget).
    pub leg_cost: Money,
}

/// Misuse (first group) or refusal (from `StageNotPlanned` on) of a reservation.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ReservationError {
    #[error("invalid reservation policy: {0}")]
    InvalidPolicy(&'static str),
    #[error("request belongs to another campaign")]
    CampaignMismatch,
    #[error("R0_plan, quantity and u(P) must be positive; costs not negative")]
    NotPositive,
    #[error("a stage is planned twice")]
    DuplicateStage,
    #[error("reservation {0:?} already exists")]
    DuplicateReservation(ReservationId),
    #[error("reservation {0:?} is not open")]
    UnknownReservation(ReservationId),
    #[error("reservation {reservation_id:?} settlement refused: {detail}")]
    InvalidSettlement {
        reservation_id: ReservationId,
        detail: &'static str,
    },
    /// T08 · SECONDARY: the card planned no such stage; nothing is interpolated or redistributed.
    #[error("stage {0:?} is not planned by the card")]
    StageNotPlanned(EntryStage),
    #[error("stage {0:?} was already reserved once")]
    StageAlreadyUsed(EntryStage),
    /// D-53: a ladder slot out of range (index, share, or shares of the stage above 1).
    #[error("stage {stage:?} ladder slot {slot:?} is invalid")]
    LadderSlotInvalid { stage: EntryStage, slot: LadderSlot },
    /// D-53: a deeper SCOUT leg without the open leg-1 grant of its ladder.
    #[error("stage {0:?} ladder leg without its leg-1 grant")]
    LadderLegWithoutFirst(EntryStage),
    /// D-53: the same `(stage, leg)` asked twice (duplicate guard).
    #[error("stage {stage:?} ladder leg {index} was already granted")]
    LadderLegDuplicate { stage: EntryStage, index: u8 },
    #[error("BUILD ended with the first PYRAMID")]
    BuildEnded,
    /// T83: a stage asks for another share than planned (carry-over).
    #[error("stage {stage:?} asks share {requested:?}, planned {planned:?}")]
    StageFractionMismatch {
        stage: EntryStage,
        requested: Rate,
        planned: Rate,
    },
    /// T83: granted risk above the stage budget (carry-over).
    #[error("stage {stage:?} risk {risk:?} above its budget {budget:?}")]
    OverStageBudget {
        stage: EntryStage,
        risk: Money,
        budget: Money,
    },
    /// A BUILD fill would push `R_filled` above `R0_plan` (module doc; T46 path, C60-08).
    #[error("BUILD fill {risk:?} on R_filled {r_filled:?} exceeds R0_plan {r0_plan:?}")]
    FilledOverPlan {
        risk: Money,
        r_filled: Money,
        r0_plan: Money,
    },
    #[error("filled + reserved + {risk:?} exceeds R0_plan {r0_plan:?}")]
    OverPlan { risk: Money, r0_plan: Money },
    /// T40: campaign cost budget exceeded.
    #[error("cost {spent:?} + {leg_cost:?} exceeds budget {budget:?}")]
    CostBudgetExceeded {
        spent: Money,
        leg_cost: Money,
        budget: Money,
    },
    /// MGMT-03 eligibility failed; every failed condition is listed.
    #[error("PYRAMID not eligible: {0:?}")]
    PyramidIneligible(BTreeSet<PyramidBlock>),
    /// RISK-04 · MGMT-03 layer limit `add_risk_r × R_filled × decay^(n−1)` (T83).
    #[error("PYRAMID layer {layer} risk {risk:?} above cap {cap:?}")]
    LayerOverCap { layer: u8, risk: Money, cap: Money },
    /// MGMT-03 campaign line: emergency loss after the add above R0_plan.
    #[error("campaign emergency loss {loss:?} above R0_plan {r0_plan:?}")]
    CampaignLossOverPlan { loss: Money, r0_plan: Money },
    #[error(transparent)]
    Num(#[from] NumError),
}

/// Plan risk, stage budgets, open reservations and filled risk of one campaign.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CampaignBudget {
    campaign_id: CampaignId,
    r0_plan: Money,
    policy: ReservationPolicy,
    stages: BTreeMap<EntryStage, StageStatus>,
    open: BTreeMap<ReservationId, Reservation>,
    /// Same original reservation identities, retaining grant and closed settlement evidence.
    /// One projection per identity, not a second fill journal; no closed grant becomes open.
    used_reservations: BTreeMap<ReservationId, ReservationSettlement>,
    r_filled: Money,
    pyramid_risk: BTreeMap<u8, Money>,
    cost_spent: Money,
    /// Actual paid funding by immutable settlement identity; receipts never credit fee costs.
    funding_costs: BTreeMap<Digest32, Money>,
    build_ended: bool,
    adds_filled: u8,
    continuations: BTreeSet<ContinuationKey>,
    /// D-53 ladder legs by grant (open and released); empty for one-leg stages.
    ladder: BTreeMap<ReservationId, LadderGrant>,
    /// D-57 ① budget carried into a stage (only CONFIRMATION; module doc).
    carry: BTreeMap<EntryStage, Money>,
    /// D-57 ① open SCOUT grants TRIGGERED cancelled, awaiting their release.
    carry_marked: BTreeSet<ReservationId>,
}

impl CampaignBudget {
    /// Opens the budget at the first CapitalRequest; `r0_plan` is fixed from here on (T16). A
    /// planned stage with a zero `stage_split` share is not planned (T08).
    pub fn open(
        campaign_id: CampaignId,
        r0_plan: Money,
        planned: &[EntryStage],
        policy: ReservationPolicy,
    ) -> Result<CampaignBudget, ReservationError> {
        policy.validate()?;
        if r0_plan.0 <= 0 {
            return Err(ReservationError::NotPositive);
        }
        let mut seen = BTreeSet::new();
        let mut stages = BTreeMap::new();
        for stage in planned {
            if !seen.insert(*stage) {
                return Err(ReservationError::DuplicateStage);
            }
            // A zero share plans no stage (T08: no budget, nothing redistributed).
            if policy.stage_share(*stage).0 > 0 {
                stages.insert(*stage, StageStatus::Open);
            }
        }
        Ok(CampaignBudget {
            campaign_id,
            r0_plan,
            policy,
            stages,
            open: BTreeMap::new(),
            used_reservations: BTreeMap::new(),
            r_filled: Money(0),
            pyramid_risk: BTreeMap::new(),
            cost_spent: Money(0),
            funding_costs: BTreeMap::new(),
            build_ended: false,
            adds_filled: 0,
            continuations: BTreeSet::new(),
            ladder: BTreeMap::new(),
            carry: BTreeMap::new(),
            carry_marked: BTreeSet::new(),
        })
    }

    pub fn campaign_id(&self) -> CampaignId {
        self.campaign_id
    }

    /// Plan 1R, invariant for the campaign (RISK-00 1, T16).
    pub fn r0_plan(&self) -> Money {
        self.r0_plan
    }

    /// `R_filled = Σ q_i · u_i` over BUILD fills, `≤ R0_plan`; the PYRAMID base (module doc).
    pub fn r_filled(&self) -> Money {
        self.r_filled
    }

    /// Filled risk `Σ q · u` (u against E_rt) of PYRAMID layer `n`; 0 if it has no fill.
    pub fn pyramid_risk(&self, layer: u8) -> Money {
        self.pyramid_risk.get(&layer).copied().unwrap_or(Money(0))
    }

    /// Filled risk of every PYRAMID layer.
    pub fn pyramid_risk_total(&self) -> Result<Money, NumError> {
        let mut total = Money(0);
        for risk in self.pyramid_risk.values() {
            total = total.checked_add(*risk)?;
        }
        Ok(total)
    }

    pub fn cost_spent(&self) -> Money {
        self.cost_spent
    }

    /// PYRAMID layers that filled.
    pub fn adds_filled(&self) -> u8 {
        self.adds_filled
    }

    /// `R0_plan × s_stage` plus the D-57 carry for a planned stage; `None` for an unplanned one.
    pub fn stage_budget(&self, stage: EntryStage) -> Result<Option<Money>, NumError> {
        if !self.stages.contains_key(&stage) {
            return Ok(None);
        }
        self.planned_stage_budget(stage)?
            .checked_add(self.stage_carry(stage))
            .map(Some)
    }

    /// `floor(R0_plan × s_stage)` without any carry.
    fn planned_stage_budget(&self, stage: EntryStage) -> Result<Money, NumError> {
        self.r0_plan
            .mul_rate(self.policy.stage_share(stage), Rounding::Floor)
    }

    /// D-57 ① budget carried into `stage` (0 without a carry).
    pub fn stage_carry(&self, stage: EntryStage) -> Money {
        self.carry.get(&stage).copied().unwrap_or(Money(0))
    }

    /// v61 review #2: re-seeds the CONFIRMATION carry of a campaign whose earlier budget was
    /// removed before any fill (the kernel keeps it per card meanwhile). Once, on a fresh budget
    /// whose CONFIRMATION is planned and `Open`, and never above this budget's SCOUT budget
    /// (`R0_plan × s_SCOUT`), so `R_filled + open + risk ≤ R0_plan` holds as for any carry.
    pub fn seed_confirmation_carry(&mut self, amount: Money) -> Result<(), ReservationError> {
        let confirmation = EntryStage::Confirmation;
        if amount.0 <= 0
            || !self.carry.is_empty()
            || !self.open.is_empty()
            || self.stages.get(&confirmation) != Some(&StageStatus::Open)
            || amount > self.planned_stage_budget(EntryStage::Scout)?
        {
            return Err(ReservationError::InvalidPolicy(
                "carry seed needs a fresh budget, an open CONFIRMATION and at most the SCOUT budget",
            ));
        }
        self.carry.insert(confirmation, amount);
        Ok(())
    }

    /// D-57 ①: the open SCOUT grant `reservation_id` was cancelled by TRIGGERED or its time box ran
    /// out (D-2 ⓐ); at its release the unfilled remainder of its leg share of the SCOUT budget
    /// carries to CONFIRMATION (module doc).
    /// Another kind of grant, or a grant already released, is ignored (nothing left to carry).
    pub fn mark_scout_carry(&mut self, reservation_id: ReservationId) {
        if self
            .open
            .get(&reservation_id)
            .is_some_and(|open| open.kind == LayerKind::Build(EntryStage::Scout))
        {
            self.carry_marked.insert(reservation_id);
        }
    }

    /// D-57 ① carry of a released, marked SCOUT grant: its unfilled remainder (module doc).
    fn apply_scout_carry(&mut self, reservation: &Reservation) -> Result<(), ReservationError> {
        if !self.carry_marked.remove(&reservation.reservation_id)
            || self.stages.get(&EntryStage::Confirmation) != Some(&StageStatus::Open)
        {
            return Ok(());
        }
        let weight = self
            .ladder
            .get(&reservation.reservation_id)
            .map_or(LadderSlot::SINGLE.weight, |grant| grant.slot.weight);
        let target = self
            .used_reservations
            .get(&reservation.reservation_id)
            .map_or(Qty(0), |settlement| settlement.target_qty);
        let unfilled = target.0.saturating_sub(reservation.filled_qty.0).max(0);
        if target.0 <= 0 || unfilled == 0 {
            return Ok(());
        }
        // `w × (1 − filled / leg_qty)` of the SCOUT budget, floored (never above the leg share).
        let leg_share = self
            .planned_stage_budget(EntryStage::Scout)?
            .mul_rate(weight, Rounding::Floor)?;
        let share = Money(
            leg_share
                .0
                .checked_mul(i128::from(unfilled))
                .ok_or(NumError::OutOfRange { target: "carry" })?
                .div_euclid(i128::from(target.0)),
        );
        if share.0 <= 0 {
            // v61 review #7d: nothing to carry (a 0 carry is not a valid snapshot entry).
            return Ok(());
        }
        let carried = self
            .stage_carry(EntryStage::Confirmation)
            .checked_add(share)?;
        self.carry.insert(EntryStage::Confirmation, carried);
        Ok(())
    }

    pub fn stage_status(&self, stage: EntryStage) -> Option<StageStatus> {
        self.stages.get(&stage).copied()
    }

    /// Open reservations in id order.
    pub fn open_reservations(&self) -> impl Iterator<Item = &Reservation> {
        self.open.values()
    }

    /// D-53 ladder leg of a grant (`None` for a one-leg stage or a PYRAMID layer).
    pub fn ladder_grant(&self, reservation_id: ReservationId) -> Option<LadderGrant> {
        self.ladder.get(&reservation_id).copied()
    }

    /// D-53 ladder legs of `stage` in grant order.
    pub fn ladder_grants(
        &self,
        stage: EntryStage,
    ) -> impl Iterator<Item = (ReservationId, LadderSlot)> + '_ {
        self.ladder
            .iter()
            .filter(move |(_, grant)| grant.stage == stage)
            .map(|(id, grant)| (*id, grant.slot))
    }

    /// The lowest open reservation of BUILD `stage`, if any.
    fn first_open_stage_reservation(&self, stage: EntryStage) -> Option<ReservationId> {
        self.open
            .values()
            .find(|reservation| reservation.kind == LayerKind::Build(stage))
            .map(|reservation| reservation.reservation_id)
    }

    /// `Σ` unfilled reserved risk of the open reservations.
    pub fn outstanding_risk(&self) -> Result<Money, NumError> {
        let mut total = Money(0);
        for reservation in self.open.values() {
            total = total.checked_add(reservation.unfilled_risk()?)?;
        }
        Ok(total)
    }

    /// `κ × R0_plan`.
    pub fn cost_budget(&self) -> Result<Money, NumError> {
        self.r0_plan
            .mul_rate(self.policy.cost_budget_r, Rounding::Floor)
    }

    /// Paid fees and funding of the campaign (T40, MGMT-07 κ).
    pub fn record_cost(&mut self, amount: Money) -> Result<(), ReservationError> {
        if amount.0 < 0 {
            return Err(ReservationError::NotPositive);
        }
        self.cost_spent = self.cost_spent.checked_add(amount)?;
        Ok(())
    }

    /// Reconciles this settlement's full paid cost, including refunds of its own prior payment.
    /// A received settlement contributes zero; it cannot offset fees or another settlement.
    pub fn reconcile_funding_cost(
        &mut self,
        source_id: Digest32,
        full_amount: Money,
    ) -> Result<Money, ReservationError> {
        let previous = self
            .funding_costs
            .get(&source_id)
            .copied()
            .unwrap_or(Money(0));
        let paid = Money(full_amount.0.max(0));
        let delta = paid.checked_sub(previous)?;
        let next = self.cost_spent.checked_add(delta)?;
        if next.0 < 0 {
            return Err(ReservationError::NotPositive);
        }
        self.cost_spent = next;
        self.funding_costs.insert(source_id, paid);
        Ok(delta)
    }

    /// Closes a reservation; its unfilled risk is dropped (RISK-00 1 "이월하지 않는다", T83).
    pub fn release(
        &mut self,
        reservation_id: ReservationId,
        reason: ReleaseReason,
    ) -> Result<Released, ReservationError> {
        let reservation = self
            .open
            .remove(&reservation_id)
            .ok_or(ReservationError::UnknownReservation(reservation_id))?;
        self.apply_scout_carry(&reservation)?;
        if let LayerKind::Build(stage) = reservation.kind {
            // A laddered stage stays reserved while another leg is open (D-53); a one-leg stage
            // has no other open reservation and closes as before.
            let status = self
                .first_open_stage_reservation(stage)
                .map_or(StageStatus::Closed(reason), StageStatus::Reserved);
            self.stages.insert(stage, status);
        }
        let released = Released {
            reservation,
            reason,
            unfilled_risk: reservation.unfilled_risk()?,
        };
        if let Some(settlement) = self.used_reservations.get_mut(&reservation_id) {
            settlement.released = Some(released);
        }
        Ok(released)
    }

    /// Closes every open reservation (kill: RISK-00 5 "증가 방향 미체결을 취소", T43).
    pub fn release_all(
        &mut self,
        reason: ReleaseReason,
    ) -> Result<Vec<Released>, ReservationError> {
        let ids: Vec<ReservationId> = self.open.keys().copied().collect();
        ids.into_iter()
            .map(|reservation_id| self.release(reservation_id, reason))
            .collect()
    }

    fn validate_leg(
        &self,
        request: &CapitalRequest,
        leg: &LegReservation,
    ) -> Result<(), ReservationError> {
        if request.campaign_id != self.campaign_id || request.layer_id != leg.layer_id {
            return Err(ReservationError::CampaignMismatch);
        }
        if leg.qty.0 <= 0 || leg.u_px.0 <= 0 || leg.leg_cost.0 < 0 {
            return Err(ReservationError::NotPositive);
        }
        if self.used_reservations.contains_key(&leg.reservation_id) {
            return Err(ReservationError::DuplicateReservation(leg.reservation_id));
        }
        Ok(())
    }

    fn evaluate_cost_budget(&self, leg_cost: Money) -> Result<(), ReservationError> {
        let budget = self.cost_budget()?;
        if self.cost_spent.checked_add(leg_cost)? > budget {
            return Err(ReservationError::CostBudgetExceeded {
                spent: self.cost_spent,
                leg_cost,
                budget,
            });
        }
        Ok(())
    }

    fn insert_reservation(
        &mut self,
        leg: LegReservation,
        kind: LayerKind,
        risk: Money,
        intent_hash: Digest32,
    ) {
        self.used_reservations.insert(
            leg.reservation_id,
            ReservationSettlement {
                intent_hash,
                target_qty: leg.qty,
                filled_qty: Qty(0),
                filled_risk: Money(0),
                released: None,
            },
        );
        self.open.insert(
            leg.reservation_id,
            Reservation {
                reservation_id: leg.reservation_id,
                layer_id: leg.layer_id,
                kind,
                reserved_risk: risk,
                filled_qty: Qty(0),
                filled_risk: Money(0),
            },
        );
    }
}
