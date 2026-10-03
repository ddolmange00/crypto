//! I47 context axes. Pure, record only (I14): never size, rank, gate or automatic exit.
//! Unknown is represented by no reading; a measured Silent reading has no card item.
use crypto_domain::envelope::Provenance;
use crypto_domain::num::Ts;
use crypto_domain::scenario::{EvidenceItem, EvidenceSource, EvidenceStance};
use crypto_domain::symbol::Side;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AxisDirection {
    SupportsLong,
    SupportsShort,
    Silent,
}

/// An axis statistic, snapped to e8 where applicable, with the latest input admission.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AxisReading {
    pub direction: AxisDirection,
    pub value_e8: i64,
    pub available_at: Ts,
    pub provenance: Provenance,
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

/// Typed readings delivered through the existing macro/cross-venue transport, then recorded
/// only by the scenario book. No capability or management provider is changed.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct DataAxisReadings {
    pub sentiment: Option<AxisReading>,
    pub liquidity: Option<AxisReading>,
    pub cot: Option<AxisReading>,
    pub oi_aggregate: Option<AxisReading>,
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

pub fn is_fresh(observed: Ts, at: Ts, max_age: crypto_domain::num::Dur) -> bool {
    at.0.checked_sub(observed.0)
        .is_some_and(|age| age >= 0 && age <= max_age.0)
}
