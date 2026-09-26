//! `R_filled` accounting, review denominators and the emergency-exit loss check (STRATEGY §5 SC-CORE
//! 「사이징」 "1R 보장" · "복기 기록" · T102 · T46; §8 RISK-00 1; PLAN I29 C60-03 · C60-08). Pure.
//!
//! API for `approval` / `reservation` / `manage`:
//! - [`record_fill_risk`] on every entry fill: `R_filled' = R_filled + q·u_px ≤ R0_plan`, else
//!   [`SizingError::RFilledAboveR0Plan`] (the fill must not be booked as within plan).
//! - [`compute_r_filled`] from the filled legs (same sum as `Campaign` / `Layer::risk`).
//! - [`compute_review_denominators`] → `R_E` (Σ q·u) and `R_I` (Σ q·|P − I|) for the review.
//! - [`build_stop_out_review`] for a stop-out after SCOUT only: record `−R_filled` with the
//!   `R0_plan` denominator (T102).
//! - [`assess_exit_loss`] for an emergency / close-through exit: realized loss vs
//!   `R0_plan × (1 + slip_allow)`, flag `PROTECTION_SLIPPAGE_EXCESS` above it (T46).
//!
//! Decisions (canon silent):
//! - Exit loss uses the shadow fee rounding (`settle_cash_flow` Pay = ceil): entry maker fee per
//!   leg, one taker fee on the whole exit fill. With slip > 0 the exit at E stays within
//!   `Σ q·u_px` (each fee ceil adds < 1e-16 USDT, the slip term of `u` covers it).
//! - `r_of_plan` (`−R_filled / R0_plan`) is floored toward −∞ (the recorded loss never looks
//!   smaller than it is).
use crypto_domain::campaign::Layer;
use crypto_domain::num::{
    CashFlow, E8, Money, NumError, Px, Qty, Rate, Rounding, settle_cash_flow,
};
use crypto_domain::symbol::Side;
use crypto_scenario::risk_geometry::FeeSchedule;

use super::SizingError;

/// One filled entry leg: fill price, quantity and its `u(P)` in the layer unit.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FilledLeg {
    pub px: Px,
    pub qty: Qty,
    pub u_px: Px,
}

impl From<&Layer> for FilledLeg {
    fn from(layer: &Layer) -> Self {
        FilledLeg {
            px: layer.avg_px,
            qty: layer.qty,
            u_px: layer.u_px,
        }
    }
}

fn validate_leg(leg: &FilledLeg) -> Result<(), SizingError> {
    if leg.px.0 <= 0 || leg.qty.0 <= 0 || leg.u_px.0 <= 0 {
        return Err(SizingError::InvalidLeg);
    }
    Ok(())
}

/// `R_filled = Σ q_i · u_i` (RISK-00 1).
pub fn compute_r_filled(legs: &[FilledLeg]) -> Result<Money, SizingError> {
    let mut total = Money(0);
    for leg in legs {
        validate_leg(leg)?;
        total = total.checked_add(Money::notional(leg.u_px, leg.qty))?;
    }
    Ok(total)
}

/// Books one fill: `R_filled + q·u_px`, refused above `R0_plan` (RISK-00 1, T36).
pub fn record_fill_risk(
    r0_plan: Money,
    r_filled: Money,
    fill: &FilledLeg,
) -> Result<Money, SizingError> {
    validate_leg(fill)?;
    let next = r_filled.checked_add(Money::notional(fill.u_px, fill.qty))?;
    if next > r0_plan {
        return Err(SizingError::RFilledAboveR0Plan {
            r_filled: next,
            r0_plan,
        });
    }
    Ok(next)
}

/// Review denominators (SC-CORE "복기 기록: R_E(u 분모)와 R_I(|P − I| 분모) 둘 다").
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ReviewDenominators {
    /// Σ q·u(P).
    pub r_e: Money,
    /// Σ q·|P − I|.
    pub r_i: Money,
}

