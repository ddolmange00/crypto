//! Step ⑨ management of filled campaigns: pinned thesis, `manage_decide` on the assembled
//! `ManageInput`, and the effects of the decision bundle (STRATEGY §6 MGMT-00 ~ MGMT-07; §5
//! 논지선; ARCHITECTURE §1-3 row `manage_decide` → runtime step ⑨; T12 T31 T32 T37 T99 T130).
//!
//! Thesis: at the first step after a campaign's first fill its thesis is pinned
//! (`crypto_scenario::thesis::create_pinned_thesis` with the card and its live track); every later
//! 1m bar (`PinnedBar::Intrabar`) and card-sTF close (`PinnedBar::Close`) steps it with the arm's
//! `ThesisPolicy`, and the emissions of the step enter `ThesisFacts`.
//!
//! Facts assembled here (each field's producer; "not built" = the canon names a producer the 80 %
//! kernel does not have, filled with the neutral value that asserts nothing):
//! - position: campaign ledger (inventory, average), build phase from the filled stages, resting
//!   increase = a working stage order, resting TACTICAL quantity, `layer_filled` = a BUILD fill
//!   of the step or one no evaluation has reached the matrix with yet (decision, canon silent: at
//!   the fill step the protection is PENDING until ⑩ re-arms it, so R4 pre-empts every row below
//!   it and MGMT-04 "첫 체결" TACTICAL could never rest; the fact is kept while the decision is R4
//!   and cleared by the first decision of another row);
//! - accounting `Consistent` (the ledger re-checks its identities on every fill); kill = authority;
//! - protection: `ProtectionState` status and `S_close`, `realtime_stop_filled` of the step (③),
//!   pinned ε of the card geometry;
//! - margin re-check at mark: not built (`buffer_violated = false`);
//! - thesis: the pinned thesis above; `S_close` verdict at a card-sTF close
//!   (`evaluate_close_stop`); `SCOUT_UNCONFIRMED` from the book signal; higher-TF opposite
//!   structure: not built (`false`); degrade facts: not built (default);
//! - continuation: `latest_trail_swing` = the latest `mgmt.k_trail` confirmed sTF pivot (low for a
//!   long) on the favourable side of the average since the campaign opened
//!   (`crypto_map::producers::pivots`); `new_trail_swing` = the same when confirmed by this close;
//!   `pullback_resume`: not built;
//! - gates: not built (all false); fingerprint `Identical` (one pinned configuration per run);
//! - target: T event = the last LevelEvent of the step on the pinned T1 view (MGMT-00 T 사건 map:
//!   APPROACH, TOUCH, HELD → REJECT, CLOSE_BREAK, ACCEPT (RETEST_HOLD when flagged), BREAK_FAIL,
//!   EXPIRE, LEAVE), else `NEAR_REJECT` at a card-sTF close when
//!   `crypto_campaign::manage::evaluate_near_reject` holds; T zone and ε of the pin; runner table
//!   of the policy; round-trip cost `c_rt` = average × (maker + taker) + slip (per unit, ceil);
//! - checkpoint: not built (`NotFired`); advance: not built (PROMOTE / PYRAMID / BUILD / R17 — BUILD
//!   stages post through the entry path, PYRAMID is ablation ④'s fixture evidence).
//!
//! Effects: `CANCEL` cancels the campaign's working stage orders and its resting TACTICAL; `EXIT`
//! = a marketable reduce-only exit of the whole inventory; `REDUCE` post-only = the resting
//! TACTICAL at its limit (replace), marketable = an exit of that quantity; `ADJUST_PROTECTION` =
//! the `S_close` candidate through `crypto_campaign::ratchet::ratchet_close_stop` (new `E_rt`
//! pending from the next 1m boundary); `REARM` / an outstanding protection debt = a protection
//! re-arm at ⑩. `PROMOTE` · `REPLAN` · `PYRAMID` · `BUILD` are recorded in the `ManageIntent`
//! only (the book has no change-request input yet, ⑧). HOLD bundles are not written.
use std::collections::BTreeSet;

use crypto_campaign::manage::{ManageDecision, ManageInput, OrderStyle, manage_decide};
use crypto_campaign::ratchet::{
    RatchetGeometry, RatchetOutcome, RatchetSource, ratchet_close_stop,
};
use crypto_domain::campaign::{ExitReason, ManageAction, ManageRule, TEvent};
use crypto_domain::ids::CampaignId;
use crypto_domain::level::{LevelEvent, LevelEventKind};
use crypto_domain::num::{Px, Qty};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_scenario::thesis::ThesisEmission;

use super::StepCampaign;
use super::booking::build_protection_payload;
use crate::kernel::payload::ManagePayload;
use crate::kernel::state::DecisionState;
use crate::kernel::symbol::{SymbolLane, SymbolStepOut};
use crate::kernel::{KernelError, StepWork};

mod input;
mod thesis;

fn manage_error(detail: impl ToString) -> KernelError {
    KernelError::Campaign(detail.to_string())
}

/// An effect of a management decision for ⑩.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) enum ManageEffect {
    CancelIncreases {
        campaign_id: CampaignId,
    },
    Exit {
        campaign_id: CampaignId,
        qty: Qty,
        reason: Option<ExitReason>,
    },
    Tactical {
        campaign_id: CampaignId,
        qty: Qty,
        limit_px: Px,
    },
    Rearm {
        campaign_id: CampaignId,
    },
}

