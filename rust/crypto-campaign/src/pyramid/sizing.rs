//! Campaign emergency line and PYRAMID layer quantity (STRATEGY §6 MGMT-03 레이어 · 캠페인 lines;
//! §8 RISK-00 4; §5 SC-CORE 「사이징」 "PYRAMID 뒤에도 캠페인 합산 비상선 손실 ≤ R0_plan", I7; T36).
//! Pure.
//!
//! - Layer line: `q·(|P − E_rt| + slip) + f_m·P·q + f_t·E_rt·q + funding_add ≤ cap(n)`; the per-unit
//!   part is `sizing::compute_u_px(P, E_rt)` (`u` against `E_rt`, ceil) and `funding_add` is
//!   `fund_rate·P` per unit (ceil). `cap(n)` is `CampaignBudget::pyramid_layer_cap` — the limit
//!   lives in `reservation`, this module only solves for the quantity under it.
//! - Campaign line (long): `Σ q_i·(P_i − E_rt) + slip·Σq + f_t·E_rt·Σq ≤ R0_plan` (short:
//!   `E_rt − P_i`), over the filled legs plus the add.
//!
//! Rounding (ARCHITECTURE §5-2, toward less risk): per-unit terms ceil, quantities floor, then the
//! venue step / minimum (`InstrumentSpec::floor_qty`, never rounded up — T96). The exact campaign
//! line is re-checked after quantization.
use crypto_domain::instrument::{InstrumentSpec, QtyDenied};
use crypto_domain::num::{CashFlow, E8, Money, Px, Qty, Rate, settle_cash_flow};
use crypto_domain::symbol::Side;
use crypto_scenario::risk_geometry::CostTerms;

use super::{PyramidError, PyramidSkip};
use crate::feasibility::PositionLeg;
use crate::sizing::compute_u_px;

fn ceil_rate_of(px: Px, rate: Rate) -> Result<Px, PyramidError> {
    let product = i128::from(px.0) * i128::from(rate.0);
    let scale = i128::from(E8);
    let floor = product.div_euclid(scale);
    let ceil = if product.rem_euclid(scale) == 0 {
        floor
    } else {
        floor + 1
    };
    i64::try_from(ceil)
        .map(Px)
        .map_err(|_| PyramidError::Overflow)
}

/// Distance from `E_rt` to the entry on the profit side (long `P − E_rt`), signed.
fn profit_side_distance(side: Side, px: Px, e_rt: Px) -> Result<Px, PyramidError> {
    Ok(match side {
        Side::Long => px.checked_sub(e_rt)?,
        Side::Short => e_rt.checked_sub(px)?,
    })
}

/// MGMT-03 campaign line: the loss if every leg exits at `E_rt` with slip and the taker fee.
pub fn compute_campaign_emergency_loss(
    side: Side,
    legs: &[PositionLeg],
    e_rt: Px,
    slip: Px,
    taker: Rate,
) -> Result<Money, PyramidError> {
    if e_rt.0 <= 0 || slip.0 < 0 || taker.0 < 0 {
        return Err(PyramidError::InvalidInput("E_rt > 0, slip and taker >= 0"));
    }
    let mut loss = Money(0);
    let mut total = Qty(0);
    for leg in legs {
        if leg.px.0 <= 0 || leg.qty.0 <= 0 {
            return Err(PyramidError::InvalidInput(
                "filled legs have px > 0 and qty > 0",
            ));
        }
        let distance = profit_side_distance(side, leg.px, e_rt)?;
        loss = loss.checked_add(Money::notional(distance, leg.qty))?;
        total = total.checked_add(leg.qty)?;
    }
    let exit_fee = settle_cash_flow(Money::notional(e_rt, total), taker, CashFlow::Pay)?;
    Ok(loss
        .checked_add(Money::notional(slip, total))?
        .checked_add(exit_fee)?)
}

