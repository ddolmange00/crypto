//! Liquidation feasibility, leverage rule and physical margin limit (STRATEGY §5 SC-CORE 「청산 실행
//! 가능성·레버리지·증거금」; §8 RISK-00 3; §12 PARAM-00 `risk.max_leverage` · `risk.leverage_rule` ·
//! `risk.liq_buffer` · `risk.margin_mode` · `mmr_table.v1`; ARCHITECTURE §1-3 rows `liq_feasible` ·
//! `leverage_rule`; PLAN I29 C60-05, T14 · T84 · T131). Pure, no IO; the MMR table text is parsed by
//! [`mmr_table::parse_mmr_table`].
//!
//! Exactness: the position is `(Q, C = Σ q_i·P_i)` (e8 quantity, e16 cost), so the average entry
//! `P̄ = C/Q` is never rounded. With `m = C/L`, `S = 1e8`, `r = mmr` (e8), `cum` (e16),
//! `X = |C − E·Q| + B·Q` (e16, B = buffer), multiplying the canon condition
//! `|P̄ − liq| ≥ |P̄ − E_rt| + B` by `L·Q·(S ∓ r) > 0` gives one integer inequality for both sides:
//! `C·(S − L·r) + S·L·cum ≥ L·(S ∓ r)·X` (− long, + short). It is linear in L, so
//! `L* = min(max_leverage, floor(C·S / K))`, `K = C·r + (S ∓ r)·X − S·cum` (K ≤ 0 → every L), capped
//! at the largest L with `L·r < S` (beyond it the liquidation price is on the wrong side of P̄).
//! `L* = 0` means DENY `LIQ_BEFORE_EMERGENCY` (T131).
//!
//! API for `approval` (allocate) and `manage`/`pyramid`:
//! - [`IsolatedPosition::from_legs`] over every filled leg of **every campaign on the symbol** plus
//!   the candidate leg (RISK-00 3 "같은 심볼의 다른 캠페인까지 합산"; PYRAMID = combined position,
//!   T131); [`resolve_outermost_emergency`] picks the E_rt the check uses.
//! - [`evaluate_feasibility`] → [`FeasibilityVerdict::Feasible`] (L*, liquidation price, margin
//!   claim) or [`FeasibilityVerdict::Denied`] ([`FeasibilityDenial::denial_reason`]).
//! - [`assess_margin_capacity`] over the granted claims in admission-key order: `fits = false` is
//!   the allocator's `CAPACITY_RANKED_OUT{rank, remaining_margin}` (the size is never shrunk).
//! - Lower-level: [`liq_feasible`] (at a given leverage), [`leverage_rule`],
//!   [`compute_liquidation_price`], [`compute_liq_buffer`], [`compute_margin_claim`].
//!
//! Decisions (canon silent):
//! - Leverage is an integer (Binance leverage is integral; Arm A `isolated_stop_leverage_cap`
//!   searches integers `ceiling..1`).
//! - The condition is used with the canon's absolute values also when E_rt is on the profit side
//!   of P̄ (a ratcheted E after PYRAMID): the distance to liquidation must then exceed
//!   `|P̄ − E_rt| + B` measured the other way, which is stricter than "liquidation beyond E".
//! - `stress_slip` has no canon formula; the caller passes it (price units). `B = stress_slip +
//!   ceil(liq_buffer_a_k · A_s)` via `risk_geometry::compute_a_buffer` (§5-2 buffers ceil).
//! - Several campaigns on one symbol with different E_rt: the outermost E (long lowest, short
//!   highest) is used — liquidation must lie beyond every emergency line.
//! - "심볼 명목" for `venue.max_notional_usdt` is the combined position's cost `C` (notional at the
//!   average entry).
//! - "Σ 예상 수수료" of the physical margin limit = entry maker fee on `C` + emergency exit taker fee
//!   on `E·Q` (the two fees of `u(P)`), each paid-rounded (ceil). Margin `C/L` is ceiled.
//! - The reported liquidation price is rounded toward the entry (long ceil, short floor).
pub mod mmr_table;

