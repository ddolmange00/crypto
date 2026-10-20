//! Book lifecycle phases: fills, campaign closures, TTL and LevelEvents (STRATEGY §5 SC-CORE
//! 수명표; T11 · T30 · T59 · T60). See the book module doc for the order and decisions.
use std::collections::BTreeSet;

use crypto_domain::ids::{CardId, LevelTrackId};
use crypto_domain::level::{LevelEvent, LevelEventKind};
use crypto_domain::scenario::{CardTag, RevisionCause, ScenarioLifecycle, ScenarioRevisionKind};

use super::input::{CardSignal, StfStep, SymbolStep};
use super::{BookError, ScenarioBook, StepContext};
use crate::pairing::{BranchEffect, evaluate_branch_effect, select_triggered_variant};
use crate::ttl::{compute_ttl_deadline, is_ttl_elapsed};

impl ScenarioBook {
    /// Fill facts: the stage is filled (idempotent). Fills of cards the book no longer holds are
    /// the campaign's (reconcile), not the book's. The first fill time is kept only under
    /// `card.scout_ttl_from_fill` (D-80): it is the card's TTL origin then, read by `apply_ttl`
    /// and by `read_card`'s `ttl_deadline` (the entry layer's `ttl_end`, ladder leg expiry), so an
    /// archived arm without the switch keeps the creation origin everywhere.
    pub(crate) fn apply_fills(&mut self, ctx: &StepContext<'_, '_>) {
        for fill in ctx.input.fills {
            if let Some(entry) = self.cards.get_mut(&fill.card_id) {
                entry.filled.insert(fill.stage);
                if ctx.policy.scout_ttl_from_fill {
                    entry.first_fill_at =
                        Some(entry.first_fill_at.map_or(fill.at, |t| t.min(fill.at)));
                }
            }
        }
    }

    /// SC-CORE "임의 → 캠페인 CLOSED → CLOSED".
    pub(crate) fn apply_campaign_closures(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
    ) -> Result<(), BookError> {
        let closed: Vec<(CardId, crypto_domain::ids::CampaignId)> = ctx
            .input
            .campaigns
            .iter()
            .filter(|view| !crate::arbitrate::is_campaign_live(view.lifecycle))
            .map(|view| (view.entry_card_pin.card_id, view.campaign_id))
            .collect();
        for (card_id, campaign_id) in closed {
            if self
                .cards
                .get(&card_id)
                .is_some_and(|entry| entry.is_open())
            {
                let cause = RevisionCause::CampaignClosed { campaign_id };
                let kind = ScenarioRevisionKind::Revised;
                self.record_revision(ctx, card_id, kind, cause, |fields| {
                    fields.lifecycle = ScenarioLifecycle::Closed;
                })?;
            }
        }
        Ok(())
    }

    /// TTL rows (T59): no fill → EXPIRED; a fill while ARMED → `SCOUT_UNCONFIRMED` once. Under
    /// `card.scout_ttl_from_fill` (D-6 ⓑ) the second row counts the TTL from the first fill.
    pub(crate) fn apply_ttl(&mut self, ctx: &mut StepContext<'_, '_>) -> Result<(), BookError> {
        let at = ctx.input.decision_at;
        let ids: Vec<CardId> = self.cards.keys().copied().collect();
        for card_id in ids {
            let Some(entry) = self.cards.get(&card_id) else {
                continue;
            };
            let card = &entry.card;
            let from = match entry.first_fill_at {
                Some(first) if ctx.policy.scout_ttl_from_fill => first,
                _ => card.created_at,
            };
            if !entry.is_open() || !is_ttl_elapsed(card.scenario_tf, from, card.ttl_bars, at)? {
                continue;
            }
            let deadline = compute_ttl_deadline(card.scenario_tf, from, card.ttl_bars)?;
            if entry.filled.is_empty() {
                let cause = RevisionCause::TtlElapsed { at: deadline };
                self.record_revision(ctx, card_id, ScenarioRevisionKind::Expired, cause, |f| {
                    f.lifecycle = ScenarioLifecycle::Expired;
                })?;
            } else if card.lifecycle == ScenarioLifecycle::Armed && !entry.scout_unconfirmed {
                ctx.out.signals.push(CardSignal::ScoutUnconfirmed {
                    card_id,
                    decided_at: at,
                });
                if let Some(entry) = self.cards.get_mut(&card_id) {
                    entry.scout_unconfirmed = true;
                }
            }
        }
        Ok(())
    }

    /// Open cards on `track` (card-id order).
    pub(crate) fn read_track_cards(&self, track: LevelTrackId) -> Vec<CardId> {
        let on_track = self
            .cards
            .values()
            .filter(|entry| entry.card.track_id == track);
        on_track
            .filter(|entry| entry.is_open())
            .map(|entry| entry.card.card_id)
            .collect()
    }

    /// LevelEvents of one symbol and sTF, grouped by bar close (module doc order).
    pub(crate) fn apply_stf_events(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        stf: &StfStep<'_>,
    ) -> Result<(), BookError> {
        let mut events: Vec<&LevelEvent> = stf
            .events
            .iter()
            .filter(|event| !self.seen.contains(&event.idempotency_key()))
            .collect();
        events.sort_by_key(|event| event.bar_ref.close_time);
        let mut start = 0;
        while start < events.len() {
            let close = events[start].bar_ref.close_time;
            let end = events[start..]
                .iter()
                .position(|event| event.bar_ref.close_time != close)
                .map_or(events.len(), |offset| start + offset);
            let group = &events[start..end];
            self.apply_event_group(ctx, symbol, stf, group)?;
            for event in group {
                self.seen.insert(event.idempotency_key());
            }
            start = end;
        }
        Ok(())
    }

