//! Entry: stage request, sizing and single-leg feasibility (`super` module docs).
use crypto_campaign::feasibility::{
    FeasibilityGrant, FeasibilityInput, FeasibilityVerdict, IsolatedPosition, PositionLeg,
    evaluate_feasibility,
};
use crypto_campaign::sizing::{
    SizedStage, StageSizing, StageSizingInput, build_multipliers, compute_r0_plan, size_stage_with,
};
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields};
use crypto_domain::ids::{LayerId, canonical_digest};
use crypto_domain::num::{Money, Px};
use crypto_domain::scenario::{FirstTargetRef, ScenarioCard, ZoneBand};
use crypto_map::lsm::geometry::compute_zone_eps;
use crypto_map::policy::LsmPolicy;

use super::{EntryCandidate, PostedStage, STAGE_INTENT_TAG, campaign_error, campaign_id_of};
use crate::kernel::KernelError;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::{DecisionState, TargetPin};
use crate::kernel::symbol::SymbolLane;

/// T1 of the card as the management target: the view band and the view's own ε (`lsm.eps_k · A_s`,
/// `compute_zone_eps`), when T1 is a view.
fn build_target_pin(
    lane: &SymbolLane<'_>,
    card: &ScenarioCard,
    lsm: &LsmPolicy,
    tick: Px,
) -> Option<TargetPin> {
    let FirstTargetRef::View { view_id } = card.targets.t1 else {
        return None;
    };
    let lanes = lane.lanes();
    let lane_view = lanes.iter().find(|l| l.stf == card.scenario_tf)?;
    let view = &lane_view.views?.read_view(view_id)?.view;
    let eps = compute_zone_eps(view.a_s_f64, tick, (view.lo, view.hi), lsm).ok()?;
    Some(TargetPin {
        view_id,
        zone: ZoneBand {
            lo: view.lo,
            hi: view.hi,
        },
        eps,
    })
}

impl StepCampaign<'_> {
    /// `(request, R0_plan)` of a posted stage (the campaign's fixed R0 when it exists).
    fn build_stage_request(
        &mut self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        posted: &PostedStage,
        equity: Money,
    ) -> Result<Option<(CapitalRequest, Money)>, KernelError> {
        let policies = &self.config.policies;
        let card = &posted.card;
        let campaign_id = campaign_id_of(card.card_id);
        let multipliers = build_multipliers(&policies.scenario, card.alignment, card.rank);
        let r0_plan = match state.campaigns.get(&campaign_id) {
            Some(campaign) => campaign.r0_plan,
            None => compute_r0_plan(equity, policies.risk.r_fraction, multipliers)
                .map_err(campaign_error)?,
        };
        let layer_index = card
            .stages
            .iter()
            .position(|s| *s == posted.stage)
            .unwrap_or(0);
        let intent_hash =
            canonical_digest(STAGE_INTENT_TAG, &(card.card_id, posted.stage, self.at.0))?;
        let request = CapitalRequest::try_from(CapitalRequestFields {
            campaign_id,
            layer_id: LayerId(layer_index as u64 + 1),
            symbol: lane.symbol(),
            side: card.side,
            risk_fraction: policies.risk.r_fraction,
            multipliers,
            stage_fraction: policies.reservation.stage_share(posted.stage),
            limit_px: posted.limit_px,
            emergency_px: card.emergency_px,
            intent_hash,
            requested_at: self.at,
        });
        match request {
            Ok(request) => Ok(Some((request, r0_plan))),
            Err(_) => {
                self.bump_drop("economics", "REQUEST_INVALID");
                self.record_approval_judgment(
                    card.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused("REQUEST_INVALID"),
                );
                Ok(None)
            }
        }
    }

    /// `size_stage_with` then the single-leg `evaluate_feasibility`: the sized stage and its margin
    /// claim, or a drop.
    fn size_and_check(
        &mut self,
        lane: &SymbolLane<'_>,
        posted: &PostedStage,
        request: &CapitalRequest,
        r0_plan: Money,
    ) -> Result<Option<(SizedStage, FeasibilityGrant, f64)>, KernelError> {
        let policies = &self.config.policies;
        let card = &posted.card;
        let spec = self
            .config
            .specs
            .get(&lane.symbol())
            .ok_or_else(|| campaign_error("no instrument spec"))?;
        let Some(book) = lane
            .book()
            .read_card(card.card_id)
            .map_err(campaign_error)?
        else {
            return Ok(None);
        };
        let thresholds = policies.scenario.gate_thresholds(card.alignment);
        let input = StageSizingInput::from_request(
            request,
            r0_plan,
            book.gate.t1_near,
            posted.terms,
            thresholds,
            spec,
        );
        let sized = match size_stage_with(&input, &policies.sizing, card.thesis_px)
            .map_err(campaign_error)?
        {
            StageSizing::Sized(sized) => sized,
            StageSizing::Skipped(skip) => {
                self.bump_drop("economics", &format!("SIZE_SKIPPED:{skip:?}"));
                self.record_approval_judgment(
                    card.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "SIZE_SKIPPED:{skip:?}"
                    )),
                );
                return Ok(None);
            }
        };
        let a_s = book.anchor.a;
        let position = IsolatedPosition::from_legs(
            card.side,
            &[PositionLeg {
                px: posted.limit_px,
                qty: sized.qty,
            }],
        )
        .map_err(campaign_error)?;
        let verdict = evaluate_feasibility(&FeasibilityInput {
            position,
            emergency: card.emergency_px,
            stress_slip: posted.terms.slip,
            a_s,
            fees: policies.scenario.fees,
            spec,
            table: &self.config.mmr,
            policy: &policies.risk,
        })
        .map_err(campaign_error)?;
        match verdict {
            FeasibilityVerdict::Feasible(grant) => Ok(Some((sized, grant, a_s))),
            FeasibilityVerdict::Denied(denial) => {
                self.bump_drop("economics", &format!("FEASIBILITY:{denial:?}"));
                self.record_approval_judgment(
                    card.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "FEASIBILITY:{denial:?}"
                    )),
                );
                Ok(None)
            }
        }
    }

    /// Sizes a posted stage into an allocation candidate (or a drop).
    pub(crate) fn size_entry(
        &mut self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        posted: PostedStage,
        equity: Money,
    ) -> Result<Option<EntryCandidate>, KernelError> {
        let Some((request, r0_plan)) = self.build_stage_request(state, lane, &posted, equity)?
        else {
            return Ok(None);
        };
        let Some((sized, grant, a_s)) = self.size_and_check(lane, &posted, &request, r0_plan)?
        else {
            return Ok(None);
        };
        let interval = posted
            .card
            .scenario_tf
            .fixed_interval()
            .ok_or_else(|| campaign_error("sTF interval"))?;
        let policies = &self.config.policies;
        let target = build_target_pin(lane, &posted.card, &policies.lsm, self.config.tick);
        Ok(Some(EntryCandidate {
            recipe: posted.recipe,
            kind: LayerKind::Build(posted.stage),
            limit_policy: posted.intent.body.limit_policy,
            request,
            sized,
            claim: grant.margin_claim,
            leverage: grant.leverage,
            r0_plan,
            terms: posted.terms,
            a_s,
            grant_expiry: self.at.checked_add(interval).map_err(campaign_error)?,
            target,
            geometry: posted.geometry,
            card: posted.card,
            pyramid: None,
        }))
    }
}
