//! Management: the `ManageInput` of a campaign (`super` module docs, facts list) and the memo of
//! what this evaluation read that the campaign remembers afterwards (`EvalMemo`).
use crypto_campaign::checkpoint::CheckpointState;
use crypto_campaign::checkpoint::fingerprint::FingerprintGrade;
use crypto_campaign::manage::{
    AccountingStatus, ContinuationFacts, ManageInput, PositionFacts, ProtectionFacts,
    RunnerTrailTf, StfBar, TargetFacts, ThesisFacts, evaluate_near_reject, orient_t_event,
};
use crypto_campaign::pyramid::PyramidTrigger;
use crypto_campaign::pyramid::evaluate_retest_layer;
use crypto_campaign::ratchet::close_stop::{CloseStopVerdict, evaluate_close_stop};
use crypto_domain::campaign::TEvent;
use crypto_domain::ids::CampaignId;
use crypto_domain::num::{E8, Px, Qty, Ts};
use crypto_domain::shadow::ProtectionStatus;
use crypto_domain::symbol::Side;
use crypto_map::producers::pivots::{compute_confirmed_pivots, is_pivot_confirmation_observed};
use crypto_scenario::book::CardSignal;
use crypto_scenario::thesis::ThesisEmission;

use super::advance::AdvanceInputs;
use super::{manage_error, map_t_event};
use crate::kernel::KernelError;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::{CampaignState, DecisionState};
use crate::kernel::symbol::{SymbolLane, SymbolStepOut};

/// What the evaluation read that the campaign memory keeps after the decision.
#[derive(Debug, Clone, Default)]
pub(super) struct EvalMemo {
    pub stf_close: bool,
    pub new_stf_trail_swing: Option<Px>,
    pub stf_swing_observed: bool,
    pub pullback_trigger: Option<PyramidTrigger>,
    /// The higher-TF opposite flip this evaluation read (R7), its `available_at`.
    pub htf_flip: Option<Ts>,
    /// The checkpoint state R12 was evaluated from (`None` = not evaluated).
    pub checkpoint_state: Option<CheckpointState>,
    /// A CONTINUATION_PROOF fact of this evaluation.
    pub continuation_proof: bool,
    /// The T event reached T (TOUCH or beyond).
    pub target_reached: bool,
    pub decided_at: Ts,
    /// Failed MGMT-03 conditions per PYRAMID path read (funnel "why no add").
    pub pyramid_blocks: super::advance::PyramidBlocksRead,
    /// A due BLUE_SKY APPROACH (L-3): `Some(true)` = read as this evaluation's T event (the
    /// virtual target lies ahead of the mark), `Some(false)` = the mark already reached it (no
    /// TACTICAL rests there), `None` = none due or no mark to judge it.
    pub blue_sky_approach: Option<bool>,
}

