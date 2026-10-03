//! PYRAMID ① / ② as an entry candidate (STRATEGY §6 MGMT-03 · MGMT-01 R11 ACCEPT · R15; §8
//! RISK-00 4 · RISK-04; §9 EXEC-00 2 PYRAMID rows; §12 `mgmt.add_risk_r` · `mgmt.max_adds` ·
//! `exec.time_box`; `crypto_campaign::pyramid` · `reservation::pyramid_limit`): a `PYRAMID` action
//! of the management decision becomes a [`PendingPyramid`]; after the step's equity snapshot it
//! is planned (`evaluate_pyramid_event`: trigger validity, post-only price `min(quote, anchor +
//! k·A_pin, p*)`, room gate on the new T, MGMT-03 eligibility line, layer cap
//! `add_risk_r × R_filled × decay^(n−1)`, campaign loss line, venue minimum) and handed to the one
//! entry path as an [`EntryCandidate`] of `LayerKind::Pyramid(n)`: the same `allocate`, the
//! campaign budget's `reserve_pyramid`, `approve_risk_increase` (kill epoch, protection debt,
//! spent intents), the working order at ⑩, the fills before ③ and the booking — never a second
//! executor.
//!
//! Decisions (canon silent):
//! - The add is priced and gated on the campaign's **entry-card snapshot** (`CampaignState::card`,
//!   pinned at the first reservation): the entry card may have left the book by the time T is
//!   accepted, and the pin is the identity the campaign manages under (MGMT-06).
//! - ① rests in the flipped zone = the T band that was accepted (read before REPLAN moves T) and
//!   is gated on the next blocking view beyond it (the replanned T); without one (BLUE_SKY) no add
//!   (MGMT-03 "새 T 기준 net_room_r"). ② is gated on the current T.
//! - Layer ids: `10 + n` for `Pyramid(n)` (BUILD layers are the stage positions); the capital
//!   request's `stage_fraction` is the layer cap as a share of `R_filled`.
//! - The candidate's single-leg feasibility is the combined position (every filled layer plus the
//!   add) against the current `E_rt`, as the joint line of `allocate` (RISK-00 3, T131).
use crypto_campaign::feasibility::{
    FeasibilityInput, FeasibilityVerdict, IsolatedPosition, PositionLeg, evaluate_feasibility,
};
use crypto_campaign::manage::PyramidPath;
use crypto_campaign::pyramid::package::{PackagePyramidPlan, evaluate_package_pyramid_event};
use crypto_campaign::pyramid::{PyramidMarket, PyramidPlan, PyramidTrigger};
use crypto_campaign::sizing::{SizedStage, build_multipliers};
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::{CapitalRequest, CapitalRequestFields};
use crypto_domain::ids::{CampaignId, LayerId, canonical_digest};
use crypto_domain::num::{E8, Money, Px, Rate};
use crypto_domain::scenario::ZoneBand;
use crypto_domain::symbol::Side;
use crypto_domain::trigger::LimitPolicy;

use super::{EntryCandidate, PyramidReservation, campaign_error};
use crate::kernel::KernelError;
use crate::kernel::campaign::StepCampaign;
use crate::kernel::campaign::manage::advance::{PyramidRead, target_zone};
use crate::kernel::campaign::manage::facts::{management_alignment, target_near};
use crate::kernel::state::{CampaignState, DecisionState};
use crate::kernel::symbol::SymbolLane;

/// Hash tag of a PYRAMID request's economic intent.
pub const PYRAMID_INTENT_TAG: &str = "crypto.v3.kernel.pyramid_intent.v1";
/// Layer id base of PYRAMID layers (module docs).
const PYRAMID_LAYER_BASE: u64 = 10;

/// A `PYRAMID` decision of step ⑨ waiting for the entry path of the same step.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct PendingPyramid {
    pub campaign_id: CampaignId,
    pub path: PyramidPath,
    /// ①: the accepted T band (the resting band); ②: the current T band.
    pub flipped_zone: ZoneBand,
}

