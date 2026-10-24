//! Entry: stage request, sizing and single-leg feasibility (`super` module docs), per D-53 SCOUT
//! ladder leg.
use crypto_campaign::feasibility::{
    FeasibilityGrant, FeasibilityInput, FeasibilityVerdict, IsolatedPosition, PositionLeg,
    evaluate_feasibility,
};
use crypto_campaign::reservation::LadderSlot;
use crypto_campaign::sizing::{
    SizedStage, StageSizing, StageSizingInput, StageSkip, build_multipliers,
    build_scored_multipliers, compute_r0_plan, size_stage_leg_with,
};
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields};
use crypto_domain::ids::{CardId, LayerId, canonical_digest};
use crypto_domain::num::{Money, Px};
use crypto_domain::scenario::{FirstTargetRef, ScenarioCard, ZoneBand};
use crypto_map::lsm::geometry::compute_zone_eps;
use crypto_map::policy::LsmPolicy;

use super::{
    EntryCandidate, PostedStage, SCOUT_LADDER_LAYER_BASE, STAGE_INTENT_TAG,
    STAGE_LADDER_INTENT_TAG, campaign_error, campaign_id_of,
};
use crate::kernel::KernelError;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::state::{DecisionState, TargetPin};
use crate::kernel::symbol::SymbolLane;

/// T1 of the card as the management target: the view band and the view's own ε (`lsm.eps_k · A_s`,
/// `compute_zone_eps`), when T1 is a view.
fn build_target_pin(
    lane: &SymbolLane<'_>,
    card: &ScenarioCard,
    lsm: &LsmPolicy,
    tick: Px,
) -> Option<TargetPin> {
    let FirstTargetRef::View { view_id } = card.targets.t1 else {
        return None;
    };
    let lanes = lane.lanes();
    let lane_view = lanes.iter().find(|l| l.stf == card.scenario_tf)?;
    let view = &lane_view.views?.read_view(view_id)?.view;
    let eps = compute_zone_eps(view.a_s_f64, tick, (view.lo, view.hi), lsm).ok()?;
    Some(TargetPin {
        view_id,
        zone: ZoneBand {
            lo: view.lo,
            hi: view.hi,
        },
        eps,
    })
}

/// Why a posted leg was not sized.
enum LegDrop {
    /// D-53 laddered leg 1 below the venue minimums: the stage falls back to one leg (not
    /// recorded yet).
    BelowMinimum(StageSkip),
    /// Dropped and recorded.
    Recorded,
}

