//! Step ⑨ management of filled campaigns: pinned thesis, `manage_decide` on the assembled
//! `ManageInput`, and the effects of the decision bundle (STRATEGY §6 MGMT-00 ~ MGMT-07; §5
//! 논지선; ARCHITECTURE §1-3 row `manage_decide` → runtime step ⑨; T12 T31 T32 T37 T99 T130).
//!
//! Thesis: at the first step after a campaign's first fill its thesis is pinned
//! (`crypto_scenario::thesis::create_pinned_thesis` with the card and its live track); every later
//! 1m bar (`PinnedBar::Intrabar`) and card-sTF close (`PinnedBar::Close`) steps it with the arm's
//! `ThesisPolicy`, and the emissions of the step enter `ThesisFacts`.
//!
//! Facts assembled here (each field's producer; "not built" = the canon names a producer the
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
//! - margin re-check at mark: [`facts`] (isolated liquidation at the granted `L*` against
//!   `E_rt ∓ B`);
//! - thesis: the pinned thesis above; `S_close` verdict at a card-sTF close
//!   (`evaluate_close_stop`); `SCOUT_UNCONFIRMED` from the book signal; higher-TF opposite
//!   structure and the degrade facts (flow, alignment, room re-check): [`facts`] at the
//!   card-sTF close;
//! - continuation: `latest_trail_swing` = the latest `mgmt.k_trail` confirmed sTF pivot (low for a
//!   long) on the favourable side of the average since the campaign opened
//!   (`crypto_map::producers::pivots`); `new_trail_swing` = the same when confirmed by this close;
//!   `pullback_resume`: [`facts`] (`crypto_campaign::pyramid::evaluate_trigger` on the
//!   confirmed k_trail swings);
//! - gates: [`facts`] (DATA_GAP · MARK_UNAVAILABLE · event window · W4);
//!   fingerprint `Identical` (one pinned configuration per run);
//! - target: T event = the last LevelEvent of the step on the pinned T1 view (MGMT-00 T 사건 map:
//!   APPROACH, TOUCH, HELD → REJECT, CLOSE_BREAK, ACCEPT (RETEST_HOLD when flagged), BREAK_FAIL,
//!   EXPIRE, LEAVE), else `NEAR_REJECT` at a card-sTF close when
//!   `crypto_campaign::manage::evaluate_near_reject` holds; T zone and ε of the pin; runner table
//!   of the policy; round-trip cost `c_rt` = average × (maker + taker) + slip (per unit, ceil);
//!   `pyramid_retest` = the filled PYRAMID ① layer's retest verdict (none is filled today);
//! - checkpoint: [`checkpoint`] (R12 at the card-sTF close); advance: [`advance`] (PROMOTE verdict,
//!   PYRAMID ① / ② eligibility, R17 new blocking inside; `build_stage` stays `None` — BUILD stages
//!   post through the entry path, which skips cards whose decision blocked increases this step).
//!
//! PROMOTE/REPLAN use `changes`: one proposal per campaign, one scenario writer pass before new
//! risk allocation, explicit answer/refusal in the ManageIntent and a durable scenario revision.
//! `storage_w4` still reads the Tape's STORAGE capability fact rather than a live census.
//!
//! Effects: `CANCEL` cancels the campaign's working stage orders and its resting TACTICAL; `EXIT`
//! = a marketable reduce-only exit of the whole inventory; `REDUCE` post-only = the resting
//! TACTICAL at its limit (replace), marketable = an exit of that quantity; `ADJUST_PROTECTION` =
//! the `S_close` candidate through `crypto_campaign::ratchet::ratchet_close_stop` (new `E_rt`
//! pending from the next 1m boundary); `REARM` / an outstanding protection debt = a protection
//! re-arm at ⑩. `PROMOTE` = the campaign-side MGMT-06 delta ([`advance`]: runner alignment WITH,
//! PYRAMID allowed, `S` floor `T.lo − ε` through the ratchet); `REPLAN` = T := the next blocking
//! view ([`advance`]), after an ACCEPT with none beyond the MGMT-04 BLUE_SKY virtual target, and
//! never behind the mark on R17 ([`changes`]); `PYRAMID` = a pending request planned into the
//! entry path of the same step after the equity snapshot (`entry::pyramid`); `BUILD` is recorded
//! in the `ManageIntent` only (the entry path posts the stage). HOLD bundles are not written.
use std::collections::{BTreeMap, BTreeSet};

