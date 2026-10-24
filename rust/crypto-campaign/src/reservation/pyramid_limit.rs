//! PYRAMID eligibility and risk limits (STRATEGY §6 MGMT-03 적격 · 레이어 · 캠페인; §8 RISK-00 4;
//! §5 정렬별 "WITH PYRAMID 적격 · NEUTRAL PROMOTE 뒤에만 · AGAINST PYRAMID 0"; T37 T83). No IO.
//!
//! The add's order price (① T ACCEPT retest band, ② PULLBACK_RESUME) and the campaign emergency
//! loss formula belong to `pyramid` (C70-04); this module takes their results as values and owns
//! the gate: eligibility, layer cap, campaign line, cost budget, and the reservation itself.
use std::collections::BTreeSet;

use crypto_domain::authority::KillMode;
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::CapitalRequest;
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Money, NumError, Rounding};
use crypto_domain::shadow::ProtectionStatus;
use crypto_domain::trend::{Alignment, Maturity};

use super::{CampaignBudget, LegReservation, ReservationError, StageStatus};

/// Identity of the continuation event that asks for the add (the `TriggerEvent.consume_key` or
/// the `LevelEvent` idempotency digest): one add per independent event (MGMT-03).
pub type ContinuationKey = Digest32;

/// Facts the MGMT-03 eligibility line reads that the budget does not own.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PyramidFacts {
    pub alignment: Alignment,
    /// The campaign was PROMOTEd (MGMT-06); AGAINST can never be (§5 정렬별).
    pub promoted: bool,
    /// Campaign PnL in R_E terms at the decision (MGMT-03 "R_E 손익 > 0"; RISK-00 4 손실 중 0).
    pub r_e_pnl: Money,
    /// Trend maturity of the card sTF (MGMT-03 "¬EXHAUSTED").
    pub maturity: Maturity,
    /// The target T is PROVISIONAL (MGMT-03 "T 비PROVISIONAL").
    pub target_provisional: bool,
    /// Room gate on the new T passed (`net_room_r ≥ room_min_r`, scenario room gate).
    pub room_passes: bool,
    /// Inside a scheduled macro window (D-30).
    pub in_event_window: bool,
    pub protection: ProtectionStatus,
    pub authority: KillMode,
    /// MGMT-01 R7 latch (`Campaign.htf_reversal_latch`).
    pub htf_reversal_latch: bool,
    pub continuation: ContinuationKey,
}

/// One failed MGMT-03 eligibility condition.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum PyramidBlock {
    /// AGAINST: PYRAMID 0, even if a promotion flag were set (T37).
    AgainstAlignment,
    /// NEUTRAL before PROMOTE.
    NeutralNotPromoted,
    /// R_E PnL ≤ 0 (no adds while losing or to recover a loss).
    NotInProfit,
    Exhausted,
    TargetProvisional,
    RoomFail,
    EventWindow,
    NotProtected,
    /// An unfilled BUILD reservation is still open (MGMT-03 "미체결 BUILD 회수 완료").
    BuildOutstanding,
    /// A PYRAMID reservation is still open.
    PyramidOutstanding,
    /// `n ≥ max_adds`.
    MaxAdds,
    /// This continuation event already produced an add.
    ContinuationUsed,
    /// KILL_ENTRIES or KILL_FLATTEN.
    Kill,
    HtfReversalLatch,
}

/// A granted PYRAMID leg: the reservation fields plus the layer funding estimate and the campaign
/// emergency loss after the add (MGMT-03 캠페인 line, computed by `pyramid`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PyramidLeg {
    /// `u_px` is measured against `E_rt` (MGMT-03 레이어 line).
    pub leg: LegReservation,
    pub funding: Money,
    pub campaign_loss_after: Money,
}

