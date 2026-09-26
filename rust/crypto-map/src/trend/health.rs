//! ③ Health (STATE-01 ③): efficiency ratio, retracement depth and swing-leg symmetry, each measured
//! against the structure side, never merged into one score.
//!
//! Rule (canon silent on the cut combination, decision recorded here and in the `trend` module
//! docs): UNKNOWN without a structure side, without `er_bars + 1` contiguous closes, or without a
//! measurable impulse leg; BROKEN when the retracement is deeper than `retrace_invalid` (the
//! continuation-invalid candidate, `01_flow_V3/04_scenario/Goal.md:693`); WEAKENING when the
//! signed ER is weak (TrendPolicy `er_bars`) or the legs are asymmetric; HEALTHY otherwise. A
//! shallow retracement is reported but is not a defect (Goal.md:692 speaks of the entry R:R, not of
//! trend health). Leg symmetry abstains below two legs since the origin, so an EARLY trend is not
//! UNKNOWN for that alone.
use crypto_domain::bar::Bar;
use crypto_domain::num::{E8, Px, Rate};
use crypto_domain::trend::Health;

use super::indicators::{Efficiency, compute_efficiency};
use super::swings::{LegState, StructureState, compute_extreme};
use super::{TrendError, TrendSide};
use crate::policy::TrendPolicy;

/// Retracement depth class of the current pullback.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RetracementClass {
    /// Below `retrace_shallow`.
    Shallow,
    Normal,
    /// Deeper than `retrace_invalid`: continuation-invalid candidate.
    ContinuationInvalid,
}

/// The three health readings.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct HealthReadings {
    pub side: Option<TrendSide>,
    pub efficiency: Option<Efficiency>,
    /// `(extreme − close) / (extreme − swing)` of the leg from the last opposite-kind swing.
    pub retracement_f64: Option<f64>,
    pub retracement: Option<RetracementClass>,
    /// `None` below two legs since the origin (abstains).
    pub legs_asymmetric: Option<bool>,
}

/// Readings at the last bar. `tail_closes` = closes of the trailing contiguous run.
pub fn compute_health_readings(
    bars: &[Bar],
    tail_closes: &[Px],
    structure: &StructureState,
    legs: Option<&LegState>,
    policy: &TrendPolicy,
) -> Result<HealthReadings, TrendError> {
    let side = structure.side();
    let up = side == Some(TrendSide::Up);
    let efficiency = side.and_then(|_| compute_efficiency(tail_closes, policy.er_bars, up));
    let depth = match side {
        Some(_) => compute_retracement(bars, structure, up)?,
        None => None,
    };
    let retracement = depth.map(|(pullback, leg)| {
        if is_ratio_above(pullback, leg, policy.retrace_invalid) {
            RetracementClass::ContinuationInvalid
        } else if is_ratio_below(pullback, leg, policy.retrace_shallow) {
            RetracementClass::Shallow
        } else {
            RetracementClass::Normal
        }
    });
    let legs_asymmetric = legs.and_then(|legs| match legs.legs_since_origin.as_slice() {
        [.., previous, last] => Some(is_ratio_below(*last, *previous, policy.leg_symmetry_min)),
        _ => None,
    });
    Ok(HealthReadings {
        side,
        efficiency,
        retracement_f64: depth.map(|(pullback, leg)| pullback.to_f64() / leg.to_f64()),
        retracement,
        legs_asymmetric,
    })
}

/// Module-doc rule.
pub fn evaluate_health(readings: &HealthReadings) -> Health {
    let (Some(_), Some(efficiency), Some(retracement)) =
        (readings.side, readings.efficiency, readings.retracement)
    else {
        return Health::Unknown;
    };
    if retracement == RetracementClass::ContinuationInvalid {
        Health::Broken
    } else if efficiency.weak || readings.legs_asymmetric == Some(true) {
        Health::Weakening
    } else {
        Health::Healthy
    }
}

/// `(pullback, leg)` from the last swing of the opposite kind (up: the last low) to the running
/// extreme since it; `None` without such a swing or for a zero leg.
fn compute_retracement(
    bars: &[Bar],
    structure: &StructureState,
    up: bool,
) -> Result<Option<(Px, Px)>, TrendError> {
    let Some(start) = structure.swings.iter().rev().find(|swing| swing.high != up) else {
        return Ok(None);
    };
    let (Some(extreme), Some(last)) = (compute_extreme(&bars[start.index..], up), bars.last())
    else {
        return Err(TrendError::Input {
            rule: "a swing lies inside the bars",
        });
    };
    let (leg, pullback) = if up {
        (extreme.0 - start.price.0, extreme.0 - last.close.0)
    } else {
        (start.price.0 - extreme.0, last.close.0 - extreme.0)
    };
    Ok((leg > 0).then_some((Px(pullback), Px(leg))))
}

/// `numerator / denominator > rate` exactly (denominator > 0).
fn is_ratio_above(numerator: Px, denominator: Px, rate: Rate) -> bool {
    i128::from(numerator.0) * i128::from(E8) > i128::from(rate.0) * i128::from(denominator.0)
}

/// `numerator / denominator < rate` exactly (denominator > 0).
pub(crate) fn is_ratio_below(numerator: Px, denominator: Px, rate: Rate) -> bool {
    i128::from(numerator.0) * i128::from(E8) < i128::from(rate.0) * i128::from(denominator.0)
}