impl StepCampaign<'_> {
    /// The trigger of `pending` (①: the flipped zone; ②: the confirmed swings of this close).
    fn build_pyramid_trigger(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        pending: &PendingPyramid,
        avg: Px,
    ) -> Option<PyramidTrigger> {
        match pending.path {
            PyramidPath::AcceptRetest => Some(PyramidTrigger::RetestAfterAccept {
                flipped_zone: pending.flipped_zone,
            }),
            PyramidPath::PullbackResume => self.read_pullback_trigger(lane, c, avg),
        }
    }

    /// The T the add is gated on (module docs): `(near edge, band)`.
    fn read_pyramid_target(
        &self,
        lane: &SymbolLane<'_>,
        c: &CampaignState,
        pending: &PendingPyramid,
    ) -> Option<(Px, ZoneBand)> {
        match pending.path {
            PyramidPath::AcceptRetest => {
                let next = self.find_target_beyond(lane, c, pending.flipped_zone)?;
                let near = match c.side {
                    Side::Long => next.zone.lo,
                    Side::Short => next.zone.hi,
                };
                Some((near, next.zone))
            }
            PyramidPath::PullbackResume => Some((target_near(c), target_zone(c))),
        }
    }

    /// Plans one pending PYRAMID into an entry candidate (module docs); `None` = dropped (the
    /// reason is counted).
    pub(crate) fn build_pyramid_candidate(
        &mut self,
        state: &DecisionState,
        lane: &SymbolLane<'_>,
        pending: &PendingPyramid,
    ) -> Result<Option<EntryCandidate>, KernelError> {
        let Some(c) = state.campaigns.get(&pending.campaign_id) else {
            return Ok(None);
        };
        if c.mgmt.scenario_change_refusal.is_some() {
            self.bump_drop("pyramid", "SCENARIO_CHANGE_REFUSED");
            return Ok(None);
        }
        let (Some(protection), Some(avg), Some(mark), Some(spec)) = (
            c.protection,
            c.ledger.open_average().map_err(campaign_error)?,
            lane.read_mark_close_at(self.at),
            self.config.specs.get(&c.symbol),
        ) else {
            self.bump_drop("pyramid", "NO_POSITION");
            return Ok(None);
        };
        if !c.is_open() || c.inventory().0 <= 0 {
            self.bump_drop("pyramid", "NO_POSITION");
            return Ok(None);
        }
        let pin = c
            .pin
            .package
            .as_ref()
            .ok_or_else(|| campaign_error("NO_PACKAGE_PIN"))?;
        let bundle = state
            .package_registry
            .fetch_pinned(pin)
            .map_err(campaign_error)?;
        let owner = crypto_scenario::bundle::binding::read_management_recipe(bundle.ir(), &c.pin)
            .map_err(campaign_error)?;
        let recipe = crypto_domain::ids::RecipeVersion {
            recipe_id: crypto_domain::ids::RecipeId(owner.package.id.clone()),
            version: owner.package.version.clone(),
        };
        let Some(terms) = self.compute_terms(lane, &c.card)? else {
            self.bump_drop("pyramid", "NO_SLIP");
            return Ok(None);
        };
        let Some(trigger) = self.build_pyramid_trigger(lane, c, pending, avg) else {
            self.bump_drop("pyramid", "NO_TRIGGER");
            return Ok(None);
        };
        let Some((t_near, target)) = self.read_pyramid_target(lane, c, pending) else {
            self.bump_drop("pyramid", "BLUE_SKY");
            return Ok(None);
        };
        let policies = &self.config.policies;
        let maturity = self
            .read_trend_frame(lane, c, mark)
            .map_or(crypto_domain::trend::Maturity::Unknown, |f| f.maturity);
        let path = match pending.path {
            PyramidPath::AcceptRetest => "ACCEPT",
            PyramidPath::PullbackResume => "PULLBACK",
        };
        let facts = self.build_pyramid_facts(
            state,
            lane,
            c,
            &PyramidRead {
                mark,
                target,
                maturity,
                path,
            },
        )?;
        let legs: Vec<PositionLeg> = c
            .ledger
            .layers()
            .map_err(campaign_error)?
            .iter()
            .map(|layer| PositionLeg {
                px: layer.avg_px,
                qty: layer.qty,
            })
            .collect();
        let market = PyramidMarket {
            side: c.side,
            a_pin: c.geometry.a_f64,
            tick: self.config.tick,
            best_quote: None,
            e_rt: protection.realtime_stop.px,
            t_near,
            terms,
            thresholds: policies.scenario.gate_thresholds(management_alignment(c)),
            stf: c.stf,
            decided_at: self.at,
            legs: &legs,
            spec,
        };
        let plan = match evaluate_package_pyramid_event(
            &c.budget,
            &owner.package,
            &facts,
            &trigger,
            &market,
            &policies.pyramid,
        )
        .map_err(campaign_error)?
        {
            PackagePyramidPlan::Refused(reason) => {
                self.bump_drop("pyramid", &format!("PACKAGE:{reason:?}"));
                return Ok(None);
            }
            PackagePyramidPlan::Common(plan) => plan,
        };
        let order = match plan {
            PyramidPlan::Planned(order) => order,
            PyramidPlan::Wait(wait) => {
                self.bump_drop("pyramid", &format!("WAIT:{wait:?}"));
                return Ok(None);
            }
            PyramidPlan::Blocked(blocks) => {
                let names: Vec<String> = blocks.iter().map(|b| format!("{b:?}")).collect();
                self.bump_drop("pyramid", &format!("BLOCKED:{}", names.join("+")));
                return Ok(None);
            }
            PyramidPlan::Skipped(skip) => {
                self.bump_drop("pyramid", &format!("SKIPPED:{skip:?}"));
                return Ok(None);
            }
        };
        let layer_id = LayerId(PYRAMID_LAYER_BASE + u64::from(order.layer));
        let r_filled = c.budget.r_filled().0.max(1);
        let share = (order.layer_cap.0.max(1) * i128::from(E8) / r_filled).clamp(1, i128::from(E8));
        let request = CapitalRequest::try_from(CapitalRequestFields {
            campaign_id: c.campaign_id,
            layer_id,
            symbol: c.symbol,
            side: c.side,
            risk_fraction: policies.risk.r_fraction,
            multipliers: build_multipliers(&policies.scenario, c.alignment, c.rank),
            stage_fraction: Rate(i64::try_from(share).map_err(campaign_error)?),
            limit_px: order.price.post_px,
            emergency_px: protection.realtime_stop.px,
            intent_hash: canonical_digest(
                PYRAMID_INTENT_TAG,
                &(c.campaign_id, order.layer, self.at.0),
            )?,
            requested_at: self.at,
        })
        .map_err(campaign_error)?;
        let mut combined = legs.clone();
        combined.push(PositionLeg {
            px: order.price.post_px,
            qty: order.size.qty,
        });
        let position = IsolatedPosition::from_legs(c.side, &combined).map_err(campaign_error)?;
        let grant = match evaluate_feasibility(&FeasibilityInput {
            position,
            emergency: protection.realtime_stop.px,
            stress_slip: terms.slip,
            a_s: c.geometry.a_f64,
            fees: policies.scenario.fees,
            spec,
            table: &self.config.mmr,
            policy: &policies.risk,
        })
        .map_err(campaign_error)?
        {
            FeasibilityVerdict::Feasible(grant) => grant,
            FeasibilityVerdict::Denied(denial) => {
                self.bump_drop("pyramid", &format!("FEASIBILITY:{denial:?}"));
                return Ok(None);
            }
        };
        Ok(Some(EntryCandidate {
            recipe,
            card: c.card.clone(),
            kind: LayerKind::Pyramid(order.layer),
            // BOOK MISSING in replay: the order rests at the fixed limit `anchor + k·A_pin`
            // (`post_px`); the ② re-peg ceiling (`cap_px`) only applies while a quote exists to
            // re-peg to (SC-CORE BOOK row).
            limit_policy: LimitPolicy {
                side: c.side,
                post_only: true,
                peg_to_best: false,
                cap_px: order.price.post_px,
                room_limit_px: order.price.p_star,
                time_box_end: order.expires_at,
            },
            request,
            sized: SizedStage {
                qty: order.size.qty,
                u_px: order.size.u_px,
                stage_budget: order.layer_cap,
                stage_risk: order.size.layer_risk,
                notional: Money::notional(order.price.post_px, order.size.qty),
                gate: order.gate,
            },
            claim: grant.margin_claim,
            leverage: grant.leverage,
            r0_plan: c.r0_plan,
            terms,
            a_s: c.geometry.a_f64,
            grant_expiry: order.expires_at,
            target: c.target,
            geometry: c.geometry,
            pyramid: Some(PyramidReservation {
                facts: order.facts,
                funding: order.size.funding,
                campaign_loss_after: order.size.campaign_loss_after,
                retest_zone: (pending.path == PyramidPath::AcceptRetest)
                    .then_some(pending.flipped_zone),
            }),
        }))
    }
}
