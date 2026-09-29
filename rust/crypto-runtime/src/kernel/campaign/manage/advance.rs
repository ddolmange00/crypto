//! R14 · R15 · R17 facts (`AdvanceFacts`) and the PROMOTE / REPLAN effects (STRATEGY §6 MGMT-01
//! R14~R17 · MGMT-03 적격 · MGMT-04 목표 연장 · MGMT-06; `crypto_campaign::promotion` ·
//! `crypto_campaign::reservation::pyramid_limit`).
//!
//! Decisions (canon silent):
//! - **PROMOTE verdict** = `crypto_campaign::promotion::evaluate_promotion` over the domain
//!   `Campaign` built from the kernel campaign (its layers, budget, protection, PROMOTE records,
//!   R7 latch), with the alignment of this close from the map frame (`facts`); evaluated at a
//!   card-sTF close only, `None` otherwise or when the frame cannot be read.
//! - **PROMOTE effect** (the campaign side of MGMT-06): the management runner alignment becomes
//!   WITH, PYRAMID is allowed (`promoted`), one PROMOTE record is kept, and the `S_close` floor
//!   `T.lo − ε` goes through the ratchet. The `ScenarioChangeRequest → ScenarioRevision` leg (the
//!   reducer re-creating the management card) is not built: the book has no change-request
//!   input (⑧); the management target moves by the REPLAN rule below instead.
//! - **REPLAN**: T := the nearest blocking view of the card sTF in the trade direction
//!   (`ViewSet`, its own ε) — beyond the accepted T after a T ACCEPT (MGMT-04 "목표 연장"), beyond
//!   the entry band on R17 (a new blocking view inside becomes the target, an expired T gives way
//!   to the next one); T reached and the R17 snapshot are reset. Without one (BLUE_SKY, MGMT-04)
//!   the target stays and nothing else changes.
//! - **R17 "new blocking inside"** = a blocking view whose band lies strictly between the entry
//!   band and T that was not there when T was set (the snapshot is taken at the first
//!   evaluation after T is set and after every REPLAN).
//! - **PYRAMID eligibility facts** = `CampaignBudget::evaluate_pyramid_eligibility` with the
//!   maturity of this close's card-sTF trend, T PROVISIONAL = the T view's track in BROKEN_PROV
//!   (no track = not provisional: PROVISIONAL is an LSM phase), the room gate at the mark
//!   against the T the add would be priced on (① the next blocking view, ② the current T) and
//!   the current `E_rt` on the entry-card snapshot's cost terms, the event window, protection,
//!   authority and the R7 latch; the continuation key names the campaign, the path and the
//!   close. ① is read at a T ACCEPT, ② when PULLBACK_RESUME is confirmed.
//! - **BUILD stage fact** stays `None`: the next BUILD stage qualifies and posts through the
//!   entry path (step ⑨ entries), which now skips a card whose management decision blocked
//!   increases in this step, so R16's ordering is kept without a second request path.
//! - **PYRAMID posting** = `crate::kernel::campaign::entry::pyramid` (the entry path).
use std::collections::BTreeSet;

use crypto_campaign::promotion::{PromoteBlock, PromotionFacts, evaluate_promotion};
use crypto_campaign::reservation::PyramidFacts;
use crypto_domain::campaign::{
    Campaign, CampaignFields, CampaignLifecycle, PromotionRecord, TEvent,
};
use crypto_domain::ids::{ViewId, canonical_digest};
use crypto_domain::level::LsmPhase;
use crypto_domain::num::{Px, Qty};
use crypto_domain::scenario::ZoneBand;
use crypto_domain::symbol::Side;
use crypto_domain::trend::{Alignment, Maturity};
use crypto_map::lsm::geometry::compute_zone_eps;
use crypto_scenario::risk_geometry::{RoomVerdict, room_gate};

use super::checkpoint::compute_net_pnl;
use super::facts::{management_alignment, target_near};
use super::manage_error;
use crate::kernel::KernelError;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::campaign::booking::build_phase;
use crate::kernel::state::{CampaignState, DecisionState, TargetPin};
use crate::kernel::symbol::SymbolLane;