impl StepCampaign<'_> {
    pub(super) fn build_manage_input(
        &self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        out: &SymbolStepOut,
        campaign_id: CampaignId,
        signals: Vec<ThesisEmission>,
    ) -> Result<Option<(ManageInput, EvalMemo)>, KernelError> {
        let Some(c) = state.campaigns.get(&campaign_id) else {
            return Ok(None);
        };
        let (Some(protection), Some(avg)) =
            (c.protection, c.ledger.open_average().map_err(manage_error)?)
        else {
            return Ok(None);
        };
        let stf_close = out.closed_stfs.contains(&c.stf);
        let stf_bar = self.read_stf_bar(lane, c, stf_close);
        let mark = lane.read_mark_close_at(self.at);
        let position = self.build_position_facts(state, c, avg)?;
        // The BLUE_SKY APPROACH: once after the target is set, and again at a card-sTF close while
        // no TACTICAL rests on it and it is not reached (a later CancelIncreases — a revised
        // scenario basis — removes the TACTICAL, and a virtual target has no new episode to
        // approach again); at most one per close.
        let rearm = stf_close && position.tactical_resting_qty.0 == 0 && !c.mgmt.target_reached;
        let blue_sky_approach = c
            .mgmt
            .blue_sky
            .filter(|sky| c.target.is_none() && (sky.approach_due || rearm))
            .and_then(|sky| {
                mark.map(|m| match c.side {
                    Side::Long => sky.px > m,
                    Side::Short => sky.px < m,
                })
            });
        let target = self.build_target_facts(
            lane,
            c,
            out,
            (stf_bar, blue_sky_approach == Some(true)),
            avg,
        )?;
        let pullback_trigger = stf_bar.and_then(|_| self.read_pullback_trigger(lane, c, avg));
        let (thesis, htf_flip, new_stf_trail_swing, stf_swing_observed) = self.build_thesis_facts(
            lane,
            c,
            out,
            (stf_bar, stf_close, pullback_trigger.as_ref()),
            avg,
            mark,
            signals,
        )?;
        let checkpoint = self.build_checkpoint(lane, c, stf_close, mark)?;
        let (advance, pyramid_blocks) = self.build_advance_facts(
            state,
            lane,
            c,
            &AdvanceInputs {
                t_event: target.event,
                stf_close,
                mark,
                pullback_resume: thesis.continuation.pullback_resume,
                runner_qty: Qty(position.inventory.0 - position.tactical_resting_qty.0),
                stf_close_px: stf_bar.map(|bar| bar.close),
            },
        )?;
        // A campaign without a pinned T view gets no T events (the card's SB/RF approach-origin T1
        // and the BLUE_SKY virtual target have no LSM track): T counts as reached once the mark
        // reaches the near edge of that T or the resting TACTICAL filled there — the same meaning
        // as TOUCH for a pinned view.
        let pinless_reached = c.target.is_none()
            && (c.step_facts.tactical_filled.0 > 0
                || mark.is_some_and(|m| match c.side {
                    Side::Long => m >= target.zone.lo,
                    Side::Short => m <= target.zone.hi,
                }));
        let memo = EvalMemo {
            stf_close,
            new_stf_trail_swing,
            stf_swing_observed,
            pullback_trigger,
            decided_at: self.at,
            pyramid_blocks,
            htf_flip,
            checkpoint_state: checkpoint.state,
            continuation_proof: thesis.continuation.new_trail_swing.is_some()
                || thesis.continuation.pullback_resume
                || matches!(target.event, TEvent::Accept | TEvent::RetestHold),
            target_reached: matches!(
                target.event,
                TEvent::Touch
                    | TEvent::Reject
                    | TEvent::CloseBreak
                    | TEvent::Accept
                    | TEvent::RetestHold
                    | TEvent::BreakFail
            ) || pinless_reached,
            blue_sky_approach,
        };
        let input = ManageInput {
            permissions: crypto_scenario::bundle::management::ManagementPermissions::DENIED,
            campaign_id,
            side: c.side,
            decided_at: self.at,
            position,
            accounting: AccountingStatus::Consistent,
            kill: state.authority.mode,
            protection: ProtectionFacts {
                status: protection.status,
                // ⚠-4: when protection left PROTECTED (not the campaign's open); a state
                // without the record falls back to the open, the pre-v61 reading.
                unprotected_since: (protection.status != ProtectionStatus::Protected)
                    .then(|| c.unprotected_since.or(c.opened_at).unwrap_or(self.at)),
                realtime_stop_filled: c.step_facts.realtime_stop_filled,
                close_stop: protection.close_stop.map(|line| line.px),
                pinned_eps: c.geometry.eps,
            },
            margin: self.build_margin_facts(lane, c, avg)?,
            thesis,
            gates: self.build_gate_facts(state, lane)?,
            fingerprint: FingerprintGrade::Identical,
            target,
            checkpoint: checkpoint.decision,
            advance,
        };
        Ok(Some((input, memo)))
    }

    fn build_position_facts(
        &self,
        state: &DecisionState,
        c: &CampaignState,
        avg: Px,
    ) -> Result<PositionFacts, KernelError> {
        let spec = self
            .config
            .specs
            .get(&c.symbol)
            .ok_or_else(|| manage_error("spec"))?;
        Ok(PositionFacts {
            build: crate::kernel::campaign::booking::build_phase(c),
            inventory: c.inventory(),
            avg_px: avg,
            tick: spec.tick,
            step: spec.step,
            resting_increase: state
                .orders
                .values()
                .any(|o| o.campaign_id == c.campaign_id),
            tactical_resting_qty: state
                .tactical
                .get(&c.campaign_id)
                .map_or(Qty(0), |t| t.qty.min(c.inventory())),
            layer_filled: c.step_facts.layer_filled || c.fill_unmanaged,
        })
    }

    #[allow(clippy::too_many_arguments)]
    fn build_thesis_facts(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        out: &SymbolStepOut,
        (stf_bar, stf_close, pullback): (Option<StfBar>, bool, Option<&PyramidTrigger>),
        avg: Px,
        mark: Option<Px>,
        signals: Vec<ThesisEmission>,
    ) -> Result<(ThesisFacts, Option<Ts>, Option<Px>, bool), KernelError> {
        let close_stop = c.protection.and_then(|p| p.close_stop);
        let close_stop_verdict = match stf_bar {
            Some(bar) => {
                evaluate_close_stop(c.side, close_stop, c.stf, c.stf, bar.close, c.inventory())
            }
            None => CloseStopVerdict::NotStfBar,
        };
        let scout_unconfirmed = out.book.as_ref().is_some_and(|book| {
            book.signals.iter().any(|signal| match signal {
                CardSignal::ScoutUnconfirmed { card_id, .. } => *card_id == c.card_id,
            })
        });
        let (latest, new_swing, new_stf_trail_swing, stf_swing_observed) =
            self.read_trail_swings(lane, c, avg, stf_close);
        let htf_flip = self.read_htf_opposite(lane, c, stf_close)?;
        let facts = ThesisFacts {
            signals,
            anchor_risk_active: c.thesis.as_ref().is_some_and(|t| t.risk_active),
            close_stop_verdict,
            scout_unconfirmed,
            htf_opposite_confirmed: htf_flip.is_some(),
            htf_latch: c.htf_latch,
            degrade: self.build_degrade_facts(lane, c, stf_close, mark)?,
            continuation: ContinuationFacts {
                new_trail_swing: new_swing,
                latest_trail_swing: latest,
                pullback_resume: self.read_pullback_resume(c, pullback),
            },
        };
        Ok((facts, htf_flip, new_stf_trail_swing, stf_swing_observed))
    }

    /// M-6 (2026-10-14 pre-shadow review): the price a reducing maker of `side` rests at without
    /// crossing — long the BOOK ask, short the bid; without a BOOK one tick beyond the last 1m close
    /// (the entry touch rule). The T1_NEAR_REJECT limit takes the better of it and its floor;
    /// before, no touch was read and the floor priced the maker through the market.
    fn read_reduce_touch(&self, lane: &SymbolLane<'_>, side: Side) -> Option<Px> {
        if let Some(quote) = lane.read_best_quote(self.at) {
            return Some(match side {
                Side::Long => quote.ask,
                Side::Short => quote.bid,
            });
        }
        let bars = &lane.feed.m1.bars;
        let end = bars.partition_point(|bar| bar.available_at <= self.at);
        let close = bars[..end].last()?.bar.close;
        let tick = self.config.specs.get(&lane.symbol())?.tick;
        match side {
            Side::Long => close.checked_add(tick).ok(),
            Side::Short => close.checked_sub(tick).ok(),
        }
    }

    /// `blue_sky_approach`: a due BLUE_SKY APPROACH ahead of the mark is this evaluation's T
    /// event (`EvalMemo::blue_sky_approach`).
    fn build_target_facts(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        out: &SymbolStepOut,
        (stf_bar, blue_sky_approach): (Option<StfBar>, bool),
        avg: Px,
    ) -> Result<TargetFacts, KernelError> {
        let (zone, eps) = super::facts::read_target_band(c);
        let slip = crate::kernel::protection::compute_exit_slip(lane, self.config, self.at)?;
        let rate = self.config.policies.fees.maker.0 + self.config.policies.fees.taker.0;
        let per_unit = (i128::from(avg.0) * i128::from(rate) + i128::from(E8) - 1) / i128::from(E8);
        let c_rt = Px(i64::try_from(per_unit).map_err(manage_error)? + slip.0);
        let event = self.read_t_event(c, out, stf_bar, zone, blue_sky_approach)?;
        // MGMT-02 한 봉 다중 관통: the views accepted with T at this close (2026-10-14 independent
        // review: the ACCEPT floor read T only, the kernel never filled them).
        let also_accepted = match (event, stf_bar) {
            (TEvent::Accept, Some(bar)) => {
                self.read_accepted_chain(lane, c, &out.events, zone, bar.close)
            }
            _ => Vec::new(),
        };
        // D-95: TACTICAL = `mgmt.tp1_share` of WITH and NEUTRAL (AGAINST keeps T1 in full).
        let mut runner_fraction = c.runner_fraction;
        if let Some(share) = self.config.policies.management.tp1_share {
            let runner = crypto_domain::num::Rate(E8 - share.0);
            runner_fraction.with = runner;
            runner_fraction.neutral = runner;
        }
        let r_unit = (avg.0 - c.card.emergency_px.0).abs();
        Ok(TargetFacts {
            event,
            alignment: super::facts::management_alignment(c),
            runner_fraction,
            r_unit_px: (r_unit > 0).then_some(Px(r_unit)),
            zone,
            eps,
            a_pin_f64: c.geometry.a_f64,
            also_accepted,
            stf_bar,
            best_opposite: self.read_reduce_touch(lane, c.side),
            tactical_filled_qty: c.step_facts.tactical_filled,
            round_trip_cost_px: c_rt,
            pyramid_retest: self.read_pyramid_retest(c, stf_bar, event),
            synthetic_approach: blue_sky_approach && event == TEvent::Approach,
        })
    }

    /// The filled PYRAMID ① layer's retest verdict at a card-sTF close after the ACCEPT
    /// (`crypto_campaign::pyramid::evaluate_retest_layer`); `None` without such a layer.
    fn read_pyramid_retest(
        &self,
        c: &CampaignState,
        stf_bar: Option<StfBar>,
        event: TEvent,
    ) -> Option<crypto_campaign::manage::RetestLayer> {
        let (layer, flipped) = c.mgmt.pyramid_retest?;
        let bar = stf_bar?;
        let layer_qty = c
            .ledger
            .layer_books()
            .find(|book| book.kind == crypto_domain::campaign::LayerKind::Pyramid(layer))
            .map(|book| book.open_qty)
            .filter(|qty| qty.0 > 0)?;
        let verdict =
            evaluate_retest_layer(c.side, flipped, bar.close, event == TEvent::RetestHold);
        Some(crypto_campaign::manage::RetestLayer { verdict, layer_qty })
    }

    fn read_stf_bar(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        stf_close: bool,
    ) -> Option<StfBar> {
        if !stf_close {
            return None;
        }
        let open = c.stf.bar_open(Ts(self.at.0 - 1)).ok()?;
        let bars = lane.bar_book().read_closed(c.stf, open, self.at)?;
        bars.last()
            .filter(|bar| bar.open_time == open)
            .map(|bar| StfBar {
                high: bar.high,
                low: bar.low,
                close: bar.close,
            })
    }

    fn read_t_event(
        &self,
        c: &CampaignState,
        out: &SymbolStepOut,
        stf_bar: Option<StfBar>,
        zone: crypto_domain::scenario::ZoneBand,
        blue_sky_approach: bool,
    ) -> Result<TEvent, KernelError> {
        if let Some(target) = c.target {
            let event = out
                .events
                .iter()
                .filter(|e| e.stf == c.stf && e.view_id == target.view_id)
                .map(|e| orient_t_event(c.side, map_t_event(e), stf_bar, zone))
                .rfind(|e| *e != TEvent::None);
            if let Some(event) = event {
                return Ok(event);
            }
        }
        // MGMT-04 BLUE_SKY "가상 목표에 TACTICAL": the virtual target emits no APPROACH of its own,
        // so the evaluation after it was set reads one (L-3).
        if blue_sky_approach {
            return Ok(TEvent::Approach);
        }
        if let Some(bar) = stf_bar
            && evaluate_near_reject(
                c.side,
                bar,
                zone,
                c.geometry.a_f64,
                &self.config.policies.management,
            )
            .map_err(manage_error)?
        {
            return Ok(TEvent::NearReject);
        }
        Ok(TEvent::None)
    }

    /// `(latest, new at this close)` k_trail swings on the favourable side (module docs).
    fn read_trail_swings(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        avg: Px,
        stf_close: bool,
    ) -> (Option<Px>, Option<Px>, Option<Px>, bool) {
        let Some(opened) = c.opened_at else {
            return (None, None, None, false);
        };
        let Some(bars) = lane.bar_book().read_closed(c.stf, Ts(opened.0), self.at) else {
            return (None, None, None, false);
        };
        let k = self.config.policies.entry.k_trail as usize;
        let stf_swing_observed = stf_close
            && is_pivot_confirmation_observed(bars, k)
            && bars
                .last()
                .is_some_and(|bar| bar.close_time().ok() == Some(self.at));
        let want_high = c.side == Side::Short;
        let favourable = |px: Px| match c.side {
            Side::Long => px > avg,
            Side::Short => px < avg,
        };
        let pivots: Vec<_> = compute_confirmed_pivots(bars, k)
            .into_iter()
            .filter(|p| p.high == want_high && favourable(p.price))
            .collect();
        let latest = pivots.last().map(|p| p.price);
        let new_swing = pivots
            .last()
            .filter(|p| stf_swing_observed && p.index + k + 1 == bars.len())
            .map(|p| p.price);
        let runner = self.read_runner_trail_swing(lane, c, avg, opened);
        let new_stf_trail_swing = new_swing;
        let new_swing = match (new_swing, runner) {
            (Some(stf), Some(m15)) => Some(match c.side {
                Side::Long => stf.max(m15),
                Side::Short => stf.min(m15),
            }),
            (stf, m15) => stf.or(m15),
        };
        (latest, new_swing, new_stf_trail_swing, stf_swing_observed)
    }

    /// Hypothesis row 102 (`crypto_campaign::manage::RunnerTrailTf::M15`): once the management
    /// target was reached, a 15m k_trail swing on the favourable side of the average confirmed by
    /// the 15m bar closing at this step also feeds R13. `None` under the canon `Stf` rule.
    fn read_runner_trail_swing(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        avg: Px,
        opened: Ts,
    ) -> Option<Px> {
        let policies = &self.config.policies;
        if policies.management.runner_trail_tf != RunnerTrailTf::M15 || !c.mgmt.target_reached {
            return None;
        }
        let bars: Vec<_> = lane
            .feed
            .m15
            .read_from(opened)
            .iter()
            .filter(|bar| bar.available_at <= self.at)
            .map(|bar| bar.bar.clone())
            .collect();
        if bars
            .last()
            .is_none_or(|bar| bar.close_time().ok() != Some(self.at))
        {
            return None;
        }
        let k = policies.entry.k_trail as usize;
        let want_high = c.side == Side::Short;
        compute_confirmed_pivots(&bars, k)
            .into_iter()
            .rfind(|p| p.high == want_high)
            .filter(|p| p.index + k + 1 == bars.len())
            .filter(|p| match c.side {
                Side::Long => p.price > avg,
                Side::Short => p.price < avg,
            })
            .map(|p| p.price)
    }
}
