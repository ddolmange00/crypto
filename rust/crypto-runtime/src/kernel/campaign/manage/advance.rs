//! R14 · R15 · R17 facts (`AdvanceFacts`) and the PROMOTE / REPLAN effects (STRATEGY §6 MGMT-01
//! R14~R17 · MGMT-03 적격 · MGMT-04 목표 연장 · MGMT-06; `crypto_campaign::promotion` ·
//! `crypto_campaign::reservation::pyramid_limit`).
//!
//! Decisions (canon silent):
//! - **PROMOTE verdict** = `crypto_campaign::promotion::evaluate_promotion` over the domain
//!   `Campaign` built from the kernel campaign (its layers, budget, protection, PROMOTE records,
//!   R7 latch), with the alignment of this close from the map frame (`facts`); evaluated at a
//!   card-sTF close only, `None` otherwise or when the frame cannot be read.
//! - **PROMOTE/REPLAN effects** are requested through `manage::changes`: the scenario writer
//!   answers the exact current revision, then the campaign consumes it. Entry geometry and pin
//!   stay fixed; WITH alignment, promotion history and the accepted stop floor apply only after
//!   that answer. Common deterministic protection and reductions do not depend on acceptance.
//! - **REPLAN**: T := the nearest blocking view of the card sTF in the trade direction
//!   (`ViewSet`, its own ε) — beyond the accepted T after a T ACCEPT (MGMT-04 "목표 연장"), beyond
//!   the entry band on R17 (a new blocking view inside becomes the target, an expired T gives way
//!   to the next one), both past the views the close has already left (`walk_passed_views`, the
//!   writer's rule); T reached and the R17 snapshot are reset. Without one after an ACCEPT
//!   (MGMT-04 BLUE_SKY) T := the virtual target, the accepted T's far edge ± the last confirmed
//!   card-sTF leg height (the card rule, [`apply_blue_sky`]); without a confirmed leg the target
//!   stays. R17 keeps T rather than move it behind the mark (`manage::changes` module docs).
//! - **R17 "new blocking inside"** = a blocking view whose band lies strictly between the entry
//!   band and T that was not there when T was set (the snapshot is taken at the first
//!   evaluation after T is set and after every REPLAN).
//! - **PYRAMID eligibility facts** = `CampaignBudget::evaluate_pyramid_eligibility` with the
//!   maturity of this close's card-sTF trend, T PROVISIONAL = the T view's track in BROKEN_PROV
//!   (no track = not provisional: PROVISIONAL is an LSM phase), the room gate at the mark
//!   against the T the add would be priced on (① the next blocking view, else the MGMT-04
//!   BLUE_SKY virtual target; ② the current T) and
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
use crypto_domain::campaign::{Campaign, CampaignFields, CampaignLifecycle, TEvent};
use crypto_domain::ids::{ViewId, canonical_digest};
use crypto_domain::level::{LevelEvent, LevelEventKind, LsmPhase};
use crypto_domain::num::{Px, Qty};
use crypto_domain::scenario::{FirstTargetRef, ZoneBand};
use crypto_domain::symbol::Side;
use crypto_domain::trend::Maturity;
use crypto_map::lsm::geometry::compute_zone_eps;
use crypto_map::targets::select_next_obstacle;
use crypto_scenario::risk_geometry::{RoomVerdict, room_gate};

use super::checkpoint::compute_net_pnl;
use super::facts::{management_alignment, target_near};
use super::manage_error;
use crate::kernel::KernelError;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::campaign::booking::build_phase;
use crate::kernel::state::{BlueSkyTarget, CampaignState, DecisionState, TargetPin};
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
    /// The card-sTF close of this evaluation, when it is one.
    pub stf_close_px: Option<Px>,
}

/// Bound of the chained-acceptance walk (views passed in one step).
const CHAIN_BOUND: usize = 16;

/// The failed MGMT-03 conditions per PYRAMID path read in one evaluation.
pub(super) type PyramidBlocksRead = Vec<(
    &'static str,
    BTreeSet<crypto_campaign::reservation::PyramidBlock>,
)>;

/// What a PYRAMID eligibility read prices on.
pub(crate) struct PyramidRead {
    pub mark: Px,
    /// The price the room gate of the eligibility reads: ① its planned resting price
    /// ([`compute_accept_retest_entry`]), ② the mark.
    pub entry: Px,
    pub target: ZoneBand,
    pub maturity: Maturity,
    pub path: &'static str,
}

