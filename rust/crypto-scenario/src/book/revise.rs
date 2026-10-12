//! View revisions (STRATEGY §5 SC-CORE 수명표 "ARMED + 뷰 기하 변경(APPROACHING 중) → REVISED,
//! 실패 → INVALIDATED(ROOM)" · "REVISED/REPLAN" paragraph; §3 OBS-04 T66; PLAN I26 C50-02).
//!
//! - An ARMED card without fill and not yet bound to a TOUCH (its level is IDLE / APPROACHING)
//!   re-reads its view and targets each step; a changed anchor band, `A_s`, `T1_near` or T2 →
//!   REVISED with the gate re-run, a failed gate (or a view that no longer yields a T1) →
//!   INVALIDATED(ROOM). Cause = the map revision in force.
//! - Every other open card (touched, TRIGGERED or filled) keeps its frozen geometry; a blocking
//!   view confirmed between the entry band and `T1_near` (`crypto_map::targets::select_nearer_t1`)
//!   → REVISED(T1 := that view, T2 := the old T1 view), `net_room_r` re-priced with I and E
//!   unchanged (E is frozen at the first fill, I5). Never an
//!   invalidation: a stage whose room fails is skipped at posting (T66 "미체결 단계의 여지를 다시
//!   검사 (실패 → 그 단계 SKIPPED)"); the campaign's REPLAN is the campaign's.
//!
//! Decisions (canon silent): the card follows its track to a re-keyed view (LSM continuity):
//! [`ScenarioBook::apply_track_rekeys`] rewrites `view_id` (REVISED) at the start of the step; a
//! view absent from the set is left alone (the LSM expires the track);
//! costs changing without geometry change do not revise a card.
use crypto_domain::ids::{CardId, ViewId};
use crypto_domain::num::{Px, stop_outward};
use crypto_domain::scenario::{
    FirstTargetRef, RevisionCause, ScenarioLifecycle, ScenarioRevisionKind, SecondTarget, Targets,
    ZoneBand,
};
use crypto_domain::symbol::Side;
use crypto_map::targets::select_nearer_t1;

use super::create::select_card_targets;
use super::input::{StfStep, SymbolStep};
use super::pricing::{
    Reprice, compute_pricing, read_package_target, read_package_thresholds, view_anchor,
};
use super::{BookError, ScenarioBook, StepContext};
use crate::cards::build_card_targets;
use crate::risk_geometry::{entry_price_limit, room_gate};
use crate::room_gate::CardGateOutcome;

impl ScenarioBook {
    /// The view a card's track follows now.
    fn read_current_view(&self, stf: &StfStep<'_>, card_id: CardId) -> Option<ViewId> {
        let card = &self.cards.get(&card_id)?.card;
        let state = stf.lsm_states.iter().find(|s| s.track_id == card.track_id);
        Some(state.map_or(card.view_id, |state| state.view_id))
    }

    /// LSM continuity re-keyed the card's track to another view id (possibly another level): the
    /// card follows (REVISED `view_id`, cause = the map revision that moved the track), before any
    /// event of the step so the dedupe key ⑥ of every candidate reads the current level.
    pub(crate) fn apply_track_rekeys(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        stf: &StfStep<'_>,
    ) -> Result<(), BookError> {
        let moved: Vec<(CardId, ViewId)> = self
            .cards
            .values()
            .filter(|entry| entry.is_open() && entry.card.symbol == symbol.symbol)
            .filter(|entry| entry.card.scenario_tf == stf.views.stf)
            .filter_map(|entry| {
                let card = &entry.card;
                let state = stf
                    .lsm_states
                    .iter()
                    .find(|s| s.track_id == card.track_id)?;
                (state.view_id != card.view_id).then_some((card.card_id, state.view_id))
            })
            .collect();
        for (card_id, view_id) in moved {
            let cause = RevisionCause::MapRevision {
                map_revision: ctx.input.map_revision,
            };
            self.record_revision(ctx, card_id, ScenarioRevisionKind::Revised, cause, |f| {
                f.view_id = view_id;
            })?;
        }
        Ok(())
    }

    pub(crate) fn apply_view_revisions(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        stf: &StfStep<'_>,
    ) -> Result<(), BookError> {
        let ids: Vec<CardId> = self
            .cards
            .values()
            .filter(|entry| entry.is_open())
            .filter(|entry| entry.card.symbol == symbol.symbol)
            .filter(|entry| entry.card.scenario_tf == stf.views.stf)
            .map(|entry| entry.card.card_id)
            .collect();
        for card_id in ids {
            let Some(view_id) = self.read_current_view(stf, card_id) else {
                continue;
            };
            let Some(entry) = self.cards.get(&card_id) else {
                continue;
            };
            let approaching = entry.card.lifecycle == ScenarioLifecycle::Armed
                && entry.filled.is_empty()
                && entry.card.touch_id.is_none();
            if approaching {
                self.revise_approaching(ctx, symbol, stf, card_id, view_id)?;
            } else {
                self.revise_nearer_t1(ctx, symbol, stf, card_id, view_id)?;
            }
        }
        Ok(())
    }

    fn invalidate_room(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        card_id: CardId,
    ) -> Result<(), BookError> {
        let cause = RevisionCause::MapRevision {
            map_revision: ctx.input.map_revision,
        };
        self.record_revision(
            ctx,
            card_id,
            ScenarioRevisionKind::Invalidated,
            cause,
            |f| {
                f.lifecycle = ScenarioLifecycle::Invalidated;
            },
        )
    }

