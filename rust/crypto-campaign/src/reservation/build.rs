//! BUILD stage reservation (STRATEGY §6 MGMT-03 BUILD · §8 RISK-00 1 · §5 SC-CORE 「진입 단계 ×
//! 카드」; T08 T16 T40 T83). No IO. Decisions are in the parent module doc.
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::CapitalRequest;
use crypto_domain::num::Money;
use crypto_domain::scenario::EntryStage;

use super::{CampaignBudget, LegReservation, ReservationError, StageStatus};

impl CampaignBudget {
    /// Reserves the stage budget for a granted BUILD request.
    pub fn reserve_stage(
        &mut self,
        stage: EntryStage,
        request: &CapitalRequest,
        leg: LegReservation,
    ) -> Result<(), ReservationError> {
        self.validate_leg(request, &leg)?;
        if self.build_ended {
            return Err(ReservationError::BuildEnded);
        }
        match self.stages.get(&stage) {
            None => return Err(ReservationError::StageNotPlanned(stage)),
            Some(StageStatus::Open) => {}
            Some(_) => return Err(ReservationError::StageAlreadyUsed(stage)),
        }
        let planned = self.policy.stage_share(stage);
        if request.stage_fraction != planned {
            return Err(ReservationError::StageFractionMismatch {
                stage,
                requested: request.stage_fraction,
                planned,
            });
        }
        let risk = Money::notional(leg.u_px, leg.qty);
        let budget = self
            .stage_budget(stage)?
            .ok_or(ReservationError::StageNotPlanned(stage))?;
        if risk > budget {
            return Err(ReservationError::OverStageBudget {
                stage,
                risk,
                budget,
            });
        }
        let committed = self
            .r_filled
            .checked_add(self.outstanding_risk()?)?
            .checked_add(risk)?;
        if committed > self.r0_plan {
            return Err(ReservationError::OverPlan {
                risk,
                r0_plan: self.r0_plan,
            });
        }
        self.evaluate_cost_budget(leg.leg_cost)?;
        self.stages
            .insert(stage, StageStatus::Reserved(leg.reservation_id));
        self.insert_reservation(leg, LayerKind::Build(stage), risk, request.intent_hash);
        Ok(())
    }
}