pub use mmr_table::{MmrRow, MmrTable, MmrTableError, parse_mmr_table};

use crypto_domain::capital::DenialReason;
use crypto_domain::instrument::InstrumentSpec;
use crypto_domain::num::{CashFlow, E8, Money, NumError, Px, Qty, Rate, settle_cash_flow};
use crypto_domain::symbol::Side;
use crypto_scenario::risk_geometry::{FeeSchedule, compute_a_buffer};

use crate::policy::{CampaignRiskPolicy, MarginMode};

const S: i128 = E8 as i128;

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum FeasibilityError {
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Table(#[from] MmrTableError),
    #[error("a position leg needs px > 0 and qty > 0")]
    InvalidLeg,
    #[error("the position has no quantity")]
    EmptyPosition,
    #[error("leverage must be >= 1")]
    LeverageZero,
    #[error("mmr must be in [0, 1) and cum >= 0")]
    MaintenanceOutOfRange,
    #[error("buffer must not be negative")]
    NegativeBuffer,
}

fn overflow() -> NumError {
    NumError::Overflow { op: "feasibility" }
}

fn mul(a: i128, b: i128) -> Result<i128, NumError> {
    a.checked_mul(b).ok_or_else(overflow)
}

fn add(a: i128, b: i128) -> Result<i128, NumError> {
    a.checked_add(b).ok_or_else(overflow)
}

fn sub(a: i128, b: i128) -> Result<i128, NumError> {
    a.checked_sub(b).ok_or_else(overflow)
}

/// One filled (or candidate) leg of the symbol's position.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PositionLeg {
    pub px: Px,
    pub qty: Qty,
}

/// Combined isolated position of one symbol: `Q = Σ q_i`, `C = Σ q_i·P_i` (one-way account, one
/// direction per symbol, D-27).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct IsolatedPosition {
    pub side: Side,
    pub qty: Qty,
    /// `Σ q_i·P_i` = notional at the average entry.
    pub cost: Money,
}

impl IsolatedPosition {
    pub fn from_legs(side: Side, legs: &[PositionLeg]) -> Result<Self, FeasibilityError> {
        let mut qty = Qty(0);
        let mut cost = Money(0);
        for leg in legs {
            if leg.px.0 <= 0 || leg.qty.0 <= 0 {
                return Err(FeasibilityError::InvalidLeg);
            }
            qty = qty.checked_add(leg.qty)?;
            cost = cost.checked_add(Money::notional(leg.px, leg.qty))?;
        }
        if qty.0 <= 0 {
            return Err(FeasibilityError::EmptyPosition);
        }
        Ok(Self { side, qty, cost })
    }
}

/// Single-tier maintenance terms `MM = Notional × mmr − cum` (from the `InstrumentSpec`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MaintenanceTerms {
    pub mmr: Rate,
    pub cum: Money,
}

impl From<&InstrumentSpec> for MaintenanceTerms {
    fn from(spec: &InstrumentSpec) -> Self {
        Self {
            mmr: spec.mmr,
            cum: spec.mmr_cum,
        }
    }
}

fn validate_terms(
    position: &IsolatedPosition,
    terms: &MaintenanceTerms,
) -> Result<(), FeasibilityError> {
    if position.qty.0 <= 0 || position.cost.0 <= 0 {
        return Err(FeasibilityError::EmptyPosition);
    }
    if !(0..E8).contains(&terms.mmr.0) || terms.cum.0 < 0 {
        return Err(FeasibilityError::MaintenanceOutOfRange);
    }
    Ok(())
}

/// `B = stress_slip + ceil(liq_buffer_a_k · A_s)` (`risk.liq_buffer`).
pub fn compute_liq_buffer(
    policy: &CampaignRiskPolicy,
    stress_slip: Px,
    a_s: f64,
) -> Result<Px, FeasibilityError> {
    if stress_slip.0 < 0 {
        return Err(FeasibilityError::NegativeBuffer);
    }
    Ok(stress_slip.checked_add(compute_a_buffer(policy.liq_buffer_a_k, a_s)?)?)
}

