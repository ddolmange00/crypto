//! Typed producer references for pinned thesis, common protection and optional RF degradation.
use super::management_axes::ManagementAxis;
use super::management_conditions::ManagementConditionFrame;
use super::management_event_conditions::validate_event;
use super::management_event_conditions::{PinnedVoidProof, TargetAxisProof};
use super::program::{AtomReading, FactIssue};
use crate::evidence::{EvidenceRecord, EvidenceVerdict, UnknownCause};
use crate::recipe::package::{
    AvailableAt, Condition, ConditionAnchor, ConditionTf, Confirmation, EventDirection, Predicate,
    ProtectionEvent, ResetCondition,
};
use crate::thesis::ThesisEmission;
use crypto_domain::bar::BarRef;
use crypto_domain::ids::{CampaignId, EpisodeId, LevelTrackId};
use crypto_domain::level::{LevelEvent, LevelEventKind};
use crypto_domain::num::{Px, Ts};
use crypto_domain::shadow::{MarkSource, StopLine};
use crypto_domain::trigger::{PinnedEpisode, PriceBasis, TriggerEventKind};
use serde::Serialize;

#[derive(Debug, Clone, Serialize)]
pub struct PinnedAxisProof {
    pub campaign_id: CampaignId,
    pub card_kind: crypto_domain::scenario::CardKind,
    pub track_id: LevelTrackId,
    pub pinned_episode: PinnedEpisode,
    pub current_episode: EpisodeId,
    pub observed_at: Option<Ts>,
    pub risk_active: bool,
    pub touch: Option<LevelEvent>,
    pub close_break: Option<LevelEvent>,
    pub break_void: Option<PinnedVoidProof>,
    pub emissions: Vec<ThesisEmission>,
}

/// The common protection selector supplies its actual S1/S2/S3/S4 tag and historical line.
/// LAST_1M/PROT_UNION remain explicitly tagged common protection reconstructions, not raw MARK.
#[derive(Debug, Clone, Copy, Serialize)]
pub struct ManagementMarkProof {
    pub minute: BarRef,
    pub source: MarkSource,
    pub union_last: bool,
    pub line: StopLine,
    pub effective_from: Ts,
    pub available_at: Ts,
    pub breached: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct ManagementAxisFrame {
    pub frame: ManagementConditionFrame,
    pub closed_bar: Option<BarRef>,
    pub thesis: Option<PinnedAxisProof>,
    pub target: Option<TargetAxisProof>,
    pub mark: Option<ManagementMarkProof>,
    pub new_trail_swing: Option<Px>,
    pub stf_swing_observed: bool,
    pub providers_at: Option<Ts>,
    pub providers: Vec<EvidenceRecord>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub context_evidence: Option<crate::evidence::context::PackageEvidenceFrame>,
}

impl ManagementAxisFrame {
    /// Same typed producers for when predicates; raw RF readings retain record-only authority.
    pub fn read_program(&self, c: &Condition) -> AtomReading {
        use Predicate as P;
        match (c.anchor, c.predicate) {
            (_, P::EvidenceConflict(_)) => AtomReading::unknown(FactIssue::RecordOnly),
            (_, P::Protection(ProtectionEvent::ERtBreach)) => self.read_mark(c),
            (ConditionAnchor::PinnedZone, P::Trigger(TriggerEventKind::CloseBreak)) => {
                self.read_risk(c)
            }
            (ConditionAnchor::PinnedZone, _) => self.read_hard(c),
            (ConditionAnchor::EntryZone, P::LevelEvent(LevelEventKind::BreakVoid)) => {
                self.read_break_void(c)
            }
            (ConditionAnchor::TargetZone, _) => self.read_target(c),
            (ConditionAnchor::BuildZone, P::Trigger(TriggerEventKind::NewSwingConfirmed)) => {
                self.read_swing(c)
            }
            (ConditionAnchor::EntryZone, P::Trigger(TriggerEventKind::PullbackResume)) => {
                self.frame.read(c)
            }
            _ => AtomReading::unknown(FactIssue::Unsupported),
        }
    }

