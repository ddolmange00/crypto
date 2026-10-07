//! Same-assessment I48 context, transported once through book, entry, management and checkpoint.
use super::{EvidenceProvider, EvidenceVerdict};
use crate::data_axes::{AxisAssessment, AxisDirection, AxisUnknownReason};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::Ts;
use crypto_domain::scenario::EvidenceSource;
use crypto_domain::symbol::Side;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum ContextSourceRef {
    #[serde(rename = "sentiment/fear_greed.v1.json")]
    FearGreed,
    #[serde(rename = "liquidity/stablecoin_supply.v1.json")]
    StablecoinLiquidity,
    #[serde(rename = "positioning/cftc_tff_<symbol>.v1.json")]
    CotPositioning,
    #[serde(rename = "cross_venue/oi_aggregate_<symbol>.v1.json")]
    OiAggregateFunding,
}
impl ContextSourceRef {
    pub const fn provider(self) -> EvidenceProvider {
        match self {
            Self::FearGreed => EvidenceProvider::FearGreed,
            Self::StablecoinLiquidity => EvidenceProvider::StablecoinLiquidity,
            Self::CotPositioning => EvidenceProvider::CotPositioning,
            Self::OiAggregateFunding => EvidenceProvider::OiAggregateFunding,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EvidenceObservation {
    pub provider: EvidenceProvider,
    pub family: super::EvidenceFamily,
    pub card_side: Side,
    pub source: EvidenceSource,
    pub source_ref: ContextSourceRef,
    pub assessed_at: Ts,
    pub source_at: Option<Ts>,
    pub available_at: Option<Ts>,
    pub valid_until: Option<Ts>,
    pub value_e8: Option<i64>,
    pub provenance: Option<Provenance>,
    pub verdict: EvidenceVerdict,
    pub unknown_reason: Option<AxisUnknownReason>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PackageEvidenceFrame {
    pub assessed_at: Ts,
    pub sentiment: AxisAssessment,
    pub liquidity: AxisAssessment,
    pub cot: AxisAssessment,
    pub oi_aggregate: AxisAssessment,
}
impl PackageEvidenceFrame {
    pub fn read(
        self,
        provider: EvidenceProvider,
        side: Side,
        at: Ts,
    ) -> Option<EvidenceObservation> {
        let (assessment, source_ref) = match provider {
            EvidenceProvider::FearGreed => (self.sentiment, ContextSourceRef::FearGreed),
            EvidenceProvider::StablecoinLiquidity => {
                (self.liquidity, ContextSourceRef::StablecoinLiquidity)
            }
            EvidenceProvider::CotPositioning => (self.cot, ContextSourceRef::CotPositioning),
            EvidenceProvider::OiAggregateFunding => {
                (self.oi_aggregate, ContextSourceRef::OiAggregateFunding)
            }
            _ => return None,
        };
        let mut observation = EvidenceObservation {
            provider,
            family: provider.family(),
            card_side: side,
            source: provider.source(),
            source_ref,
            assessed_at: self.assessed_at,
            source_at: assessment.source_at,
            available_at: assessment.available_at,
            valid_until: assessment.valid_until,
            value_e8: None,
            provenance: None,
            verdict: EvidenceVerdict::Unknown,
            unknown_reason: assessment.unknown_reason,
        };
        if self.assessed_at > at
            || assessment.source_at.is_some_and(|v| v > self.assessed_at)
            || assessment
                .available_at
                .is_some_and(|v| v > self.assessed_at)
        {
            observation.unknown_reason = Some(AxisUnknownReason::NotYetAvailable);
        } else if assessment.valid_until.is_some_and(|v| at >= v) {
            observation.unknown_reason = Some(AxisUnknownReason::Stale);
        } else if let Some(reading) = assessment.reading {
            if assessment.unknown_reason.is_some()
                || assessment.source_at.is_none()
                || assessment.valid_until.is_none()
                || assessment.available_at != Some(reading.available_at)
                || assessment
                    .source_at
                    .is_some_and(|v| v > reading.available_at)
                || reading.provenance != Provenance::CModelled
                || reading.available_at > at
            {
                observation.unknown_reason = Some(AxisUnknownReason::InvalidObservation);
            } else {
                observation.value_e8 = Some(reading.value_e8);
                observation.provenance = Some(reading.provenance);
                observation.verdict = match (reading.direction, side) {
                    (AxisDirection::Silent, _) => EvidenceVerdict::Silent,
                    (AxisDirection::SupportsLong, Side::Long)
                    | (AxisDirection::SupportsShort, Side::Short) => EvidenceVerdict::Supporting,
                    _ => EvidenceVerdict::Conflicting,
                };
                observation.unknown_reason = None;
            }
        } else if observation.unknown_reason.is_none() {
            observation.unknown_reason = Some(AxisUnknownReason::Missing);
        }
        Some(observation)
    }
}
