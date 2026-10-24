//! Sizing: Equity_snapshot, R0_plan, `u(P)` denominator and stage quantity (STRATEGY §5 SC-CORE
//! 「사이징 — 최악 손실 = 비상선 기준 1R」 · 「청산 실행 가능성」 표 `account.equity_basis`; §8 RISK-00 1;
//! ARCHITECTURE §1-3 row `size_stage`; PLAN I29 C60-03 · C60-04, T36c · T96 · T98 · T126 · T132).
//! Pure, no IO. `R_filled` accounting, review denominators and the T46 exit-loss check are in
//! [`accounting`].
//!
//! Reuse: `u(P)`, the room gate and p* are `crypto_scenario::risk_geometry` (`u_cost`,
//! `room_gate`, `room_limit_price`); this module only converts `u(P)` to the layer unit and sizes.
//!
//! API for `approval` / `reservation` (one stage = one `CapitalRequest`, RISK-00 1):
//! 1. [`compute_equity_snapshot`] once, at the campaign's first `CapitalRequest`;
//!    [`build_multipliers`] + [`compute_r0_plan`] → `Campaign.r0_plan`, never recomputed (T132).
//! 2. Per stage: [`StageSizingInput::from_request`] (or the struct literal) → [`size_stage`] →
//!    [`StageSizing::Sized`] (quantity at the grant boundary, `stage_risk = q·u`) or
//!    [`StageSizing::Skipped`] ([`StageSkip::denial_reason`] maps to the domain code where one
//!    exists; sub-minimum legs have none, T96).
//! 3. On a fill: [`accounting::record_fill_risk`] keeps `R_filled = Σ q_i·u_i ≤ R0_plan`.
//!
//! D-53 SCOUT ladder: each leg is its own `CapitalRequest` (same `s_stage`) sized by
//! [`size_stage_leg`] / [`size_stage_leg_with`] against its share `w_leg` of the stage budget; the
//! leg shares sum to 1, so `Σ_legs q·u ≤ R0_plan × s_stage` (the reservation re-checks the sum).
//!
//! Feasibility (liquidation, L*, physical margin) is `crate::feasibility`, run on the combined
//! position after sizing.
//!
//! Rounding (ARCHITECTURE §5-2, all toward less risk): R0_plan floor (each factor in the order
//! r_fraction → m_align → m_rank), stage budget floor, `u(P)` **ceil** to the e8 layer unit
//! (`Layer.u_px`), quantity floor (`floor(budget / u_px)`, then `InstrumentSpec::floor_qty`: step
//! floor, min qty, min notional at the limit price). So `q·u_px ≤ R0_plan·s_stage` exactly.
//!
//! Decisions (canon silent):
//! - `u(P)` is ceiled to the e8 grid once (the `Layer.u_px` unit) and the ceiled value is both the
//!   quantity denominator and the `R_filled` term, so the two never disagree.
//! - The stage runs the room gate again at its actual limit price (RISK-00 1 "실제 지정가로 여지
//!   게이트를 다시 돌리고, 실패하면 SKIPPED"); p* itself is `risk_geometry::room_limit_price`.
//! - A limit price at or beyond E (long `E ≥ P`) cannot be sized (`u` would not be a loss
//!   distance): skipped as `EmergencyNotBeyondLimit` → INCOMPLETE_PROFILE.
//! - `funding_paid` in [`EquityInputs`] is signed (positive = paid, negative = received); fees are
//!   a non-negative amount paid.
pub mod accounting;

use crypto_domain::capital::{CapitalRequest, DenialReason, Multipliers};
use crypto_domain::instrument::{InstrumentSpec, QtyDenied};
use crypto_domain::num::{E8, Money, NumError, Px, Qty, Rate, Rounding};
use crypto_domain::symbol::Side;
use crypto_domain::trend::{Alignment, Rank};
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::risk_geometry::{
    CostTerms, GateReading, GateThresholds, RoomVerdict, room_gate, u_cost,
};

/// Why sizing could not run (malformed input or arithmetic), as opposed to a skipped stage.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum SizingError {
    #[error(transparent)]
    Num(#[from] NumError),
    #[error("Equity_snapshot {equity:?} is not positive: there is no risk budget")]
    EquityNotPositive { equity: Money },
    #[error("R0_plan {r0_plan:?} is not positive")]
    R0PlanNotPositive { r0_plan: Money },
    #[error("stage_fraction {fraction:?} is outside (0, 1]")]
    StageFractionOutOfRange { fraction: Rate },
    #[error("R_filled {r_filled:?} would exceed R0_plan {r0_plan:?} (RISK-00 1, T36)")]
    RFilledAboveR0Plan { r_filled: Money, r0_plan: Money },
    #[error("a filled leg needs px > 0, qty > 0 and u(P) > 0")]
    InvalidLeg,
}

