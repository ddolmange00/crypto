//! Closed-bar pullback proof from the common confirmed-swing producer, never an entry hit guess.
use super::program::{AtomReading, FactIssue};
use crate::recipe::package::{
    AvailableAt, Condition, ConditionAnchor, ConditionTf, Confirmation, EventDirection, Predicate,
    ResetCondition,
};
use crypto_domain::bar::BarRef;
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trigger::{PriceBasis, TriggerEventKind};
use serde::{Deserialize, Serialize};

/// Availability bars of the two confirmed pivots; the pivot extreme is not its availability.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PullbackProof {
    pub pullback: BarRef,
    pub internal: BarRef,
    pub internal_px: Px,
    pub close: Px,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ManagementConditionFrame {
    pub symbol: Symbol,
    pub side: Side,
    pub stf: Tf,
    pub opened_at: Ts,
    pub decision_at: Ts,
    pub bar: Option<BarRef>,
    pub pullback: Option<PullbackProof>,
}
impl ManagementConditionFrame {
    pub fn read(&self, condition: &Condition) -> AtomReading {
        let unknown = AtomReading::unknown;
        if condition.predicate != Predicate::Trigger(TriggerEventKind::PullbackResume)
            || condition.timeframe != ConditionTf::Stf
            || condition.anchor != ConditionAnchor::EntryZone
            || condition.direction != EventDirection::WithCard
            || condition.price_basis != PriceBasis::Bar
            || condition.confirmation != Confirmation::ClosedBar
            || condition.available_at != AvailableAt::BarClose
            || condition.reset_condition != ResetCondition::NextStfClose
        {
            return unknown(FactIssue::Unsupported);
        }
        if !condition.required_sequence.is_empty()
            && condition.required_sequence
                != [Predicate::Trigger(TriggerEventKind::NewSwingConfirmed)]
        {
            return unknown(FactIssue::Unsupported);
        }
        let (Some(bar), Some(proof)) = (&self.bar, &self.pullback) else {
            return unknown(FactIssue::Missing);
        };
        if [bar, &proof.pullback, &proof.internal]
            .iter()
            .any(|reference| {
                reference.symbol != self.symbol
                    || reference.tf != self.stf
                    || reference.close_time <= self.opened_at
            })
            || proof.internal_px.0 <= 0
            || proof.close.0 <= 0
        {
            return unknown(FactIssue::InvalidObservation);
        }
        if bar.close_time > self.decision_at
            || proof.pullback.close_time > self.decision_at
            || proof.internal.close_time > self.decision_at
        {
            return unknown(FactIssue::Future);
        }
        let Ok(valid_until) = self.stf.bar_close(bar.close_time) else {
            return unknown(FactIssue::InvalidObservation);
        };
        if self.decision_at >= valid_until {
            return unknown(FactIssue::Expired);
        }
        // The internal correction pivot precedes the new pullback pivot. The required swing
        // precedes the resume close; simultaneous confirmations cannot satisfy a sequence.
        if proof.pullback.close_time > bar.close_time
            || proof.internal.close_time >= proof.pullback.close_time
            || (!condition.required_sequence.is_empty()
                && proof.pullback.close_time >= bar.close_time)
        {
            return unknown(FactIssue::InvalidObservation);
        }
        let beyond = match self.side {
            Side::Long => proof.close > proof.internal_px,
            Side::Short => proof.close < proof.internal_px,
        };
        let mut reading = AtomReading::known(beyond, bar.close_time);
        reading.valid_until = Some(valid_until);
        reading
    }
}