    pub fn read(&self, axis: ManagementAxis, c: &Condition) -> AtomReading {
        use ManagementAxis as A;
        match (axis, c.predicate) {
            (A::Emergency, Predicate::Protection(ProtectionEvent::ERtBreach)) => self.read_mark(c),
            (A::Hard, _) => self.read_hard(c),
            (A::Soft | A::Add, Predicate::Trigger(TriggerEventKind::CloseBreak)) => {
                self.read_risk(c)
            }
            (A::Soft | A::Add, Predicate::EvidenceConflict(_)) => self.read_evidence(c),
            (A::Soft | A::Add, Predicate::LevelEvent(LevelEventKind::BreakVoid)) => {
                self.read_break_void(c)
            }
            (
                A::Continuation,
                Predicate::LevelEvent(LevelEventKind::Accept)
                | Predicate::Trigger(TriggerEventKind::RetestHold | TriggerEventKind::RetestReject),
            ) => self.read_target(c),
            (A::Continuation, Predicate::Trigger(TriggerEventKind::PullbackResume)) => {
                self.frame.read(c)
            }
            (A::Continuation, Predicate::Trigger(TriggerEventKind::NewSwingConfirmed)) => {
                self.read_swing(c)
            }
            _ => AtomReading::unknown(FactIssue::Unsupported),
        }
    }

    pub(super) fn closed_reading(&self, value: bool) -> AtomReading {
        let Some(after_fill) = self.frame.opened_at.0.checked_add(1).map(Ts) else {
            return AtomReading::unknown(FactIssue::InvalidObservation);
        };
        self.read_closed_bar_since(value, after_fill)
    }

    fn read_closed_bar_since(&self, value: bool, earliest: Ts) -> AtomReading {
        let Some(bar) = &self.closed_bar else {
            return AtomReading::unknown(FactIssue::Missing);
        };
        if bar.symbol != self.frame.symbol || bar.tf != self.frame.stf || bar.close_time < earliest
        {
            return AtomReading::unknown(FactIssue::InvalidObservation);
        }
        let Ok(end) = bar.tf.bar_close(bar.close_time) else {
            return AtomReading::unknown(FactIssue::InvalidObservation);
        };
        AtomReading {
            valid_until: Some(end),
            ..AtomReading::known(value, bar.close_time)
        }
        .assess_at(self.frame.decision_at)
    }

    fn is_pinned_bar_condition(c: &Condition, reset: ResetCondition) -> bool {
        c.timeframe == ConditionTf::Stf
            && c.anchor == ConditionAnchor::PinnedZone
            && c.direction == EventDirection::AgainstCard
            && c.price_basis == PriceBasis::Bar
            && c.confirmation == Confirmation::ClosedBar
            && c.reset_condition == reset
    }

    fn read_risk(&self, c: &Condition) -> AtomReading {
        if !Self::is_pinned_bar_condition(c, ResetCondition::NextStfClose)
            || c.available_at != AvailableAt::BarClose
            || !c.required_sequence.is_empty()
        {
            return AtomReading::unknown(FactIssue::Unsupported);
        }
        let Some(proof) = &self.thesis else {
            return AtomReading::unknown(FactIssue::Missing);
        };
        if proof.risk_active {
            let Some(event) = proof.close_break else {
                return AtomReading::unknown(FactIssue::Missing);
            };
            if event.kind != LevelEventKind::CloseBreak || event.episode_id != proof.current_episode
            {
                return AtomReading::unknown(FactIssue::InvalidObservation);
            }
            if let Err(issue) =
                validate_event(self, &event, proof.track_id, proof.pinned_episode.view_id)
            {
                return AtomReading::unknown(issue);
            }
            // A copied first-fill BROKEN_PROV state already has this actual risk. It is not
            // a new post-entry swing or a pair death. Admit its same-close observation only;
            // the ordinary closed-bar conditions remain strictly after the fill.
            if proof.observed_at == Some(self.frame.opened_at)
                && self
                    .closed_bar
                    .as_ref()
                    .is_some_and(|bar| bar.close_time == self.frame.opened_at)
            {
                return self.read_closed_bar_since(true, self.frame.opened_at);
            }
        }
        self.pinned_closed_reading(proof.risk_active)
    }

    fn read_swing(&self, c: &Condition) -> AtomReading {
        if c.timeframe != ConditionTf::Stf
            || c.anchor != ConditionAnchor::BuildZone
            || c.direction != EventDirection::WithCard
            || c.price_basis != PriceBasis::Bar
            || c.confirmation != Confirmation::ClosedBar
            || c.available_at != AvailableAt::BarClose
            || c.reset_condition != ResetCondition::NextStfClose
            || !c.required_sequence.is_empty()
        {
            return AtomReading::unknown(FactIssue::Unsupported);
        }
        if !self.stf_swing_observed || self.closed_bar.as_ref() != self.frame.bar.as_ref() {
            return AtomReading::unknown(FactIssue::Missing);
        }
        self.closed_reading(self.new_trail_swing.is_some())
    }

