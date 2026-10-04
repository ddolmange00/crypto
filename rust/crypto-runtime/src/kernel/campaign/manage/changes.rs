//! One bounded management request pass after the common decisions, before new risk allocation.
use std::collections::BTreeMap;

use crypto_campaign::manage::{ManageDecision, ManageInput};
use crypto_campaign::promotion::{
    PromotionFacts, build_promote_request, build_replan_request, compute_accept_stop_floor,
};
use crypto_domain::campaign::{Campaign, ManageAction, ManageRule};
use crypto_domain::ids::{CampaignId, CardId, Revision};
use crypto_domain::level::LevelEventKind;
use crypto_domain::scenario::{
    RevisionCause, ScenarioChangeRequest, ScenarioRevisionKind, ZoneBand,
};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_map::lsm::geometry::compute_zone_eps;

use super::advance::{build_domain_campaign, snapshot_blocking_inside, target_zone};
use super::manage_error;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::payload::ManagePayload;
use crate::kernel::state::{DecisionState, TargetPin};
use crate::kernel::symbol::{SymbolLane, SymbolStepOut};
use crate::kernel::{KernelError, StepWork};
use crate::strategy_registry::RegistryCardSelector;

pub(crate) struct PendingScenarioChange {
    pub campaign: Campaign,
    pub request: ScenarioChangeRequest,
    pub target: Option<TargetPin>,
    pub payload: ManagePayload,
}

pub(super) struct ProposedChange {
    campaign: Campaign,
    request: ScenarioChangeRequest,
    target: Option<TargetPin>,
}