impl CampaignBudget {
    /// Every MGMT-03 eligibility condition that fails (empty = eligible).
    pub fn evaluate_pyramid_eligibility(&self, facts: &PyramidFacts) -> BTreeSet<PyramidBlock> {
        let mut blocks = BTreeSet::new();
        let mut block = |failed: bool, reason: PyramidBlock| {
            if failed {
                blocks.insert(reason);
            }
        };
        block(
            facts.alignment == Alignment::Against,
            PyramidBlock::AgainstAlignment,
        );
        block(
            facts.alignment == Alignment::Neutral && !facts.promoted,
            PyramidBlock::NeutralNotPromoted,
        );
        block(facts.r_e_pnl.0 <= 0, PyramidBlock::NotInProfit);
        block(
            facts.maturity == Maturity::Exhausted,
            PyramidBlock::Exhausted,
        );
        block(facts.target_provisional, PyramidBlock::TargetProvisional);
        block(!facts.room_passes, PyramidBlock::RoomFail);
        block(facts.in_event_window, PyramidBlock::EventWindow);
        block(
            facts.protection != ProtectionStatus::Protected,
            PyramidBlock::NotProtected,
        );
        let open_kind = |pyramid: bool| {
            self.open
                .values()
                .any(|reservation| matches!(reservation.kind, LayerKind::Pyramid(_)) == pyramid)
        };
        block(open_kind(false), PyramidBlock::BuildOutstanding);
        block(open_kind(true), PyramidBlock::PyramidOutstanding);
        block(
            self.adds_filled >= self.policy.max_adds,
            PyramidBlock::MaxAdds,
        );
        block(
            self.continuations.contains(&facts.continuation),
            PyramidBlock::ContinuationUsed,
        );
        block(!facts.authority.allows_new_risk(), PyramidBlock::Kill);
        block(facts.htf_reversal_latch, PyramidBlock::HtfReversalLatch);
        blocks
    }

    /// Layer `n` cap `add_risk_r × base × decay^(n−1)` (RISK-00 4), base = `R_filled(BUILD)`
    /// (≤ v63) or `R0_plan` (D-91, [`super::PyramidRiskBase`]); 0 for `n = 0`.
    pub fn pyramid_layer_cap(&self, layer: u8) -> Result<Money, NumError> {
        if layer == 0 {
            return Ok(Money(0));
        }
        let mut cap = self
            .pyramid_cap_base()
            .mul_rate(self.policy.add_risk_r, Rounding::Floor)?;
        for _ in 1..layer {
            cap = cap.mul_rate(self.policy.add_risk_decay, Rounding::Floor)?;
        }
        Ok(cap)
    }

    /// The base of [`Self::pyramid_layer_cap`]: `R_filled(BUILD)` or the fixed `R0_plan`. A
    /// campaign with no BUILD fill has base 0 under both (no add to a position BUILD never
    /// opened — e.g. a budget restored around an orphan release — as under the `R_filled` base).
    pub fn pyramid_cap_base(&self) -> Money {
        match self.policy.add_risk_base {
            super::PyramidRiskBase::RFilled => self.r_filled,
            super::PyramidRiskBase::R0Plan if self.r_filled.0 > 0 => self.r0_plan,
            super::PyramidRiskBase::R0Plan => Money(0),
        }
    }

    /// Reserves a PYRAMID layer; returns its kind `Pyramid(n)`.
    pub fn reserve_pyramid(
        &mut self,
        request: &CapitalRequest,
        facts: &PyramidFacts,
        pyramid: PyramidLeg,
    ) -> Result<LayerKind, ReservationError> {
        let leg = pyramid.leg;
        self.validate_leg(request, &leg)?;
        if pyramid.funding.0 < 0 {
            return Err(ReservationError::NotPositive);
        }
        let blocks = self.evaluate_pyramid_eligibility(facts);
        if !blocks.is_empty() {
            return Err(ReservationError::PyramidIneligible(blocks));
        }
        let layer = self.adds_filled.saturating_add(1);
        let risk = Money::notional(leg.u_px, leg.qty).checked_add(pyramid.funding)?;
        let cap = self.pyramid_layer_cap(layer)?;
        if risk > cap {
            return Err(ReservationError::LayerOverCap { layer, risk, cap });
        }
        if pyramid.campaign_loss_after > self.r0_plan {
            return Err(ReservationError::CampaignLossOverPlan {
                loss: pyramid.campaign_loss_after,
                r0_plan: self.r0_plan,
            });
        }
        self.evaluate_cost_budget(leg.leg_cost)?;
        self.build_ended = true;
        for status in self.stages.values_mut() {
            if *status == StageStatus::Open {
                *status = StageStatus::Forgone;
            }
        }
        self.continuations.insert(facts.continuation);
        let kind = LayerKind::Pyramid(layer);
        self.insert_reservation(leg, kind, risk, request.intent_hash);
        Ok(kind)
    }
}