fn map_t_event(event: &LevelEvent) -> TEvent {
    match event.kind {
        LevelEventKind::LevelApproach => TEvent::Approach,
        LevelEventKind::Touch => TEvent::Touch,
        LevelEventKind::LevelHeld => TEvent::Reject,
        LevelEventKind::CloseBreak => TEvent::CloseBreak,
        LevelEventKind::Accept if event.retest_hold => TEvent::RetestHold,
        LevelEventKind::Accept => TEvent::Accept,
        LevelEventKind::BreakFail => TEvent::BreakFail,
        LevelEventKind::LevelExpire => TEvent::Expire,
        LevelEventKind::LevelLeave => TEvent::Leave,
        _ => TEvent::None,
    }
}

impl StepCampaign<'_> {
    pub(crate) fn manage_campaigns(
        &mut self,
        state: &mut DecisionState,
        lane: &SymbolLane<'_>,
        out: &SymbolStepOut,
        emissions: &[(CampaignId, Vec<ThesisEmission>)],
        work: &mut StepWork,
    ) -> Result<Vec<ManageEffect>, KernelError> {
        let ids: Vec<CampaignId> = state
            .campaigns
            .values()
            .filter(|c| c.symbol == lane.symbol() && c.is_open() && c.inventory().0 > 0)
            .map(|c| c.campaign_id)
            .collect();
        let mut effects = Vec::new();
        for campaign_id in ids {
            let signals = emissions
                .iter()
                .find(|(id, _)| *id == campaign_id)
                .map(|(_, s)| s.clone())
                .unwrap_or_default();
            let Some(input) = self.build_manage_input(state, lane, out, campaign_id, signals)?
            else {
                continue;
            };
            let decision =
                manage_decide(&input, &self.config.policies.management).map_err(manage_error)?;
            if decision.bundle.rule != ManageRule::R4
                && let Some(c) = state.campaigns.get_mut(&campaign_id)
            {
                c.fill_unmanaged = false;
            }
            self.apply_decision(
                state,
                lane,
                campaign_id,
                &input,
                &decision,
                &mut effects,
                work,
            )?;
            if state
                .debt
                .debt(campaign_id)
                .map_err(manage_error)?
                .is_some()
            {
                effects.push(ManageEffect::Rearm { campaign_id });
            }
        }
        Ok(effects)
    }

    /// Effects and state writes of one decision (module docs).
    #[allow(clippy::too_many_arguments)]
    fn apply_decision(
        &mut self,
        state: &mut DecisionState,
        lane: &SymbolLane<'_>,
        campaign_id: CampaignId,
        input: &ManageInput,
        decision: &ManageDecision,
        effects: &mut Vec<ManageEffect>,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        let actions: BTreeSet<ManageAction> = decision.bundle.actions.iter().copied().collect();
        let only_hold = actions
            .iter()
            .all(|a| matches!(a, ManageAction::Hold | ManageAction::AddBlock));
        if decision.set_htf_latch
            && let Some(c) = state.campaigns.get_mut(&campaign_id)
        {
            c.htf_latch = true;
        }
        if only_hold {
            return Ok(());
        }
        let exit_reason = decision.bundle.exit.map(|cause| cause.reason);
        if actions.contains(&ManageAction::Cancel) {
            effects.push(ManageEffect::CancelIncreases { campaign_id });
        }
        if actions.contains(&ManageAction::Exit) {
            effects.push(ManageEffect::Exit {
                campaign_id,
                qty: input.position.inventory,
                reason: exit_reason,
            });
        } else if actions.contains(&ManageAction::Reduce)
            && let Some(order) = decision.order
        {
            match order.style {
                OrderStyle::PostOnly { limit_px } => effects.push(ManageEffect::Tactical {
                    campaign_id,
                    qty: order.qty,
                    limit_px,
                }),
                OrderStyle::Marketable => effects.push(ManageEffect::Exit {
                    campaign_id,
                    qty: order.qty,
                    reason: exit_reason,
                }),
                OrderStyle::FillRecord => {}
            }
        }
        if actions.contains(&ManageAction::Rearm) {
            effects.push(ManageEffect::Rearm { campaign_id });
        }
        if let Some(candidate) = decision.close_stop_candidate {
            self.apply_close_stop(state, campaign_id, candidate, work)?;
        }
        work.push(
            K::ManageIntent,
            self.at,
            &ManagePayload {
                symbol: lane.symbol(),
                campaign_id,
                rule: decision.bundle.rule,
                reason: format!("{:?}", decision.reason),
                actions: actions.into_iter().collect(),
                exit: exit_reason,
                reduce_e8: decision.order.map(|o| o.qty.0),
                limit_e8: decision.order.and_then(|o| match o.style {
                    OrderStyle::PostOnly { limit_px } => Some(limit_px.0),
                    _ => None,
                }),
                close_stop_candidate_e8: decision.close_stop_candidate.map(|px| px.0),
                decided_at_us: self.at.0,
            },
        )
    }

    fn apply_close_stop(
        &mut self,
        state: &mut DecisionState,
        campaign_id: CampaignId,
        candidate: Px,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        let Some(c) = state.campaigns.get_mut(&campaign_id) else {
            return Ok(());
        };
        let Some(protection) = c.protection else {
            return Ok(());
        };
        let geometry = RatchetGeometry {
            side: c.side,
            eps: c.geometry.eps,
            a_pin: c.geometry.a_f64,
            emergency_m: self.config.policies.scenario.emergency_m,
            tick: self.config.tick,
        };
        let expected = protection.close_stop.map_or(0, |line| line.version);
        let outcome = ratchet_close_stop(
            &protection,
            &[RatchetSource::RuleC { candidate }],
            &geometry,
            expected,
            self.at,
        )
        .map_err(manage_error)?;
        if let RatchetOutcome::Tightened {
            state: next,
            realtime,
            ..
        } = outcome
        {
            work.push(
                K::ProtectionMoved,
                self.at,
                &build_protection_payload(c, &next),
            )?;
            c.protection = Some(next);
            c.pending_stop = realtime;
        }
        Ok(())
    }
}
