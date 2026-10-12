//! BUILD stage reservation (STRATEGY §6 MGMT-03 BUILD · §8 RISK-00 1 · §5 SC-CORE 「진입 단계 ×
//! 카드」; T08 T16 T40 T83; D-53 SCOUT ladder). No IO. Decisions are in the parent module doc.
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::CapitalRequest;
use crypto_domain::num::{E8, Money, Rounding};
use crypto_domain::scenario::EntryStage;

use super::{
    CampaignBudget, LadderGrant, LadderSlot, LegReservation, ReservationError, StageStatus,
};

impl CampaignBudget {
    /// Reserves the stage budget for a granted BUILD request (one-leg stage).
    pub fn reserve_stage(
        &mut self,
        stage: EntryStage,
        request: &CapitalRequest,
        leg: LegReservation,
    ) -> Result<(), ReservationError> {
        self.reserve_stage_leg(stage, LadderSlot::SINGLE, request, leg)
    }

    /// Reserves one D-53 ladder leg of a BUILD stage (parent module doc): leg 1 (index 0) opens
    /// the stage; a deeper leg joins the stage's open leg-1 grant. Leg risk `q × u` ≤
    /// `floor(stage budget × w)`, the stage's legs together ≤ the stage budget, and the campaign
    /// line `R_filled + outstanding + risk ≤ R0_plan` as for any stage. [`LadderSlot::SINGLE`] is
    /// the one-leg rule exactly.
    pub fn reserve_stage_leg(
        &mut self,
        stage: EntryStage,
        slot: LadderSlot,
        request: &CapitalRequest,
        leg: LegReservation,
    ) -> Result<(), ReservationError> {
        self.validate_leg(request, &leg)?;
        if self.build_ended {
            return Err(ReservationError::BuildEnded);
        }
        if !slot.is_valid() {
            return Err(ReservationError::LadderSlotInvalid { stage, slot });
        }
        self.validate_stage_slot(stage, slot)?;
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
        let leg_cap = budget.mul_rate(slot.weight, Rounding::Floor)?;
        if risk > leg_cap {
            return Err(ReservationError::OverStageBudget {
                stage,
                risk,
                budget: leg_cap,
            });
        }
        let stage_risk = self.compute_ladder_risk(stage)?.checked_add(risk)?;
        if stage_risk > budget {
            return Err(ReservationError::OverStageBudget {
                stage,
                risk: stage_risk,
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
        if slot.index == 0 {
            self.stages
                .insert(stage, StageStatus::Reserved(leg.reservation_id));
        }
        if !slot.is_single() {
            self.ladder
                .insert(leg.reservation_id, LadderGrant { stage, slot });
        }
        self.insert_reservation(leg, LayerKind::Build(stage), risk, request.intent_hash);
        Ok(())
    }

    /// Leg 1 needs an open stage; a deeper leg needs the stage reserved by its ladder's leg 1, a
    /// free `(stage, leg)` and room for its share (shares of one stage ≤ 1).
    fn validate_stage_slot(
        &self,
        stage: EntryStage,
        slot: LadderSlot,
    ) -> Result<(), ReservationError> {
        let status = self
            .stages
            .get(&stage)
            .ok_or(ReservationError::StageNotPlanned(stage))?;
        if slot.index == 0 {
            return match status {
                StageStatus::Open => Ok(()),
                _ => Err(ReservationError::StageAlreadyUsed(stage)),
            };
        }
        match status {
            StageStatus::Reserved(_) => {}
            StageStatus::Open => return Err(ReservationError::LadderLegWithoutFirst(stage)),
            _ => return Err(ReservationError::StageAlreadyUsed(stage)),
        }
        let mut has_first = false;
        let mut shares = i128::from(slot.weight.0);
        for (_, granted) in self.ladder_grants(stage) {
            if granted.index == slot.index {
                return Err(ReservationError::LadderLegDuplicate {
                    stage,
                    index: slot.index,
                });
            }
            has_first |= granted.index == 0;
            shares += i128::from(granted.weight.0);
        }
        if !has_first {
            return Err(ReservationError::LadderLegWithoutFirst(stage));
        }
        if shares > i128::from(E8) {
            return Err(ReservationError::LadderSlotInvalid { stage, slot });
        }
        Ok(())
    }

    /// `Σ` granted risk `q × u` of the ladder legs of `stage` (open and released; the released
    /// remainder is not reusable, T83).
    fn compute_ladder_risk(&self, stage: EntryStage) -> Result<Money, ReservationError> {
        let mut total = Money(0);
        for (id, _) in self.ladder_grants(stage) {
            let reserved = match self.open.get(&id) {
                Some(open) => open.reserved_risk,
                None => self
                    .used_reservations
                    .get(&id)
                    .and_then(|settlement| settlement.released)
                    .map_or(Money(0), |released| released.reservation.reserved_risk),
            };
            total = total.checked_add(reserved)?;
        }
        Ok(total)
    }
}
