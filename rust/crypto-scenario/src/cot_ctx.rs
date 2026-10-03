//! CFTC TFF Futures Only BTC/ETH context (I47 A7). Record only.
//! Both expected market codes of an as-of date are summed in base units in memory,
//! then leveraged-funds net / OI is snapped to e8. Incomplete weeks remain explicit
//! Unknown sentinels. The z uses up to 52 published weekly readings INCLUDING the current
//! week, population standard deviation. Incomplete historical weeks are skipped; the
//! CURRENT incomplete week or fewer than 26 published complete weeks is Unknown.
//! Historical revised source values remain B_RECONSTRUCTED; the rule output is C_MODELLED.
use crate::data_axes::{AxisDirection, AxisReading, AxisRow, is_fresh};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::convert::{e8_to_f64, stat_to_hash_e8};
use crypto_domain::num::{Dur, E8, Ts};
use serde::Serialize;

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct CotWeek {
    pub as_of_us: i64,
    pub release_at_us: i64,
    pub available_at_us: i64,
    pub net_oi_e8: Option<i64>,
}
impl AxisRow for CotWeek {
    fn at(&self) -> Ts {
        Ts(self.release_at_us)
    }
    fn available_at(&self) -> Ts {
        Ts(self.available_at_us)
    }
}
/// Brief/lead 2026-10-04, # unverified initial. Market codes from the integrated
/// producer crypto_etl.sources.cftc.MARKET_CODES (lead measurement 2026-10-03).
#[derive(Debug, Clone, Copy, Serialize)]
pub struct CotPolicy {
    pub history_weeks: usize,
    pub min_weeks: usize,
    pub cadence: Dur,
    pub max_age: Dur,
    pub extreme_z_e8: i64,
    pub btc_codes: [&'static str; 2],
    pub eth_codes: [&'static str; 2],
}
impl CotPolicy {
    pub const INITIAL: Self = Self {
        history_weeks: 52,
        min_weeks: 26,
        cadence: Dur(7 * Dur::DAY.0),
        max_age: Dur(14 * Dur::DAY.0),
        extreme_z_e8: 2 * E8,
        btc_codes: ["133741", "133742"],
        eth_codes: ["146021", "146022"],
    };
}

pub fn evaluate_cot(rows: &[CotWeek], at: Ts, policy: &CotPolicy) -> Option<AxisReading> {
    // A partially published newest week is Unknown; do not replace it with the older stance.
    let end = rows.partition_point(|row| row.at() <= at).checked_sub(1)?;
    let last = &rows[end];
    if !is_fresh(last.at(), at, policy.max_age) {
        return None;
    }
    if last.available_at() > at || last.net_oi_e8.is_none() {
        return None;
    }
    let mut published: Vec<_> = rows[..=end]
        .iter()
        .rev()
        .filter(|r| r.available_at() <= at && r.net_oi_e8.is_some())
        .take(policy.history_weeks)
        .collect();
    published.reverse();
    if published.len() < policy.min_weeks
        || published.windows(2).any(|p| {
            p[1].as_of_us
                .checked_sub(p[0].as_of_us)
                .filter(|d| *d > 0)
                .and_then(|d| d.checked_rem(policy.cadence.0))
                != Some(0)
        })
    {
        return None;
    }
    let values: Vec<f64> = published
        .iter()
        .map(|r| r.net_oi_e8.map(|value| e8_to_f64(i128::from(value))))
        .collect::<Option<_>>()?;
    let mean = values.iter().sum::<f64>() / values.len() as f64;
    let variance =
        values.iter().map(|x| (x - mean) * (x - mean)).sum::<f64>() / values.len() as f64;
    if !variance.is_finite() || variance <= 0.0 {
        return None;
    }
    let z = (e8_to_f64(i128::from(last.net_oi_e8?)) - mean) / variance.sqrt();
    let value_e8 = stat_to_hash_e8(z).ok()?;
    let direction = if value_e8 >= policy.extreme_z_e8 {
        AxisDirection::SupportsShort
    } else if value_e8 <= -policy.extreme_z_e8 {
        AxisDirection::SupportsLong
    } else {
        AxisDirection::Silent
    };
    Some(AxisReading {
        direction,
        value_e8,
        available_at: published.iter().map(|r| r.available_at()).max()?,
        provenance: Provenance::CModelled,
    })
}