pub fn compute_review_denominators(
    legs: &[FilledLeg],
    thesis: Px,
) -> Result<ReviewDenominators, SizingError> {
    let r_e = compute_r_filled(legs)?;
    let mut r_i = Money(0);
    for leg in legs {
        let distance = Px(leg
            .px
            .checked_sub(thesis)?
            .0
            .checked_abs()
            .ok_or(NumError::Overflow { op: "|P − I|" })?);
        r_i = r_i.checked_add(Money::notional(distance, leg.qty))?;
    }
    Ok(ReviewDenominators { r_e, r_i })
}

/// Stop-out record after SCOUT only (T102): `−R_filled` with the `R0_plan` denominator.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StopOutReview {
    /// `−R_filled`.
    pub recorded_pnl: Money,
    pub r0_plan: Money,
    /// `−R_filled / R0_plan`, floored (e.g. −0.40 after a full SCOUT).
    pub r_of_plan: Rate,
}

pub fn build_stop_out_review(
    r0_plan: Money,
    r_filled: Money,
) -> Result<StopOutReview, SizingError> {
    if r0_plan.0 <= 0 {
        return Err(SizingError::R0PlanNotPositive { r0_plan });
    }
    if r_filled.0 < 0 || r_filled > r0_plan {
        return Err(SizingError::RFilledAboveR0Plan { r_filled, r0_plan });
    }
    let scaled = r_filled
        .0
        .checked_mul(i128::from(E8))
        .ok_or(NumError::Overflow {
            op: "R_filled × 1e8",
        })?;
    // −R_filled / R0_plan floored = −ceil(R_filled / R0_plan).
    let ceil = scaled.div_euclid(r0_plan.0) + i128::from(scaled.rem_euclid(r0_plan.0) != 0);
    let r_of_plan =
        Rate(-i64::try_from(ceil).map_err(|_| NumError::OutOfRange { target: "Rate" })?);
    Ok(StopOutReview {
        recorded_pnl: Money(-r_filled.0),
        r0_plan,
        r_of_plan,
    })
}

/// T46 verdict of one exit of every filled leg at `exit_px` by taker.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ExitLossAssessment {
    /// Price loss + entry fees + exit fee (negative = profit).
    pub loss: Money,
    /// `R0_plan × (1 + slip_allow)`, floored.
    pub allowed_loss: Money,
    /// `PROTECTION_SLIPPAGE_EXCESS` (T46): `loss > allowed_loss`.
    pub protection_slippage_excess: bool,
}

/// Realized loss when every filled leg exits at `exit_px` by taker (SC-CORE "1R 보장"; T46 (a) E
/// fill, (b) close-through exit). Within `R0_plan` for an exit at E; beyond only on a gap past E.
pub fn assess_exit_loss(
    side: Side,
    legs: &[FilledLeg],
    exit_px: Px,
    fees: FeeSchedule,
    r0_plan: Money,
    slip_allow: Rate,
) -> Result<ExitLossAssessment, SizingError> {
    let mut entry_notional = Money(0);
    let mut entry_fees = Money(0);
    let mut qty = Qty(0);
    for leg in legs {
        validate_leg(leg)?;
        let notional = Money::notional(leg.px, leg.qty);
        entry_notional = entry_notional.checked_add(notional)?;
        entry_fees =
            entry_fees.checked_add(settle_cash_flow(notional, fees.maker, CashFlow::Pay)?)?;
        qty = qty.checked_add(leg.qty)?;
    }
    let exit_notional = Money::notional(exit_px, qty);
    let exit_fee = settle_cash_flow(exit_notional, fees.taker, CashFlow::Pay)?;
    let price_loss = match side {
        Side::Long => entry_notional.checked_sub(exit_notional)?,
        Side::Short => exit_notional.checked_sub(entry_notional)?,
    };
    let loss = price_loss.checked_add(entry_fees)?.checked_add(exit_fee)?;
    let allowed_loss = r0_plan.checked_add(r0_plan.mul_rate(slip_allow, Rounding::Floor)?)?;
    Ok(ExitLossAssessment {
        loss,
        allowed_loss,
        protection_slippage_excess: loss > allowed_loss,
    })
}