/// Isolated liquidation price at leverage `L` (`m = C/L`): long `(C − m − cum)/(Q(1 − mmr))`, short
/// `(m + C + cum)/(Q(1 + mmr))` (SC-CORE 청산가 행, cum = 0 in `mmr_table.v1`), rounded toward the
/// entry.
pub fn compute_liquidation_price(
    position: &IsolatedPosition,
    leverage: u32,
    terms: &MaintenanceTerms,
) -> Result<Px, FeasibilityError> {
    validate_terms(position, terms)?;
    if leverage == 0 {
        return Err(FeasibilityError::LeverageZero);
    }
    let (c, q, r, cum, l) = (
        position.cost.0,
        i128::from(position.qty.0),
        i128::from(terms.mmr.0),
        terms.cum.0,
        i128::from(leverage),
    );
    let value = match position.side {
        Side::Long => {
            let numerator = mul(S, sub(mul(c, l - 1)?, mul(l, cum)?)?)?;
            let denominator = mul(mul(l, q)?, S - r)?;
            let floor = numerator.div_euclid(denominator);
            floor + i128::from(numerator.rem_euclid(denominator) != 0)
        }
        Side::Short => {
            let numerator = mul(S, add(mul(c, l + 1)?, mul(l, cum)?)?)?;
            let denominator = mul(mul(l, q)?, S + r)?;
            numerator.div_euclid(denominator)
        }
    };
    i64::try_from(value)
        .map(Px)
        .map_err(|_| NumError::OutOfRange { target: "Px" }.into())
}

/// Integer terms of the feasibility inequality (module doc).
struct LiqTerms {
    c: i128,
    r: i128,
    cum: i128,
    /// `S ∓ r`.
    side_factor: i128,
    /// `X = |C − E·Q| + B·Q`.
    x: i128,
}

fn build_liq_terms(
    position: &IsolatedPosition,
    terms: &MaintenanceTerms,
    emergency: Px,
    buffer: Px,
) -> Result<LiqTerms, FeasibilityError> {
    validate_terms(position, terms)?;
    if buffer.0 < 0 {
        return Err(FeasibilityError::NegativeBuffer);
    }
    let c = position.cost.0;
    let r = i128::from(terms.mmr.0);
    let e_q = Money::notional(emergency, position.qty).0;
    let b_q = Money::notional(buffer, position.qty).0;
    let x = add(sub(c, e_q)?.checked_abs().ok_or_else(overflow)?, b_q)?;
    let side_factor = match position.side {
        Side::Long => S - r,
        Side::Short => S + r,
    };
    Ok(LiqTerms {
        c,
        r,
        cum: terms.cum.0,
        side_factor,
        x,
    })
}

/// Largest L with `L·r < S` (liquidation on the loss side of P̄); `None` = no cap (mmr 0).
fn mmr_leverage_cap(r: i128) -> Option<i128> {
    (r > 0).then(|| (S - 1).div_euclid(r))
}

fn is_feasible_at(t: &LiqTerms, leverage: u32) -> Result<bool, FeasibilityError> {
    let l = i128::from(leverage);
    if mmr_leverage_cap(t.r).is_some_and(|cap| l > cap) {
        return Ok(false);
    }
    let lhs = add(mul(t.c, sub(S, mul(l, t.r)?)?)?, mul(mul(S, l)?, t.cum)?)?;
    let rhs = mul(mul(l, t.side_factor)?, t.x)?;
    Ok(lhs >= rhs)
}

/// `|P̄ − liq| ≥ |P̄ − E_rt| + B` at `leverage` (`liq_feasible`; false = `LIQ_BEFORE_EMERGENCY`, T84).
pub fn liq_feasible(
    position: &IsolatedPosition,
    leverage: u32,
    terms: &MaintenanceTerms,
    emergency: Px,
    buffer: Px,
) -> Result<bool, FeasibilityError> {
    if leverage == 0 {
        return Err(FeasibilityError::LeverageZero);
    }
    is_feasible_at(
        &build_liq_terms(position, terms, emergency, buffer)?,
        leverage,
    )
}