    fn apply_event_group(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        stf: &StfStep<'_>,
        group: &[&LevelEvent],
    ) -> Result<(), BookError> {
        let kinds = |kind: LevelEventKind| group.iter().filter(move |e| e.kind == kind);
        for event in kinds(LevelEventKind::LevelExpire) {
            self.apply_level_expire(ctx, event)?;
        }
        for event in group
            .iter()
            .filter(|e| crate::pairing::event_branch(e.kind).is_some())
        {
            self.apply_branch_event(ctx, event)?;
        }
        for event in kinds(LevelEventKind::CapabilityGap) {
            self.apply_tag_event(ctx, event, CardTag::Gapped)?;
        }
        for event in kinds(LevelEventKind::RoleUncertain) {
            self.apply_tag_event(ctx, event, CardTag::RoleUncertain)?;
        }
        for event in kinds(LevelEventKind::Touch) {
            self.apply_touch_binding(ctx, symbol, stf, event)?;
        }
        let mut tracks = BTreeSet::new();
        for event in group {
            let creating = matches!(
                event.kind,
                LevelEventKind::Touch | LevelEventKind::LevelApproach
            );
            if creating && tracks.insert(event.track_id) {
                let touch = group
                    .iter()
                    .find(|e| e.track_id == event.track_id && e.kind == LevelEventKind::Touch);
                self.apply_creation(ctx, symbol, stf, touch.copied().unwrap_or(event))?;
            }
        }
        Ok(())
    }

    /// LEVEL_EXPIRE: ARMED cards of the track without fill → EXPIRED; the track's bookkeeping
    /// ends.
    fn apply_level_expire(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        event: &LevelEvent,
    ) -> Result<(), BookError> {
        for card_id in self.read_track_cards(event.track_id) {
            let expire = self.cards.get(&card_id).is_some_and(|entry| {
                entry.card.lifecycle == ScenarioLifecycle::Armed && entry.filled.is_empty()
            });
            if expire {
                let cause = RevisionCause::LevelEvent(event.idempotency_key());
                self.record_revision(ctx, card_id, ScenarioRevisionKind::Expired, cause, |f| {
                    f.lifecycle = ScenarioLifecycle::Expired;
                })?;
            }
        }
        self.consumed.remove(&event.track_id);
        self.last_created
            .retain(|(track, _), _| *track != event.track_id);
        Ok(())
    }

    /// Whether `event` belongs to the card's touch lineage (a bound card only takes its touch's
    /// results; a card not yet bound takes the track's).
    fn is_same_touch(&self, card_id: CardId, event: &LevelEvent) -> bool {
        self.cards.get(&card_id).is_some_and(|entry| {
            entry.card.touch_id.is_none() || entry.card.touch_id == event.touch_id
        })
    }

    /// HELD / BREAK_FAIL / ACCEPT: own branch → TRIGGERED; partner branch with no fill →
    /// INVALIDATED(PAIR). Only ARMED cards react (a TRIGGERED card's thesis is the campaign's).
    fn apply_branch_event(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        event: &LevelEvent,
    ) -> Result<(), BookError> {
        let key = event.idempotency_key();
        for card_id in self.read_track_cards(event.track_id) {
            let Some(entry) = self.cards.get(&card_id) else {
                continue;
            };
            if entry.card.lifecycle != ScenarioLifecycle::Armed
                || entry.scout_unconfirmed
                || !self.is_same_touch(card_id, event)
            {
                continue;
            }
            let no_fill = entry.filled.is_empty();
            let variant = select_triggered_variant(entry.card.variant, event.kind);
            let cause = RevisionCause::LevelEvent(key);
            match evaluate_branch_effect(entry.card.kind, event.kind) {
                Some(BranchEffect::Trigger) => {
                    self.record_revision(
                        ctx,
                        card_id,
                        ScenarioRevisionKind::Revised,
                        cause,
                        |f| {
                            f.lifecycle = ScenarioLifecycle::Triggered;
                            f.variant = variant;
                        },
                    )?;
                    if let Some(entry) = self.cards.get_mut(&card_id) {
                        entry.triggered_by = Some(key);
                    }
                    ctx.touched.insert(card_id);
                }
                Some(BranchEffect::PairFired) if no_fill => {
                    let kind = ScenarioRevisionKind::Invalidated;
                    self.record_revision(ctx, card_id, kind, cause, |f| {
                        f.lifecycle = ScenarioLifecycle::Invalidated;
                    })?;
                }
                Some(BranchEffect::PairFired) | None => {}
            }
        }
        Ok(())
    }

    /// CAPABILITY_GAP (GAPPED) / ROLE_UNCERTAIN: tag the open cards of the track.
    fn apply_tag_event(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        event: &LevelEvent,
        tag: CardTag,
    ) -> Result<(), BookError> {
        for card_id in self.read_track_cards(event.track_id) {
            let tagged = self
                .cards
                .get(&card_id)
                .is_some_and(|entry| entry.card.tags.contains(&tag));
            if !tagged {
                let cause = RevisionCause::LevelEvent(event.idempotency_key());
                self.record_revision(ctx, card_id, ScenarioRevisionKind::Revised, cause, |f| {
                    f.tags.insert(tag);
                })?;
            }
        }
        Ok(())
    }
}
