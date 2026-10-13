//! PIT observations for package predicates; absence and expiry are explicit unknown values.
use super::expression::Fact;
use super::program::{AtomReading, FactIssue};
use crate::tags::SymbolCapabilities;
use crypto_domain::capability::Capability;
use crypto_domain::level::{AnchorLine, Grade, LevelEventKind, LsmPhase};
use crypto_domain::num::Ts;
use crypto_domain::scenario::CardVariant;
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Direction, Health, Maturity, TrendContext};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct Observation<T> {
    pub value: T,
    pub available_at: Ts,
    pub valid_until: Option<Ts>,
}
impl<T: Copy> Observation<T> {
    fn compare(self, expected: T, at: Ts) -> AtomReading
    where
        T: PartialEq,
    {
        AtomReading {
            valid_until: self.valid_until,
            ..AtomReading::known(self.value == expected, self.available_at)
        }
        .assess_at(at)
    }
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct TrendObservation {
    pub tf: Tf,
    pub value: Option<TrendContext>,
    pub available_at: Ts,
    pub valid_until: Ts,
}

#[derive(Debug, Clone, Copy, Default)]
pub struct FactSnapshot<'a> {
    pub trends: &'a [TrendObservation],
    pub capabilities: Option<&'a SymbolCapabilities>,
    pub alignment: Option<Observation<Alignment>>,
    pub grade: Option<Observation<Grade>>,
    /// D-71: STRUCTURE for a structure view, the line for an overlay view (D-70).
    pub anchor_line: Option<Observation<AnchorLine>>,
    pub phase: Option<Observation<LsmPhase>>,
    pub event: Option<Observation<LevelEventKind>>,
    pub variant: Option<Observation<CardVariant>>,
    pub context_evidence: Option<(
        crate::evidence::context::PackageEvidenceFrame,
        crypto_domain::symbol::Side,
    )>,
}
fn compare<T: Copy + PartialEq>(
    observation: Option<Observation<T>>,
    expected: T,
    at: Ts,
) -> AtomReading {
    observation.map_or_else(
        || AtomReading::unknown(FactIssue::Missing),
        |v| v.compare(expected, at),
    )
}
impl FactSnapshot<'_> {
    fn trend<T: Copy + PartialEq>(
        &self,
        tf: Tf,
        expected: T,
        at: Ts,
        select: impl FnOnce(TrendContext) -> Option<T>,
    ) -> AtomReading {
        let mut matches = self.trends.iter().filter(|v| v.tf == tf);
        let Some(observed) = matches.next() else {
            return AtomReading::unknown(FactIssue::Missing);
        };
        if matches.next().is_some() {
            return AtomReading::unknown(FactIssue::Ambiguous);
        }
        let unknown = |issue| {
            AtomReading {
                available_at: Some(observed.available_at),
                valid_until: Some(observed.valid_until),
                ..AtomReading::unknown(issue)
            }
            .assess_at(at)
        };
        let Some(value) = observed.value else {
            return unknown(FactIssue::Missing);
        };
        if value.tf != observed.tf {
            return unknown(FactIssue::InvalidObservation);
        }
        let Some(value) = select(value) else {
            return unknown(FactIssue::Missing);
        };
        Observation {
            value,
            available_at: observed.available_at,
            valid_until: Some(observed.valid_until),
        }
        .compare(expected, at)
    }
    pub fn read(&self, fact: &Fact, at: Ts) -> AtomReading {
        match fact {
            Fact::Always(value) => AtomReading::known(*value, at),
            Fact::Direction(f) => self.trend(f.timeframe, f.value, at, |v| {
                (v.direction != Direction::Unknown).then_some(v.direction)
            }),
            Fact::Health(f) => self.trend(f.timeframe, f.value, at, |v| {
                (v.health != Health::Unknown).then_some(v.health)
            }),
            Fact::Maturity(f) => self.trend(f.timeframe, f.value, at, |v| {
                (v.maturity != Maturity::Unknown).then_some(v.maturity)
            }),
            Fact::Alignment(v) => compare(self.alignment, *v, at),
            Fact::Grade(v) => compare(self.grade, *v, at),
            Fact::AnchorLine(v) => compare(self.anchor_line, *v, at),
            Fact::LevelPhase(v) => compare(self.phase, *v, at),
            Fact::LevelEvent(v) => compare(self.event, *v, at),
            Fact::Variant(v) => compare(self.variant, *v, at),
            Fact::Capability(f) => {
                let Some(caps) = self.capabilities else {
                    return AtomReading::unknown(FactIssue::Missing);
                };
                let value = match f.capability {
                    Capability::Ohlcv1m => caps.bars.get(&Tf::M1).copied(),
                    Capability::BookTicker => Some(caps.book),
                    Capability::Funding => Some(caps.funding),
                    _ => None,
                };
                value.map_or_else(
                    || AtomReading::unknown(FactIssue::Unsupported),
                    |v| AtomReading::known(v == f.state, at),
                )
            }
            Fact::Evidence(selection) => {
                let Some(provider) = selection
                    .provider()
                    .filter(|_| selection.is_selected_for(selection.phase))
                else {
                    return AtomReading::unknown(FactIssue::RecordOnly);
                };
                let Some((frame, side)) = self.context_evidence else {
                    return AtomReading::unknown(FactIssue::Missing);
                };
                read_context_evidence(frame, provider, side, selection.stance, at)
            }
        }
    }
}

pub fn read_context_evidence(
    frame: crate::evidence::context::PackageEvidenceFrame,
    provider: crate::evidence::EvidenceProvider,
    side: crypto_domain::symbol::Side,
    stance: crypto_domain::scenario::EvidenceStance,
    at: Ts,
) -> AtomReading {
    use crate::data_axes::AxisUnknownReason as U;
    use crate::evidence::EvidenceVerdict as V;
    use crypto_domain::scenario::EvidenceStance as S;
    let Some(observation) = frame.read(provider, side, at) else {
        return AtomReading::unknown(FactIssue::RecordOnly);
    };
    let issue = observation.unknown_reason.map(|reason| match reason {
        U::NotYetAvailable => FactIssue::Future,
        U::Stale => FactIssue::Expired,
        U::InvalidObservation | U::Arithmetic | U::DegenerateStatistic => {
            FactIssue::InvalidObservation
        }
        _ => FactIssue::Missing,
    });
    let truth = if observation.verdict == V::Unknown {
        super::program::Truth::Unknown
    } else {
        super::program::Truth::from_bool(matches!(
            (observation.verdict, stance),
            (V::Supporting, S::Supporting) | (V::Conflicting, S::Conflicting)
        ))
    };
    AtomReading {
        truth,
        available_at: observation.available_at,
        valid_until: observation.valid_until,
        issue,
        evidence: Some(observation),
    }
    .assess_at(at)
}