    fn read_evidence(&self, c: &Condition) -> AtomReading {
        let Predicate::EvidenceConflict(provider) = c.predicate else {
            return AtomReading::unknown(FactIssue::Unsupported);
        };
        if c.timeframe != ConditionTf::Stf
            || c.anchor != ConditionAnchor::EntryZone
            || c.direction != EventDirection::AgainstCard
            || c.price_basis != PriceBasis::Bar
            || c.confirmation != Confirmation::ClosedBar
            || c.available_at != AvailableAt::EvidenceReading
            || c.reset_condition != ResetCondition::NextStfClose
            || !c.required_sequence.is_empty()
        {
            return AtomReading::unknown(FactIssue::Unsupported);
        }
        if provider.is_context() {
            let Some(context) = self.context_evidence else {
                return AtomReading::unknown(FactIssue::Missing);
            };
            return super::facts::read_context_evidence(
                context,
                provider,
                self.frame.side,
                crypto_domain::scenario::EvidenceStance::Conflicting,
                self.frame.decision_at,
            );
        }
        let Some(at) = self.providers_at else {
            return AtomReading::unknown(FactIssue::Missing);
        };
        if at > self.frame.decision_at {
            return AtomReading::unknown(FactIssue::Future);
        }
        if self
            .closed_bar
            .as_ref()
            .is_none_or(|bar| bar.close_time != at)
        {
            return AtomReading::unknown(FactIssue::Expired);
        }
        let mut matching = self
            .providers
            .iter()
            .filter(|r| r.provider == provider && r.card_side == self.frame.side);
        let Some(record) = matching.next() else {
            return AtomReading::unknown(FactIssue::Missing);
        };
        if matching.next().is_some() {
            return AtomReading::unknown(FactIssue::Ambiguous);
        }
        if record.inputs.iter().any(|input| input.available_at > at) {
            return AtomReading::unknown(FactIssue::Future);
        }
        if record.verdict == EvidenceVerdict::Unknown {
            return AtomReading::unknown(match record.unknown_cause {
                Some(UnknownCause::NotYetAvailable(_)) => FactIssue::Future,
                Some(UnknownCause::InvalidInput(_)) => FactIssue::InvalidObservation,
                _ => FactIssue::Missing,
            });
        }
        if record.inputs.is_empty() {
            return AtomReading::unknown(FactIssue::Missing);
        }
        let mut reading = self.closed_reading(record.verdict == EvidenceVerdict::Conflicting);
        reading.available_at = record.inputs.iter().map(|input| input.available_at).max();
        reading.assess_at(self.frame.decision_at)
    }

    fn read_mark(&self, c: &Condition) -> AtomReading {
        read_management_mark_condition(self.mark, self.frame.symbol, self.frame.decision_at, c)
    }
}

pub fn read_management_mark_condition(
    mark: Option<ManagementMarkProof>,
    symbol: crypto_domain::symbol::Symbol,
    at: Ts,
    c: &Condition,
) -> AtomReading {
    if c.timeframe != ConditionTf::M1
        || c.anchor != ConditionAnchor::PinnedZone
        || c.direction != EventDirection::AgainstCard
        || c.price_basis != PriceBasis::Mark
        || c.confirmation != Confirmation::IntrabarRange
        || c.available_at != AvailableAt::Mark1m
        || c.reset_condition != ResetCondition::CampaignClose
        || !c.required_sequence.is_empty()
    {
        return AtomReading::unknown(FactIssue::Unsupported);
    }
    let Some(proof) = mark else {
        return AtomReading::unknown(FactIssue::Missing);
    };
    if proof.minute.symbol != symbol
        || proof.minute.tf != crypto_domain::time::Tf::M1
        || proof.line.px.0 <= 0
        || proof.effective_from > proof.minute.close_time
        || proof.available_at < proof.minute.close_time
    {
        return AtomReading::unknown(FactIssue::InvalidObservation);
    }
    if proof.available_at > at {
        return AtomReading::unknown(FactIssue::Future);
    }
    if !proof.breached && proof.minute.close_time != at {
        return AtomReading::unknown(FactIssue::Expired);
    }
    AtomReading::known(proof.breached, proof.available_at)
}
