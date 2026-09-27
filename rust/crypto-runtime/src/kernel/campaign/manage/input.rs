//! Management: the `ManageInput` of a campaign (`super` module docs, facts list).
use crypto_campaign::checkpoint::CheckpointDecision;
use crypto_campaign::checkpoint::fingerprint::FingerprintGrade;
use crypto_campaign::manage::{
    AccountingStatus, AdvanceFacts, ContinuationFacts, GateFacts, ManageInput, MarginFacts,
    PositionFacts, ProtectionFacts, StfBar, TargetFacts, ThesisFacts, evaluate_near_reject,
};
use crypto_campaign::ratchet::close_stop::{CloseStopVerdict, evaluate_close_stop};
use crypto_domain::campaign::TEvent;
use crypto_domain::ids::CampaignId;
use crypto_domain::num::{E8, Px, Qty, Ts};
use crypto_domain::shadow::ProtectionStatus;
use crypto_domain::symbol::Side;
use crypto_map::producers::pivots::compute_confirmed_pivots;
use crypto_scenario::book::CardSignal;
use crypto_scenario::thesis::ThesisEmission;

use super::{manage_error, map_t_event};
use crate::kernel::KernelError;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::{CampaignState, DecisionState};
use crate::kernel::symbol::{SymbolLane, SymbolStepOut};

impl StepCampaign<'_> {
    pub(super) fn build_manage_input(
        &self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        out: &SymbolStepOut,
        campaign_id: CampaignId,
        signals: Vec<ThesisEmission>,
    ) -> Result<Option<ManageInput>, KernelError> {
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
        Ok(Some(ManageInput {
            campaign_id,
            side: c.side,
            decided_at: self.at,
            position: self.build_position_facts(state, c, avg)?,
            accounting: AccountingStatus::Consistent,
            kill: state.authority.mode,
            protection: ProtectionFacts {
                status: protection.status,
                unprotected_since: (protection.status != ProtectionStatus::Protected)
                    .then(|| c.opened_at.unwrap_or(self.at)),
                realtime_stop_filled: c.step_facts.realtime_stop_filled,
                close_stop: protection.close_stop.map(|line| line.px),
                pinned_eps: c.geometry.eps,
            },
            margin: MarginFacts {
                buffer_violated: false,
                feasible_reduce_qty: None,
            },
            thesis: self.build_thesis_facts(lane, c, out, (stf_bar, stf_close), avg, signals),
            gates: GateFacts {
                event_window: self.is_in_event_window(),
                ..GateFacts::default()
            },
            fingerprint: FingerprintGrade::Identical,
            target: self.build_target_facts(lane, c, out, stf_bar, avg)?,
            checkpoint: CheckpointDecision::NotFired,
            advance: AdvanceFacts::default(),
        }))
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
            tick: self.config.tick,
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

    fn build_thesis_facts(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        out: &SymbolStepOut,
        (stf_bar, stf_close): (Option<StfBar>, bool),
        avg: Px,
        signals: Vec<ThesisEmission>,
    ) -> ThesisFacts {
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
        let (latest, new_swing) = self.read_trail_swings(lane, c, avg, stf_close);
        ThesisFacts {
            signals,
            anchor_risk_active: c.thesis.as_ref().is_some_and(|t| t.risk_active),
            close_stop_verdict,
            scout_unconfirmed,
            htf_opposite_confirmed: false,
            htf_latch: c.htf_latch,
            degrade: Default::default(),
            continuation: ContinuationFacts {
                new_trail_swing: new_swing,
                latest_trail_swing: latest,
                pullback_resume: false,
            },
        }
    }

    fn build_target_facts(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        out: &SymbolStepOut,
        stf_bar: Option<StfBar>,
        avg: Px,
    ) -> Result<TargetFacts, KernelError> {
        let (zone, eps) = c.target.map_or(
            (
                crypto_domain::scenario::ZoneBand {
                    lo: c.geometry.lo,
                    hi: c.geometry.hi,
                },
                c.geometry.eps,
            ),
            |t| (t.zone, t.eps),
        );
        let slip = crate::kernel::protection::compute_exit_slip(lane, self.config);
        let rate = self.config.policies.fees.maker.0 + self.config.policies.fees.taker.0;
        let per_unit = (i128::from(avg.0) * i128::from(rate) + i128::from(E8) - 1) / i128::from(E8);
        let c_rt = Px(i64::try_from(per_unit).map_err(manage_error)? + slip.0);
        Ok(TargetFacts {
            event: self.read_t_event(c, out, stf_bar, zone)?,
            alignment: c.alignment,
            runner_fraction: c.runner_fraction,
            zone,
            eps,
            a_pin_f64: c.geometry.a_f64,
            also_accepted: Vec::new(),
            stf_bar,
            best_opposite: None,
            tactical_filled_qty: c.step_facts.tactical_filled,
            round_trip_cost_px: c_rt,
            pyramid_retest: None,
        })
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
    ) -> Result<TEvent, KernelError> {
        if let Some(target) = c.target {
            let event = out
                .events
                .iter()
                .filter(|e| e.stf == c.stf && e.view_id == target.view_id)
                .map(map_t_event)
                .rfind(|e| *e != TEvent::None);
            if let Some(event) = event {
                return Ok(event);
            }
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
    ) -> (Option<Px>, Option<Px>) {
        let Some(opened) = c.opened_at else {
            return (None, None);
        };
        let Some(bars) = lane.bar_book().read_closed(c.stf, Ts(opened.0), self.at) else {
            return (None, None);
        };
        let k = self.config.policies.entry.k_trail as usize;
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
            .filter(|p| stf_close && p.index + k + 1 == bars.len())
            .map(|p| p.price);
        (latest, new_swing)
    }
}
