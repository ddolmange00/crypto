//! I47 B1/B2: cross-venue single-side OI and weighted SETTLED funding context.
//! Same funding family as RF4: count the family once. Record only (I14).
//! Require 24 contiguous complete closed-hour rows, each PIT-visible and with funding
//! for ALL expected OI venues. Mean weighted funding/hour × 8 is compared against
//! RF4's per-interval bound (0.0005/8h). Time-mean and this normalization are
//! # unverified initial (lead instruction 2026-10-04); never use estimated funding.
use crate::data_axes::{
    AxisAssessment, AxisDirection, AxisReading, AxisRow, AxisUnknownReason, is_fresh,
    read_visible_tail, unavailable_tail,
};
use crate::evidence::EvidencePolicy;
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Ts, Vol};
use serde::{Deserialize, Serialize, Serializer};

#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
pub struct OiAggregateRow {
    pub at_us: i64,
    pub available_at_us: i64,
    pub complete: bool,
    #[serde(serialize_with = "serialize_volume")]
    pub aggregate_single_base_e8: Option<i128>,
    pub weighted_funding_per_hour_e8: Option<i64>,
    pub venues_expected: Vec<String>,
    pub venues_present: Vec<String>,
    pub weighted_funding_venues: Vec<String>,
}
fn serialize_volume<S: Serializer>(value: &Option<i128>, s: S) -> Result<S::Ok, S::Error> {
    value.map(Vol).serialize(s)
}
impl AxisRow for OiAggregateRow {
    fn at(&self) -> Ts {
        Ts(self.at_us)
    }
    fn available_at(&self) -> Ts {
        Ts(self.available_at_us)
    }
}
/// Brief/lead 2026-10-04, # unverified initial except the reused RF4 extreme.
#[derive(Debug, Clone, Copy, Serialize)]
pub struct OiAggregatePolicy {
    pub window_hours: usize,
    pub cadence: Dur,
    pub max_age: Dur,
    pub interval_hours: i64,
    pub funding_extreme_e8: i64,
    pub venues: [&'static str; 2],
}
impl OiAggregatePolicy {
    pub const INITIAL: Self = Self {
        window_hours: 24,
        cadence: Dur::HOUR,
        max_age: Dur(2 * Dur::HOUR.0),
        interval_hours: 8,
        funding_extreme_e8: EvidencePolicy::INITIAL.rf4_funding_extreme.0,
        venues: ["binance", "bybit"],
    };
}

pub fn evaluate_oi_aggregate(
    rows: &[OiAggregateRow],
    at: Ts,
    policy: &OiAggregatePolicy,
) -> Option<AxisReading> {
    assess_oi_aggregate(rows, at, policy).reading
}
pub fn assess_oi_aggregate(
    rows: &[OiAggregateRow],
    at: Ts,
    policy: &OiAggregatePolicy,
) -> AxisAssessment {
    let Some(end) = read_visible_tail(rows, at) else {
        return unavailable_tail(rows, at, policy.max_age);
    };
    let last = &rows[end];
    let mut assessment = AxisAssessment::observed(last.at(), last.available_at(), policy.max_age);
    if !is_fresh(last.at(), at, policy.max_age) {
        return assessment.refuse(AxisUnknownReason::Stale);
    }
    let Some(start) = end
        .checked_add(1)
        .and_then(|n| n.checked_sub(policy.window_hours))
    else {
        return assessment.refuse(AxisUnknownReason::InsufficientHistory);
    };
    let Some(window) = rows.get(start..=end) else {
        return assessment.refuse(AxisUnknownReason::InsufficientHistory);
    };
    assessment.available_at = window.iter().map(AxisRow::available_at).max();
    if window
        .windows(2)
        .any(|p| p[1].at_us.checked_sub(p[0].at_us) != Some(policy.cadence.0))
    {
        return assessment.refuse(AxisUnknownReason::Gap);
    }
    let mut total = 0i128;
    for row in window {
        let all_venues = |v: &[String]| {
            v.len() == policy.venues.len()
                && policy
                    .venues
                    .iter()
                    .all(|venue| v.iter().any(|x| x == venue))
        };
        if row.available_at() > at {
            return assessment.refuse(AxisUnknownReason::NotYetAvailable);
        }
        if !row.complete
            || row.aggregate_single_base_e8.is_none_or(|v| v <= 0)
            || !all_venues(&row.venues_expected)
            || !all_venues(&row.venues_present)
            || !all_venues(&row.weighted_funding_venues)
        {
            return assessment.refuse(AxisUnknownReason::Incomplete);
        }
        let Some(rate) = row.weighted_funding_per_hour_e8 else {
            return assessment.refuse(AxisUnknownReason::Incomplete);
        };
        let Some(next) = total.checked_add(i128::from(rate)) else {
            return assessment.refuse(AxisUnknownReason::Arithmetic);
        };
        total = next;
    }
    let calculated = (|| {
        let scaled = total.checked_mul(i128::from(policy.interval_hours))?;
        let count = i128::try_from(policy.window_hours).ok()?;
        let bound = i128::from(policy.funding_extreme_e8).checked_mul(count)?;
        let direction = if scaled >= bound {
            AxisDirection::SupportsShort
        } else if scaled <= -bound {
            AxisDirection::SupportsLong
        } else {
            AxisDirection::Silent
        };
        Some(AxisReading {
            direction,
            value_e8: i64::try_from(scaled.checked_div(count)?).ok()?,
            available_at: window.iter().map(AxisRow::available_at).max()?,
            provenance: Provenance::CModelled,
        })
    })();
    match calculated {
        Some(reading) => assessment.known(reading),
        None => assessment.refuse(AxisUnknownReason::Arithmetic),
    }
}