/// `account.equity_basis` inputs (SC-CORE 「청산 실행 가능성」 표; S-13).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EquityInputs {
    /// `account.shadow_equity_init`.
    pub init: Money,
    /// Σ realized PnL before fees and funding.
    pub realized_pnl: Money,
    /// Σ fees paid (≥ 0).
    pub fees_paid: Money,
    /// Σ funding, positive = paid, negative = received.
    pub funding_paid: Money,
    /// Σ unrealized PnL at the 1m mark over every open campaign.
    pub unrealized_at_mark: Money,
}

/// `Equity_snapshot = init + Σ실현(수수료·펀딩 차감) + min(0, Σ미실현@mark)`: unrealized profit is
/// excluded, unrealized loss counts (T132).
pub fn compute_equity_snapshot(inputs: &EquityInputs) -> Result<Money, SizingError> {
    if inputs.fees_paid.0 < 0 {
        return Err(NumError::Negative { what: "fees_paid" }.into());
    }
    let unrealized_loss = Money(inputs.unrealized_at_mark.0.min(0));
    Ok(inputs
        .init
        .checked_add(inputs.realized_pnl)?
        .checked_sub(inputs.fees_paid)?
        .checked_sub(inputs.funding_paid)?
        .checked_add(unrealized_loss)?)
}

/// `m_align` × `m_rank` of the card (RISK-00 1; the two only size multipliers, no clamp), read
/// from their single declaration `ScenarioPolicy` (`risk.alignment_mult` · `risk.rank_mult`).
pub fn build_multipliers(card: &ScenarioPolicy, alignment: Alignment, rank: Rank) -> Multipliers {
    Multipliers {
        alignment: card.alignment_mult.read(alignment),
        rank: card.rank_mult(rank),
    }
}

/// [`build_multipliers`] of a campaign's opening entry, whose score tier is known: a NEUTRAL entry
/// at tier mid or higher reads `ScenarioPolicy::alignment_mult_neutral_scored` (D-94, engine v64;
/// `score_low` = tier `Low`). Every other entry and the earlier arms read [`build_multipliers`].
pub fn build_scored_multipliers(
    card: &ScenarioPolicy,
    alignment: Alignment,
    rank: Rank,
    score_low: bool,
) -> Multipliers {
    Multipliers {
        alignment: card.read_alignment_mult(alignment, score_low),
        rank: card.rank_mult(rank),
    }
}

/// `R0_plan = r_fraction × Equity_snapshot × m_align × m_rank` (RISK-00 1), floored per factor.
/// Computed once from the first `CapitalRequest`'s snapshot and fixed for the campaign.
pub fn compute_r0_plan(
    equity_snapshot: Money,
    risk_fraction: Rate,
    multipliers: Multipliers,
) -> Result<Money, SizingError> {
    if equity_snapshot.0 <= 0 {
        return Err(SizingError::EquityNotPositive {
            equity: equity_snapshot,
        });
    }
    let r0_plan = equity_snapshot
        .mul_rate(risk_fraction, Rounding::Floor)?
        .mul_rate(multipliers.alignment, Rounding::Floor)?
        .mul_rate(multipliers.rank, Rounding::Floor)?;
    if r0_plan.0 <= 0 {
        return Err(SizingError::R0PlanNotPositive { r0_plan });
    }
    Ok(r0_plan)
}

/// `u(P)` per unit of base in the layer unit (e8 price), ceiled from the exact
/// `risk_geometry::u_cost`.
pub fn compute_u_px(entry: Px, emergency: Px, terms: &CostTerms) -> Result<Px, SizingError> {
    let exact = u_cost(entry, emergency, terms)?.0;
    let scale = i128::from(E8);
    let floor = exact.div_euclid(scale);
    let ceil = if exact.rem_euclid(scale) == 0 {
        floor
    } else {
        floor + 1
    };
    i64::try_from(ceil)
        .map(Px)
        .map_err(|_| NumError::OutOfRange { target: "Px" }.into())
}

