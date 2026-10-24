//! ⑩ working stage orders: posting an admitted increase, the per-step tick, the end of an order,
//! the re-arm acknowledgement (`super` module docs).
use crypto_campaign::feasibility::{
    IsolatedPosition, MaintenanceTerms, RepricedLeg, compute_liq_buffer,
    is_repriced_leg_feasible, resolve_outermost_emergency,
};
use crypto_campaign::reservation::ReleaseReason;
use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::{CampaignId, Digest32};
use crypto_domain::num::{E8, Money, Px, Qty, floor_to_step, stop_outward};
use crypto_domain::scenario::{EntryStage, ScenarioLifecycle};
use crypto_domain::shadow::{OrderIntent, OrderState, ProtectionStateFields, ProtectionStatus};
use crypto_domain::symbol::Side;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_scenario::risk_geometry::{RoomVerdict, compute_a_buffer, entry_price_limit, room_gate};
use crypto_shadow::limit_policy::{
    CancelCause, LimitAction, LimitTick, QuoteBasis, SweepReplan, UpstreamCancel, WorkingOrder,
};

use super::{ApprovedEntryMeta, effect_error, read_fill_arms};
use crate::kernel::campaign::StepCampaign;
use crate::kernel::campaign::booking::build_protection_payload;
use crate::kernel::commitment::{self, CertifiedExecutionTerms, SweepCertification};
use crate::kernel::payload::{CapitalPayload, OrderClosedPayload, OrderPayload};
use crate::kernel::state::{DecisionState, StageOrder};
use crate::kernel::symbol::SymbolLane;
use crate::kernel::{KernelError, StepWork};

