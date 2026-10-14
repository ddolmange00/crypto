//! Entry condition adapter over common-grammar evidence, never a name-only predicate lookup.
use super::program::{AtomReading, FactIssue, Truth};
use crate::recipe::package::{
    AvailableAt, Condition, ConditionAnchor, ConditionTf, Confirmation, EventDirection, Predicate,
    ResetCondition, Setup,
};
use crate::trigger::{CardContext, TriggerHit, TriggerLedger};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::level::{LevelEvent, LevelEventKey, LevelEventKind, LsmPhase, LsmRow};
use crypto_domain::num::Ts;
use crypto_domain::scenario::EntryStage;
use crypto_domain::time::Tf;
use crypto_domain::trigger::{PriceBasis, TriggerEventKind};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ConditionEvaluation {
    pub condition_id: String,
    pub reading: AtomReading,
    pub consume_key: Option<Digest32>,
    pub sequence: Vec<LevelEventKey>,
}

/// The hit has already passed common qualification. History may be incomplete: an absent
/// prerequisite is Unknown, so NOT cannot turn a retained-history gap into permission.
pub struct EntryConditionFrame<'a> {
    pub card: &'a CardContext,
    pub card_created_at: Ts,
    pub hit: &'a TriggerHit,
    pub level_events: &'a [LevelEvent],
    pub triggered_by: Option<&'a LevelEvent>,
    pub decision_at: Ts,
    pub ledger: &'a TriggerLedger,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SetupEvaluation {
    pub reading: AtomReading,
    pub phase: Option<LevelEventKey>,
    pub sequence: Vec<LevelEventKey>,
}

fn timeframe(tf: ConditionTf, stf: Tf) -> Tf {
    match tf {
        ConditionTf::Stf => stf,
        ConditionTf::M15 => Tf::M15,
        ConditionTf::M5 => Tf::M5,
        ConditionTf::M1 => Tf::M1,
    }
}

fn sequence_kind(predicate: Predicate) -> Option<LevelEventKind> {
    use LevelEventKind as L;
    use TriggerEventKind as T;
    match predicate {
        Predicate::LevelEvent(kind) => Some(kind),
        Predicate::Trigger(kind) => match kind {
            T::LevelApproach => Some(L::LevelApproach),
            T::LevelLeave => Some(L::LevelLeave),
            T::Touch => Some(L::Touch),
            T::CloseBreak | T::GapThrough => Some(L::CloseBreak),
            T::Accept => Some(L::Accept),
            T::BreakFail => Some(L::BreakFail),
            T::BreakVoid => Some(L::BreakVoid),
            T::TestTimeout => Some(L::TestTimeout),
            _ => None,
        },
        _ => None,
    }
}