/// Inputs of [`size_layer`].
#[derive(Debug, Clone, Copy)]
pub struct LayerSizingInput<'a> {
    pub side: Side,
    pub post_px: Px,
    pub e_rt: Px,
    pub terms: CostTerms,
    /// `CampaignBudget::pyramid_layer_cap(n)`.
    pub layer_cap: Money,
    pub r0_plan: Money,
    /// Filled legs of the campaign (unfilled reservations excluded, T15).
    pub legs: &'a [PositionLeg],
    pub spec: &'a InstrumentSpec,
}

/// A sized PYRAMID layer.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LayerSize {
    pub qty: Qty,
    /// `u(P_add)` against `E_rt`, ceil (the future `Layer.u_px`).
    pub u_px: Px,
    /// `funding_add` over the expected hold, paid (ceil).
    pub funding: Money,
    /// Expected entry fee + funding of the leg (the T40 cost budget input).
    pub leg_cost: Money,
    /// `q·u + funding_add ≤ layer_cap`.
    pub layer_risk: Money,
    pub campaign_loss_after: Money,
}

fn floor_div_qty(amount: Money, per_unit: Px) -> Result<i64, PyramidError> {
    if amount.0 <= 0 {
        return Ok(0);
    }
    let units = amount.0.div_euclid(i128::from(per_unit.0));
    Ok(i64::try_from(units).unwrap_or(i64::MAX))
}

/// Largest venue quantity under both MGMT-03 lines, or the skip reason.
pub fn size_layer(
    input: &LayerSizingInput<'_>,
) -> Result<Result<LayerSize, PyramidSkip>, PyramidError> {
    let terms = &input.terms;
    let u_px = compute_u_px(input.post_px, input.e_rt, terms)?;
    let fund_px = ceil_rate_of(input.post_px, terms.fund_rate)?;
    let layer_unit = u_px.checked_add(fund_px)?;
    let distance = profit_side_distance(input.side, input.post_px, input.e_rt)?;
    let exit_fee_px = ceil_rate_of(input.e_rt, terms.fees.taker)?;
    let campaign_unit = distance.checked_add(terms.slip)?.checked_add(exit_fee_px)?;
    if layer_unit.0 <= 0 || campaign_unit.0 <= 0 {
        return Err(PyramidError::InvalidInput(
            "per-unit layer and campaign risk > 0",
        ));
    }
    let base = compute_campaign_emergency_loss(
        input.side,
        input.legs,
        input.e_rt,
        terms.slip,
        terms.fees.taker,
    )?;
    let layer_qty = floor_div_qty(input.layer_cap, layer_unit)?;
    let campaign_qty = floor_div_qty(input.r0_plan.checked_sub(base)?, campaign_unit)?;
    let qty = match input
        .spec
        .floor_qty(Qty(layer_qty.min(campaign_qty)), input.post_px)
    {
        Ok(qty) => qty,
        Err(QtyDenied::Num(error)) => return Err(error.into()),
        Err(QtyDenied::BelowMinQty { .. } | QtyDenied::BelowMinNotional { .. }) => {
            return Ok(Err(PyramidSkip::BelowVenueMinimum {
                layer_qty: Qty(layer_qty),
                campaign_qty: Qty(campaign_qty),
            }));
        }
    };
    let notional = Money::notional(input.post_px, qty);
    let funding = settle_cash_flow(notional, terms.fund_rate, CashFlow::Pay)?;
    let entry_fee = settle_cash_flow(notional, terms.fees.maker, CashFlow::Pay)?;
    let layer_risk = Money::notional(u_px, qty).checked_add(funding)?;
    let mut legs = input.legs.to_vec();
    legs.push(PositionLeg {
        px: input.post_px,
        qty,
    });
    let campaign_loss_after = compute_campaign_emergency_loss(
        input.side,
        &legs,
        input.e_rt,
        terms.slip,
        terms.fees.taker,
    )?;
    if layer_risk > input.layer_cap || campaign_loss_after > input.r0_plan {
        return Ok(Err(PyramidSkip::OverLimit {
            layer_risk,
            campaign_loss_after,
        }));
    }
    Ok(Ok(LayerSize {
        qty,
        u_px,
        funding,
        leg_cost: entry_fee.checked_add(funding)?,
        layer_risk,
        campaign_loss_after,
    }))
}