/// One stage's sizing inputs (RISK-00 1 `q_stage`; every stage is its own `CapitalRequest`).
#[derive(Debug, Clone, Copy)]
pub struct StageSizingInput<'a> {
    pub side: Side,
    /// The stage's actual limit price `P_stage` (≤ min(cap, p*) long, set by scenario).
    pub limit_px: Px,
    /// E at posting (frozen at the first fill).
    pub emergency_px: Px,
    pub t1_near: Px,
    pub terms: CostTerms,
    pub thresholds: GateThresholds,
    /// The campaign's fixed `R0_plan`.
    pub r0_plan: Money,
    /// `s_stage` (policy `stage_split`).
    pub stage_fraction: Rate,
    /// D-57 ① budget carried into this stage (`reservation::CampaignBudget::stage_carry`; 0 for
    /// every stage without a carry): the stage budget is `floor(R0_plan × s_stage) + carry`.
    pub carry: Money,
    /// The spec in force at the request (`InstrumentHistory::spec_at`).
    pub spec: &'a InstrumentSpec,
}

impl<'a> StageSizingInput<'a> {
    /// Side, limit, E and `s_stage` from the request; the rest from the card and the spec.
    pub fn from_request(
        request: &CapitalRequest,
        r0_plan: Money,
        t1_near: Px,
        terms: CostTerms,
        thresholds: GateThresholds,
        spec: &'a InstrumentSpec,
    ) -> Self {
        Self {
            side: request.side,
            limit_px: request.limit_px,
            emergency_px: request.emergency_px,
            t1_near,
            terms,
            thresholds,
            r0_plan,
            stage_fraction: request.stage_fraction,
            carry: Money(0),
            spec,
        }
    }
}

/// A sized stage: the quantity quantized at the grant boundary.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SizedStage {
    pub qty: Qty,
    /// `u(P_stage)` in the layer unit (the future `Layer.u_px`).
    pub u_px: Px,
    /// `R0_plan × s_stage`, floored, plus the D-57 carry.
    pub stage_budget: Money,
    /// The budget this request sizes against: `stage_budget × w_leg`, floored (D-53 SCOUT ladder
    /// leg share; `stage_budget` itself for a one-leg stage).
    pub leg_budget: Money,
    /// `q · u_px ≤ leg_budget`.
    pub stage_risk: Money,
    /// `q · P_stage`.
    pub notional: Money,
    /// The room gate at the actual limit price (passed).
    pub gate: GateReading,
}

/// Why a stage is skipped (no size change, no redistribution — RISK-00 1, RISK-02).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StageSkip {
    /// E is not beyond the limit price on the loss side.
    EmergencyNotBeyondLimit,
    /// Room gate at the actual limit price: `net_room_r < room_min_r` or target ≤ 0.
    RoomFail(GateReading),
    /// Room gate at the actual limit price: target < `cost_multiple` × cost.
    CostFail(GateReading),
    /// Floored quantity below `min_qty` (or zero) — the leg is dropped, never raised (T96).
    BelowMinQty { qty: Qty, min_qty: Qty },
    /// Notional at the limit price below `min_notional` — dropped, never raised (T96).
    BelowMinNotional {
        notional: Money,
        min_notional: Money,
    },
}

impl StageSkip {
    /// Domain denial code; sub-minimum legs have none (capital.rs `DenialReason` doc, T96).
    pub fn denial_reason(&self) -> Option<DenialReason> {
        match self {
            StageSkip::EmergencyNotBeyondLimit => Some(DenialReason::IncompleteProfile),
            StageSkip::RoomFail(_) => Some(DenialReason::RoomFail),
            StageSkip::CostFail(_) => Some(DenialReason::CostFail),
            StageSkip::BelowMinQty { .. } | StageSkip::BelowMinNotional { .. } => None,
        }
    }
}

/// Result of [`size_stage`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StageSizing {
    Sized(SizedStage),
    Skipped(StageSkip),
}

fn is_emergency_beyond(side: Side, limit: Px, emergency: Px) -> bool {
    match side {
        Side::Long => emergency < limit,
        Side::Short => emergency > limit,
    }
}

