//! DefiLlama total circulating USD → 30-day supply context, I47 A5, record only.
//! Source supply stays i128 throughout; percentage arithmetic is checked integer e8.
//! Every intervening daily observation must be published; gaps are Unknown, never filled.
use crate::data_axes::{
    AxisAssessment, AxisDirection, AxisReading, AxisRow, AxisUnknownReason, is_fresh,
    read_visible_tail, unavailable_tail,
};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, E8, Ts, Vol};
use serde::{Deserialize, Deserializer, Serialize};

fn deserialize_supply<'de, D: Deserializer<'de>>(d: D) -> Result<Vol, D::Error> {
    i128::deserialize(d).map(Vol)
}
#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
pub struct SupplyRow {
    pub at_us: i64,
    pub available_at_us: i64,
    #[serde(deserialize_with = "deserialize_supply")]
    pub total_circulating_usd_e8: Vol,
}
impl AxisRow for SupplyRow {
    fn at(&self) -> Ts {
        Ts(self.at_us)
    }
    fn available_at(&self) -> Ts {
        Ts(self.available_at_us)
    }
}
/// Brief/lead 2026-10-04; all cutoffs # unverified initial.
#[derive(Debug, Clone, Copy, Serialize)]
pub struct LiquidityPolicy {
    pub change_days: usize,
    pub cadence: Dur,
    pub long_change_e8: i64,
    pub short_change_e8: i64,
    pub max_age: Dur,
}
impl LiquidityPolicy {
    pub const INITIAL: Self = Self {
        change_days: 30,
        cadence: Dur::DAY,
        long_change_e8: 2 * E8 / 100,
        short_change_e8: -E8 / 100,
        // Row D (at = D 00:00 UTC) becomes visible at D+30h (`stablecoin_liquidity.py`
        // available_at = at + DAY + PUBLISH_LAG 6h) and is superseded by row D+1 at D+54h; a
        // 2-day age refused every row for the last 6h of each day (STALE with complete data).
        max_age: Dur(2 * Dur::DAY.0 + 6 * Dur::HOUR.0),
    };
}
pub fn evaluate_liquidity(
    rows: &[SupplyRow],
    at: Ts,
    policy: &LiquidityPolicy,
) -> Option<AxisReading> {
    assess_liquidity(rows, at, policy).reading
}
pub fn assess_liquidity(rows: &[SupplyRow], at: Ts, policy: &LiquidityPolicy) -> AxisAssessment {
    let Some(end) = read_visible_tail(rows, at) else {
        return unavailable_tail(rows, at, policy.max_age);
    };
    let last = &rows[end];
    let mut assessment = AxisAssessment::observed(last.at(), last.available_at(), policy.max_age);
    if !is_fresh(last.at(), at, policy.max_age) {
        return assessment.refuse(AxisUnknownReason::Stale);
    }
    let Some(start) = end.checked_sub(policy.change_days) else {
        return assessment.refuse(AxisUnknownReason::InsufficientHistory);
    };
    let window = &rows[start..=end];
    assessment.available_at = window.iter().map(AxisRow::available_at).max();
    if window.iter().any(|r| r.available_at() > at) {
        return assessment.refuse(AxisUnknownReason::NotYetAvailable);
    }
    if window.iter().any(|r| r.total_circulating_usd_e8.0 <= 0) {
        return assessment.refuse(AxisUnknownReason::InvalidObservation);
    }
    if window
        .windows(2)
        .any(|p| p[1].at_us.checked_sub(p[0].at_us) != Some(policy.cadence.0))
    {
        return assessment.refuse(AxisUnknownReason::Gap);
    }
    let calculated = (|| {
        let first = rows[start].total_circulating_usd_e8.0;
        let change = last.total_circulating_usd_e8.0.checked_sub(first)?;
        let scaled = change.checked_mul(i128::from(E8))?;
        let value_e8 = i64::try_from(scaled.checked_div(first)?).ok()?;
        // Compare the exact numerator, so rounding cannot turn a sub-threshold change into a stance.
        let direction = if scaled >= first.checked_mul(i128::from(policy.long_change_e8))? {
            AxisDirection::SupportsLong
        } else if scaled <= first.checked_mul(i128::from(policy.short_change_e8))? {
            AxisDirection::SupportsShort
        } else {
            AxisDirection::Silent
        };
        Some(AxisReading {
            direction,
            value_e8,
            available_at: window.iter().map(AxisRow::available_at).max()?,
            provenance: Provenance::CModelled,
        })
    })();
    match calculated {
        Some(reading) => assessment.known(reading),
        None => assessment.refuse(AxisUnknownReason::Arithmetic),
    }
}