/// L-4 (2026-10-14 pre-shadow review): the price PYRAMID ① rests at before the quote and p*,
/// `min(mark, T.hi + k·A_pin)` long / `max(mark, T.lo − k·A_pin)` short (MGMT-03 가격 ①,
/// `pyramid.retest_offset_k`). Right after the ACCEPT the mark sits above that retest band, so a
/// room gate at the mark under-read the room and refused adds the order price would pass.
pub(crate) fn compute_accept_retest_entry(
    c: &CampaignState,
    accepted: ZoneBand,
    mark: Px,
    k: crypto_domain::num::Rate,
) -> Px {
    let Ok(buffer) = crypto_scenario::risk_geometry::compute_a_buffer(k, c.geometry.a_f64) else {
        return mark;
    };
    match c.side {
        Side::Long => accepted
            .hi
            .checked_add(buffer)
            .map_or(mark, |edge| mark.min(edge)),
        Side::Short => accepted
            .lo
            .checked_sub(buffer)
            .map_or(mark, |edge| mark.max(edge)),
    }
}

/// The management target band of `c` ([`super::facts::read_target_band`]).
pub(crate) fn target_zone(c: &CampaignState) -> ZoneBand {
    super::facts::read_target_band(c).0
}

/// The domain `Campaign` of `c` at `mark` (the promotion rule's input).
pub(super) fn build_domain_campaign(c: &CampaignState, mark: Px) -> Result<Campaign, KernelError> {
    let protection = c
        .protection
        .ok_or_else(|| manage_error("promotion of an unprotected campaign"))?;
    Ok(Campaign::try_from(CampaignFields {
        campaign_id: c.campaign_id,
        symbol: c.symbol,
        side: c.side,
        lifecycle: CampaignLifecycle::Open,
        entry_card_pin: c.pin.clone(),
        current_management_scenario_revision: c.current_management_scenario_revision,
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
        // `>=` / `<=` as the writer's `select_nearest_blocking` (crypto-map targets): a view
        // starting at the band's edge is the next one on both sides of the REPLAN contract.
        .filter(|entry| match c.side {
            Side::Long => entry.view.lo >= zone.hi,
            Side::Short => entry.view.hi <= zone.lo,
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

/// MGMT-04 BLUE_SKY (2026-10-14 pre-shadow review L-3): T := the virtual target `px` of an
/// accepted T with no blocking view beyond. The accepted view's events no longer reach
/// management (its retest and LEAVE were read as T events of a level price had left), the
/// TACTICAL rests on `px` at the next evaluation (one APPROACH, `input`), the runner keeps its
/// k_trail ratchet, and the R17 snapshot is retaken against `px`.
pub(super) fn apply_blue_sky(lane: &SymbolLane<'_>, c: &mut CampaignState, px: Px) {
    c.target = None;
    c.mgmt.blue_sky = Some(BlueSkyTarget {
        px,
        approach_due: true,
    });
    c.mgmt.target_reached = false;
    c.mgmt.pyramid_retest = None;
    c.mgmt.blocking_inside = Some(snapshot_blocking_inside(lane, c));
}

/// Blocking views strictly between the entry band and T (the R17 snapshot).
pub(super) fn snapshot_blocking_inside(
    lane: &SymbolLane<'_>,
    c: &CampaignState,
) -> BTreeSet<ViewId> {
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
    /// The band the next management target lies beyond: `from`, moved past every next blocking view
    /// the close `close` has already left (long `close > hi`, short `close < lo`). A level price
    /// left behind is passed, not skipped; the writer's REPLAN check walks the same way from the same
    /// anchor (book `select_management_targets`, the step's `last_px`). 2026-10-14 independent
    /// review S2: a breakout through several levels left T on a passed level, and R17 regressed T to
    /// one.
    pub(crate) fn walk_passed_views(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        from: ZoneBand,
        close: Px,
    ) -> ZoneBand {
        let mut beyond = from;
        for _ in 0..CHAIN_BOUND {
            let Some(next) = self.find_target_beyond(lane, c, beyond) else {
                break;
            };
            let passed = match c.side {
                Side::Long => close > next.zone.hi,
                Side::Short => close < next.zone.lo,
            };
            if !passed {
                break;
            }
            beyond = next.zone;
        }
        beyond
    }

    /// The next blocking views beyond `accepted` that were ACCEPTED at this same close and left by
    /// it, nearest first: the zones accepted with T (MGMT-02 한 봉 다중 관통 — the ACCEPT floor sits
    /// on the farthest, `crypto_campaign::manage` `compute_accept_stop`).
    pub(crate) fn read_accepted_chain(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        events: &[LevelEvent],
        accepted: ZoneBand,
        close: Px,
    ) -> Vec<ZoneBand> {
        let mut chain = Vec::new();
        let mut beyond = accepted;
        for _ in 0..CHAIN_BOUND {
            let Some(next) = self.find_target_beyond(lane, c, beyond) else {
                break;
            };
            let passed = match c.side {
                Side::Long => close > next.zone.hi,
                Side::Short => close < next.zone.lo,
            };
            let accepted_now = events.iter().any(|e| {
                e.stf == c.stf
                    && e.view_id == next.view_id
                    && e.kind == LevelEventKind::Accept
                    && !e.gapped
                    && e.available_at <= self.at
            });
            if !(passed && accepted_now) {
                break;
            }
            beyond = next.zone;
            chain.push(next.zone);
        }
        chain
    }

    /// The next obstacle beyond `beyond` as a management target (module docs); `None` = BLUE_SKY.
    /// When `beyond` resolves to a view of the card-sTF set, the writer's rule
    /// (`crypto_map::targets::select_next_obstacle`: a blocking split piece contiguous with it is
    /// part of it) from that view's current band; otherwise the nearest blocking view beyond it.
    /// The anchor is resolved as the writer does, by view id: the pinned T (its band was pinned
    /// at selection; view bands move with ATR each close) or, from the entry geometry, the card's
    /// anchor view (R17). A band the walk took from the current set matches exactly.
    pub(crate) fn find_target_beyond(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        beyond: ZoneBand,
    ) -> Option<TargetPin> {
        let lanes = lane.lanes();
        let set = lanes.iter().find(|l| l.stf == c.stf).and_then(|l| l.views);
        let entry_band = ZoneBand {
            lo: c.geometry.lo,
            hi: c.geometry.hi,
        };
        let anchor_id = if let Some(t) = c.target.filter(|t| t.zone == beyond) {
            Some(t.view_id)
        } else if beyond == entry_band {
            lane.book()
                .read_card(c.card_id)
                .ok()
                .flatten()
                .map(|ctx| ctx.card.view_id)
        } else {
            None
        };
        let anchor = set.and_then(|set| {
            anchor_id.and_then(|id| set.read_view(id)).or_else(|| {
                set.views
                    .iter()
                    .chain(set.overlays.iter())
                    .find(|entry| entry.view.lo == beyond.lo && entry.view.hi == beyond.hi)
            })
        });
        let (view_id, zone, a_s) = match (set, anchor) {
            (Some(set), Some(anchor)) => {
                let next = select_next_obstacle(set, anchor, c.side)?;
                let zone = ZoneBand {
                    lo: next.view.lo,
                    hi: next.view.hi,
                };
                (next.view.view_id, zone, next.view.a_s_f64)
            }
            _ => find_blocking_beyond(lane, c, beyond).into_iter().next()?,
        };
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
        let entry = read.entry;
        let protection = c
            .protection
            .ok_or_else(|| manage_error("PYRAMID facts of an unprotected campaign"))?;
        // MGMT-03 "T 비PROVISIONAL": a pinned view in BROKEN_PROV, or no pin at all while T is the
        // card's SB/RF approach-origin band (OBS-04 provisional, no view identity) — pyramids never
        // price off a provisional target. Without a pin and with a view T1, T is the card's point;
        // a BLUE_SKY target is a measured move, not a provisional band.
        let target_provisional = match c.target {
            Some(t) => {
                let lanes = lane.lanes();
                lanes
                    .iter()
                    .find(|l| l.stf == c.stf)
                    .and_then(|l| l.lsm.read_track(t.view_id))
                    .is_some_and(|track| track.state.phase == LsmPhase::BrokenProv)
            }
            None if c.mgmt.blue_sky.is_some() => false,
            None => matches!(c.card.targets.t1, FirstTargetRef::ApproachOrigin { .. }),
        };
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
                    entry,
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
            // PYRAMID 1 is priced on the new T: the next blocking view beyond the accepted one
            // (past the views the close has left), else the BLUE_SKY virtual target (MGMT-03 /
            // MGMT-04). Falling back to the accepted T itself put the target behind the mark and
            // the room gate always failed (L-3).
            let accepted = target_zone(c);
            let close = inputs.stf_close_px.unwrap_or(mark);
            let beyond = self.walk_passed_views(lane, c, accepted, close);
            let entry = compute_accept_retest_entry(
                c,
                accepted,
                mark,
                self.config.policies.pyramid.retest_offset_k,
            );
            let read = PyramidRead {
                mark,
                entry,
                target: self
                    .find_target_beyond(lane, c, beyond)
                    .map(|t| t.zone)
                    .or_else(|| self.read_blue_sky_target(lane, c, beyond, mark))
                    .unwrap_or(accepted),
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
                entry: mark,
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
        if c.mgmt.blocking_inside.is_none() && (c.target.is_some() || c.mgmt.blue_sky.is_some()) {
            c.mgmt.blocking_inside = Some(snapshot_blocking_inside(lane, c));
        }
    }
}