/// Grant-boundary quantization (`InstrumentSpec::floor_qty`): a sub-minimum leg is a skip (T96).
fn floor_stage_qty(
    spec: &InstrumentSpec,
    raw: Qty,
    limit_px: Px,
) -> Result<Result<Qty, StageSkip>, SizingError> {
    match spec.floor_qty(raw, limit_px) {
        Ok(qty) => Ok(Ok(qty)),
        Err(QtyDenied::Num(error)) => Err(error.into()),
        Err(QtyDenied::BelowMinQty { qty, min_qty }) => {
            Ok(Err(StageSkip::BelowMinQty { qty, min_qty }))
        }
        Err(QtyDenied::BelowMinNotional {
            notional,
            min_notional,
        }) => Ok(Err(StageSkip::BelowMinNotional {
            notional,
            min_notional,
        })),
    }
}

/// `risk.r_denominator` (D-17; 절제 ⑪): the line `u(P)` and the stage's room gate are measured
/// against.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RDenominator {
    /// Emergency line E (D-17 기본).
    Emergency,
    /// Ablation ⑪: thesis line I.
    Thesis,
}

/// Sizing switches (STRATEGY §12 PARAM-00 `risk.r_denominator`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SizingPolicy {
    /// `risk.r_denominator` E `# unverified initial` (D-17; 절제 ⑪ = I).
    pub r_denominator: RDenominator,
}

impl SizingPolicy {
    pub const fn v3_initial() -> Self {
        Self {
            r_denominator: RDenominator::Emergency,
        }
    }
}

/// [`size_stage`] with the R denominator of `policy`: under [`RDenominator::Thesis`] the stage is
/// sized and gated against the card's thesis line `thesis_px` in place of E (ablation ⑪); the
/// default is `size_stage(input)` unchanged.
pub fn size_stage_with(
    input: &StageSizingInput<'_>,
    policy: &SizingPolicy,
    thesis_px: Px,
) -> Result<StageSizing, SizingError> {
    size_stage_leg_with(input, policy, thesis_px, WHOLE_STAGE)
}

/// [`size_stage_with`] for one D-53 SCOUT ladder leg owning `leg_weight` of the stage budget.
pub fn size_stage_leg_with(
    input: &StageSizingInput<'_>,
    policy: &SizingPolicy,
    thesis_px: Px,
    leg_weight: Rate,
) -> Result<StageSizing, SizingError> {
    match policy.r_denominator {
        RDenominator::Emergency => size_stage_leg(input, leg_weight),
        RDenominator::Thesis => size_stage_leg(
            &StageSizingInput {
                emergency_px: thesis_px,
                ..*input
            },
            leg_weight,
        ),
    }
}

/// The whole stage budget (a one-leg stage).
const WHOLE_STAGE: Rate = Rate(E8);

/// `q_stage = floor_step(R0_plan × s_stage / u(P_stage))` after the room gate at the actual limit
/// price (RISK-00 1; `size_stage`, ARCHITECTURE §1-3). Venue minimums drop the leg (T96).
pub fn size_stage(input: &StageSizingInput<'_>) -> Result<StageSizing, SizingError> {
    size_stage_leg(input, WHOLE_STAGE)
}