impl StepCampaign<'_> {
    /// Card judgments speak for leg 1; a deeper D-53 ladder leg's refusal is only counted.
    pub(super) fn record_leg_judgment(
        &mut self,
        slot: LadderSlot,
        card: CardId,
        judgment: crypto_scenario::bundle::readiness::Judgment,
    ) {
        if slot.index == 0 {
            self.record_approval_judgment(card, judgment);
        }
    }

    /// `risk.trend_size` reading: how many of {the card sTF lane's 4H `flow`, the last-24h 15m
    /// close-to-close move} run with the card side (an unknown reading counts as not with).
    fn count_trend_agreement(
        &self,
        lane: &SymbolLane<'_>,
        card: &crypto_domain::scenario::ScenarioCard,
    ) -> u8 {
        use crypto_domain::symbol::Side;
        use crypto_domain::trend::Direction;
        let lanes = lane.lanes();
        let flow = lanes
            .iter()
            .find(|l| l.stf == card.scenario_tf)
            .and_then(|l| l.trend)
            .and_then(|observed| observed.value)
            .map(|trend| trend.flow);
        let flow_with = matches!(
            (card.side, flow),
            (Side::Long, Some(Direction::Up)) | (Side::Short, Some(Direction::Down))
        );
        let bars = &lane.feed.m15.bars;
        let end = bars.partition_point(|bar| bar.available_at <= self.at);
        let move_with = end > 96 && {
            let (now, then) = (bars[end - 1].bar.close.0, bars[end - 97].bar.close.0);
            match card.side {
                Side::Long => now > then,
                Side::Short => now < then,
            }
        };
        u8::from(flow_with) + u8::from(move_with)
    }

    /// `(request, R0_plan)` of a posted stage (the campaign's fixed R0 when it exists).
    fn build_stage_request(
        &mut self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        posted: &PostedStage,
        equity: Money,
    ) -> Result<Option<(CapitalRequest, Money)>, KernelError> {
        let policies = &self.config.policies;
        let card = &posted.card;
        let campaign_id = campaign_id_of(card.card_id);
        let mut multipliers = build_multipliers(&policies.scenario, card.alignment, card.rank);
        let pending = state
            .pending_carry
            .get(&card.card_id)
            .filter(|_| posted.stage == crypto_domain::scenario::EntryStage::Confirmation);
        let r0_plan = match (state.campaigns.get(&campaign_id), pending) {
            (Some(campaign), _) => campaign.r0_plan,
            // v61 review #2: the CONFIRMATION re-opening a campaign removed before any fill keeps
            // that campaign's R0_plan (its score tier applied once, at the first opening).
            (None, Some(pending)) => pending.r0_plan,
            // D-54 · D-63: the opening stage's score tier scales the campaign risk once (×0.5 ·
            // 1 · 2 · 3, `entry.score`); R0_plan stays fixed for every later stage, leg and
            // PYRAMID check (T16).
            // D-94: m_align of the opening entry reads its score tier (NEUTRAL 1.0 at tier mid or
            // higher, 0.7 at Low); the request records the multipliers R0_plan was built from.
            (None, None) => {
                multipliers = build_scored_multipliers(
                    &policies.scenario,
                    card.alignment,
                    card.rank,
                    posted.score_tier == crypto_scenario::score::SizeTier::Low,
                );
                let r0 = compute_r0_plan(equity, policies.risk.r_fraction, multipliers)
                    .map_err(campaign_error)?
                    .mul_rate(
                        posted.score_tier.read_multiplier(&policies.entry.score),
                        crypto_domain::num::Rounding::Floor,
                    )
                    .map_err(campaign_error)?;
                match policies.risk.trend_size {
                    Some(table) => r0
                        .mul_rate(
                            table.read(self.count_trend_agreement(lane, card)),
                            crypto_domain::num::Rounding::Floor,
                        )
                        .map_err(campaign_error)?,
                    None => r0,
                }
            }
        };
        let layer_index = card
            .stages
            .iter()
            .position(|s| *s == posted.stage)
            .unwrap_or(0);
        // Leg 1 keeps the pre-D-53 identity (the one-leg arm reproduces it); a deeper leg has its
        // own intent (idempotency key = stage + leg) and its own layer.
        let (intent_hash, layer_id) = match posted.ladder.index {
            0 => (
                canonical_digest(STAGE_INTENT_TAG, &(card.card_id, posted.stage, self.at.0))?,
                LayerId(layer_index as u64 + 1),
            ),
            leg => (
                canonical_digest(
                    STAGE_LADDER_INTENT_TAG,
                    &(card.card_id, posted.stage, leg, self.at.0),
                )?,
                LayerId(SCOUT_LADDER_LAYER_BASE + u64::from(leg)),
            ),
        };
        let request = CapitalRequest::try_from(CapitalRequestFields {
            campaign_id,
            layer_id,
            symbol: lane.symbol(),
            side: card.side,
            risk_fraction: policies.risk.r_fraction,
            multipliers,
            stage_fraction: policies.reservation.stage_share(posted.stage),
            limit_px: posted.limit_px,
            emergency_px: card.emergency_px,
            intent_hash,
            requested_at: self.at,
        });
        match request {
            Ok(request) => Ok(Some((request, r0_plan))),
            Err(_) => {
                self.bump_drop("economics", "REQUEST_INVALID");
                self.record_leg_judgment(
                    posted.ladder,
                    card.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused("REQUEST_INVALID"),
                );
                Ok(None)
            }
        }
    }

    /// `size_stage_leg_with` (the leg's share of the stage budget) then the single-leg
    /// `evaluate_feasibility`: the sized leg and its margin claim, or a drop.
    fn size_and_check(
        &mut self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        posted: &PostedStage,
        request: &CapitalRequest,
        (r0_plan, carry): (Money, Money),
    ) -> Result<Result<(SizedStage, FeasibilityGrant, f64), LegDrop>, KernelError> {
        let policies = &self.config.policies;
        let card = &posted.card;
        let spec = self
            .config
            .specs
            .get(&lane.symbol())
            .ok_or_else(|| campaign_error("no instrument spec"))?;
        let Some(book) = lane
            .book()
            .read_card(card.card_id)
            .map_err(campaign_error)?
        else {
            return Ok(Err(LegDrop::Recorded));
        };
        // D-60 ② (⚠-5) · D-88: the same thresholds as the intent — the package `min_room_r` floor
        // joined with the alignment row (`compute_stage_thresholds`); v59/v60 arm: the row only.
        let thresholds = if policies.entry.sizing_room_floor {
            self.compute_stage_thresholds(state, card)?
        } else {
            policies.scenario.gate_thresholds(card.alignment)
        };
        let input = StageSizingInput {
            carry,
            ..StageSizingInput::from_request(
                request,
                r0_plan,
                book.gate.t1_near,
                posted.terms,
                thresholds,
                spec,
            )
        };
        let sized = match size_stage_leg_with(
            &input,
            &policies.sizing,
            card.thesis_px,
            posted.ladder.weight,
        )
        .map_err(campaign_error)?
        {
            StageSizing::Sized(sized) => sized,
            StageSizing::Skipped(
                skip @ (StageSkip::BelowMinQty { .. } | StageSkip::BelowMinNotional { .. }),
            ) if posted.ladder.index == 0 && !posted.ladder.is_single() => {
                return Ok(Err(LegDrop::BelowMinimum(skip)));
            }
            StageSizing::Skipped(skip) => {
                self.bump_drop("economics", &format!("SIZE_SKIPPED:{skip:?}"));
                self.record_leg_judgment(
                    posted.ladder,
                    card.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "SIZE_SKIPPED:{skip:?}"
                    )),
                );
                return Ok(Err(LegDrop::Recorded));
            }
        };
        let a_s = book.anchor.a;
        let position = IsolatedPosition::from_legs(
            card.side,
            &[PositionLeg {
                px: posted.limit_px,
                qty: sized.qty,
            }],
        )
        .map_err(campaign_error)?;
        let verdict = evaluate_feasibility(&FeasibilityInput {
            position,
            emergency: card.emergency_px,
            stress_slip: posted.terms.slip,
            a_s,
            fees: policies.scenario.fees,
            spec,
            table: &self.config.mmr,
            policy: &policies.risk,
        })
        .map_err(campaign_error)?;
        match verdict {
            FeasibilityVerdict::Feasible(grant) => Ok(Ok((sized, grant, a_s))),
            FeasibilityVerdict::Denied(denial) => {
                self.bump_drop("economics", &format!("FEASIBILITY:{denial:?}"));
                self.record_leg_judgment(
                    posted.ladder,
                    card.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "FEASIBILITY:{denial:?}"
                    )),
                );
                Ok(Err(LegDrop::Recorded))
            }
        }
    }

    /// Sizes a posted stage's legs into allocation candidates, leg 1 first (`super` module docs,
    /// D-53): a laddered leg 1 below the venue minimums falls back to today's one-leg SCOUT (its
    /// intent unchanged, the whole stage budget) and drops the deeper legs; any other leg-1 drop
    /// drops the stage; a deeper leg that cannot be sized is dropped alone (its share unused).
    pub(crate) fn size_entries(
        &mut self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        posted: Vec<PostedStage>,
        equity: Money,
    ) -> Result<Vec<EntryCandidate>, KernelError> {
        let mut legs = posted.into_iter();
        let Some(first) = legs.next() else {
            return Ok(Vec::new());
        };
        let fallback = (!first.ladder.is_single()).then(|| PostedStage {
            ladder: LadderSlot::SINGLE,
            ..first.clone()
        });
        let lead = match self.size_entry(state, lane, first, equity)? {
            Ok(candidate) => candidate,
            Err(LegDrop::BelowMinimum(skip)) => {
                self.bump_drop("economics", &format!("LADDER_LEG1_ONE_LEG:{skip:?}"));
                let Some(single) = fallback else {
                    return Ok(Vec::new());
                };
                let single = self.size_entry(state, lane, single, equity)?;
                return Ok(single.ok().into_iter().collect());
            }
            Err(LegDrop::Recorded) => return Ok(Vec::new()),
        };
        let mut candidates = vec![lead];
        for leg in legs {
            match self.size_entry(state, lane, leg, equity)? {
                Ok(candidate) => candidates.push(candidate),
                Err(_) => self.bump_drop("economics", "LADDER_LEG_DROPPED"),
            }
        }
        Ok(candidates)
    }

    /// Sizes one posted leg into an allocation candidate (or a drop).
    fn size_entry(
        &mut self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        posted: PostedStage,
        equity: Money,
    ) -> Result<Result<EntryCandidate, LegDrop>, KernelError> {
        let Some((request, r0_plan)) = self.build_stage_request(state, lane, &posted, equity)?
        else {
            return Ok(Err(LegDrop::Recorded));
        };
        // D-57 ①: the SCOUT budget TRIGGERED released unfilled sizes CONFIRMATION too.
        let carry = match state.campaigns.get(&campaign_id_of(posted.card.card_id)) {
            Some(c) => c.budget.stage_carry(posted.stage),
            // v61 review #2: the removed campaign's carry, re-seeded at reservation.
            None if posted.stage == crypto_domain::scenario::EntryStage::Confirmation => {
                match state.pending_carry.get(&posted.card.card_id) {
                    Some(pending) => pending.carry,
                    // D-73 · D-2 ⓐ: a CONFIRMATION that opens the campaign carries the SCOUT share
                    // no SCOUT used (withheld from a counter-trend card, skipped by rank, not
                    // planned or never reserved), once (`R_filled ≤ R0_plan` holds).
                    None if posted.confirm_only_carry
                        || self.config.policies.entry.scout_budget_carry =>
                    {
                        r0_plan
                            .mul_rate(
                                self.config
                                    .policies
                                    .reservation
                                    .stage_share(crypto_domain::scenario::EntryStage::Scout),
                                crypto_domain::num::Rounding::Floor,
                            )
                            .map_err(campaign_error)?
                    }
                    None => Money(0),
                }
            }
            None => Money(0),
        };
        let (sized, grant, a_s) =
            match self.size_and_check(state, lane, &posted, &request, (r0_plan, carry))? {
                Ok(sized) => sized,
                Err(drop) => return Ok(Err(drop)),
            };
        let interval = posted
            .card
            .scenario_tf
            .fixed_interval()
            .ok_or_else(|| campaign_error("sTF interval"))?;
        let policies = &self.config.policies;
        let target = build_target_pin(lane, &posted.card, &policies.lsm, self.config.tick);
        Ok(Ok(EntryCandidate {
            recipe: posted.recipe,
            kind: LayerKind::Build(posted.stage),
            limit_policy: posted.intent.body.limit_policy,
            request,
            sized,
            claim: grant.margin_claim,
            leverage: grant.leverage,
            r0_plan,
            terms: posted.terms,
            a_s,
            grant_expiry: self.at.checked_add(interval).map_err(campaign_error)?,
            target,
            geometry: posted.geometry,
            confirm_only_carry: posted.confirm_only_carry,
            expected_r_e8: posted.expected_r_e8,
            card: posted.card,
            pyramid: None,
            ladder: posted.ladder,
        }))
    }
}
