//! Entry: one allocation over the step's candidates, BUILD reservation, grant and approval
//! (`super` module docs).
use std::collections::BTreeMap;

use crypto_campaign::accounting::CampaignLedger;
use crypto_campaign::approval::{
    AllocationCandidate, AllocationVerdict, ApprovalError, IncreaseContext, MarginBook,
    RiskApproval, allocate, approve_risk_increase,
};
use crypto_campaign::feasibility::MarginClaim;
use crypto_campaign::reservation::{CampaignBudget, LegReservation, PyramidLeg};
use crypto_domain::campaign::{CampaignPin, LayerKind};
use crypto_domain::capital::{CapitalGrant, CapitalGrantFields, FeasibilityChecks};
use crypto_domain::ids::{Digest32, ReservationId, Revision};
use crypto_domain::num::Money;
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{OrderIntent, OrderIntentBody};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::transition::DurableTransitionKind as K;

use crypto_scenario::bundle::readiness::Judgment;

use super::{ApprovedEntry, EntryCandidate, campaign_error};
use crate::kernel::campaign::StepCampaign;
use crate::kernel::campaign::siblings::{
    JointLeg, is_side_joint_admissible, read_inventory_legs, read_working_leg,
};
use crate::kernel::commitment::{self, GrantedMarginBook, GrantedMarginSource, MarginRefusal};
use crate::kernel::level_ban::{SideClaim, SideClaims};
use crate::kernel::payload::CapitalPayload;
use crate::kernel::state::{CampaignState, CampaignStepFacts, DecisionState, ManagementMemory};
use crate::kernel::{KernelConfig, KernelError, StepWork};

/// Joint same-symbol liquidation line of `allocate`: held inventory + every working leg that can
/// still fill (D-86 ⑤, `siblings::read_working_leg`; an unreadable one refuses the side) +
/// admitted + candidate, at the outermost E (`siblings::is_side_joint_admissible`: when the joint
/// spans two or more campaigns it must also be feasible at the highest granted L* of its legs; a
/// single campaign keeps the v63 check, some L ≥ 1 feasible).
fn build_joint_check<'c>(
    config: &'c KernelConfig,
    state: &DecisionState,
    by_hash: &'c BTreeMap<Digest32, &'c EntryCandidate>,
) -> impl Fn(&[&AllocationCandidate], &AllocationCandidate) -> bool + 'c {
    // Held inventory at its open cost basis with E_rt and the campaign's highest granted L*
    // (`siblings::read_inventory_legs`); an inventory that cannot be read (no basis, no
    // protection) refuses its side (v63 left it out of the line).
    let mut held: BTreeMap<(Symbol, Side), Option<Vec<JointLeg>>> = BTreeMap::new();
    for c in state.campaigns.values().filter(|c| c.inventory().0 > 0) {
        held.entry((c.symbol, c.side))
            .or_insert_with(|| read_inventory_legs(state, c.symbol, c.side).ok());
    }
    let working = read_side_working_legs(state);
    move |admitted: &[&AllocationCandidate], candidate: &AllocationCandidate| {
        let (symbol, side) = (candidate.request.symbol, candidate.request.side);
        let mut legs: Vec<JointLeg> = match working.get(&(symbol, side)) {
            Some(Some(legs)) => legs.clone(),
            Some(None) => return false,
            None => Vec::new(),
        };
        match held.get(&(symbol, side)) {
            Some(Some(inventory)) => legs.extend(inventory.iter().copied()),
            Some(None) => return false,
            None => {}
        }
        for other in admitted.iter().chain(std::iter::once(&candidate)) {
            if other.request.symbol == symbol && other.request.side == side {
                let Some(facts) = by_hash.get(&other.request.intent_hash) else {
                    return false;
                };
                legs.push(JointLeg {
                    campaign_id: other.request.campaign_id,
                    qty: other.qty,
                    cost: Money::notional(other.request.limit_px, other.qty),
                    emergency: other.request.emergency_px,
                    leverage: facts.leverage,
                });
            }
        }
        let Some(facts) = by_hash.get(&candidate.request.intent_hash) else {
            return false;
        };
        is_side_joint_admissible(config, symbol, side, &legs, (facts.terms.slip, facts.a_s))
    }
}

