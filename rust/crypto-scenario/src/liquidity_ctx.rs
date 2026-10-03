//! DefiLlama total circulating USD → 30-day supply context, I47 A5, record only.
//! Source supply stays i128 throughout; percentage arithmetic is checked integer e8.
//! Every intervening daily observation must be published; gaps are Unknown, never filled.
use crate::data_axes::{AxisDirection, AxisReading, AxisRow, is_fresh, read_visible_tail};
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
        max_age: Dur(2 * Dur::DAY.0),
    };
}
pub fn evaluate_liquidity(
    rows: &[SupplyRow],
    at: Ts,
    policy: &LiquidityPolicy,
) -> Option<AxisReading> {
    let end = read_visible_tail(rows, at)?;
    let start = end.checked_sub(policy.change_days)?;
    let window = &rows[start..=end];
    let last = window.last()?;
    if !is_fresh(last.at(), at, policy.max_age)
        || window
            .iter()
            .any(|r| r.available_at() > at || r.total_circulating_usd_e8.0 <= 0)
        || window
            .windows(2)
            .any(|p| p[1].at_us.checked_sub(p[0].at_us) != Some(policy.cadence.0))
    {
        return None;
    }
    let first = window.first()?.total_circulating_usd_e8.0;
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
}