use crypto_campaign::checkpoint::CheckpointDecision;
use crypto_campaign::manage::{
    IncreaseKind, ManageDecision, ManageInput, OrderStyle, manage_decide,
};
use crypto_campaign::ratchet::{
    RatchetGeometry, RatchetOutcome, RatchetSource, ratchet_close_stop,
};
use crypto_domain::campaign::{ExitReason, ManageAction, ManageRule, TEvent};
use crypto_domain::ids::CampaignId;
use crypto_domain::ids::CardId;
use crypto_domain::level::{LevelEvent, LevelEventKind};
use crypto_domain::num::{Px, Qty};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_scenario::thesis::ThesisEmission;

use super::StepCampaign;
use super::booking::build_protection_payload;
use crate::kernel::campaign::entry::pyramid::PendingPyramid;
use crate::kernel::payload::ManagePayload;
use crate::kernel::state::{CampaignState, DecisionState};
use crate::kernel::symbol::{SymbolLane, SymbolStepOut};
use crate::kernel::{KernelError, StepWork};

pub(crate) mod advance;
pub(crate) mod changes;
mod checkpoint;
pub(crate) mod facts;
mod input;
mod package;
pub(crate) mod package_axes;
mod package_target;
mod thesis;

use input::EvalMemo;

fn manage_error(detail: impl ToString) -> KernelError {
    KernelError::Campaign(detail.to_string())
}