/// Hash tag of a PYRAMID continuation key.
const CONTINUATION_TAG: &str = "crypto.v3.kernel.pyramid_continuation.v1";

/// What the advance facts read beside the campaign.
pub(super) struct AdvanceInputs {
    pub t_event: TEvent,
    pub stf_close: bool,
    pub mark: Option<Px>,
    pub pullback_resume: bool,
    /// Runner quantity the promotion rule reads (inventory less the resting TACTICAL).
    pub runner_qty: Qty,
}

/// The failed MGMT-03 conditions per PYRAMID path read in one evaluation.
pub(super) type PyramidBlocksRead = Vec<(
    &'static str,
    BTreeSet<crypto_campaign::reservation::PyramidBlock>,
)>;

/// What a PYRAMID eligibility read prices on.
pub(crate) struct PyramidRead {
    pub mark: Px,
    pub target: ZoneBand,
    pub maturity: Maturity,
    pub path: &'static str,
}

/// The management target band of `c`.
pub(crate) fn target_zone(c: &CampaignState) -> ZoneBand {
    c.target.map_or(
        ZoneBand {
            lo: c.geometry.lo,
            hi: c.geometry.hi,
        },
        |t| t.zone,
    )
}

/// The domain `Campaign` of `c` at `mark` (the promotion rule's input).
fn build_domain_campaign(c: &CampaignState, mark: Px) -> Result<Campaign, KernelError> {
    let protection = c
        .protection
        .ok_or_else(|| manage_error("promotion of an unprotected campaign"))?;
    Ok(Campaign::try_from(CampaignFields {
        campaign_id: c.campaign_id,
        symbol: c.symbol,
        side: c.side,
        lifecycle: CampaignLifecycle::Open,
        entry_card_pin: c.pin.clone(),
        current_management_scenario_revision: c.pin.card_revision,
        r0_plan: c.r0_plan,
        r_filled: c.budget.r_filled(),
        build_state: build_phase(c),
        layers: c.ledger.layers().map_err(manage_error)?,
        realized: c.ledger.realized().map_err(manage_error)?,
        unrealized: c.ledger.unrealized(mark).map_err(manage_error)?,
        protection,
        cost_budget: c.budget.cost_budget().map_err(manage_error)?,
        cost_spent: c.budget.cost_spent(),
        promotion_history: c.mgmt.promotions.clone(),
        htf_reversal_latch: c.htf_latch,
    })?)
}

/// Blocking views of the card sTF beyond `zone` in the trade direction, nearest first.
fn find_blocking_beyond(
    lane: &SymbolLane<'_>,
    c: &CampaignState,
    zone: ZoneBand,
) -> Vec<(ViewId, ZoneBand, f64)> {
    let lanes = lane.lanes();
    let Some(views) = lanes.iter().find(|l| l.stf == c.stf).and_then(|l| l.views) else {
        return Vec::new();
    };
    let mut found: Vec<(ViewId, ZoneBand, f64)> = views
        .views
        .iter()
        .filter(|entry| entry.view.blocking)
        .filter(|entry| match c.side {
            Side::Long => entry.view.lo > zone.hi,
            Side::Short => entry.view.hi < zone.lo,
        })
        .map(|entry| {
            (
                entry.view.view_id,
                ZoneBand {
                    lo: entry.view.lo,
                    hi: entry.view.hi,
                },
                entry.view.a_s_f64,
            )
        })
        .collect();
    match c.side {
        Side::Long => found.sort_by_key(|(_, band, _)| band.lo),
        Side::Short => found.sort_by_key(|(_, band, _)| std::cmp::Reverse(band.hi)),
    }
    found
}

/// Blocking views strictly between the entry band and T (the R17 snapshot).
fn snapshot_blocking_inside(lane: &SymbolLane<'_>, c: &CampaignState) -> BTreeSet<ViewId> {
    let entry = ZoneBand {
        lo: c.geometry.lo,
        hi: c.geometry.hi,
    };
    let target = target_zone(c);
    find_blocking_beyond(lane, c, entry)
        .into_iter()
        .filter(|(_, band, _)| match c.side {
            Side::Long => band.hi < target.lo,
            Side::Short => band.lo > target.hi,
        })
        .map(|(view_id, _, _)| view_id)
        .collect()
}

