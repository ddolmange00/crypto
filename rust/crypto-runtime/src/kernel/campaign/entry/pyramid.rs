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
//!   is gated on the next blocking view beyond it (the replanned T); without one, on the BLUE_SKY
//!   virtual target (MGMT-03 "새 T 기준 net_room_r", MGMT-04: the accepted band's far edge +/- the
//!   last confirmed sTF leg). No confirmed leg = no add (`BLUE_SKY`). ② is gated on the current T.
//! - Layer ids: `10 + n` for `Pyramid(n)` (BUILD layers are the stage positions); the capital
//!   request's `stage_fraction` is the layer cap as a share of `R_filled`.
//! - The candidate's single-leg feasibility is the combined position (every filled layer plus the
//!   add) against the current `E_rt`, as the joint line of `allocate` (RISK-00 3, T131).
//!   Its capital reservation covers only the new leg at that joint approval's original L*;
//!   existing held legs retain their own original grants.
use crypto_campaign::feasibility::{
    FeasibilityInput, FeasibilityVerdict, IsolatedPosition, PositionLeg, compute_margin_claim,
    evaluate_feasibility,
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
use crate::kernel::campaign::manage::advance::{
    PyramidRead, compute_accept_retest_entry, target_zone,
};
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
    /// ①: the band the next target lies beyond — `flipped_zone`, or the last view the close has
    /// already left beyond it (`manage::advance` `walk_passed_views`); ②: `flipped_zone`.
    pub beyond: ZoneBand,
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
        mark: Px,
    ) -> Option<(Px, ZoneBand)> {
        match pending.path {
            PyramidPath::AcceptRetest => {
                let zone = match self.find_target_beyond(lane, c, pending.beyond) {
                    Some(next) => next.zone,
                    None => self.read_blue_sky_target(lane, c, pending.beyond, mark)?,
                };
                let near = match c.side {
                    Side::Long => zone.lo,
                    Side::Short => zone.hi,
                };
                Some((near, zone))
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
        if let Some(reason) = self.assess_card_readiness(state, &c.card) {
            self.bump_drop("pyramid", &reason);
            return Ok(None);
        }
        if c.mgmt.scenario_change_refusal.is_some() {
            self.bump_drop("pyramid", "SCENARIO_CHANGE_REFUSED");
            self.record_input_judgment(
                c.card_id,
                crypto_scenario::bundle::readiness::Judgment::refused(
                    "PACKAGE_PYRAMID_INPUTS:SCENARIO_CHANGE_REFUSED",
                ),
            );
            return Ok(None);
        }
        let (Some(protection), Some(avg), Some(mark), Some(spec)) = (
            c.protection,
            c.ledger.open_average().map_err(campaign_error)?,
            lane.read_mark_close_at(self.at),
            self.config.specs.get(&c.symbol),
        ) else {
            self.bump_drop("pyramid", "NO_POSITION");
            self.record_input_judgment(
                c.card_id,
                crypto_scenario::bundle::readiness::Judgment::refused(
                    "PACKAGE_PYRAMID_INPUTS:NO_POSITION",
                ),
            );
            return Ok(None);
        };
        if !c.is_open() || c.inventory().0 <= 0 {
            self.bump_drop("pyramid", "NO_POSITION");
            self.record_input_judgment(
                c.card_id,
                crypto_scenario::bundle::readiness::Judgment::refused(
                    "PACKAGE_PYRAMID_INPUTS:NO_POSITION",
                ),
            );
            return Ok(None);
        }
        let Some(pin) = c.pin.package.as_ref() else {
            self.bump_drop("pyramid", "PACKAGE_COMPATIBILITY:NO_PACKAGE_PIN");
            return Ok(None);
        };
        if c.card.pin.package.as_ref() != Some(pin) {
            self.bump_drop("pyramid", "PACKAGE_CAMPAIGN_PIN_DIFFERS");
            self.record_input_judgment(
                c.card_id,
                crypto_scenario::bundle::readiness::Judgment::refused(
                    "PACKAGE_CAMPAIGN_PIN_DIFFERS",
                ),
            );
            return Ok(None);
        }
        let bundle = state
            .package_registry
            .fetch_pinned(pin)
            .map_err(campaign_error)?;
        let (_, caps) = lane.step_costs(self.at)?;
        let required = crypto_scenario::bundle::readiness::assess_required_capabilities(
            bundle.ir(),
            &crypto_scenario::bundle::facts::FactSnapshot {
                capabilities: Some(&caps),
                ..Default::default()
            },
            self.at,
        );
        if let Some(reason) = required.reason() {
            self.bump_drop("pyramid", reason);
            self.record_input_judgment(c.card_id, required);
            return Ok(None);
        }
        let owner =
            match crypto_scenario::bundle::binding::read_management_recipe(bundle.ir(), &c.pin) {
                Ok(owner) => owner,
                Err(error) => {
                    self.record_input_judgment(
                        c.card_id,
                        crypto_scenario::bundle::readiness::Judgment::refused(format!(
                            "PACKAGE_RECIPE_BINDING:{error}"
                        )),
                    );
                    self.bump_drop("pyramid", "PACKAGE_RECIPE_BINDING");
                    return Ok(None);
                }
            };
        let recipe = crypto_domain::ids::RecipeVersion {
            recipe_id: crypto_domain::ids::RecipeId(owner.package.id.clone()),
            version: owner.package.version.clone(),
        };
        let Some(terms) = self.compute_terms(lane, &c.card)? else {
            self.bump_drop("pyramid", "NO_SLIP");
            self.record_input_judgment(
                c.card_id,
                crypto_scenario::bundle::readiness::Judgment::refused(
                    "PACKAGE_PYRAMID_INPUTS:NO_SLIP",
                ),
            );
            return Ok(None);
        };
        let Some(trigger) = self.build_pyramid_trigger(lane, c, pending, avg) else {
            self.bump_drop("pyramid", "NO_TRIGGER");
            self.record_input_judgment(
                c.card_id,
                crypto_scenario::bundle::readiness::Judgment::refused(
                    "PACKAGE_PYRAMID_INPUTS:NO_TRIGGER",
                ),
            );
            return Ok(None);
        };
        let Some((t_near, target)) = self.read_pyramid_target(lane, c, pending, mark) else {
            self.bump_drop("pyramid", "BLUE_SKY");
            self.record_input_judgment(
                c.card_id,
                crypto_scenario::bundle::readiness::Judgment::refused(
                    "PACKAGE_PYRAMID_INPUTS:BLUE_SKY",
                ),
            );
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
        let entry = match pending.path {
            PyramidPath::AcceptRetest => compute_accept_retest_entry(
                c,
                pending.flipped_zone,
                mark,
                policies.pyramid.retest_offset_k,
            ),
            PyramidPath::PullbackResume => mark,
        };
        let facts = self.build_pyramid_facts(
            state,
            lane,
            c,
            &PyramidRead {
                mark,
                entry,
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
            tick: spec.tick,
            best_quote: lane.read_best_quote(self.at).map(|q| match c.side {
                crypto_domain::symbol::Side::Long => q.bid,
                crypto_domain::symbol::Side::Short => q.ask,
            }),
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
                self.record_input_judgment(
                    c.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "PACKAGE:{reason:?}"
                    )),
                );
                return Ok(None);
            }
            PackagePyramidPlan::Common(plan) => plan,
        };
        let order = match plan {
            PyramidPlan::Planned(order) => order,
            PyramidPlan::Wait(wait) => {
                self.bump_drop("pyramid", &format!("WAIT:{wait:?}"));
                self.record_input_judgment(
                    c.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!("WAIT:{wait:?}")),
                );
                return Ok(None);
            }
            PyramidPlan::Blocked(blocks) => {
                let names: Vec<String> = blocks.iter().map(|b| format!("{b:?}")).collect();
                self.bump_drop("pyramid", &format!("BLOCKED:{}", names.join("+")));
                self.record_input_judgment(
                    c.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "BLOCKED:{}",
                        names.join("+")
                    )),
                );
                return Ok(None);
            }
            PyramidPlan::Skipped(skip) => {
                self.bump_drop("pyramid", &format!("SKIPPED:{skip:?}"));
                self.record_input_judgment(
                    c.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "SKIPPED:{skip:?}"
                    )),
                );
                return Ok(None);
            }
        };
        let layer_id = LayerId(PYRAMID_LAYER_BASE + u64::from(order.layer));
        // The layer's share of its cap base (`R_filled` ≤ v63, `R0_plan` D-91): 0.5 · 0.5^(n−1).
        let base = c.budget.pyramid_cap_base().0.max(1);
        let share = (order.layer_cap.0.max(1) * i128::from(E8) / base).clamp(1, i128::from(E8));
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
                self.record_approval_judgment(
                    c.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(format!(
                        "FEASIBILITY:{denial:?}"
                    )),
                );
                return Ok(None);
            }
        };
        let claim = compute_margin_claim(
            &IsolatedPosition {
                side: c.side,
                qty: order.size.qty,
                cost: Money::notional(order.price.post_px, order.size.qty),
            },
            grant.leverage,
            protection.realtime_stop.px,
            policies.scenario.fees,
        )
        .map_err(campaign_error)?;
        self.record_input_judgment(
            c.card_id,
            crypto_scenario::bundle::readiness::Judgment::Passed,
        );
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
                touch_peg: false,
            },
            request,
            sized: SizedStage {
                qty: order.size.qty,
                u_px: order.size.u_px,
                stage_budget: order.layer_cap,
                leg_budget: order.layer_cap,
                stage_risk: order.size.layer_risk,
                notional: Money::notional(order.price.post_px, order.size.qty),
                gate: order.gate,
            },
            claim,
            leverage: grant.leverage,
            r0_plan: c.r0_plan,
            terms,
            a_s: c.geometry.a_f64,
            grant_expiry: order.expires_at,
            target: c.target,
            geometry: c.geometry,
            confirm_only_carry: false,
            expected_r_e8: None,
            pyramid: Some(PyramidReservation {
                facts: order.facts,
                funding: order.size.funding,
                campaign_loss_after: order.size.campaign_loss_after,
                retest_zone: (pending.path == PyramidPath::AcceptRetest)
                    .then_some(pending.flipped_zone),
            }),
            ladder: crypto_campaign::reservation::LadderSlot::SINGLE,
        }))
    }
}
