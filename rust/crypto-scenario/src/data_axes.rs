//! I47 context axes. Pure readings; selected I48 package contexts never supply a size or score.
//! Unknown retains its source/time reason; a measured Silent reading has no card item.
use crypto_domain::envelope::Provenance;
use crypto_domain::num::Ts;
use crypto_domain::scenario::{EvidenceItem, EvidenceSource, EvidenceStance};
use crypto_domain::symbol::Side;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AxisDirection {
    SupportsLong,
    SupportsShort,
    Silent,
}

/// An axis statistic, snapped to e8 where applicable, with the latest input admission.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AxisReading {
    pub direction: AxisDirection,
    pub value_e8: i64,
    pub available_at: Ts,
    pub provenance: Provenance,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum AxisUnknownReason {
    Disabled,
    Missing,
    StructuralMissing,
    NotYetAvailable,
    Stale,
    InsufficientHistory,
    Incomplete,
    Gap,
    InvalidObservation,
    Arithmetic,
    DegenerateStatistic,
}

/// Exact result of one existing policy evaluation, including failures. No second reader runs.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AxisAssessment {
    pub reading: Option<AxisReading>,
    pub source_at: Option<Ts>,
    pub available_at: Option<Ts>,
    pub valid_until: Option<Ts>,
    pub unknown_reason: Option<AxisUnknownReason>,
}
impl AxisAssessment {
    pub fn unavailable(reason: AxisUnknownReason) -> Self {
        Self {
            reading: None,
            source_at: None,
            available_at: None,
            valid_until: None,
            unknown_reason: Some(reason),
        }
    }
    pub fn observed(source_at: Ts, available_at: Ts, max_age: crypto_domain::num::Dur) -> Self {
        // Existing freshness is inclusive at max_age; expiry is the next integer microsecond.
        let valid_until = source_at
            .0
            .checked_add(max_age.0)
            .and_then(|v| v.checked_add(1))
            .map(Ts);
        Self {
            source_at: Some(source_at),
            available_at: Some(available_at),
            valid_until,
            ..Self::unavailable(AxisUnknownReason::Arithmetic)
        }
    }
    pub fn known(mut self, reading: AxisReading) -> Self {
        self.available_at = Some(reading.available_at);
        if self.valid_until.is_some() {
            self.reading = Some(reading);
            self.unknown_reason = None;
        }
        self
    }
    pub fn refuse(mut self, reason: AxisUnknownReason) -> Self {
        self.reading = None;
        self.unknown_reason = Some(reason);
        self
    }
}

impl AxisReading {
    pub fn item(self, source: EvidenceSource, side: Side) -> Option<EvidenceItem> {
        let stance = match (self.direction, side) {
            (AxisDirection::Silent, _) => return None,
            (AxisDirection::SupportsLong, Side::Long)
            | (AxisDirection::SupportsShort, Side::Short) => EvidenceStance::Supporting,
            _ => EvidenceStance::Conflicting,
        };
        Some(EvidenceItem {
            source,
            stance,
            provenance: self.provenance,
            available_at: self.available_at,
        })
    }
}

/// Typed readings delivered through the existing macro/cross-venue transport. Selected package
/// facts and card lists share this assessment; no capability, size or score is supplied.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct DataAxisReadings {
    pub sentiment: Option<AxisReading>,
    pub liquidity: Option<AxisReading>,
    pub cot: Option<AxisReading>,
    pub oi_aggregate: Option<AxisReading>,
    /// Present only for the native one-pass I48 producer; legacy fixtures/artifacts retain None.
    pub package_evidence: Option<crate::evidence::context::PackageEvidenceFrame>,
}

impl DataAxisReadings {
    pub fn items(self, side: Side) -> impl Iterator<Item = EvidenceItem> {
        [
            (self.sentiment, EvidenceSource::FearGreed),
            (self.liquidity, EvidenceSource::StablecoinLiquidity),
            (self.cot, EvidenceSource::CotPositioning),
            (self.oi_aggregate, EvidenceSource::OiAggregateFunding),
        ]
        .into_iter()
        .filter_map(move |(reading, source)| reading.and_then(|r| r.item(source, side)))
    }
}

/// Timing contract for ascending observation series. Availability need not be monotonic:
/// a receipt-delayed historical row must not hide another row already published.
pub trait AxisRow {
    fn at(&self) -> Ts;
    fn available_at(&self) -> Ts;
}

pub fn read_visible_tail<R: AxisRow>(rows: &[R], at: Ts) -> Option<usize> {
    let end = rows.partition_point(|row| row.at() <= at);
    rows[..end].iter().rposition(|row| row.available_at() <= at)
}

pub fn unavailable_tail<R: AxisRow>(
    rows: &[R],
    at: Ts,
    max_age: crypto_domain::num::Dur,
) -> AxisAssessment {
    let end = rows.partition_point(|row| row.at() <= at);
    match end.checked_sub(1).and_then(|i| rows.get(i)) {
        Some(row) => AxisAssessment::observed(row.at(), row.available_at(), max_age)
            .refuse(AxisUnknownReason::NotYetAvailable),
        None => AxisAssessment::unavailable(if rows.is_empty() {
            AxisUnknownReason::Missing
        } else {
            AxisUnknownReason::NotYetAvailable
        }),
    }
}

pub fn is_fresh(observed: Ts, at: Ts, max_age: crypto_domain::num::Dur) -> bool {
    at.0.checked_sub(observed.0)
        .is_some_and(|age| age >= 0 && age <= max_age.0)
}
