//! Allocation, reservation and approval of the campaign probe (`super` module docs): one
//! `allocate` over a close's candidates with the joint same-symbol liquidation line, then for every
//! admitted candidate `CampaignBudget::open` + `reserve_stage` and `approve_risk_increase` under the
//! measurement-only CLEAR authority.
use std::collections::BTreeMap;

use crypto_campaign::approval::{
    AllocationCandidate, AllocationVerdict, ApprovalError, IncreaseContext, MarginBook, allocate,
    approve_risk_increase,
};
use crypto_campaign::feasibility::{
    FeasibilityInput, FeasibilityVerdict, IsolatedPosition, PositionLeg, evaluate_feasibility,
    resolve_outermost_emergency,
};
use crypto_campaign::reservation::{CampaignBudget, LegReservation, ReservationPolicy};
use crypto_domain::capital::{CapitalGrant, CapitalGrantFields, CapitalRequest, FeasibilityChecks};
use crypto_domain::ids::{Digest32, ReservationId, Revision};
use crypto_domain::num::{Money, Px, Qty};

use super::{CampaignProbe, Pending, bump, name_variant, refuse};
use crate::replay::ReplayError;
use crate::replay::driver::StepView;

impl CampaignProbe {
    pub(super) fn allocate_and_approve(
        &mut self,
        step: &StepView<'_>,
        equity: Money,
        candidates: Vec<AllocationCandidate>,
        pending: &BTreeMap<Digest32, Pending>,
    ) -> Result<(), ReplayError> {
        if candidates.is_empty() {
            return Ok(());
        }
        let (spec, table, policy, fees) =
            (&self.spec, &self.table, &self.policy, step.scenario.fees);
        let joint = |admitted: &[&AllocationCandidate], candidate: &AllocationCandidate| {
            let side = candidate.request.side;
            let same = admitted
                .iter()
                .filter(|other| {
                    other.request.symbol == candidate.request.symbol && other.request.side == side
                })
                .chain(std::iter::once(&candidate));
            let legs: Vec<PositionLeg> = same
                .clone()
                .map(|other| PositionLeg {
                    px: other.request.limit_px,
                    qty: other.qty,
                })
                .collect();
            let lines: Vec<Px> = same.map(|other| other.request.emergency_px).collect();
            let (Ok(position), Some(emergency)) = (
                IsolatedPosition::from_legs(side, &legs),
                resolve_outermost_emergency(side, &lines),
            ) else {
                return false;
            };
            let Some(facts) = pending.get(&candidate.request.intent_hash) else {
                return false;
            };
            matches!(
                evaluate_feasibility(&FeasibilityInput {
                    position,
                    emergency,
                    stress_slip: facts.stress_slip,
                    a_s: facts.a_s,
                    fees,
                    spec,
                    table,
                    policy,
                }),
                Ok(FeasibilityVerdict::Feasible(_))
            )
        };
        let allocation = allocate(
            candidates,
            MarginBook {
                equity_snapshot: equity,
                committed: Vec::new(),
            },
            &joint,
        )
        .map_err(|error| refuse(error.to_string()))?;
        for row in &allocation.rows {
            match &row.verdict {
                AllocationVerdict::Denied(reason) => {
                    bump(&mut self.counts.allocation_denied, &name_variant(&reason));
                }
                AllocationVerdict::Admitted => {
                    self.counts.allocated += 1;
                    let request = &row.candidate.request;
                    if let Some(facts) = pending.get(&request.intent_hash) {
                        self.reserve_and_approve(step, request, row.candidate.qty, facts)?;
                    }
                }
            }
        }
        Ok(())
    }

    fn reserve_and_approve(
        &mut self,
        step: &StepView<'_>,
        request: &CapitalRequest,
        qty: Qty,
        facts: &Pending,
    ) -> Result<(), ReplayError> {
        let reservation_id = ReservationId(1);
        let mut budget = CampaignBudget::open(
            request.campaign_id,
            facts.r0_plan,
            &facts.planned,
            ReservationPolicy::INITIAL,
        )
        .map_err(|error| refuse(error.to_string()))?;
        let leg = LegReservation {
            reservation_id,
            layer_id: request.layer_id,
            qty,
            u_px: facts.sized.u_px,
            leg_cost: facts.expected_fees,
        };
        if let Err(error) = budget.reserve_stage(facts.stage, request, leg) {
            bump(&mut self.counts.reserve_refused, &name_variant(&error));
            return Ok(());
        }
        let checks = FeasibilityChecks {
            margin: true,
            liquidation: true,
            liquidity: true,
            min_qty: true,
            min_notional: true,
            protection: true,
            cost_budget: true,
        };
        let grant = CapitalGrant::try_from(CapitalGrantFields {
            campaign_id: request.campaign_id,
            layer_id: request.layer_id,
            qty,
            feasibility: checks,
            reservation_id,
            kill_epoch: self.authority.kill_epoch,
            intent_hash: request.intent_hash,
            expiry: facts.grant_expiry,
        })?;
        let ctx = IncreaseContext {
            authority: &self.authority,
            protection: &self.protection,
            budget: &budget,
            spent: &self.spent,
            reconciled: true,
            sized_revision: Revision(0),
            current_revision: Revision(0),
            now: step.decision_at,
        };
        match approve_risk_increase(request, &grant, &ctx) {
            Ok(_) => self.counts.approved += 1,
            Err(ApprovalError::Refused(refusals)) => {
                for refusal in refusals {
                    bump(&mut self.counts.approval_refused, &name_variant(&refusal));
                }
            }
            Err(error) => return Err(refuse(error.to_string())),
        }
        Ok(())
    }
}