/// One D-53 SCOUT ladder leg: `q_leg = floor_step(floor(R0_plan × s_stage) × w_leg / u(P_leg))`
/// after the room gate at the leg's own limit — its loss at E is at most its share of the stage
/// budget, so a deeper leg (shorter distance to E) gets a larger quantity for the same risk. A leg
/// below the venue minimums is dropped, never raised (T96). `w_leg = 1` is [`size_stage`] exactly.
pub fn size_stage_leg(
    input: &StageSizingInput<'_>,
    leg_weight: Rate,
) -> Result<StageSizing, SizingError> {
    if leg_weight.0 <= 0 || leg_weight.0 > E8 {
        return Err(SizingError::StageFractionOutOfRange {
            fraction: leg_weight,
        });
    }
    if input.r0_plan.0 <= 0 {
        return Err(SizingError::R0PlanNotPositive {
            r0_plan: input.r0_plan,
        });
    }
    if input.stage_fraction.0 <= 0 || input.stage_fraction.0 > E8 {
        return Err(SizingError::StageFractionOutOfRange {
            fraction: input.stage_fraction,
        });
    }
    if !is_emergency_beyond(input.side, input.limit_px, input.emergency_px) {
        return Ok(StageSizing::Skipped(StageSkip::EmergencyNotBeyondLimit));
    }
    let gate = room_gate(
        input.side,
        input.limit_px,
        input.emergency_px,
        input.t1_near,
        &input.terms,
        input.thresholds,
    )?;
    match gate.verdict {
        RoomVerdict::Pass => {}
        RoomVerdict::RoomFail => return Ok(StageSizing::Skipped(StageSkip::RoomFail(gate))),
        RoomVerdict::CostFail => return Ok(StageSizing::Skipped(StageSkip::CostFail(gate))),
    }
    let u_px = compute_u_px(input.limit_px, input.emergency_px, &input.terms)?;
    if u_px.0 <= 0 {
        return Err(NumError::NotPositive { what: "u(P)" }.into());
    }
    if input.carry.0 < 0 {
        return Err(NumError::Negative { what: "stage carry" }.into());
    }
    let stage_budget = input
        .r0_plan
        .mul_rate(input.stage_fraction, Rounding::Floor)?
        .checked_add(input.carry)?;
    let leg_budget = stage_budget.mul_rate(leg_weight, Rounding::Floor)?;
    // Money (e16) / price (e8) = quantity (e8): q·u_px ≤ budget.
    let raw = leg_budget.0.div_euclid(i128::from(u_px.0));
    let raw = Qty(i64::try_from(raw).map_err(|_| NumError::OutOfRange { target: "Qty" })?);
    let qty = match floor_stage_qty(input.spec, raw, input.limit_px)? {
        Ok(qty) => qty,
        Err(skip) => return Ok(StageSizing::Skipped(skip)),
    };
    Ok(StageSizing::Sized(SizedStage {
        qty,
        u_px,
        stage_budget,
        leg_budget,
        stage_risk: Money::notional(u_px, qty),
        notional: Money::notional(input.limit_px, qty),
        gate,
    }))
}

/// One D-57 ② touch re-peg of a working CONFIRMATION / CONVICTION order (lead decision 2026-10-13:
/// total risk is fixed at the invalidation line).
#[derive(Debug, Clone, Copy)]
pub struct TouchRepegInput<'a> {
    pub side: Side,
    /// The touch the order is about to rest at.
    pub limit_px: Px,
    /// The order's E (unchanged by a re-peg).
    pub emergency_px: Px,
    pub terms: CostTerms,
    /// The stage order's approved risk `q_approved × u_approved` (its original grant).
    pub approved_risk: Money,
    /// The grant's approved quantity: the re-peg sizes within it, down when `u` widens and back
    /// up when it narrows (2026-10-14 pre-shadow review E-6; before, the current quantity capped it
    /// and a re-peg never raised it).
    pub cap_qty: Qty,
    pub spec: &'a InstrumentSpec,
}

/// Result of [`size_touch_repeg`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TouchRepeg {
    /// The quantity and `u(P)` at the new price: `q·u ≤ approved_risk`, `q ≤ cap_qty`.
    Sized { qty: Qty, u_px: Px },
    /// Below the venue minimums (or E not beyond the price): the stage ends (`StageRecheckFailed`).
    Skipped(StageSkip),
}

/// `q_new = floor_step(approved_risk / u(P_touch))`, capped at the approved quantity (the approval
/// covers at most its quantity), so the loss at E of a fill at the touch is at most the
/// approved risk; `u` is the layer-unit `u(P)` of [`compute_u_px`] (distance to E plus costs),
/// the same unit the fill books `R_filled` with. A quantity below the venue minimums is a skip.
pub fn size_touch_repeg(input: &TouchRepegInput<'_>) -> Result<TouchRepeg, SizingError> {
    if !is_emergency_beyond(input.side, input.limit_px, input.emergency_px) {
        return Ok(TouchRepeg::Skipped(StageSkip::EmergencyNotBeyondLimit));
    }
    if input.approved_risk.0 <= 0 || input.cap_qty.0 <= 0 {
        return Err(NumError::NotPositive {
            what: "approved risk and quantity",
        }
        .into());
    }
    let u_px = compute_u_px(input.limit_px, input.emergency_px, &input.terms)?;
    if u_px.0 <= 0 {
        return Err(NumError::NotPositive { what: "u(P)" }.into());
    }
    let raw = input.approved_risk.0.div_euclid(i128::from(u_px.0));
    let raw = Qty(i64::try_from(raw).map_err(|_| NumError::OutOfRange { target: "Qty" })?);
    match floor_stage_qty(input.spec, raw.min(input.cap_qty), input.limit_px)? {
        Ok(qty) => Ok(TouchRepeg::Sized { qty, u_px }),
        Err(skip) => Ok(TouchRepeg::Skipped(skip)),
    }
}