/// D-86 ⑤: the working legs that can still fill per `(symbol, side)`; `None` = a leg of that side
/// could not be read (the side's joint is refused).
fn read_side_working_legs(
    state: &DecisionState,
) -> BTreeMap<(Symbol, Side), Option<Vec<JointLeg>>> {
    let mut working: BTreeMap<(Symbol, Side), Option<Vec<JointLeg>>> = BTreeMap::new();
    for order in state.orders.values() {
        let slot = working
            .entry((order.symbol, order.order.side()))
            .or_insert_with(|| Some(Vec::new()));
        match read_working_leg(state, order) {
            Ok(Some(leg)) => {
                if let Some(legs) = slot {
                    legs.push(leg);
                }
            }
            Ok(None) => {}
            Err(_) => *slot = None,
        }
    }
    working
}

impl StepCampaign<'_> {
    /// One `allocate` over the step's candidates, then reservation + approval of the admitted
    /// (module docs).
    pub(crate) fn approve_entries(
        &mut self,
        state: &mut DecisionState,
        equity: Money,
        candidates: Vec<EntryCandidate>,
        work: &mut StepWork,
    ) -> Result<Vec<ApprovedEntry>, KernelError> {
        // All symbols share this capital book. An unknown original grant cannot release
        // capacity merely because its campaign's next candidate belongs to another symbol.
        let mut capital_refusal = None;
        for campaign in state
            .campaigns
            .values_mut()
            .filter(|c| c.is_open() || c.inventory().0 > 0)
        {
            commitment::refresh(campaign)?;
            capital_refusal = capital_refusal.or(commitment::refusal(campaign));
        }
        let mut eligible = Vec::new();
        // D-86: the NEW campaigns of this step per (symbol, side) that `allocate` admits and that
        // were approved, in admission order (v61 review #7c: a candidate losing allocation does
        // not claim); the ③ cap in money at this step's Equity_snapshot.
        let mut claimed: SideClaims = BTreeMap::new();
        let pending_risk_cap = match self.config.policies.entry.side_slot {
            Some(slot) => Some(
                crate::kernel::level_ban::compute_pending_risk_cap(
                    &slot,
                    equity,
                    self.config.policies.risk.r_fraction,
                )
                .map_err(campaign_error)?,
            ),
            None => None,
        };
        for candidate in candidates {
            let reason = if let Some(refusal) = capital_refusal {
                Some(refusal.code().to_owned())
            } else if let Some(reason) =
                self.assess_new_campaign(state, &candidate, &BTreeMap::new(), pending_risk_cap)
            {
                Some(reason.to_owned())
            } else if let Err(reason) = self.validate_exchange_candidate(&candidate) {
                Some(reason)
            } else if state
                .campaigns
                .get(&candidate.request.campaign_id)
                .is_some_and(|c| {
                    c.margin_sources
                        .as_ref()
                        .is_some_and(|book| book.sources.len() >= book.source_limit)
                })
            {
                Some(MarginRefusal::SourceBudget.code().to_owned())
            } else if state.has_terminal_source_pending(candidate.card.symbol) {
                Some(crate::kernel::takeover::PENDING_REASON.to_owned())
            } else if let Some(pin) = candidate.card.pin.package.as_ref() {
                let mut readiness = state.package_registry.assess_readiness(pin);
                readiness.inputs = state.package_registry.assess_increase_inputs(
                    pin,
                    candidate.card.symbol,
                    candidate.card.scenario_tf,
                    &state.capabilities,
                );
                readiness.refusal().map(str::to_owned).or_else(|| {
                    state
                        .campaigns
                        .get(&candidate.request.campaign_id)
                        .filter(|c| c.pin.package.as_ref() != Some(pin))
                        .map(|_| "PACKAGE_CAMPAIGN_PIN_DIFFERS".to_owned())
                })
            } else {
                Some("NO_PACKAGE_PIN".to_owned())
            };
            if let Some(reason) = reason {
                self.bump_drop("approval", &reason);
                self.record_leg_judgment(
                    candidate.ladder,
                    candidate.card.card_id,
                    Judgment::refused(reason),
                );
            } else {
                eligible.push(candidate);
            }
        }
        let candidates = eligible;
        if candidates.is_empty() {
            return Ok(Vec::new());
        }
        let by_hash: BTreeMap<Digest32, &EntryCandidate> = candidates
            .iter()
            .map(|c| (c.request.intent_hash, c))
            .collect();
        let allocation_input: Vec<AllocationCandidate> = candidates
            .iter()
            .map(|c| {
                AllocationCandidate::for_card(&c.card, c.request.clone(), c.sized.qty, c.claim)
                    .with_expected_r(c.expected_r_e8)
            })
            .collect();
        let committed: Vec<MarginClaim> = state
            .campaigns
            .values()
            .filter(|c| c.is_open() || c.inventory().0 > 0)
            .flat_map(|c| c.claims.iter().copied())
            .collect();
        let joint = build_joint_check(self.config, state, &by_hash);
        let book = MarginBook {
            equity_snapshot: equity,
            committed,
        };
        let allocation = allocate(allocation_input, book, &joint).map_err(campaign_error)?;
        let mut approved = Vec::new();
        for row in &allocation.rows {
            let Some(candidate) = by_hash.get(&row.candidate.request.intent_hash) else {
                continue;
            };
            match &row.verdict {
                AllocationVerdict::Denied(reason) => {
                    self.bump_drop("capacity", &format!("ALLOCATION:{reason:?}"));
                    self.record_leg_judgment(
                        candidate.ladder,
                        candidate.card.card_id,
                        Judgment::refused(format!("ALLOCATION:{reason:?}")),
                    );
                }
                AllocationVerdict::Admitted => {
                    if let Some(reason) =
                        self.assess_new_campaign(state, candidate, &claimed, pending_risk_cap)
                    {
                        self.bump_drop("approval", reason);
                        self.record_leg_judgment(
                            candidate.ladder,
                            candidate.card.card_id,
                            Judgment::refused(reason),
                        );
                        continue;
                    }
                    if let Some(entry) = self.reserve_and_approve(state, candidate, work)? {
                        claimed
                            .entry((candidate.card.symbol, candidate.card.side))
                            .or_default()
                            .entry(candidate.request.campaign_id)
                            .or_insert(SideClaim {
                                r0_plan: candidate.r0_plan,
                                zone: crate::kernel::level_ban::read_card_zone(&candidate.card),
                            });
                        approved.push(entry);
                    }
                }
            }
        }
        Ok(approved)
    }

    /// D-58 ② · D-86 (`crate::kernel::level_ban::assess_new_campaign`) for one candidate.
    fn assess_new_campaign(
        &self,
        state: &DecisionState,
        candidate: &EntryCandidate,
        claimed: &SideClaims,
        pending_risk_cap: Option<Money>,
    ) -> Option<&'static str> {
        crate::kernel::level_ban::assess_new_campaign(
            state,
            &self.config.policies.entry,
            crate::kernel::level_ban::NewCampaign {
                campaign_id: candidate.request.campaign_id,
                symbol: candidate.card.symbol,
                side: candidate.card.side,
                level_id: candidate.card.view_id.level_id,
                zone: crate::kernel::level_ban::read_card_zone(&candidate.card),
                r0_plan: Some(candidate.r0_plan),
            },
            claimed,
            pending_risk_cap,
        )
    }

    // Refuse an inconsistent producer before allocation or reservation. Do not round an
    // already sized/feasible candidate: that would change its original risk and fee proof.
    fn validate_exchange_candidate(&self, candidate: &EntryCandidate) -> Result<(), String> {
        let request = &candidate.request;
        let spec = self
            .config
            .specs
            .get(&request.symbol)
            .ok_or("EXCHANGE_SPEC:MISSING")?;
        if spec.symbol != request.symbol || spec.venue != self.config.venue {
            return Err("EXCHANGE_SPEC:IDENTITY".into());
        }
        if request.limit_px.0 <= 0 || request.limit_px.0.rem_euclid(spec.tick.0) != 0 {
            return Err("EXCHANGE_SPEC:LIMIT_TICK".into());
        }
        let qty = spec
            .floor_qty(candidate.sized.qty, request.limit_px)
            .map_err(|error| format!("EXCHANGE_SPEC:{error}"))?;
        if qty != candidate.sized.qty {
            return Err("EXCHANGE_SPEC:QTY_STEP".into());
        }
        Ok(())
    }

    /// The campaign budget with the candidate's stage reserved: `(budget, reservation id)`, or a
    /// drop.
    fn reserve_leg(
        &mut self,
        state: &DecisionState,
        candidate: &EntryCandidate,
    ) -> Result<Option<(CampaignBudget, ReservationId)>, KernelError> {
        let request = &candidate.request;
        let campaign_id = request.campaign_id;
        let mut budget = match state.campaigns.get(&campaign_id) {
            Some(campaign) => campaign.budget.clone(),
            None => {
                let mut budget = CampaignBudget::open(
                    campaign_id,
                    candidate.r0_plan,
                    &candidate.card.stages,
                    self.config.policies.reservation,
                )
                .map_err(campaign_error)?;
                // v61 review #2: the carry of this card's removed, never-filled campaign.
                if let Some(pending) = state.pending_carry.get(&candidate.card.card_id)
                    && pending.r0_plan == candidate.r0_plan
                    && candidate.kind == LayerKind::Build(EntryStage::Confirmation)
                {
                    budget
                        .seed_confirmation_carry(pending.carry)
                        .map_err(campaign_error)?;
                } else if (candidate.confirm_only_carry
                    || self.config.policies.entry.scout_budget_carry)
                    && candidate.kind == LayerKind::Build(EntryStage::Confirmation)
                    && !state.pending_carry.contains_key(&candidate.card.card_id)
                {
                    // D-73 · D-2 ⓐ: the SCOUT budget no SCOUT used (withheld from a
                    // counter-trend card, skipped by rank, not planned or never reserved), once.
                    let scout = candidate
                        .r0_plan
                        .mul_rate(
                            self.config
                                .policies
                                .reservation
                                .stage_share(EntryStage::Scout),
                            crypto_domain::num::Rounding::Floor,
                        )
                        .map_err(campaign_error)?;
                    if scout.0 > 0 {
                        budget
                            .seed_confirmation_carry(scout)
                            .map_err(campaign_error)?;
                    }
                }
                budget
            }
        };
        let reservation_id = ReservationId(
            state
                .campaigns
                .get(&campaign_id)
                .map_or(1, |c| c.next_reservation),
        );
        let leg = LegReservation {
            reservation_id,
            layer_id: request.layer_id,
            qty: candidate.sized.qty,
            u_px: candidate.sized.u_px,
            leg_cost: candidate.claim.expected_fees,
        };
        let reserved = match (candidate.kind, &candidate.pyramid) {
            (LayerKind::Build(stage), _) => {
                budget.reserve_stage_leg(stage, candidate.ladder, request, leg)
            }
            (LayerKind::Pyramid(_), Some(pyramid)) => budget
                .reserve_pyramid(
                    request,
                    &pyramid.facts,
                    PyramidLeg {
                        leg,
                        funding: pyramid.funding,
                        campaign_loss_after: pyramid.campaign_loss_after,
                    },
                )
                .map(|_| ()),
            (LayerKind::Pyramid(_), None) => {
                return Err(campaign_error(
                    "PYRAMID candidate without its reservation facts",
                ));
            }
        };
        match reserved {
            Ok(()) => Ok(Some((budget, reservation_id))),
            Err(error) => {
                self.bump_drop("capacity", &format!("RESERVE:{error:?}"));
                self.record_leg_judgment(
                    candidate.ladder,
                    candidate.card.card_id,
                    Judgment::refused(format!("RESERVE:{error:?}")),
                );
                Ok(None)
            }
        }
    }

    /// The grant at the current kill epoch and `approve_risk_increase` (or an approval drop).
    fn grant_and_approve(
        &mut self,
        state: &DecisionState,
        candidate: &EntryCandidate,
        budget: &CampaignBudget,
        reservation_id: ReservationId,
    ) -> Result<Option<RiskApproval>, KernelError> {
        let request = &candidate.request;
        let grant = CapitalGrant::try_from(CapitalGrantFields {
            campaign_id: request.campaign_id,
            layer_id: request.layer_id,
            qty: candidate.sized.qty,
            feasibility: FeasibilityChecks {
                margin: true,
                liquidation: true,
                liquidity: true,
                min_qty: true,
                min_notional: true,
                protection: true,
                cost_budget: true,
            },
            reservation_id,
            kill_epoch: state.authority.kill_epoch,
            intent_hash: request.intent_hash,
            expiry: candidate.grant_expiry,
        })?;
        let ctx = IncreaseContext {
            authority: &state.authority,
            protection: &state.debt,
            budget,
            spent: &state.spent,
            reconciled: true,
            sized_revision: Revision(0),
            current_revision: Revision(0),
            now: self.at,
        };
        match approve_risk_increase(request, &grant, &ctx) {
            Ok(approval) => Ok(Some(approval)),
            Err(ApprovalError::Refused(refusals)) => {
                let names: Vec<String> = refusals.iter().map(|r| format!("{r:?}")).collect();
                self.bump_drop("approval", &format!("APPROVAL:{}", names.join("+")));
                self.record_leg_judgment(
                    candidate.ladder,
                    candidate.card.card_id,
                    Judgment::refused(format!("APPROVAL:{}", names.join("+"))),
                );
                Ok(None)
            }
            Err(error) => Err(campaign_error(error)),
        }
    }

    /// Reserve the stage, grant and approve one admitted candidate (module docs).
    fn reserve_and_approve(
        &mut self,
        state: &mut DecisionState,
        candidate: &EntryCandidate,
        work: &mut StepWork,
    ) -> Result<Option<ApprovedEntry>, KernelError> {
        if state
            .campaigns
            .get(&candidate.request.campaign_id)
            .is_some_and(|c| {
                c.margin_sources
                    .as_ref()
                    .is_none_or(|book| book.sources.len() >= book.source_limit)
            })
        {
            let reason = MarginRefusal::SourceBudget.code();
            self.bump_drop("approval", reason);
            self.record_leg_judgment(
                candidate.ladder,
                candidate.card.card_id,
                Judgment::refused(reason),
            );
            return Ok(None);
        }
        if let Err(reason) = self.validate_candidate_binding(state, candidate) {
            self.bump_drop("approval", &reason);
            if candidate.ladder.index == 0 {
                self.record_input_judgment(candidate.card.card_id, Judgment::refused(reason));
            }
            return Ok(None);
        }
        let Some((budget, reservation_id)) = self.reserve_leg(state, candidate)? else {
            return Ok(None);
        };
        let Some(approval) = self.grant_and_approve(state, candidate, &budget, reservation_id)?
        else {
            return Ok(None);
        };
        self.record_leg_judgment(candidate.ladder, candidate.card.card_id, Judgment::Passed);
        let request = &candidate.request;
        let order = OrderIntent::seal(OrderIntentBody {
            recipe: Some(candidate.recipe.clone()),
            package: candidate.card.pin.package.clone(),
            campaign_id: request.campaign_id,
            layer_id: request.layer_id,
            symbol: request.symbol,
            side: request.side,
            qty: candidate.sized.qty,
            reduce_only: false,
            approval_id: Some(approval.approval_id()),
            limit_policy: Some(candidate.limit_policy),
            created_at: self.at,
        })?;
        work.push(
            K::CapitalReserved,
            self.at,
            &CapitalPayload {
                symbol: request.symbol,
                campaign_id: request.campaign_id,
                kind: candidate.kind,
                reservation_id,
                qty_e8: candidate.sized.qty.0,
                u_e8: candidate.sized.u_px.0,
                reason: "RESERVED".to_string(),
            },
        )?;
        let margin_source = GrantedMarginSource {
            reservation_id,
            layer_id: request.layer_id,
            approval_intent_hash: request.intent_hash,
            kind: candidate.kind,
            target_qty: candidate.sized.qty,
            limit_px: request.limit_px,
            emergency_px: request.emergency_px,
            u_px: candidate.sized.u_px,
            leverage: candidate.leverage,
            margin: candidate.claim.margin,
            expected_fees: candidate.claim.expected_fees,
        };
        self.install_campaign(state, candidate, budget, margin_source)?;
        Ok(Some(ApprovedEntry {
            margin_source,
            campaign_id: request.campaign_id,
            symbol: request.symbol,
            kind: candidate.kind,
            retest_zone: candidate.pyramid.as_ref().and_then(|p| p.retest_zone),
            layer_id: request.layer_id,
            reservation_id,
            u_px: candidate.sized.u_px,
            emergency_px: request.emergency_px,
            order,
            approval: approval.into_order_intent(),
        }))
    }

    fn install_campaign(
        &self,
        state: &mut DecisionState,
        candidate: &EntryCandidate,
        budget: CampaignBudget,
        margin_source: GrantedMarginSource,
    ) -> Result<(), KernelError> {
        let next_reservation = margin_source
            .reservation_id
            .0
            .checked_add(1)
            .ok_or_else(|| campaign_error("reservation cursor overflow"))?;
        let campaign_id = candidate.request.campaign_id;
        if let Some(campaign) = state.campaigns.get_mut(&campaign_id) {
            let sources = campaign
                .margin_sources
                .as_mut()
                .ok_or_else(|| campaign_error("original margin source missing after approval"))?;
            sources.register(margin_source)?;
            campaign.budget = budget;
            campaign.next_reservation = next_reservation;
            campaign.mgmt.leverage = campaign.mgmt.leverage.max(candidate.leverage);
            return commitment::refresh(campaign);
        }
        let card = &candidate.card;
        let policies = &self.config.policies;
        let pin = CampaignPin {
            entry_recipe: Some(candidate.recipe.clone()),
            package: card.pin.package.clone(),
            card_id: card.card_id,
            card_revision: card.revision,
            map_revision: card.pin.map_revision,
            recipe_versions: card.pin.recipe_versions.clone(),
            policy_version: "v3_initial".to_string(),
            config_hash: card.pin.config_hash,
            release_bundle_id: Digest32([0; 32]),
        };
        let mut margin_sources = GrantedMarginBook::new(policies.margin_source_limit)?;
        margin_sources.register(margin_source)?;
        let mut campaign = CampaignState {
            current_management_scenario_revision: card.revision,
            campaign_id,
            card_id: card.card_id,
            symbol: card.symbol,
            side: card.side,
            stf: card.scenario_tf,
            alignment: card.alignment,
            rank: card.rank,
            entry_view: card.view_id,
            pin,
            planned: card.stages.clone(),
            r0_plan: candidate.r0_plan,
            budget,
            ledger: CampaignLedger::open(campaign_id, card.side, policies.scenario.fees),
            geometry: candidate.geometry,
            target: candidate.target,
            runner_fraction: policies.scenario.runner_fraction,
            opened_at: None,
            protection: None,
            unprotected_since: None,
            protection_book: None,
            pending_stop: None,
            thesis: None,
            htf_latch: false,
            stages_filled: Default::default(),
            next_reservation,
            closed: None,
            step_facts: CampaignStepFacts::default(),
            claims: vec![candidate.claim],
            margin_sources: Some(margin_sources),
            stop_lines: Vec::new(),
            fill_unmanaged: false,
            closure_reported: false,
            mgmt: ManagementMemory {
                leverage: candidate.leverage,
                ..ManagementMemory::default()
            },
            card: card.clone(),
        };
        commitment::refresh(&mut campaign)?;
        // v61 review #2: a re-seeded carry is consumed with the new campaign.
        state.pending_carry.remove(&card.card_id);
        state.campaigns.insert(campaign_id, campaign);
        Ok(())
    }
}