impl EntryConditionFrame<'_> {
    fn source_reading(&self, condition: &Condition) -> AtomReading {
        let (ctx, hit, at) = (self.card, self.hit, self.decision_at);
        if hit.event.card_id != ctx.card_id
            || hit.event.recipe_id != ctx.recipe_id
            || hit.event.bar_ref.symbol != ctx.symbol
            || hit.event.available_at < hit.event.bar_ref.close_time
        {
            return AtomReading::unknown(FactIssue::InvalidObservation);
        }
        let timing = AtomReading {
            valid_until: hit.valid_until,
            ..AtomReading::known(true, hit.event.available_at)
        }
        .assess_at(at);
        if timing.truth != Truth::True {
            return timing;
        }
        let anchor = match hit.stage {
            EntryStage::Conviction => ConditionAnchor::BuildZone,
            _ => ConditionAnchor::EntryZone,
        };
        if condition.anchor != anchor
            && !(hit.stage == EntryStage::Conviction
                && condition.anchor == ConditionAnchor::EntryZone)
        {
            return AtomReading::unknown(FactIssue::Unsupported);
        }
        if condition.direction != EventDirection::WithCard
            || condition.price_basis != hit.event.price_basis
            || condition.price_basis != PriceBasis::Bar
        {
            return AtomReading::unknown(FactIssue::Unsupported);
        }
        let tf = timeframe(condition.timeframe, ctx.stf);
        let known = |matches, available_at| {
            AtomReading {
                valid_until: hit.valid_until,
                ..AtomReading::known(matches, available_at)
            }
            .assess_at(at)
        };
        match condition.predicate {
            Predicate::Trigger(kind) => {
                if condition.available_at != AvailableAt::BarClose
                    || condition.confirmation != Confirmation::ClosedBar
                {
                    return AtomReading::unknown(FactIssue::Unsupported);
                }
                known(
                    kind == hit.event.event && tf == hit.event.trigger_tf,
                    hit.event.available_at,
                )
            }
            Predicate::LevelEvent(kind) => {
                if condition.available_at != AvailableAt::LevelEvent
                    || condition.confirmation != Confirmation::ClosedBar
                    || hit.stage != EntryStage::Confirmation
                {
                    return AtomReading::unknown(FactIssue::Unsupported);
                }
                let Some(event) = self.triggered_by else {
                    return AtomReading::unknown(FactIssue::Missing);
                };
                if event.track_id != ctx.track_id
                    || event.stf != ctx.stf
                    || event.bar_ref != hit.event.bar_ref
                    || event.available_at != hit.event.available_at
                {
                    return AtomReading::unknown(FactIssue::InvalidObservation);
                }
                known(kind == event.kind && tf == event.stf, event.available_at)
            }
            _ => AtomReading::unknown(FactIssue::Unsupported),
        }
    }

    fn read_sequence(
        &self,
        required: &[Predicate],
        setup: bool,
    ) -> Result<Vec<LevelEventKey>, FactIssue> {
        let ctx = self.card;
        let end = self.hit.event.available_at;
        let relevant = self.level_events.iter().filter(|event| {
            event.track_id == ctx.track_id
                && event.stf == ctx.stf
                && (event.episode_id == ctx.episode_id
                    || (setup
                        && event.kind == LevelEventKind::LevelApproach
                        && event.available_at <= ctx.episode_start))
                && event.bar_ref.symbol == ctx.symbol
                && event.available_at >= self.card_created_at
        });
        let mut unique = BTreeMap::new();
        for event in relevant {
            if let Some(previous) = unique.insert(event.idempotency_key(), event)
                && previous != event
            {
                return Err(FactIssue::Ambiguous);
            }
        }
        let mut history: Vec<_> = unique
            .into_values()
            .filter(|event| event.available_at < end && event.available_at <= self.decision_at)
            .collect();
        history.sort_by_key(|event| (event.available_at, event.idempotency_key()));
        let mut cursor = None;
        let mut refs = Vec::new();
        for predicate in required {
            let kind = sequence_kind(*predicate).ok_or(FactIssue::Unsupported)?;
            let after =
                |event: &&&LevelEvent| cursor.is_none_or(|previous| event.available_at > previous);
            let event = history
                .iter()
                .find(|event| {
                    event.kind == kind
                        && after(event)
                        && (!matches!(predicate, Predicate::Trigger(TriggerEventKind::GapThrough))
                            || event.gapped)
                })
                .or_else(|| {
                    // A card created at a TOUCH whose episode has no LEVEL_APPROACH of its own in the
                    // card lifetime (L16 retest, L15 HELD → BEYOND, L03, or an L02 whose approach
                    // came before this card) still reached the band: the TOUCH proves the approach.
                    // Setup only; condition sequences keep their exact event kinds.
                    (setup && kind == LevelEventKind::LevelApproach)
                        .then(|| {
                            history
                                .iter()
                                .find(|event| event.kind == LevelEventKind::Touch && after(event))
                        })
                        .flatten()
                })
                .ok_or(FactIssue::Missing)?;
            cursor = Some(event.available_at);
            refs.push(event.idempotency_key());
        }
        Ok(refs)
    }

    /// Setup evidence must belong to this card lifetime and precede the qualifying hit.
    /// Only phase transitions proven by existing LSM event contracts are admitted. A TOUCH of the
    /// card's episode stands for LEVEL_APPROACH when the episode has no approach of its own in
    /// that lifetime (2026-10-14 pre-shadow review E-2: re-touch cards could never enter).
    pub fn evaluate_setup(&self, setup: &Setup) -> SetupEvaluation {
        let mut result = SetupEvaluation {
            reading: AtomReading::unknown(FactIssue::Missing),
            phase: None,
            sequence: Vec::new(),
        };
        if self.card_created_at > self.hit.event.available_at {
            result.reading = AtomReading::unknown(FactIssue::InvalidObservation);
            return result;
        }
        match self.read_sequence(&setup.required_sequence, true) {
            Ok(sequence) => result.sequence = sequence,
            Err(issue) => {
                result.reading = AtomReading::unknown(issue);
                return result;
            }
        }
        let phase = self
            .level_events
            .iter()
            .filter(|event| {
                event.track_id == self.card.track_id
                    && event.stf == self.card.stf
                    && event.bar_ref.symbol == self.card.symbol
                    && event.available_at >= self.card_created_at
                    && event.available_at < self.hit.event.available_at
                    && event.available_at <= self.decision_at
                    && (event.episode_id == self.card.episode_id
                        || (event.kind == LevelEventKind::LevelApproach
                            && event.available_at <= self.card.episode_start))
            })
            .find(|event| {
                let phase = match event.lsm_row {
                    LsmRow::L01 => Some(LsmPhase::Approaching),
                    // L16: HELD → a retest TOUCH opens a new TESTING episode.
                    LsmRow::L02 | LsmRow::L16 => Some(LsmPhase::Testing),
                    LsmRow::L03 | LsmRow::L05 | LsmRow::L15 => Some(LsmPhase::BrokenProv),
                    LsmRow::L06 => Some(LsmPhase::Held),
                    LsmRow::L10 | LsmRow::L11 => Some(LsmPhase::Idle),
                    _ => None,
                };
                phase.is_some_and(|phase| setup.level_phases.contains(&phase))
            });
        if let Some(phase) = phase {
            result.phase = Some(phase.idempotency_key());
            result.reading = AtomReading {
                valid_until: self.hit.valid_until,
                ..AtomReading::known(true, self.hit.event.available_at)
            }
            .assess_at(self.decision_at);
        }
        result
    }

    fn consume_key(&self, condition: &Condition) -> Result<Digest32, FactIssue> {
        let ctx = self.card;
        let epoch = match condition.reset_condition {
            ResetCondition::NewEpisode => format!("episode:{:016x}", ctx.episode_id.0),
            ResetCondition::NewTouch => {
                format!("touch:{:016x}", ctx.touch_id.ok_or(FactIssue::Missing)?.0)
            }
            ResetCondition::NextStfClose => format!(
                "close:{}",
                ctx.stf
                    .bar_open(self.hit.event.available_at)
                    .map_err(|_| FactIssue::InvalidObservation)?
                    .0
            ),
            ResetCondition::CampaignClose => format!("campaign:{:016x}", ctx.card_id.0),
        };
        #[derive(Serialize)]
        struct Key<'a> {
            card: String,
            recipe: &'a str,
            package: Option<Digest32>,
            condition: &'a Condition,
            epoch: String,
        }
        canonical_digest(
            "crypto.v3.EntryConditionConsume.v1",
            &Key {
                card: format!("{:016x}", ctx.card_id.0),
                recipe: &ctx.recipe_id.0,
                package: ctx.package.as_ref().map(|pin| pin.content_hash),
                condition,
                epoch,
            },
        )
        .map_err(|_| FactIssue::InvalidObservation)
    }

    pub fn evaluate(&self, condition: &Condition) -> ConditionEvaluation {
        let mut out = ConditionEvaluation {
            condition_id: condition.id.clone(),
            reading: self.source_reading(condition),
            consume_key: None,
            sequence: Vec::new(),
        };
        if out.reading.truth != Truth::True {
            return out;
        }
        match self.read_sequence(&condition.required_sequence, false) {
            Ok(sequence) => out.sequence = sequence,
            Err(issue) => {
                out.reading = AtomReading::unknown(issue);
                return out;
            }
        }
        match self.consume_key(condition) {
            Ok(key) => {
                out.consume_key = Some(key);
                if self.ledger.is_condition_consumed(&key) {
                    out.reading.truth = Truth::False;
                }
            }
            Err(issue) => out.reading = AtomReading::unknown(issue),
        }
        out
    }
}