impl StepCampaign<'_> {
    /// Follow actual non-management writer records in sequence, retaining the entry snapshot.
    /// A filled campaign cancels its old unfilled stages when that basis changes (D15/T07).
    pub(crate) fn apply_observed_management_revisions(
        &self,
        state: &mut DecisionState,
        outs: &[SymbolStepOut],
        effects: &mut Vec<super::ManageEffect>,
        blocked: &mut BTreeMap<CardId, String>,
    ) {
        for record in outs
            .iter()
            .filter_map(|o| o.book.as_ref())
            .flat_map(|b| &b.revisions)
        {
            if matches!(record.revision.cause, RevisionCause::ChangeRequest { .. }) {
                continue;
            }
            for c in state.campaigns.values_mut().filter(|c| {
                c.is_open()
                    && c.card_id == record.card.card_id
                    && !state.protection_takeovers.contains_key(&c.campaign_id)
                    && !state.opposite_holds.contains(&c.symbol)
            }) {
                if record.revision.from != c.current_management_scenario_revision
                    || record.card.pin.package != c.pin.package
                    || record.card.pin.recipe_versions != c.pin.recipe_versions
                    || record.card.pin.config_hash != c.pin.config_hash
                    || record.card.emergency_px != c.card.emergency_px
                    || record.card.thesis_px != c.card.thesis_px
                {
                    continue;
                }
                c.current_management_scenario_revision = record.revision.to;
                if c.opened_at.is_some() {
                    effects.push(super::ManageEffect::CancelIncreases {
                        campaign_id: c.campaign_id,
                    });
                    blocked.insert(c.card_id, "SCENARIO_BASIS_REVISED".into());
                }
            }
        }
    }

    pub(super) fn build_management_change(
        &self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        out: &SymbolStepOut,
        campaign_id: CampaignId,
        input: &ManageInput,
        decision: &ManageDecision,
    ) -> Result<Option<ProposedChange>, KernelError> {
        let c = state
            .campaigns
            .get(&campaign_id)
            .ok_or_else(|| manage_error("change campaign"))?;
        let promote = decision.bundle.actions.contains(&ManageAction::Promote);
        let replan = decision.bundle.actions.contains(&ManageAction::Replan);
        if !promote && !replan {
            return Ok(None);
        }
        let mark = lane
            .read_mark_close_at(self.at)
            .ok_or_else(|| manage_error("change mark"))?;
        let campaign = build_domain_campaign(c, mark)?;
        let after_accept = decision.bundle.rule != ManageRule::R17;
        let beyond = if after_accept {
            target_zone(c)
        } else {
            ZoneBand {
                lo: c.geometry.lo,
                hi: c.geometry.hi,
            }
        };
        let target = replan
            .then(|| self.find_target_beyond(lane, c, beyond))
            .flatten();
        let event = c.target.and_then(|t| {
            out.events.iter().rev().find(|e| {
                e.stf == c.stf
                    && e.view_id == t.view_id
                    && e.available_at <= self.at
                    && matches!(e.kind, LevelEventKind::Accept | LevelEventKind::LevelExpire)
            })
        });
        let request = if promote {
            let accept = event
                .filter(|e| e.kind == LevelEventKind::Accept)
                .ok_or_else(|| manage_error("PROMOTE has an actual T ACCEPT cause"))?;
            let frame = self
                .read_trend_frame(lane, c, mark)
                .ok_or_else(|| manage_error("PROMOTE has the current confirmed alignment"))?;
            let facts = PromotionFacts {
                t_event: input.target.event,
                entry_alignment: c.alignment,
                current_alignment: frame.alignment,
                runner_qty: input
                    .position
                    .inventory
                    .checked_sub(input.position.tactical_resting_qty)
                    .map_err(manage_error)?,
            };
            // The writer validates the ACCEPT's current confirmed view. The original
            // target epsilon may predate it; both sides must use the same causal input.
            let lanes = lane.lanes();
            let view = &lanes
                .iter()
                .find(|l| l.stf == c.stf)
                .and_then(|l| l.views)
                .filter(|views| views.decision_at == self.at)
                .and_then(|views| views.read_view(accept.view_id))
                .ok_or_else(|| manage_error("PROMOTE has this close's accepted target view"))?
                .view;
            let zone = ZoneBand {
                lo: view.lo,
                hi: view.hi,
            };
            let eps = compute_zone_eps(
                view.a_s_f64,
                self.config.tick,
                (zone.lo, zone.hi),
                &self.config.policies.lsm,
            )
            .map_err(manage_error)?;
            let floor = compute_accept_stop_floor(c.side, zone, eps, self.config.tick)
                .map_err(manage_error)?;
            build_promote_request(
                &campaign,
                &facts,
                accept.idempotency_key(),
                floor,
                target.map(|t| t.view_id),
            )
            .map_err(manage_error)?
        } else {
            let Some(target) = target else {
                return Ok(None);
            };
            let cause = event.map_or(
                RevisionCause::MapRevision {
                    map_revision: Revision(lane.map_revision()),
                },
                |e| RevisionCause::LevelEvent(e.idempotency_key()),
            );
            build_replan_request(&campaign, cause, target.view_id)
        };
        Ok(Some(ProposedChange {
            campaign,
            request,
            target,
        }))
    }

    pub(super) fn queue_management_change(
        &mut self,
        change: ProposedChange,
        mut payload: ManagePayload,
    ) {
        payload.scenario_change_request = Some(change.request.clone());
        self.pending_scenario_changes.push(PendingScenarioChange {
            campaign: change.campaign,
            request: change.request,
            target: change.target,
            payload,
        });
    }

    /// Every campaign produced at most one request; PROMOTE folds its same ACCEPT's REPLAN in.
    pub(crate) fn apply_management_changes(
        &mut self,
        state: &mut DecisionState,
        lanes: &mut [SymbolLane<'_>],
        outs: &[SymbolStepOut],
        blocked_cards: &mut BTreeMap<CardId, String>,
        effects: &mut Vec<super::ManageEffect>,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        for mut pending in std::mem::take(&mut self.pending_scenario_changes) {
            let selector = RegistryCardSelector {
                current: &state.package_registry,
                previous: &state.package_registry,
                observed: &state.capabilities,
                previous_observed: &state.capabilities,
                barrier: self.at,
                previous_barrier: state.last_decision_at,
            };
            let lane = lanes
                .iter_mut()
                .zip(outs)
                .find(|(lane, _)| lane.symbol() == pending.campaign.symbol);
            let answer = match lane {
                Some((lane, out)) => lane.apply_management_change(
                    self.at,
                    &pending.campaign,
                    &pending.request,
                    &out.events,
                    self.btc,
                    &selector,
                ),
                None => Err(manage_error("management change symbol lane is unavailable")),
            };
            match answer {
                Ok((record, campaign)) => {
                    let kind = match record.revision.kind {
                        ScenarioRevisionKind::Promoted => K::ScenarioPromoted,
                        _ => K::ScenarioRevised,
                    };
                    work.push(
                        kind,
                        self.at,
                        &crate::replay::lines::build_revision_line(&record),
                    )?;
                    let c = state
                        .campaigns
                        .get_mut(&pending.request.campaign_id)
                        .ok_or_else(|| manage_error("management answer campaign exists"))?;
                    c.current_management_scenario_revision =
                        campaign.current_management_scenario_revision;
                    c.mgmt.scenario_change_refusal = None;
                    c.mgmt.promotions = campaign.promotion_history.clone();
                    if let Some(alignment) = pending.request.requested_policy_delta.runner_alignment
                    {
                        c.mgmt.alignment = Some(alignment);
                    }
                    if let Some(target) = pending.target {
                        c.target = Some(target);
                        c.mgmt.target_reached = false;
                        c.mgmt.pyramid_retest = None;
                        if let Some(lane) = lanes.iter().find(|l| l.symbol() == c.symbol) {
                            c.mgmt.blocking_inside = Some(snapshot_blocking_inside(lane, c));
                        }
                    }
                    pending.payload.scenario_change_revision = Some(record.revision.to);
                    effects.push(super::ManageEffect::CancelIncreases {
                        campaign_id: pending.request.campaign_id,
                    });
                    blocked_cards.insert(
                        pending.request.entry_card_pin.card_id,
                        "SCENARIO_MANAGEMENT_REVISED".into(),
                    );
                    if let Some(floor) = pending.request.requested_policy_delta.close_stop_floor {
                        self.apply_close_stop(state, pending.request.campaign_id, floor, work)?;
                    }
                }
                Err(error) => {
                    let id = pending.request.campaign_id;
                    pending.payload.scenario_change_refusal = Some(error.to_string());
                    if let Some(c) = state.campaigns.get_mut(&id) {
                        c.mgmt.scenario_change_refusal = Some(error.to_string());
                    }
                    blocked_cards.insert(
                        pending.request.entry_card_pin.card_id,
                        "SCENARIO_CHANGE_REFUSED".into(),
                    );
                    self.pending_pyramids.retain(|p| p.campaign_id != id);
                    self.bump_drop("manage", "SCENARIO_CHANGE_REFUSED");
                }
            }
            work.push(K::ManageIntent, self.at, &pending.payload)?;
        }
        Ok(())
    }
}
