//! Alternative.me daily index → contrarian context, I47 A8, record only (I14).
use crate::data_axes::{
    AxisAssessment, AxisDirection, AxisReading, AxisRow, AxisUnknownReason, is_fresh,
    read_visible_tail, unavailable_tail,
};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, E8, Ts};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
pub struct SentimentRow {
    pub at_us: i64,
    pub available_at_us: i64,
    pub value: u8,
}
impl AxisRow for SentimentRow {
    fn at(&self) -> Ts {
        Ts(self.at_us)
    }
    fn available_at(&self) -> Ts {
        Ts(self.available_at_us)
    }
}

/// Brief/lead 2026-10-04; all cutoffs # unverified initial.
#[derive(Debug, Clone, Copy, Serialize)]
pub struct SentimentPolicy {
    pub fear_max: u8,
    pub greed_min: u8,
    pub max_age: Dur,
}
impl SentimentPolicy {
    pub const INITIAL: Self = Self {
        fear_max: 20,
        greed_min: 80,
        max_age: Dur(2 * Dur::DAY.0),
    };
}

pub fn evaluate_sentiment(
    rows: &[SentimentRow],
    at: Ts,
    policy: &SentimentPolicy,
) -> Option<AxisReading> {
    assess_sentiment(rows, at, policy).reading
}

pub fn assess_sentiment(rows: &[SentimentRow], at: Ts, policy: &SentimentPolicy) -> AxisAssessment {
    let Some(end) = read_visible_tail(rows, at) else {
        return unavailable_tail(rows, at, policy.max_age);
    };
    let row = &rows[end];
    let assessment = AxisAssessment::observed(row.at(), row.available_at(), policy.max_age);
    if row.value > 100 {
        return assessment.refuse(AxisUnknownReason::InvalidObservation);
    }
    if !is_fresh(row.at(), at, policy.max_age) {
        return assessment.refuse(AxisUnknownReason::Stale);
    }
    let direction = if row.value <= policy.fear_max {
        AxisDirection::SupportsLong
    } else if row.value >= policy.greed_min {
        AxisDirection::SupportsShort
    } else {
        AxisDirection::Silent
    };
    assessment.known(AxisReading {
        direction,
        value_e8: i64::from(row.value) * E8,
        available_at: row.available_at(),
        provenance: Provenance::CModelled,
    })
}
