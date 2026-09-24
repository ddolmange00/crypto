//! Round numbers (STRATEGY §3 OBS-03 #5): a context partition for strength adjustment, never a
//! member or a zone (OBS-04 blocking table "라운드 … 아니오"). Semantics of Arm A
//! `structure/round_grid.py:136` `build_round_levels`, computed on the e8 grid with integers:
//! the unit is the power of ten with `mark / unit ∈ [10, 100)`, the grid is the unit multiples
//! `10·unit ..= 100·unit` inside the observed domain `[domain_lo, domain_hi]`, and a multiple of
//! `10·unit` is tier 2 (one more trailing zero). Arm A's float `log10` seed and ±1 search are not
//! needed: the decade is the digit count of the e8 integer.
use crypto_domain::num::Px;

use super::ProducerError;

/// Decimal tier of a round level (Arm A `RoundLevelFact.tier`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum RoundTier {
    /// Multiple of the unit.
    Unit,
    /// Multiple of ten units.
    TenUnits,
}

/// One round price of the observed domain.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct RoundLevel {
    pub price: Px,
    /// Grid step (the mark's decimal scale), shared by every level of one call.
    pub unit: Px,
    pub tier: RoundTier,
}

/// Grid multiples of the scale window (`10·unit ..= 100·unit`).
const LOWEST_MULTIPLE: i128 = 10;
const HIGHEST_MULTIPLE: i128 = 100;

/// Round levels of `[domain_lo, domain_hi]` at the decimal scale of `mark`, ascending. A domain
/// outside the scale window has none; a mark below `1e-7` has no unit on the e8 grid.
pub fn build_round_levels(
    mark: Px,
    domain_lo: Px,
    domain_hi: Px,
) -> Result<Vec<RoundLevel>, ProducerError> {
    if mark.0 <= 0 || domain_lo.0 <= 0 || domain_hi < domain_lo {
        return Err(ProducerError::RoundScale {
            rule: "mark > 0 and 0 < domain_lo <= domain_hi",
        });
    }
    let unit = compute_round_unit(mark.0)?;
    let first = LOWEST_MULTIPLE.max(ceil_div(i128::from(domain_lo.0), unit));
    let last = HIGHEST_MULTIPLE.min(i128::from(domain_hi.0).div_euclid(unit));
    let unit_px = Px(i64::try_from(unit).map_err(|_| ProducerError::RoundScale {
        rule: "unit exceeds the e8 price range",
    })?);
    let mut levels = Vec::new();
    for multiple in first..=last {
        let price = i64::try_from(multiple * unit).map_err(|_| ProducerError::RoundScale {
            rule: "round price exceeds the e8 price range",
        })?;
        levels.push(RoundLevel {
            price: Px(price),
            unit: unit_px,
            tier: if multiple % LOWEST_MULTIPLE == 0 {
                RoundTier::TenUnits
            } else {
                RoundTier::Unit
            },
        });
    }
    Ok(levels)
}

/// `10^e` (e8 units) with `10·10^e <= mark < 100·10^e`.
fn compute_round_unit(mark: i64) -> Result<i128, ProducerError> {
    let mut unit: i128 = 1;
    let mark = i128::from(mark);
    if mark < LOWEST_MULTIPLE {
        return Err(ProducerError::RoundScale {
            rule: "mark below 1e-7 has no decimal unit on the e8 grid",
        });
    }
    while mark >= HIGHEST_MULTIPLE * unit {
        unit *= 10;
    }
    Ok(unit)
}

fn ceil_div(value: i128, divisor: i128) -> i128 {
    let quotient = value.div_euclid(divisor);
    if value.rem_euclid(divisor) == 0 {
        quotient
    } else {
        quotient + 1
    }
}