/// One working leg of a joint position re-priced by a D-57 ② touch re-peg: its `qty` was costed
/// at `granted_px` (the grant's limit) and would now rest at `touch_px`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RepricedLeg {
    pub qty: Qty,
    pub granted_px: Px,
    pub touch_px: Px,
}

/// v61 review #1: [`liq_feasible`] of `joint` with `leg` re-costed from its granted price to the
/// touch price (`C' = C − q·P_granted + q·P_touch`), at the grant's original leverage — a long
/// re-pegged up (short down) moves the liquidation price toward E, so the grant-time check does
/// not cover the touch.
pub fn is_repriced_leg_feasible(
    joint: &IsolatedPosition,
    leg: RepricedLeg,
    leverage: u32,
    terms: &MaintenanceTerms,
    (emergency, buffer): (Px, Px),
) -> Result<bool, FeasibilityError> {
    let cost = joint
        .cost
        .checked_sub(Money::notional(leg.granted_px, leg.qty))?
        .checked_add(Money::notional(leg.touch_px, leg.qty))?;
    let position = IsolatedPosition {
        side: joint.side,
        qty: joint.qty,
        cost,
    };
    liq_feasible(&position, leverage, terms, emergency, buffer)
}

/// `L* = min(max_leverage, highest L keeping liquidation beyond E_rt + B)` (`risk.leverage_rule`,
/// `leverage_rule`). `0` = no leverage ≥ 1 is feasible → DENY `LIQ_BEFORE_EMERGENCY` (T131).
pub fn leverage_rule(
    position: &IsolatedPosition,
    terms: &MaintenanceTerms,
    emergency: Px,
    buffer: Px,
    max_leverage: u32,
) -> Result<u32, FeasibilityError> {
    let t = build_liq_terms(position, terms, emergency, buffer)?;
    let k = sub(
        add(mul(t.c, t.r)?, mul(t.side_factor, t.x)?)?,
        mul(S, t.cum)?,
    )?;
    let mut best = i128::from(max_leverage);
    if k > 0 {
        best = best.min(mul(t.c, S)?.div_euclid(k));
    }
    if let Some(cap) = mmr_leverage_cap(t.r) {
        best = best.min(cap);
    }
    let best = u32::try_from(best.max(0)).map_err(|_| overflow())?;
    Ok(best)
}

/// Picks the E_rt the combined check uses: long lowest, short highest (module decision).
pub fn resolve_outermost_emergency(side: Side, lines: &[Px]) -> Option<Px> {
    let lines = lines.iter().copied();
    match side {
        Side::Long => lines.min(),
        Side::Short => lines.max(),
    }
}

/// Isolated margin and expected fees one position claims against Equity_snapshot.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MarginClaim {
    /// `ceil(C / L)`.
    pub margin: Money,
    /// Entry maker fee on `C` + emergency taker fee on `E·Q` (module decision).
    pub expected_fees: Money,
}

impl MarginClaim {
    pub fn total(&self) -> Result<Money, NumError> {
        self.margin.checked_add(self.expected_fees)
    }
}

pub fn compute_margin_claim(
    position: &IsolatedPosition,
    leverage: u32,
    emergency: Px,
    fees: FeeSchedule,
) -> Result<MarginClaim, FeasibilityError> {
    if leverage == 0 {
        return Err(FeasibilityError::LeverageZero);
    }
    let l = i128::from(leverage);
    let c = position.cost.0;
    let margin = Money(c.div_euclid(l) + i128::from(c.rem_euclid(l) != 0));
    let entry_fee = settle_cash_flow(position.cost, fees.maker, CashFlow::Pay)?;
    let exit_fee = settle_cash_flow(
        Money::notional(emergency, position.qty),
        fees.taker,
        CashFlow::Pay,
    )?;
    Ok(MarginClaim {
        margin,
        expected_fees: entry_fee.checked_add(exit_fee)?,
    })
}

