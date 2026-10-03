//! Actual pinned/target event chains; reset follows LSM rows, never a guessed market label.
use super::management_axis_conditions::ManagementAxisFrame;
use super::program::{AtomReading, FactIssue};
use crate::recipe::package::{
    AvailableAt, Condition, ConditionAnchor, ConditionTf, Confirmation, EventDirection, Predicate,
    ResetCondition,
};
use crypto_domain::campaign::TEvent;
use crypto_domain::ids::{LevelTrackId, ViewId};
use crypto_domain::level::{LevelEvent, LevelEventKind as L, LsmRow};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{CardKind, ZoneBand};
use crypto_domain::symbol::Side;
use crypto_domain::time::Tf;
use crypto_domain::trigger::{PriceBasis, ThesisSignalKind, TriggerEventKind as T};
use serde::Serialize;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct PinnedVoidProof {
    pub event: LevelEvent,
    pub close_break: Option<LevelEvent>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct TargetEventProof {
    pub event: LevelEvent,
    /// Common close orientation, with actual LEVEL_HELD adapted to a package retest proof.
    /// This does not replace common REJECT management or its runner/protection action.
    pub oriented: TEvent,
    /// Actual predecessor at this emission; later intrabar touches cannot rewrite its sequence.
    pub predecessor: Option<LevelEvent>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct TargetAxisProof {
    pub view_id: ViewId,
    pub track_id: LevelTrackId,
    pub zone: ZoneBand,
    /// Actual confirmed target observation; absence does not erase its earlier event chain.
    pub observed_at: Option<Ts>,
    pub close_break: Option<LevelEvent>,
    pub accepted: Option<LevelEvent>,
    pub event: Option<TargetEventProof>,
}

pub(super) fn validate_event(
    frame: &ManagementAxisFrame,
    event: &LevelEvent,
    track: LevelTrackId,
    view: ViewId,
) -> Result<(), FactIssue> {
    let touch_tf = matches!(event.kind, L::Touch | L::LevelApproach)
        && matches!(event.bar_ref.tf, Tf::M1 | Tf::M5);
    if event.track_id != track
        || event.view_id != view
        || event.stf != frame.frame.stf
        || event.bar_ref.symbol != frame.frame.symbol
        || (!touch_tf && event.bar_ref.tf != frame.frame.stf)
        || event.gapped
        || event.available_at < event.bar_ref.close_time
    {
        return Err(FactIssue::InvalidObservation);
    }
    if event.available_at > frame.frame.decision_at {
        return Err(FactIssue::Future);
    }
    Ok(())
}

fn validate_sequence(
    frame: &ManagementAxisFrame,
    prior: Option<LevelEvent>,
    event: &LevelEvent,
    kind: L,
    across_target_episodes: bool,
) -> Result<(), FactIssue> {
    let prior = prior.ok_or(FactIssue::Missing)?;
    validate_event(frame, &prior, event.track_id, event.view_id)?;
    let same_episode = prior.episode_id == event.episode_id;
    // L14 carries the new TESTING episode. Only its exact predecessor episode and touch chain
    // are valid; an arbitrary earlier episode does not satisfy BREAK_FAIL.
    let break_fail_step = event.kind == L::BreakFail
        && event.lsm_row == LsmRow::L14
        && prior.episode_id.0.checked_add(1) == Some(event.episode_id.0)
        && prior.touch_id.is_some()
        && prior.touch_id == event.touch_id;
    if prior.kind != kind
        || prior.available_at >= event.available_at
        || prior.bar_ref.close_time >= event.bar_ref.close_time
        || (across_target_episodes && prior.episode_id > event.episode_id)
        || (!same_episode && !break_fail_step && !across_target_episodes)
    {
        return Err(FactIssue::InvalidObservation);
    }
    Ok(())
}

fn is_closed_bar_condition(
    c: &Condition,
    anchor: ConditionAnchor,
    direction: EventDirection,
) -> bool {
    c.timeframe == ConditionTf::Stf
        && c.anchor == anchor
        && c.direction == direction
        && c.price_basis == PriceBasis::Bar
        && c.confirmation == Confirmation::ClosedBar
}

impl ManagementAxisFrame {
    pub(super) fn read_hard(&self, c: &Condition) -> AtomReading {
        if !is_closed_bar_condition(c, ConditionAnchor::PinnedZone, EventDirection::AgainstCard)
            || c.reset_condition != ResetCondition::CampaignClose
            || !matches!(
                c.available_at,
                AvailableAt::LevelEvent | AvailableAt::BarClose
            )
            || (!c.required_sequence.is_empty()
                && c.required_sequence != [Predicate::LevelEvent(L::CloseBreak)]
                && !(c.predicate == Predicate::LevelEvent(L::LevelHeld)
                    && c.required_sequence == [Predicate::Trigger(T::Touch)]))
        {
            return AtomReading::unknown(FactIssue::Unsupported);
        }
        let Some(proof) = &self.thesis else {
            return AtomReading::unknown(FactIssue::Missing);
        };
        if proof.card_kind.side() != self.frame.side {
            return AtomReading::unknown(FactIssue::InvalidObservation);
        }
        if !crate::recipe::grammar::pair_fire_predicates(proof.card_kind).contains(&c.predicate) {
            let declared_kind = [CardKind::SB, CardKind::RF, CardKind::RB, CardKind::SX]
                .iter()
                .any(|kind| {
                    crate::recipe::grammar::pair_fire_predicates(*kind).contains(&c.predicate)
                });
            return if declared_kind {
                self.pinned_closed_reading(false)
            } else {
                AtomReading::unknown(FactIssue::Unsupported)
            };
        }
        for emission in &proof.emissions {
            if emission.signal.kind != ThesisSignalKind::PairFired || emission.death.is_none() {
                continue;
            }
            let event = &emission.event;
            let predicate = if event.kind == L::Accept && event.retest_hold {
                Predicate::Trigger(match self.frame.side {
                    Side::Long => T::RetestReject,
                    Side::Short => T::RetestHold,
                })
            } else {
                Predicate::LevelEvent(event.kind)
            };
            if c.predicate != predicate {
                continue;
            }
            if emission.signal.campaign_id != proof.campaign_id
                || emission.signal.pinned_episode != proof.pinned_episode
                || emission.signal.level_event != event.idempotency_key()
            {
                return AtomReading::unknown(FactIssue::InvalidObservation);
            }
            if let Err(issue) =
                validate_event(self, event, proof.track_id, proof.pinned_episode.view_id)
            {
                return AtomReading::unknown(issue);
            }
            if event.bar_ref.close_time < self.frame.opened_at {
                return AtomReading::unknown(FactIssue::InvalidObservation);
            }
            let sequence = match c.required_sequence.as_slice() {
                [] => Ok(()),
                [Predicate::Trigger(T::Touch)] => {
                    validate_sequence(self, proof.touch, event, L::Touch, false)
                }
                _ => validate_sequence(self, proof.close_break, event, L::CloseBreak, false),
            };
            if let Err(issue) = sequence {
                return AtomReading::unknown(issue);
            }
            // CAMPAIGN_CLOSE latches this actual confirmed death; a later STF close or GAP
            // cannot turn it into an expired condition while the exit is still pending.
            let available = if c.available_at == AvailableAt::LevelEvent {
                event.available_at
            } else {
                event.bar_ref.close_time
            };
            let result = AtomReading::known(true, available);
            return result.assess_at(self.frame.decision_at);
        }
        self.pinned_closed_reading(false)
    }

    pub(super) fn pinned_closed_reading(&self, value: bool) -> AtomReading {
        if self.thesis.as_ref().is_none_or(|proof| {
            proof.observed_at.is_none()
                || proof.observed_at != self.closed_bar.as_ref().map(|bar| bar.close_time)
        }) {
            return AtomReading::unknown(FactIssue::Missing);
        }
        self.closed_reading(value)
    }

    pub(super) fn read_break_void(&self, c: &Condition) -> AtomReading {
        if !is_closed_bar_condition(c, ConditionAnchor::EntryZone, EventDirection::AgainstCard)
            || c.available_at != AvailableAt::LevelEvent
            || c.reset_condition != ResetCondition::NewEpisode
            || c.required_sequence != [Predicate::LevelEvent(L::CloseBreak)]
        {
            return AtomReading::unknown(FactIssue::Unsupported);
        }
        let Some(proof) = &self.thesis else {
            return AtomReading::unknown(FactIssue::Missing);
        };
        let Some(void) = proof.break_void else {
            return self.pinned_closed_reading(false);
        };
        if let Err(issue) = validate_event(
            self,
            &void.event,
            proof.track_id,
            proof.pinned_episode.view_id,
        ) {
            return AtomReading::unknown(issue);
        }
        if void.event.kind != L::BreakVoid || void.event.lsm_row != LsmRow::L13 {
            return AtomReading::unknown(FactIssue::InvalidObservation);
        }
        if void.event.episode_id != proof.current_episode {
            return self.pinned_closed_reading(false);
        }
        if let Err(issue) =
            validate_sequence(self, void.close_break, &void.event, L::CloseBreak, false)
        {
            return AtomReading::unknown(issue);
        }
        if void.event.bar_ref.close_time <= self.frame.opened_at {
            return AtomReading::unknown(FactIssue::InvalidObservation);
        }
        // NEW_EPISODE latches the actual confirmed event even if this close is missing.
        AtomReading::known(true, void.event.available_at).assess_at(self.frame.decision_at)
    }

    pub(super) fn read_target(&self, c: &Condition) -> AtomReading {
        let expected = match c.predicate {
            Predicate::LevelEvent(L::Accept) => TEvent::Accept,
            Predicate::Trigger(T::RetestHold | T::RetestReject) => TEvent::RetestHold,
            _ => return AtomReading::unknown(FactIssue::Unsupported),
        };
        let (sequence, available) = if expected == TEvent::Accept {
            (
                Predicate::LevelEvent(L::CloseBreak),
                AvailableAt::LevelEvent,
            )
        } else {
            (Predicate::LevelEvent(L::Accept), AvailableAt::BarClose)
        };
        if !is_closed_bar_condition(c, ConditionAnchor::TargetZone, EventDirection::WithCard)
            || c.available_at != available
            || c.reset_condition != ResetCondition::NextStfClose
            || (!c.required_sequence.is_empty() && c.required_sequence != [sequence])
        {
            return AtomReading::unknown(FactIssue::Unsupported);
        }
        let Some(proof) = &self.target else {
            return AtomReading::unknown(FactIssue::Missing);
        };
        let Some(observed_at) = proof.observed_at else {
            return AtomReading::unknown(FactIssue::Missing);
        };
        if observed_at > self.frame.decision_at {
            return AtomReading::unknown(FactIssue::Future);
        }
        if self
            .closed_bar
            .as_ref()
            .is_none_or(|bar| bar.close_time != observed_at)
        {
            return AtomReading::unknown(FactIssue::Missing);
        }
        let side_matches = !matches!(
            (c.predicate, self.frame.side),
            (Predicate::Trigger(T::RetestHold), Side::Short)
                | (Predicate::Trigger(T::RetestReject), Side::Long)
        );
        let Some(reading) = proof.event else {
            return self.closed_reading(false);
        };
        if let Err(issue) = validate_event(self, &reading.event, proof.track_id, proof.view_id) {
            return AtomReading::unknown(issue);
        }
        if !side_matches
            || reading.oriented != expected
            || self.closed_bar.as_ref() != Some(&reading.event.bar_ref)
        {
            return self.closed_reading(false);
        }
        let event_matches = if expected == TEvent::Accept {
            reading.event.kind == L::Accept && !reading.event.retest_hold
        } else {
            (reading.event.kind == L::Accept && reading.event.retest_hold)
                || (reading.event.kind == L::LevelHeld
                    && reading.event.lsm_row == LsmRow::L06
                    && reading.event.held_shape.is_some())
        };
        if !event_matches {
            return AtomReading::unknown(FactIssue::InvalidObservation);
        }
        // A held target is a retest only after an actual favourable ACCEPT, even when
        // the declaration omits the redundant sequence. Missing history is Unknown.
        if expected == TEvent::RetestHold || !c.required_sequence.is_empty() {
            let (kind, across) = if expected == TEvent::Accept {
                (L::CloseBreak, false)
            } else {
                (L::Accept, true)
            };
            if let Err(issue) =
                validate_sequence(self, reading.predecessor, &reading.event, kind, across)
            {
                return AtomReading::unknown(issue);
            }
        }
        let mut result = self.closed_reading(true);
        if available == AvailableAt::LevelEvent {
            result.available_at = Some(reading.event.available_at);
        }
        result.assess_at(self.frame.decision_at)
    }
}