    fn revise_approaching(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        stf: &StfStep<'_>,
        card_id: CardId,
        view_id: ViewId,
    ) -> Result<(), BookError> {
        let Some(view) = stf.views.read_view(view_id) else {
            return Ok(());
        };
        let Some(entry) = self.cards.get(&card_id) else {
            return Ok(());
        };
        let (kind, side) = (entry.card.kind, entry.card.side);
        let Some(pricing) = compute_pricing(symbol, side, stf.views.stf, ctx.policy)? else {
            return Ok(());
        };
        let anchor = view_anchor(view, symbol.tick, ctx.lsm)?;
        let target = read_package_target(ctx, &entry.card)?;
        let targets = match select_card_targets(stf, view_id, kind, ctx.policy.anchor_rule, target)?
        {
            Ok(targets) => targets,
            Err(_) => return self.invalidate_room(ctx, card_id),
        };
        let t1_near = stop_outward(targets.t1_near, symbol.tick, side)?;
        let new_targets = build_card_targets(&targets, t1_near);
        let old = &entry.anchor;
        let same_anchor = old.lo == anchor.lo
            && old.hi == anchor.hi
            && old.a.to_bits() == anchor.a.to_bits()
            && old.eps == anchor.eps;
        if same_anchor && entry.card.targets == new_targets {
            return Ok(());
        }
        let reprice = Reprice {
            anchor,
            t1_near,
            sweep: None,
            terms: pricing.terms,
            tick: symbol.tick,
        };
        match self.evaluate_reprice(ctx, card_id, &reprice)? {
            CardGateOutcome::Pass(_) => {
                let cause = RevisionCause::MapRevision {
                    map_revision: ctx.input.map_revision,
                };
                self.reprice_card(ctx, card_id, &reprice, cause, |f| {
                    f.targets = new_targets;
                })
            }
            CardGateOutcome::Fail(_) | CardGateOutcome::IncompleteProfile(_) => {
                self.invalidate_room(ctx, card_id)
            }
        }
    }

    fn revise_nearer_t1(
        &mut self,
        ctx: &mut StepContext<'_, '_>,
        symbol: &SymbolStep<'_>,
        stf: &StfStep<'_>,
        card_id: CardId,
        view_id: ViewId,
    ) -> Result<(), BookError> {
        let Some((targets, entry_px)) = self.find_nearer_t1(stf, card_id, view_id, symbol)? else {
            return Ok(());
        };
        let Some(entry) = self.cards.get(&card_id) else {
            return Ok(());
        };
        let (card, t1_near) = (&entry.card, targets.t1_near);
        let side = card.side;
        let Some(pricing) = compute_pricing(symbol, side, card.scenario_tf, ctx.policy)? else {
            return Ok(());
        };
        // I and E stay as they are (frozen at the first fill, re-derived at posting otherwise).
        let emergency = card.emergency_px;
        let thresholds = read_package_thresholds(ctx, card)?;
        let terms = &pricing.terms;
        let reading = room_gate(side, entry_px, emergency, t1_near, terms, thresholds)?;
        let limit = entry_price_limit(side, t1_near, emergency, terms, thresholds, symbol.tick)?;
        let order_limit = match side {
            Side::Long => entry_px.min(limit),
            Side::Short => entry_px.max(limit),
        };
        let cause = RevisionCause::MapRevision {
            map_revision: ctx.input.map_revision,
        };
        let net_room_r = reading.net_room_r.unwrap_or_default();
        let kind = ScenarioRevisionKind::Revised;
        self.record_revision(ctx, card_id, kind, cause, move |f| {
            f.targets = targets;
            f.net_room_r = net_room_r;
        })?;
        if let Some(entry) = self.cards.get_mut(&card_id) {
            entry.gate.t1_near = t1_near;
            entry.gate.reading = reading;
            entry.gate.order_limit = order_limit;
        }
        Ok(())
    }

    /// T66 geometry: the new targets (T1 := the nearer view, T2 := the old T1 view) and the gate
    /// price, when a nearer blocking view moves `T1_near`.
    fn find_nearer_t1(
        &self,
        stf: &StfStep<'_>,
        card_id: CardId,
        view_id: ViewId,
        symbol: &SymbolStep<'_>,
    ) -> Result<Option<(Targets, Px)>, BookError> {
        let Some(entry) = self.cards.get(&card_id) else {
            return Ok(None);
        };
        let (card, entry_px) = (&entry.card, entry.gate.reference_px);
        let side = card.side;
        let band = match side {
            Side::Long => ZoneBand {
                lo: card.anchor_zone.lo,
                hi: entry_px.max(card.anchor_zone.hi),
            },
            Side::Short => ZoneBand {
                lo: entry_px.min(card.anchor_zone.lo),
                hi: card.anchor_zone.hi,
            },
        };
        let old = card.targets;
        let Some(nearer) = select_nearer_t1(stf.views, side, band, view_id, old.t1_near) else {
            return Ok(None);
        };
        let t1_near = stop_outward(nearer.near, symbol.tick, side)?;
        if t1_near == old.t1_near {
            return Ok(None);
        }
        let t2 = match old.t1 {
            FirstTargetRef::View { view_id } => SecondTarget::View {
                view_id,
                near: old.t1_near,
            },
            FirstTargetRef::ApproachOrigin { .. } => old.t2,
        };
        let t1 = FirstTargetRef::View {
            view_id: nearer.view_id,
        };
        Ok(Some((Targets { t1, t1_near, t2 }, entry_px)))
    }
}