/// Physical margin limit `Σ isolated margin + Σ expected fees ≤ Equity_snapshot` (RISK-00 3).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MarginCapacity {
    pub fits: bool,
    /// `Equity_snapshot − Σ committed claims` before the candidate (the `CAPACITY_RANKED_OUT` field).
    pub remaining_margin: Money,
}

pub fn assess_margin_capacity(
    equity_snapshot: Money,
    committed: &[MarginClaim],
    candidate: &MarginClaim,
) -> Result<MarginCapacity, FeasibilityError> {
    let mut remaining = equity_snapshot;
    for claim in committed {
        remaining = remaining.checked_sub(claim.total()?)?;
    }
    Ok(MarginCapacity {
        fits: candidate.total()? <= remaining,
        remaining_margin: remaining,
    })
}

/// Why a combined position is not feasible.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FeasibilityDenial {
    /// L* < 1 (T84 · T131).
    LiqBeforeEmergency,
    /// Combined notional above `venue.max_notional_usdt`: tier unknown (RISK-00 3 MMR row).
    NotionalAboveModelledTier {
        notional: Money,
        max_notional: Money,
    },
}

impl FeasibilityDenial {
    /// Domain code; the modelled-tier refusal has none (capital.rs `DenialReason` doc).
    pub fn denial_reason(&self) -> Option<DenialReason> {
        match self {
            FeasibilityDenial::LiqBeforeEmergency => Some(DenialReason::LiqBeforeEmergency),
            FeasibilityDenial::NotionalAboveModelledTier { .. } => None,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FeasibilityGrant {
    /// L*.
    pub leverage: u32,
    pub liquidation_px: Px,
    pub buffer: Px,
    pub margin_claim: MarginClaim,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FeasibilityVerdict {
    Feasible(FeasibilityGrant),
    Denied(FeasibilityDenial),
}

/// Inputs of [`evaluate_feasibility`] for one symbol's combined position.
#[derive(Debug, Clone, Copy)]
pub struct FeasibilityInput<'a> {
    /// Every campaign's filled legs on the symbol plus the candidate leg.
    pub position: IsolatedPosition,
    /// [`resolve_outermost_emergency`] over the campaigns' E_rt (the candidate's E before a fill).
    pub emergency: Px,
    pub stress_slip: Px,
    /// `A_s` of the card view (statistic).
    pub a_s: f64,
    pub fees: FeeSchedule,
    pub spec: &'a InstrumentSpec,
    pub table: &'a MmrTable,
    pub policy: &'a CampaignRiskPolicy,
}

/// Notional cap → L* → liquidation price → margin claim (RISK-00 3). The physical margin limit
/// is portfolio-wide: [`assess_margin_capacity`].
pub fn evaluate_feasibility(
    input: &FeasibilityInput<'_>,
) -> Result<FeasibilityVerdict, FeasibilityError> {
    match input.policy.margin_mode {
        MarginMode::Isolated => {}
    }
    input.table.validate_spec(input.spec)?;
    if input.position.cost > input.table.max_notional {
        return Ok(FeasibilityVerdict::Denied(
            FeasibilityDenial::NotionalAboveModelledTier {
                notional: input.position.cost,
                max_notional: input.table.max_notional,
            },
        ));
    }
    let terms = MaintenanceTerms::from(input.spec);
    let buffer = compute_liq_buffer(input.policy, input.stress_slip, input.a_s)?;
    let leverage = leverage_rule(
        &input.position,
        &terms,
        input.emergency,
        buffer,
        input.policy.read_max_leverage(input.spec.symbol),
    )?;
    if leverage == 0 {
        return Ok(FeasibilityVerdict::Denied(
            FeasibilityDenial::LiqBeforeEmergency,
        ));
    }
    Ok(FeasibilityVerdict::Feasible(FeasibilityGrant {
        leverage,
        liquidation_px: compute_liquidation_price(&input.position, leverage, &terms)?,
        buffer,
        margin_claim: compute_margin_claim(&input.position, leverage, input.emergency, input.fees)?,
    }))
}