impl StepCampaign<'_> {
    /// The nearest blocking view beyond `beyond` as a management target (module docs); `None` =
    /// BLUE_SKY.
    pub(crate) fn find_target_beyond(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        beyond: ZoneBand,
    ) -> Option<TargetPin> {
        let (view_id, zone, a_s) = find_blocking_beyond(lane, c, beyond).into_iter().next()?;
        let eps = compute_zone_eps(
            a_s,
            self.config.tick,
            (zone.lo, zone.hi),
            &self.config.policies.lsm,
        )
        .ok()?;
        Some(TargetPin { view_id, zone, eps })
    }

    /// R14 verdict at a card-sTF close (module docs).
    fn evaluate_promote(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        inputs: &AdvanceInputs,
    ) -> Result<Option<BTreeSet<PromoteBlock>>, KernelError> {
        let (true, Some(mark)) = (inputs.stf_close, inputs.mark) else {
            return Ok(None);
        };
        let Some(frame) = self.read_trend_frame(lane, c, mark) else {
            return Ok(None);
        };
        let campaign = build_domain_campaign(c, mark)?;
        Ok(Some(evaluate_promotion(
            &campaign,
            &PromotionFacts {
                t_event: inputs.t_event,
                entry_alignment: c.alignment,
                current_alignment: frame.alignment,
                runner_qty: inputs.runner_qty,
            },
        )))
    }

    /// MGMT-03 eligibility of a PYRAMID path priced on `read.target` (module docs): the failed
    /// conditions (empty = eligible), recorded by the caller as a funnel reason.
    fn evaluate_pyramid_blocks(
        &self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        read: &PyramidRead,
    ) -> Result<BTreeSet<crypto_campaign::reservation::PyramidBlock>, KernelError> {
        let facts = self.build_pyramid_facts(state, lane, c, read)?;
        Ok(c.budget.evaluate_pyramid_eligibility(&facts))
    }

    /// The MGMT-03 eligibility facts of a PYRAMID path priced on `read.target` (module docs; T
    /// PROVISIONAL = the T view's track in BROKEN_PROV).
    pub(crate) fn build_pyramid_facts(
        &self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        read: &PyramidRead,
    ) -> Result<PyramidFacts, KernelError> {
        let (mark, target, maturity, path) = (read.mark, read.target, read.maturity, read.path);
        let protection = c
            .protection
            .ok_or_else(|| manage_error("PYRAMID facts of an unprotected campaign"))?;
        let target_provisional = c.target.is_some_and(|t| {
            let lanes = lane.lanes();
            lanes
                .iter()
                .find(|l| l.stf == c.stf)
                .and_then(|l| l.lsm.read_track(t.view_id))
                .is_some_and(|track| track.state.phase == LsmPhase::BrokenProv)
        });
        let room_passes = match self.compute_terms(lane, &c.card)? {
            Some(terms) => {
                let near = match c.side {
                    Side::Long => target.lo,
                    Side::Short => target.hi,
                };
                let thresholds = self
                    .config
                    .policies
                    .scenario
                    .gate_thresholds(management_alignment(c));
                room_gate(
                    c.side,
                    mark,
                    protection.realtime_stop.px,
                    near,
                    &terms,
                    thresholds,
                )
                .map_err(manage_error)?
                .verdict
                    == RoomVerdict::Pass
            }
            None => false,
        };
        Ok(PyramidFacts {
            alignment: management_alignment(c),
            promoted: !c.mgmt.promotions.is_empty(),
            r_e_pnl: compute_net_pnl(c, mark)?,
            maturity,
            target_provisional,
            room_passes,
            in_event_window: self.is_in_event_window(),
            protection: protection.status,
            authority: state.authority.mode,
            htf_reversal_latch: c.htf_latch,
            continuation: canonical_digest(
                CONTINUATION_TAG,
                &(c.campaign_id, path, target_near(c).0, self.at.0),
            )?,
        })
    }

    /// `AdvanceFacts` of this evaluation (module docs) and, per PYRAMID path read, the failed
    /// MGMT-03 conditions (the funnel's "why no add").
    pub(super) fn build_advance_facts(
        &self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        inputs: &AdvanceInputs,
    ) -> Result<(crypto_campaign::manage::AdvanceFacts, PyramidBlocksRead), KernelError> {
        let promotion = self.evaluate_promote(lane, c, inputs)?;
        let mut facts = crypto_campaign::manage::AdvanceFacts {
            promotion,
            new_blocking_inside: self.read_new_blocking_inside(lane, c),
            ..Default::default()
        };
        let mut blocks = PyramidBlocksRead::default();
        let (true, Some(mark)) = (inputs.stf_close, inputs.mark) else {
            return Ok((facts, blocks));
        };
        let maturity = self
            .read_trend_frame(lane, c, mark)
            .map_or(Maturity::Unknown, |frame| frame.maturity);
        if inputs.t_event == TEvent::Accept {
            let read = PyramidRead {
                mark,
                target: self
                    .find_target_beyond(lane, c, target_zone(c))
                    .map_or(target_zone(c), |t| t.zone),
                maturity,
                path: "ACCEPT",
            };
            let failed = self.evaluate_pyramid_blocks(state, lane, c, &read)?;
            facts.pyramid_accept_eligible = failed.is_empty();
            blocks.push(("ACCEPT", failed));
        }
        if inputs.pullback_resume {
            let read = PyramidRead {
                mark,
                target: target_zone(c),
                maturity,
                path: "PULLBACK",
            };
            let failed = self.evaluate_pyramid_blocks(state, lane, c, &read)?;
            facts.pyramid_pullback_eligible = failed.is_empty();
            blocks.push(("PULLBACK", failed));
        }
        Ok((facts, blocks))
    }

    /// R17 "new blocking inside" against the campaign's snapshot (module docs).
    fn read_new_blocking_inside(&self, lane: &SymbolLane<'_>, c: &CampaignState) -> bool {
        let Some(snapshot) = &c.mgmt.blocking_inside else {
            return false;
        };
        snapshot_blocking_inside(lane, c)
            .iter()
            .any(|view_id| !snapshot.contains(view_id))
    }

    /// Takes the R17 snapshot of a campaign without one (the first evaluation after T is set).
    pub(super) fn ensure_blocking_snapshot(&self, lane: &SymbolLane<'_>, c: &mut CampaignState) {
        if c.mgmt.blocking_inside.is_none() && c.target.is_some() {
            c.mgmt.blocking_inside = Some(snapshot_blocking_inside(lane, c));
        }
    }

    /// PROMOTE effect (module docs); returns the `S_close` floor `T.lo − ε` of the accepted T.
    pub(super) fn apply_promote(&self, c: &mut CampaignState) -> Result<Px, KernelError> {
        let (zone, eps) = c
            .target
            .map_or((target_zone(c), c.geometry.eps), |t| (t.zone, t.eps));
        let floor = crypto_campaign::promotion::compute_accept_stop_floor(
            c.side,
            zone,
            eps,
            self.config.tick,
        )
        .map_err(manage_error)?;
        c.mgmt.promotions.push(PromotionRecord {
            at: self.at,
            from_revision: c.pin.card_revision,
            to_revision: c.pin.card_revision,
        });
        c.mgmt.alignment = Some(Alignment::With);
        Ok(floor)
    }

    /// REPLAN effect (module docs): T := the next blocking view beyond the accepted T
    /// (`after_accept`) or beyond the entry band (R17); `true` when T moved.
    pub(super) fn apply_replan(
        &self,
        lane: &SymbolLane<'_>,
        c: &mut CampaignState,
        after_accept: bool,
    ) -> bool {
        let beyond = if after_accept {
            target_zone(c)
        } else {
            ZoneBand {
                lo: c.geometry.lo,
                hi: c.geometry.hi,
            }
        };
        let Some(next) = self.find_target_beyond(lane, c, beyond) else {
            return false;
        };
        c.target = Some(next);
        c.mgmt.target_reached = false;
        c.mgmt.pyramid_retest = None;
        c.mgmt.blocking_inside = Some(snapshot_blocking_inside(lane, c));
        true
    }
}
