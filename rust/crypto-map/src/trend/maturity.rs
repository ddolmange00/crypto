//! ④ Maturity (STATE-01 ④; PLAN I25 C40-07 · C40-09 EXHAUSTED tag, T29b · T76).
//!
//! `LATE` ⇔ confirmed legs ≥ `late_legs` ∨ current leg ≥ `late_leg_multiple` × median; `EARLY` ⇔
//! confirmed legs ≤ `early_legs_max`; `MID` otherwise; `EXHAUSTED` ⇔ LATE ∧ failed extension ∧
//! `near_major`. Median = the last `maturity_median_legs` completed same-direction legs before the
//! current leg; fewer than `maturity_median_min` → `UNKNOWN`. Legs come from the structure side
//! (`swings`), so a direction flicker to TRANSITION keeps the count and only an opposite structure
//! confirmation resets it (T76).
//!
//! Decisions (canon silent):
//! - LATE is tested before EARLY: one leg ≥ 2 × median is LATE (an overextended first leg is not
//!   early);
//! - the median pool is the whole input's same-direction legs (not only the current trend's): the
//!   current trend alone has < 3 legs whenever it is EARLY or MID, so a trend-local pool would make
//!   every EARLY/MID trend UNKNOWN; an even pool uses the mean of the two middle legs, compared
//!   exactly as `2·current ≥ multiple·(a + b)`;
//! - failed extension = the last two swings of the side's kind (up: highs) differ by less than
//!   `failed_extension · A_s` (ceil), or the caller's leg-target BREAK_FAIL flag; without two such
//!   swings or without `A_s` it is not failed (EXHAUSTED is not claimed on missing input).
use crypto_domain::num::{E8, Px, Rounding};
use crypto_domain::trend::Maturity;

use super::swings::Swing;
use super::{TfTrend, TrendError, TrendSide};
use crate::policy::TrendPolicy;

/// Maturity of `trend` given ② `near_major` and whether the leg-target zone had a BREAK_FAIL.
pub fn evaluate_maturity(
    trend: &TfTrend,
    near_major: bool,
    leg_target_break_fail: bool,
    policy: &TrendPolicy,
) -> Result<Maturity, TrendError> {
    let Some(legs) = trend.legs.as_ref() else {
        return Ok(Maturity::Unknown);
    };
    let keep = usize::try_from(policy.maturity_median_legs).unwrap_or(usize::MAX);
    let min = usize::try_from(policy.maturity_median_min).unwrap_or(usize::MAX);
    let pool = &legs.prior_legs[legs.prior_legs.len().saturating_sub(keep)..];
    if pool.len() < min || pool.is_empty() {
        return Ok(Maturity::Unknown);
    }
    let twice_median = compute_twice_median(pool);
    let long_leg = i128::from(legs.current_leg.0) * 2 * i128::from(E8)
        >= i128::from(policy.late_leg_multiple.0) * twice_median;
    let late = legs.confirmed_legs >= policy.late_legs || long_leg;
    if !late {
        return Ok(if legs.confirmed_legs <= policy.early_legs_max {
            Maturity::Early
        } else {
            Maturity::Mid
        });
    }
    let failed = leg_target_break_fail || is_extension_failed(trend, legs.side, policy)?;
    Ok(if failed && near_major {
        Maturity::Exhausted
    } else {
        Maturity::Late
    })
}

/// `2 × median` of `pool` (non-empty) in e8 price units, exact.
fn compute_twice_median(pool: &[Px]) -> i128 {
    let mut sorted: Vec<i128> = pool.iter().map(|leg| i128::from(leg.0)).collect();
    sorted.sort();
    let middle = sorted.len() / 2;
    if sorted.len() % 2 == 1 {
        2 * sorted[middle]
    } else {
        sorted[middle - 1] + sorted[middle]
    }
}

/// Module-doc rule (without the BREAK_FAIL flag).
fn is_extension_failed(
    trend: &TfTrend,
    side: TrendSide,
    policy: &TrendPolicy,
) -> Result<bool, TrendError> {
    let Some(a_s) = trend.atr else {
        return Ok(false);
    };
    let up = side == TrendSide::Up;
    let mut kind = trend
        .structure
        .swings
        .iter()
        .rev()
        .filter(|swing| swing.high == up);
    let (Some(last), Some(prior)): (Option<&Swing>, Option<&Swing>) = (kind.next(), kind.next())
    else {
        return Ok(false);
    };
    let bound = Px::from_stat(policy.failed_extension.to_f64() * a_s, Rounding::Ceil)?;
    let extension = if up {
        last.price.0 - prior.price.0
    } else {
        prior.price.0 - last.price.0
    };
    Ok(extension < bound.0)
}