impl StepCampaign<'_> {
    pub(super) fn apply_rearm(
        &mut self,
        state: &mut DecisionState,
        campaign_id: CampaignId,
        qty: Qty,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        state
            .debt
            .record_protection_ack(campaign_id, qty, self.at)
            .map_err(effect_error)?;
        let Some(c) = state.campaigns.get_mut(&campaign_id) else {
            return Ok(());
        };
        let evicted = c
            .protection_book
            .as_ref()
            .is_some_and(|book| book.evicted_minutes() > 0);
        if let Some(protection) = c.protection
            && protection.status != ProtectionStatus::Protected
            && !evicted
        {
            let next = crypto_domain::shadow::ProtectionState::try_from(ProtectionStateFields {
                status: ProtectionStatus::Protected,
                ..*protection
            })?;
            work.push(
                K::ProtectionMoved,
                self.at,
                &build_protection_payload(c, &next),
            )?;
            c.record_protection_status(next.status, self.at);
            c.protection = Some(next);
        }
        Ok(())
    }

    pub(super) fn post_increase(
        &mut self,
        state: &mut DecisionState,
        lanes: &[SymbolLane<'_>],
        order: OrderIntent,
        kill_epoch: u64,
        meta: &ApprovedEntryMeta,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        if let Err(reason) = self.validate_increase_binding(state, lanes, &order, meta) {
            self.bump_drop("effect", &reason);
            if let Some(c) = state.campaigns.get(&meta.campaign_id) {
                self.record_approval_judgment(
                    c.card_id,
                    crypto_scenario::bundle::readiness::Judgment::refused(reason.clone()),
                );
            }
            return self.release_reservation(state, meta, ReleaseReason::Cancelled, &reason, work);
        }
        let working = WorkingOrder::open(
            order.clone(),
            kill_epoch,
            meta.emergency_px,
            meta.emergency_px,
        )
        .map_err(effect_error)?;
        let lane = lanes.iter().find(|lane| lane.symbol() == meta.symbol);
        let book = lane.and_then(|lane| lane.read_market(self.at).book);
        let last = lanes
            .iter()
            .find(|lane| lane.symbol() == meta.symbol)
            .and_then(|lane| lane.feed.m1.bars.last())
            .map_or(meta.emergency_px, |bar| bar.bar.close);
        let arms = read_fill_arms(lanes, meta.symbol, self.at)?;
        let authority = state.authority.clone();
        let venue_tick = self
            .config
            .specs
            .get(&meta.symbol)
            .ok_or_else(|| effect_error("no instrument spec"))?
            .tick;
        let tick = LimitTick {
            now: self.at,
            tick: venue_tick,
            quote: book.map_or(QuoteBasis::LastTrade(last), QuoteBasis::Book),
            authority: &authority,
            mark_extreme: None,
            sweep_extreme: None,
            cancel: None,
            fill_arms: &arms,
        };
        let step = working
            .evaluate_tick(&tick, |_| None, &self.config.policies.fill)
            .map_err(effect_error)?;
        let body = &order.body;
        let payload = OrderPayload {
            recipe: body.recipe.clone(),
            package: body.package.clone(),
            symbol: meta.symbol,
            campaign_id: meta.campaign_id,
            card_id: state.campaigns.get(&meta.campaign_id).map(|c| c.card_id),
            intent_hash: order.intent_hash.to_hex(),
            side: body.side,
            stage: match meta.kind {
                LayerKind::Build(stage) => Some(stage),
                LayerKind::Pyramid(_) => None,
            },
            layer_kind: Some(meta.kind),
            reduce_only: false,
            qty_e8: body.qty.0,
            limit_e8: step.order.resting_px().map(|px| px.0),
            emergency_e8: meta.emergency_px.0,
            time_box_end_us: body.limit_policy.map(|p| p.time_box_end.0),
            kill_epoch,
        };
        work.push(K::OrderIntent, self.at, &payload)?;
        work.push(K::ShadowOrderCreated, self.at, &payload)?;
        if let Some(lane) = lane {
            crate::kernel::market::record_order_inputs(
                work,
                self.at,
                order.intent_hash,
                "POST",
                &lane.market_evidence(self.at),
            )?;
        }
        state.orders.insert(
            order.intent_hash,
            StageOrder {
                margin_source: Some(meta.margin_source),
                terminal_source_id: None,
                order: step.order,
                approval_intent_hash: meta.approval_intent_hash,
                consumed_fills: 0,
                campaign_id: meta.campaign_id,
                symbol: meta.symbol,
                kind: meta.kind,
                retest_zone: meta.retest_zone,
                layer_id: meta.layer_id,
                reservation_id: meta.reservation_id,
                u_px: meta.u_px,
                sweep_extreme: meta.emergency_px,
                pending_cancel: false,
                posted_at: self.at,
            },
        );
        Ok(())
    }

    pub(super) fn release_reservation(
        &mut self,
        state: &mut DecisionState,
        meta: &ApprovedEntryMeta,
        reason: ReleaseReason,
        label: &str,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        if let Some(c) = state.campaigns.get_mut(&meta.campaign_id)
            && c.budget.release(meta.reservation_id, reason).is_ok()
        {
            crate::kernel::commitment::refresh(c)?;
            work.push(
                K::CapitalReleased,
                self.at,
                &CapitalPayload {
                    symbol: meta.symbol,
                    campaign_id: meta.campaign_id,
                    kind: meta.kind,
                    reservation_id: meta.reservation_id,
                    qty_e8: 0,
                    u_e8: meta.u_px.0,
                    reason: label.to_string(),
                },
            )?;
            if c.opened_at.is_none()
                && c.inventory().0 == 0
                && !state.protection_takeovers.contains_key(&meta.campaign_id)
                && !state
                    .orders
                    .values()
                    .any(|o| o.campaign_id == meta.campaign_id)
            {
                let cap = usize::try_from(self.config.policies.entry.pending_carry_cap)
                    .unwrap_or(usize::MAX);
                state.remove_unfilled_campaign(meta.campaign_id, self.at, cap);
            }
        }
        Ok(())
    }

    /// One tick per working order not posted in this step, then terminal orders leave (module
    /// docs).
    pub(crate) fn apply_order_ticks(
        &mut self,
        state: &mut DecisionState,
        lanes: &[SymbolLane<'_>],
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        let keys: Vec<Digest32> = state.orders.keys().copied().collect();
        let authority = state.authority.clone();
        // A control-only cut (`position_resume` `apply_control_inputs`) passes no lanes: it has no
        // card book and no market. It settles only an exit cancel and a kill there; any other order
        // keeps resting until the next market step. Before, the missing card read as an elapsed TTL
        // and a re-pegged order was re-quoted at its emergency price (2026-10-19 pre-build review).
        let control_cut = lanes.is_empty();
        // D-86 ⑥: after a campaign of a side filled, every working leg of the side is re-certified
        // on the joint liquidation line (inventory + every leg that can still fill, outermost E,
        // highest granted L*), newest sibling first (`siblings::select_sibling_cancels`); a
        // selected leg is cancelled below (`StageRecheckFailed`, `fill:SIBLING_LIQ_INFEASIBLE`).
        // Selected before the other cancels of this pass, so a leg another cause ends here still
        // counts in the joint (conservative). Not applied under a kill (the kill cancels every leg).
        // The stress slip is the range of the symbol's last 1m bar, the bar this tick reads
        // (`siblings::compute_bar_slip`); no bar → the leg is selected (fail-closed). A control-only
        // cut (no lanes) cancels nothing here.
        let sibling = if control_cut {
            std::collections::BTreeSet::new()
        } else {
            crate::kernel::campaign::siblings::select_sibling_cancels(
                state,
                self.config,
                |symbol| {
                    let bar = lanes
                        .iter()
                        .find(|lane| lane.symbol() == symbol)?
                        .feed
                        .m1
                        .bars
                        .last()?;
                    crate::kernel::campaign::siblings::compute_bar_slip(
                        self.config,
                        symbol,
                        bar.bar.high,
                        bar.bar.low,
                    )
                },
            )
        };
        for key in keys {
            let Some(order) = state.orders.get(&key).cloned() else {
                continue;
            };
            if control_cut
                && !order.pending_cancel
                && order.order.kill_epoch() == authority.kill_epoch
                && authority.mode.allows_new_risk()
            {
                continue;
            }
            if state.funding_holds.contains_key(&order.campaign_id) {
                self.bump_drop("fill", crate::kernel::takeover::PENDING_REASON);
                continue;
            }
            let lane = lanes.iter().find(|lane| lane.symbol() == order.symbol);
            if state.has_terminal_source_pending(order.symbol)
                && !order.pending_cancel
                && !order.order.is_terminal()
            {
                continue;
            }
            let mut next = order.clone();
            if order.posted_at < self.at && !order.order.is_terminal() {
                let arms = read_fill_arms(lanes, order.symbol, self.at)?;
                let cancel = self.read_upstream_cancel(state, lane, &order);
                let last = lane
                    .and_then(|l| l.feed.m1.bars.last())
                    .map_or(order.order.emergency_px(), |bar| bar.bar.close);
                let mark_extreme = lane
                    .and_then(|l| l.feed.m1.bars.last())
                    .map(|bar| match order.order.side() {
                        Side::Long => bar.bar.low,
                        Side::Short => bar.bar.high,
                    });
                let venue_tick = self
                    .config
                    .specs
                    .get(&order.symbol)
                    .ok_or_else(|| effect_error("no instrument spec"))?
                    .tick;
                let quote = lane
                    .and_then(|lane| lane.read_market(self.at).book)
                    .map_or(QuoteBasis::LastTrade(last), QuoteBasis::Book);
                // v61 review #7a: under a kill (latched or a new epoch) the shadow tick cancels the
                // order; no re-gate and no resize certificate is written first.
                let killed = order.order.kill_epoch() != authority.kill_epoch
                    || !authority.mode.allows_new_risk();
                let cancel = match cancel {
                    Some(cause) => Some(cause),
                    None if killed => None,
                    None if sibling.contains(&key) => {
                        self.bump_drop("fill", crate::kernel::level_ban::SIBLING_LIQ_INFEASIBLE);
                        Some(UpstreamCancel::StageRecheckFailed)
                    }
                    None => self.assess_touch_regate(state, lane, &order, quote, venue_tick),
                };
                // D-57 ② (lead decision 2026-10-13): risk fixed at E — the re-pegged touch order
                // is resized before it rests at the new price.
                let (order, cancel) = match cancel {
                    Some(cause) => (order, Some(cause)),
                    None if killed => (order, None),
                    None => match self.resize_touch_order(state, lane, &order, quote, venue_tick)? {
                        Ok(Some(resized)) => {
                            next = resized.clone();
                            (resized, None)
                        }
                        Ok(None) => (order, None),
                        Err(cause) => (order, Some(cause)),
                    },
                };
                let tick = LimitTick {
                    now: self.at,
                    tick: venue_tick,
                    quote,
                    authority: &authority,
                    mark_extreme,
                    sweep_extreme: Some(order.sweep_extreme),
                    cancel,
                    fill_arms: &arms,
                };
                let mut replanned_terms: Option<CertifiedExecutionTerms> = None;
                let step = order
                    .order
                    .evaluate_tick(
                        &tick,
                        |sweep| {
                            let (replan, terms) =
                                self.compute_sweep_replan(state, lane, &order, (sweep, quote))?;
                            replanned_terms = Some(terms);
                            Some(replan)
                        },
                        &self.config.policies.fill,
                    )
                    .map_err(effect_error)?;
                match step.action {
                    LimitAction::Expire
                        if order.kind == LayerKind::Build(EntryStage::Scout)
                            && self.config.policies.entry.scout_budget_carry =>
                    {
                        // D-2 ⓐ (2026-10-14 pre-shadow review): a SCOUT leg whose time box ran
                        // out carries its unfilled share to CONFIRMATION, as a TRIGGERED cancel
                        // does (D-57 ①). Before, the share was dropped.
                        self.bump_drop("fill", "ORDER_EXPIRE:SCOUT_CARRY");
                        if let Some(campaign) = state.campaigns.get_mut(&order.campaign_id) {
                            campaign.budget.mark_scout_carry(order.reservation_id);
                        }
                    }
                    LimitAction::Cancel(cause) => {
                        self.bump_drop("fill", &format!("ORDER_CANCEL:{cause:?}"));
                        if cause == CancelCause::Upstream(UpstreamCancel::Triggered)
                            && self.config.policies.entry.scout_budget_carry
                            && let Some(campaign) = state.campaigns.get_mut(&order.campaign_id)
                        {
                            // D-57 ①: TRIGGERED cancelled this SCOUT leg; the unfilled remainder
                            // of its share carries to CONFIRMATION at its release.
                            campaign.budget.mark_scout_carry(order.reservation_id);
                        }
                    }
                    LimitAction::ReplaceOnSweep { .. } => {
                        let terms = replanned_terms
                            .ok_or_else(|| effect_error("native T97 terms missing"))?;
                        let campaign = state
                            .campaigns
                            .get_mut(&order.campaign_id)
                            .ok_or_else(|| effect_error("native T97 campaign missing"))?;
                        commitment::record_sweep_terms(
                            campaign,
                            &order,
                            &step,
                            terms,
                            self.config,
                        )?;
                        next.u_px = terms.u_px;
                        next.sweep_extreme = order.sweep_extreme;
                        self.bump_drop("fill", "ORDER_SWEEP_REPLAN");
                    }
                    _ => {}
                }
                if matches!(
                    step.action,
                    LimitAction::Post { .. }
                        | LimitAction::Requote { .. }
                        | LimitAction::ReplaceOnSweep { .. }
                ) && let Some(lane) = lane
                {
                    crate::kernel::market::record_order_inputs(
                        work,
                        self.at,
                        key,
                        "REQUOTE",
                        &lane.market_evidence(self.at),
                    )?;
                }
                next.order = step.order;
            }
            if next.order.is_terminal() {
                self.finalize_order(state, &next, work)?;
            } else {
                state.orders.insert(key, next);
            }
        }
        Ok(())
    }

    /// T97 cancel/replace after a deeper sweep (`super` module docs): `E' = min(I, sweep) −
    /// max(m·A_pin, tick)` (long; short mirrored) aligned outward, the room gate re-run at the
    /// resting price on the card's `T1_near` with `E'`, and `q' = floor_step(q·u / u')` (never
    /// more than the approved quantity). A touch-pegged order is replanned at the touch it is
    /// about to rest at (`read_touch_px`), not at its previous resting price (v61 review #6).
    /// `None` = the gate refused (the order is cancelled).
    fn compute_sweep_replan(
        &self,
        state: &DecisionState,
        lane: Option<&SymbolLane<'_>>,
        order: &StageOrder,
        (sweep, quote): (Px, QuoteBasis<'_>),
    ) -> Option<(SweepReplan, CertifiedExecutionTerms)> {
        let lane = lane?;
        let c = state.campaigns.get(&order.campaign_id)?;
        if !commitment::may_replan(c, order) {
            return None;
        }
        let book = lane.book().read_card(c.card_id).ok()??;
        let terms = self.compute_terms(lane, book.card).ok()??;
        let policies = &self.config.policies;
        let spec = self.config.specs.get(&order.symbol)?;
        let tick = spec.tick;
        let buffer = compute_a_buffer(policies.scenario.emergency_m, c.geometry.a_f64)
            .ok()?
            .max(tick);
        let side = c.side;
        let raw = match side {
            Side::Long => {
                let thesis = c.geometry.lo.0.checked_sub(c.geometry.eps.0)?;
                Px(thesis.min(sweep.0).checked_sub(buffer.0)?)
            }
            Side::Short => {
                let thesis = c.geometry.hi.0.checked_add(c.geometry.eps.0)?;
                Px(thesis.max(sweep.0).checked_add(buffer.0)?)
            }
        };
        let emergency = stop_outward(raw, tick, side).ok()?;
        let resting = match order.order.read_touch_px(quote, tick).ok()? {
            Some(touch) => touch,
            None => order.order.resting_px()?,
        };
        let t1 = book.gate.t1_near;
        // D-88: the card's one stage threshold (`package_gate_thresholds`), as at creation and
        // every stage re-gate.
        let thresholds = self.compute_stage_thresholds(state, book.card).ok()?;
        let reading = room_gate(side, resting, emergency, t1, &terms, thresholds).ok()?;
        if reading.verdict != RoomVerdict::Pass || reading.u.0 <= 0 {
            return None;
        }
        let scale = i128::from(E8);
        let u_px = Px(i64::try_from((reading.u.0 + scale - 1) / scale).ok()?);
        let risk = Money::notional(order.u_px, order.order.target());
        let units = i64::try_from(risk.0.div_euclid(i128::from(u_px.0))).ok()?;
        let qty = floor_to_step(Qty(units), spec.step)
            .ok()?
            .min(order.order.target());
        if qty.0 <= 0 {
            return None;
        }
        let room_limit_px =
            entry_price_limit(side, t1, emergency, &terms, thresholds, tick).ok()?;
        let replan = SweepReplan {
            emergency_px: emergency,
            qty,
            room_limit_px,
        };
        let (joint_position, joint_emergency) = self.read_sweep_joint(state, order, &replan)?;
        let liquidation_buffer =
            compute_liq_buffer(&policies.risk, terms.slip, c.geometry.a_f64).ok()?;
        // D-86: a joint spanning sibling campaigns must also be feasible at its highest granted
        // L*, as at approval (the certificate below re-checks it at this leg's original L*).
        let side_leverage = crate::kernel::campaign::siblings::read_side_joint_leverage(
            state,
            order.symbol,
            side,
        )
        .ok()?;
        if let Some(leverage) = side_leverage
            && !crypto_campaign::feasibility::liq_feasible(
                &joint_position,
                leverage,
                &MaintenanceTerms::from(spec),
                joint_emergency,
                liquidation_buffer,
            )
            .unwrap_or(false)
        {
            return None;
        }
        let certificate = commitment::assess_sweep_terms(
            c,
            order,
            SweepCertification {
                replan,
                u_px,
                sweep_basis: sweep,
                at: self.at,
                joint_position,
                joint_emergency,
                liquidation_buffer,
            },
            self.config,
        )
        .ok()?;
        Some((replan, certificate))
    }

    /// The same symbol's actual open cost bases and still-working reservation quantities.
    /// This reads existing owners at this cut; no new grant, leverage choice or aggregate history.
    fn read_sweep_joint(
        &self,
        state: &DecisionState,
        order: &StageOrder,
        replan: &SweepReplan,
    ) -> Option<(IsolatedPosition, Px)> {
        let mut qty = Qty(0);
        let mut cost = Money(0);
        let mut lines = vec![replan.emergency_px];
        for c in state
            .campaigns
            .values()
            .filter(|c| c.symbol == order.symbol && c.side == order.order.side())
        {
            if c.inventory().0 > 0 {
                qty = qty.checked_add(c.inventory()).ok()?;
                cost = cost.checked_add(c.ledger.open_basis().ok()?).ok()?;
                lines.push(c.protection?.realtime_stop.px);
            }
            for reservation in c.budget.open_reservations() {
                let book = c.margin_sources.as_ref()?;
                let source = book.sources.get(&reservation.reservation_id)?;
                let current = book.current_terms(source);
                let (pending, emergency) = if c.campaign_id == order.campaign_id
                    && reservation.reservation_id == order.reservation_id
                {
                    (replan.qty, replan.emergency_px)
                } else {
                    (
                        current
                            .target_qty
                            .checked_sub(reservation.filled_qty)
                            .ok()?,
                        current.emergency_px,
                    )
                };
                if pending.0 > 0 {
                    qty = qty.checked_add(pending).ok()?;
                    cost = cost
                        .checked_add(Money::notional(source.limit_px, pending))
                        .ok()?;
                    lines.push(emergency);
                }
            }
        }
        Some((
            IsolatedPosition {
                side: order.order.side(),
                qty,
                cost,
            },
            resolve_outermost_emergency(order.order.side(), &lines)?,
        ))
    }

    /// D-57 ②: a `touch_peg` order re-runs the stage room gate (package floor included,
    /// `compute_stage_thresholds`) at the touch it is about to peg to, and before the thesis line
    /// as at the post (`crypto_scenario::intent`); a failure cancels the stage
    /// (`StageRecheckFailed`, counted `STAGE_SKIPPED:TOUCH_ROOM_GATE`). An input that cannot be
    /// read (book, card, terms, package) fails the gate too: an increase order never rests on an
    /// unchecked price. A zone-capped order or a PYRAMID layer is not re-gated here.
    fn assess_touch_regate(
        &mut self,
        state: &DecisionState,
        lane: Option<&SymbolLane<'_>>,
        order: &StageOrder,
        quote: QuoteBasis<'_>,
        venue_tick: Px,
    ) -> Option<UpstreamCancel> {
        if !order.order.limit_policy().touch_peg || order.order.booked().0 > 0 {
            // v61 review #4: a partly filled order keeps the price its gate passed at.
            return None;
        }
        let passes = self.is_touch_gate_passed(state, lane, order, quote, venue_tick);
        if passes {
            return None;
        }
        self.bump_drop("economics", "STAGE_SKIPPED:TOUCH_ROOM_GATE");
        Some(UpstreamCancel::StageRecheckFailed)
    }

    fn is_touch_gate_passed(
        &self,
        state: &DecisionState,
        lane: Option<&SymbolLane<'_>>,
        order: &StageOrder,
        quote: QuoteBasis<'_>,
        venue_tick: Px,
    ) -> bool {
        let Ok(Some(px)) = order.order.read_touch_px(quote, venue_tick) else {
            return false;
        };
        let (Some(lane), Some(campaign)) = (lane, state.campaigns.get(&order.campaign_id)) else {
            return false;
        };
        let Ok(Some(book)) = lane.book().read_card(campaign.card_id) else {
            return false;
        };
        let card = book.card;
        let (Ok(Some(terms)), Ok(thresholds)) = (
            self.compute_terms(lane, card),
            self.compute_stage_thresholds(state, card),
        ) else {
            return false;
        };
        let before_thesis = match card.side {
            Side::Long => px > card.thesis_px,
            Side::Short => px < card.thesis_px,
        };
        before_thesis
            && room_gate(
                card.side,
                px,
                order.order.emergency_px(),
                book.gate.t1_near,
                &terms,
                thresholds,
            )
            .is_ok_and(|reading| reading.verdict == RoomVerdict::Pass)
    }

    /// D-57 ② re-peg sizing of a touch-pegged stage order (lead decision 2026-10-13, total risk
    /// fixed at the invalidation line): at the touch it is about to rest at, `q_new =
    /// floor_step(approved / u(P_touch))`, never above the granted quantity (E-6)
    /// (`crypto_campaign::sizing::size_touch_repeg`); a changed `(q, u)` is a quantity-only replace
    /// on the same reservation, certified at the original L* (`commitment::certify_touch_resize`),
    /// so its fills book `R_filled` at the new `u` and the loss at E of a fill is at most the
    /// approved risk. Below the venue minimums → `STAGE_SKIPPED:TOUCH_SIZE_FLOOR`; a joint
    /// position that would liquidate before E with this leg at the touch →
    /// `STAGE_SKIPPED:TOUCH_LIQ`. Once the order has booked a fill its `u` is fixed (one `u` per
    /// layer): it stops re-pegging and rests at its price until the time box ends (v61 review
    /// #4); a partly filled order resting nowhere ends its remainder
    /// (`STAGE_SKIPPED:TOUCH_PARTIAL_UNRESTED`). An input that cannot be read or certified ends the
    /// stage too. `Ok(None)` = rest unchanged; `Err` = the stage's cancel.
    fn resize_touch_order(
        &mut self,
        state: &mut DecisionState,
        lane: Option<&SymbolLane<'_>>,
        order: &StageOrder,
        quote: QuoteBasis<'_>,
        venue_tick: Px,
    ) -> Result<Result<Option<StageOrder>, UpstreamCancel>, KernelError> {
        use crypto_campaign::sizing::{TouchRepeg, TouchRepegInput, size_touch_repeg};
        if !order.order.limit_policy().touch_peg {
            return Ok(Ok(None));
        }
        let skip = |this: &mut Self, reason: &str| {
            this.bump_drop("economics", reason);
            Ok(Err(UpstreamCancel::StageRecheckFailed))
        };
        let Ok(Some(px)) = order.order.read_touch_px(quote, venue_tick) else {
            if order.order.booked().0 > 0 {
                return skip(self, "STAGE_SKIPPED:TOUCH_PARTIAL_UNRESTED");
            }
            return skip(self, "STAGE_SKIPPED:TOUCH_INPUTS");
        };
        if order.order.booked().0 > 0 {
            // v61 review #4: the remainder rests at its price (`read_touch_px` returns it); one
            // that rests nowhere is cancelled rather than re-posted at a price with another `u`.
            return Ok(Ok(None));
        }
        let Some(source) = order.margin_source else {
            return skip(self, "STAGE_SKIPPED:TOUCH_INPUTS");
        };
        let (Some(lane), Some(campaign)) = (lane, state.campaigns.get(&order.campaign_id)) else {
            return skip(self, "STAGE_SKIPPED:TOUCH_INPUTS");
        };
        let Ok(Some(book)) = lane.book().read_card(campaign.card_id) else {
            return skip(self, "STAGE_SKIPPED:TOUCH_INPUTS");
        };
        let (Ok(Some(terms)), Some(spec)) = (
            self.compute_terms(lane, book.card),
            self.config.specs.get(&order.symbol),
        ) else {
            return skip(self, "STAGE_SKIPPED:TOUCH_INPUTS");
        };
        let repeg = size_touch_repeg(&TouchRepegInput {
            side: order.order.side(),
            limit_px: px,
            emergency_px: order.order.emergency_px(),
            terms,
            approved_risk: Money::notional(source.u_px, source.target_qty),
            cap_qty: source.target_qty,
            spec,
        });
        let (qty, u_px) = match repeg {
            Ok(TouchRepeg::Sized { qty, u_px }) => (qty, u_px),
            Ok(TouchRepeg::Skipped(_)) => return skip(self, "STAGE_SKIPPED:TOUCH_SIZE_FLOOR"),
            Err(_) => return skip(self, "STAGE_SKIPPED:TOUCH_INPUTS"),
        };
        if qty == order.order.target() && u_px == order.u_px {
            return Ok(Ok(None));
        }
        let Ok(resized) = order.order.resize_target(qty) else {
            return skip(self, "STAGE_SKIPPED:TOUCH_SIZE_FLOOR");
        };
        let replan = SweepReplan {
            emergency_px: order.order.emergency_px(),
            qty,
            room_limit_px: order.order.limit_policy().room_limit_px,
        };
        let a_pin = campaign.geometry.a_f64;
        let (Some((joint_position, joint_emergency)), Ok(liquidation_buffer)) = (
            self.read_sweep_joint(state, order, &replan),
            compute_liq_buffer(&self.config.policies.risk, terms.slip, a_pin),
        ) else {
            return skip(self, "STAGE_SKIPPED:TOUCH_INPUTS");
        };
        // v61 review #1: the certificate checks the joint at the grant's limit price; the order
        // will rest at the touch, so the joint is re-checked with this leg costed there, at the
        // original L* (the certificate's margin fields stay the grant's). D-86: a joint spanning
        // sibling campaigns is checked at its highest granted L*, as at approval.
        let Ok(side_leverage) = crate::kernel::campaign::siblings::read_side_joint_leverage(
            state,
            order.symbol,
            order.order.side(),
        ) else {
            return skip(self, "STAGE_SKIPPED:TOUCH_INPUTS");
        };
        let repriced = is_repriced_leg_feasible(
            &joint_position,
            RepricedLeg {
                qty,
                granted_px: source.limit_px,
                touch_px: px,
            },
            side_leverage.map_or(source.leverage, |l| l.max(source.leverage)),
            &MaintenanceTerms::from(spec),
            (joint_emergency, liquidation_buffer),
        );
        match repriced {
            Ok(true) => {}
            Ok(false) => return skip(self, "STAGE_SKIPPED:TOUCH_LIQ"),
            Err(_) => return skip(self, "STAGE_SKIPPED:TOUCH_INPUTS"),
        }
        let campaign = state
            .campaigns
            .get_mut(&order.campaign_id)
            .ok_or_else(|| effect_error("touch resize campaign missing"))?;
        let certified = commitment::certify_touch_resize(
            campaign,
            order,
            &resized,
            commitment::TouchCertification {
                u_px,
                at: self.at,
                joint_position,
                joint_emergency,
                liquidation_buffer,
            },
            self.config,
        );
        if certified.is_err() {
            return skip(self, "STAGE_SKIPPED:TOUCH_CERTIFY");
        }
        self.bump_drop("fill", "ORDER_TOUCH_RESIZE");
        let mut next = order.clone();
        next.order = resized;
        next.u_px = u_px;
        Ok(Ok(Some(next)))
    }

    fn read_upstream_cancel(
        &self,
        state: &DecisionState,
        lane: Option<&SymbolLane<'_>>,
        order: &StageOrder,
    ) -> Option<UpstreamCancel> {
        if state.has_funding_hold(order.symbol) {
            return Some(UpstreamCancel::StageRecheckFailed);
        }
        if order.pending_cancel {
            return Some(UpstreamCancel::Exit);
        }
        if crypto_shadow::effect_gate::has_opposite_inventory(
            state
                .campaigns
                .values()
                .map(|c| (c.symbol, c.side, c.inventory())),
            order.symbol,
            order.order.side(),
        ) {
            // SC-CORE 「위·아래 레벨 동시 ARMED」: the first fill occupied the symbol. Arbitration
            // admits both sides only while neither holds a position, so the other side's resting
            // increase leaves here. Left working, its fill would book opposite inventory and hold
            // the symbol (`takeover::record_opposite_holds`).
            return Some(UpstreamCancel::OppositeInventory);
        }
        if self.is_in_event_window() {
            // D-30: a window cancels the working increase orders (EXEC-00 취소 조건 `MacroWindow`).
            return Some(UpstreamCancel::MacroWindow);
        }
        let campaign = state.campaigns.get(&order.campaign_id)?;
        let pin = &order.order.intent().body.package;
        if pin != &campaign.pin.package
            || !pin.as_ref().is_some_and(|pin| {
                state.package_registry.can_increase(
                    pin,
                    order.symbol,
                    campaign.stf,
                    &state.capabilities,
                )
            })
        {
            return Some(UpstreamCancel::StageRecheckFailed);
        }
        if matches!(order.kind, LayerKind::Pyramid(_)) {
            // A PYRAMID layer lives by its own time box (EXEC-00 `exec.time_box` PYRAMID ① 3 ·
            // ② 1 sTF bars), not the entry card's TTL: the card may have left the book while the
            // campaign lives on.
            return None;
        }
        let card = lane.and_then(|l| l.book().read_card(campaign.card_id).ok().flatten());
        if card.as_ref().is_some_and(|ctx| {
            ctx.package_review
                .is_some_and(|review| !review.allows_entry(ctx.card, self.at))
        }) {
            return Some(UpstreamCancel::StageRecheckFailed);
        }
        match card {
            None => Some(UpstreamCancel::Ttl),
            Some(ctx)
                if order.kind == LayerKind::Build(EntryStage::Scout)
                    && ctx.card.lifecycle == ScenarioLifecycle::Triggered =>
            {
                Some(UpstreamCancel::Triggered)
            }
            Some(_) => None,
        }
    }

    fn finalize_order(
        &mut self,
        state: &mut DecisionState,
        order: &StageOrder,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        let booked = order.order.booked();
        let state_name = order.order.state();
        let reason = match (booked.0 > 0, state_name) {
            (true, _) | (_, OrderState::Filled) => ReleaseReason::Completed,
            (false, OrderState::Expired) => ReleaseReason::Expired,
            (false, _) if !state.authority.mode.allows_new_risk() => ReleaseReason::Killed,
            _ => ReleaseReason::Cancelled,
        };
        if let Some(c) = state.campaigns.get_mut(&order.campaign_id)
            && c.budget
                .released_reservation(order.reservation_id)
                .is_none()
        {
            c.budget
                .release(order.reservation_id, reason)
                .map_err(effect_error)?;
            crate::kernel::commitment::refresh(c)?;
        }
        let source_id = crate::kernel::terminal_source::archive_stage_order(
            state,
            order,
            self.at,
            crate::kernel::terminal_source::OrderRemoval::NativeTerminal,
            work,
        )?;
        state.orders.remove(&order.order.intent_hash());
        if state_name != OrderState::Filled {
            work.push(
                K::ShadowOrderCanceled,
                self.at,
                &OrderClosedPayload {
                    source_id,
                    symbol: order.symbol,
                    campaign_id: order.campaign_id,
                    intent_hash: order.order.intent_hash().to_hex(),
                    cause: if state
                        .campaigns
                        .get(&order.campaign_id)
                        .is_some_and(|campaign| {
                            order
                                .order
                                .intent()
                                .body
                                .package
                                .as_ref()
                                .is_some_and(|pin| {
                                    !state.package_registry.can_increase(
                                        pin,
                                        order.symbol,
                                        campaign.stf,
                                        &state.capabilities,
                                    )
                                })
                        }) {
                        format!("PACKAGE_INELIGIBLE:{state_name:?}:{reason:?}")
                    } else {
                        format!("{state_name:?}:{reason:?}")
                    },
                    booked_e8: booked.0,
                },
            )?;
        }
        let orphan = state
            .campaigns
            .get(&order.campaign_id)
            .is_some_and(|c| c.opened_at.is_none() && c.inventory().0 == 0)
            && !state.protection_takeovers.contains_key(&order.campaign_id)
            && !state
                .orders
                .values()
                .any(|o| o.campaign_id == order.campaign_id);
        if orphan {
            let cap =
                usize::try_from(self.config.policies.entry.pending_carry_cap).unwrap_or(usize::MAX);
            state.remove_unfilled_campaign(order.campaign_id, self.at, cap);
        }
        state.terminal_pending.remove(&order.order.intent_hash());
        Ok(())
    }
}