/// An effect of a management decision for ⑩.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) enum ManageEffect {
    CancelIncreases {
        campaign_id: CampaignId,
        /// Why the working increases leave (funnel `cancel:INCREASE:<source>`; diagnostics only).
        source: String,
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

/// Writes what the evaluation read into the campaign memory (module docs): the R7 flip, the
/// proof and T-reached marks, and the checkpoint state (advanced only when R12 decided).
fn record_memo(
    c: &mut CampaignState,
    memo: &EvalMemo,
    checkpoint: &CheckpointDecision,
    rule: ManageRule,
) {
    if let Some(flip) = memo.htf_flip {
        c.mgmt.htf_flip_seen = Some(flip);
    }
    if memo.continuation_proof {
        c.mgmt.last_proof_at = Some(memo.decided_at);
    }
    if memo.target_reached {
        c.mgmt.target_reached = true;
    }
    // The BLUE_SKY APPROACH is spent by the R11 decision that read it (TACTICAL rested) or by a
    // mark already at the virtual target; a row above R11 leaves it due for the next evaluation.
    let spent = match memo.blue_sky_approach {
        Some(true) => rule == ManageRule::R11,
        Some(false) => true,
        None => false,
    };
    if spent && let Some(sky) = &mut c.mgmt.blue_sky {
        sky.approach_due = false;
    }
    let Some(evaluated) = memo.checkpoint_state else {
        return;
    };
    let next = match (rule, checkpoint) {
        (ManageRule::R12, CheckpointDecision::Hold { next, .. })
        | (ManageRule::R12, CheckpointDecision::Reduce { next, .. }) => *next,
        _ => c.mgmt.checkpoint.unwrap_or(evaluated),
    };
    c.mgmt.checkpoint = Some(next);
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

/// What one symbol's management step produced for ⑩ and for the entries of the same step.
#[derive(Debug, Default)]
pub(crate) struct ManageOutcome {
    pub effects: Vec<ManageEffect>,
    /// Cards whose campaign decision blocked increases this step (R7 · R9 · R10 · R18 …), with the
    /// block names joined by `+` for the funnel: the entry path posts no BUILD stage for them
    /// (MGMT-01 "증가 행만 차단").
    pub blocked_cards: BTreeMap<CardId, String>,
}

impl StepCampaign<'_> {
    pub(crate) fn manage_campaigns(
        &mut self,
        state: &mut DecisionState,
        lane: &SymbolLane<'_>,
        out: &SymbolStepOut,
        emissions: &[(CampaignId, Vec<ThesisEmission>)],
        work: &mut StepWork,
    ) -> Result<ManageOutcome, KernelError> {
        let ids: Vec<CampaignId> = state
            .campaigns
            .values()
            .filter(|c| {
                c.symbol == lane.symbol()
                    && c.is_open()
                    && c.inventory().0 > 0
                    && !state.protection_takeovers.contains_key(&c.campaign_id)
                    && !state.opposite_holds.contains(&c.symbol)
            })
            .map(|c| c.campaign_id)
            .collect();
        let mut outcome = ManageOutcome::default();
        for campaign_id in ids {
            if let Some(c) = state.campaigns.get_mut(&campaign_id) {
                self.ensure_blocking_snapshot(lane, c);
            }
            let mut signals = emissions
                .iter()
                .find(|(id, _)| *id == campaign_id)
                .map(|(_, s)| s.clone())
                .unwrap_or_default();
            if let Some(death) = state
                .campaigns
                .get(&campaign_id)
                .and_then(|campaign| thesis::read_pending_thesis_death(campaign, self.at))
                && !state
                    .exits
                    .iter()
                    .any(|exit| exit.campaign_id == campaign_id)
                && !signals.contains(&death)
            {
                signals.push(death);
            }
            let Some((mut input, memo)) =
                self.build_manage_input(state, lane, out, campaign_id, signals)?
            else {
                continue;
            };
            if memo.stf_close
                && let Some(c) = state.campaigns.get_mut(&campaign_id)
            {
                // A refused scenario change holds increases until the next card-sTF close, where
                // management decides again (and asks again when its rule still wants the change).
                // Before, only a later successful change lifted it, so one refusal blocked BUILD
                // and PYRAMID for the rest of the campaign (2026-10-14 pre-shadow review M-4).
                c.mgmt.scenario_change_refusal = None;
            }
            self.record_package_target_events(state, lane, out, campaign_id)?;
            self.apply_package_management_input(state, lane, &memo, &mut input, work)?;
            let decision =
                manage_decide(&input, &self.config.policies.management).map_err(manage_error)?;
            for (path, blocks) in &memo.pyramid_blocks {
                if !blocks.is_empty() {
                    let names: Vec<String> = blocks.iter().map(|b| format!("{b:?}")).collect();
                    self.bump_drop("pyramid", &format!("INELIGIBLE_{path}:{}", names.join("+")));
                }
            }
            if let Some(c) = state.campaigns.get_mut(&campaign_id) {
                if decision.bundle.rule != ManageRule::R4 {
                    c.fill_unmanaged = false;
                }
                record_memo(c, &memo, &input.checkpoint, decision.bundle.rule);
                if !input.permissions.build {
                    outcome
                        .blocked_cards
                        .insert(c.card_id, "PACKAGE_BUILD_DENIED".into());
                }
                if !decision.increase_blocks.is_empty() {
                    let names: Vec<String> = decision
                        .increase_blocks
                        .iter()
                        .map(|block| format!("{block:?}"))
                        .collect();
                    outcome.blocked_cards.insert(c.card_id, names.join("+"));
                }
            }
            self.apply_decision(
                state,
                lane,
                out,
                campaign_id,
                &input,
                &decision,
                &mut outcome.effects,
                work,
            )?;
            if let Some(c) = state.campaigns.get(&campaign_id)
                && c.mgmt.scenario_change_refusal.is_some()
            {
                outcome
                    .blocked_cards
                    .insert(c.card_id, "SCENARIO_CHANGE_REFUSED".into());
            }
            if state
                .debt
                .debt(campaign_id)
                .map_err(manage_error)?
                .is_some()
            {
                outcome.effects.push(ManageEffect::Rearm { campaign_id });
            }
        }
        Ok(outcome)
    }

    /// Effects and state writes of one decision (module docs).
    #[allow(clippy::too_many_arguments)]
    fn apply_decision(
        &mut self,
        state: &mut DecisionState,
        lane: &SymbolLane<'_>,
        out: &SymbolStepOut,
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
        // D-95: every evaluation of a campaign past its TP1 (a HOLD included), not on an exit.
        if !actions.contains(&ManageAction::Exit) {
            self.apply_profit_lock(state, lane, campaign_id, input, work)?;
        }
        if only_hold {
            return Ok(());
        }
        let close_stop_candidate = decision.close_stop_candidate;
        let change = self.build_management_change(state, lane, out, campaign_id, input, decision);
        if actions.contains(&ManageAction::Pyramid)
            && let Some(IncreaseKind::Pyramid(path)) = decision.increase
            && let Some(c) = state.campaigns.get(&campaign_id)
        {
            // Read the T band before REPLAN moves it: ① rests in the accepted band and is gated on
            // the target beyond the views accepted with it.
            let accepted = advance::target_zone(c);
            let mark = lane.read_mark_close_at(self.at);
            let beyond = match (path, mark) {
                (crypto_campaign::manage::PyramidPath::AcceptRetest, Some(mark)) => {
                    let close = input.target.stf_bar.map_or(mark, |bar| bar.close);
                    self.walk_passed_views(lane, c, accepted, close)
                }
                _ => accepted,
            };
            self.pending_pyramids.push(PendingPyramid {
                campaign_id,
                path,
                flipped_zone: accepted,
                beyond,
            });
        }
        let exit_reason = decision.bundle.exit.map(|cause| cause.reason);
        if actions.contains(&ManageAction::Cancel) {
            let source = match (decision.bundle.exit, decision.increase_blocks.iter().next()) {
                (Some(cause), _) => format!("EXIT:{:?}", cause.reason),
                (None, Some(block)) => format!("BLOCK:{block:?}"),
                (None, None) => "MANAGE".to_string(),
            };
            effects.push(ManageEffect::CancelIncreases {
                campaign_id,
                source,
            });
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
        if let Some(candidate) = close_stop_candidate {
            self.apply_close_stop(state, campaign_id, candidate, work)?;
        }
        let mut payload = ManagePayload {
            scenario_change_request: None,
            scenario_change_revision: None,
            scenario_change_refusal: None,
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
        };
        match change {
            Ok(Some(changes::ManagementChange::Request(change))) => {
                self.queue_management_change(*change, payload);
                Ok(())
            }
            Ok(Some(changes::ManagementChange::BlueSky(px))) => {
                if let Some(c) = state.campaigns.get_mut(&campaign_id) {
                    advance::apply_blue_sky(lane, c, px);
                }
                self.bump_drop("manage", "BLUE_SKY_TARGET");
                work.push(K::ManageIntent, self.at, &payload)
            }
            Ok(Some(changes::ManagementChange::Keep(why))) => {
                if let Some(c) = state.campaigns.get_mut(&campaign_id) {
                    c.mgmt.blocking_inside = Some(advance::snapshot_blocking_inside(lane, c));
                }
                self.bump_drop("manage", why);
                work.push(K::ManageIntent, self.at, &payload)
            }
            Ok(None) => work.push(K::ManageIntent, self.at, &payload),
            Err(error) => {
                payload.scenario_change_refusal = Some(error.to_string());
                if let Some(c) = state.campaigns.get_mut(&campaign_id) {
                    c.mgmt.scenario_change_refusal = Some(error.to_string());
                }
                self.pending_pyramids
                    .retain(|p| p.campaign_id != campaign_id);
                self.bump_drop("manage", "SCENARIO_CHANGE_REFUSED");
                work.push(K::ManageIntent, self.at, &payload)
            }
        }
    }

    /// D-95 profit lock: after the TP1 (TACTICAL) fill, E_rt goes to break-even (avg ± c_rt) and
    /// then one `profit_lock_step_r`·R step for each further step of the most favourable 1m extreme
    /// beyond the TP1 price (R = |avg − card E|). The `S_close` candidate is the lock ± the D-62 ②
    /// trail margin, so the derived E_rt lands on the lock; the ratchet keeps no-retreat and the
    /// structural candidates (the more protective line wins).
    fn apply_profit_lock(
        &mut self,
        state: &mut DecisionState,
        lane: &SymbolLane<'_>,
        campaign_id: CampaignId,
        input: &ManageInput,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        let Some(step_r) = self.config.policies.management.profit_lock_step_r else {
            return Ok(());
        };
        let Some(r_unit) = input.target.r_unit_px.filter(|r| r.0 > 0) else {
            return Ok(());
        };
        let bars = &lane.feed.m1.bars;
        let end = bars.partition_point(|bar| bar.available_at <= self.at);
        let last = bars[..end].last().map(|bar| (bar.bar.high, bar.bar.low));
        let Some(c) = state.campaigns.get_mut(&campaign_id) else {
            return Ok(());
        };
        let side = c.side;
        let Some(lock) = c.mgmt.profit_lock.as_mut() else {
            return Ok(());
        };
        if let Some((high, low)) = last {
            lock.peak_px = match side {
                crypto_domain::symbol::Side::Long => lock.peak_px.max(high),
                crypto_domain::symbol::Side::Short => lock.peak_px.min(low),
            };
        }
        let beyond = match side {
            crypto_domain::symbol::Side::Long => lock.peak_px.0 - lock.tp1_px.0,
            crypto_domain::symbol::Side::Short => lock.tp1_px.0 - lock.peak_px.0,
        };
        let step_px = i128::from(r_unit.0) * i128::from(step_r.0) / i128::from(crypto_domain::num::E8);
        let steps = if step_px > 0 { i128::from(beyond.max(0)) / step_px } else { 0 };
        let locked = i128::from(input.target.round_trip_cost_px.0) + steps * step_px;
        let margin = crypto_scenario::risk_geometry::compute_a_buffer(
            self.config.policies.scenario.trail_emergency_m,
            c.geometry.a_f64,
        )
        .map_err(manage_error)?;
        let tick = self
            .config
            .specs
            .get(&c.symbol)
            .ok_or_else(|| manage_error("profit lock instrument spec unavailable"))?
            .tick;
        let margin = i128::from(margin.0.max(tick.0));
        let avg = i128::from(input.position.avg_px.0);
        let candidate = match side {
            crypto_domain::symbol::Side::Long => avg + locked + margin,
            crypto_domain::symbol::Side::Short => avg - locked - margin,
        };
        let candidate = i64::try_from(candidate)
            .map(Px)
            .map_err(|_| manage_error("profit lock price out of range"))?;
        if candidate.0 <= 0 {
            return Ok(());
        }
        self.apply_close_stop(state, campaign_id, candidate, work)
    }

    pub(super) fn apply_close_stop(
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
        let tick = self
            .config
            .specs
            .get(&c.symbol)
            .ok_or_else(|| manage_error("stop instrument spec unavailable"))?
            .tick;
        let geometry = RatchetGeometry {
            side: c.side,
            eps: c.geometry.eps,
            a_pin: c.geometry.a_f64,
            emergency_m: self.config.policies.scenario.emergency_m,
            trail_emergency_m: self.config.policies.scenario.trail_emergency_m,
            average_entry: c.ledger.open_average().ok().flatten(),
            tick,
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
