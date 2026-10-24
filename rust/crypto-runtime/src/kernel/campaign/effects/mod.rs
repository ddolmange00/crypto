//! Step ⑩: the effect gate (`crypto_shadow::effect_gate`) over the step's management effects and
//! approved entries, then one tick per working stage order (`WorkingOrder::evaluate_tick`) (STRATEGY
//! §8 RISK-06; §9 EXEC-00 2 · 3 · EXEC-04; T19 T44 T68 T97 T99 T130).
//!
//! Request order: management effects in symbol rank × campaign order (cancels, exits, re-arms),
//! then the approved increases; the gate itself applies the EXIT inner order (cancel increases →
//! reduce-only exits → protection re-arm → increases).
//!
//! Decisions (canon silent):
//! - **Reduce intents**: a marketable exit and a resting TACTICAL are reduce-only `OrderIntent`s
//!   of layer 0 without a limit policy (the gate reads side, quantity and identity; the TACTICAL
//!   limit rests beside the intent); `created_at` = the barrier, so each decision is its own
//!   intent.
//! - A re-arm acknowledges the admitted coverage (`record_protection_ack`) and marks the
//!   protection PROTECTED (`ProtectionMoved` when the status changes).
//! - **Working order posting**: an admitted increase opens its `WorkingOrder` (sweep basis = its
//!   E; no sweep record precedes the post) and ticks at once (price posted at the barrier, fillable
//!   from the next bar); quote basis = the explicit PIT book when READY, else last trade.
//! - **Tick cancels**: the campaign's `CANCEL` → `Exit`; card no longer open in the book →
//!   `Ttl`; SCOUT while the card is TRIGGERED → `Triggered` (T68). A deeper sweep re-computes
//!   E·q and re-runs the gate (`orders::compute_sweep_replan`, SC-CORE 「논지선 I와 비상선 E」
//!   cancel/replace, T97); a refused gate cancels (`SweepGateFailed`). The working order's `u`
//!   follows the replan so the fill books the recomputed risk.
//! - A terminal order leaves the book: its reservation is released (`Completed` with a fill,
//!   else `Expired` / `Killed` / `Cancelled`) and `ShadowOrderCanceled` records the end.
use std::collections::{BTreeMap, BTreeSet};

use crypto_campaign::reservation::ReleaseReason;
use crypto_domain::campaign::LayerKind;
use crypto_domain::ids::{CampaignId, LayerId};
use crypto_domain::num::{Px, Qty};
use crypto_domain::shadow::{FillArm, OrderIntent, OrderIntentBody, StopLine};
use crypto_shadow::effect_gate::{
    AdmittedEffect, CampaignExposure, EffectContext, EffectOutcome, EffectRequest, effect_gate,
};

use super::StepCampaign;
use super::entry::ApprovedEntry;
use super::manage::ManageEffect;
use crate::kernel::state::{DecisionState, PendingExit, TacticalOrder};
use crate::kernel::symbol::SymbolLane;
use crate::kernel::{KernelError, StepWork};

mod orders;
mod readiness;

/// `E_rt` reference of a campaign without protection yet (working orders only, zero inventory):
/// no re-arm is requested for it (`push_manage_request`), so the gate never compares this line.
const NO_LINE: StopLine = StopLine {
    px: Px(0),
    version: 0,
};

fn effect_error(detail: impl ToString) -> KernelError {
    KernelError::Campaign(detail.to_string())
}

/// What a request stands for, by request index.
enum Plan {
    Cancel {
        source: String,
    },
    Exit {
        reason: Option<crypto_domain::campaign::ExitReason>,
    },
    Tactical {
        limit_px: Px,
    },
    Rearm,
    Increase(Box<ApprovedEntryMeta>),
}

struct ApprovedEntryMeta {
    margin_source: crate::kernel::commitment::GrantedMarginSource,
    approval_intent_hash: crypto_domain::ids::Digest32,
    campaign_id: CampaignId,
    symbol: crypto_domain::symbol::Symbol,
    kind: LayerKind,
    retest_zone: Option<crypto_domain::scenario::ZoneBand>,
    layer_id: LayerId,
    reservation_id: crypto_domain::ids::ReservationId,
    u_px: Px,
    emergency_px: Px,
}

/// Fill arms of `symbol`'s orders at `at` (`SymbolLane::fill_arms`; a symbol without a lane gets
/// the route's arms of a book-less symbol: trade-through and TOB).
fn read_fill_arms(
    lanes: &[crate::kernel::symbol::SymbolLane<'_>],
    symbol: crypto_domain::symbol::Symbol,
    at: crypto_domain::num::Ts,
) -> Result<BTreeSet<FillArm>, KernelError> {
    match lanes.iter().find(|lane| lane.symbol() == symbol) {
        Some(lane) => lane.fill_arms(at),
        None => Ok([FillArm::TradeThrough, FillArm::Tob].into_iter().collect()),
    }
}

impl StepCampaign<'_> {
    fn build_reduce_intent(
        &self,
        state: &DecisionState,
        campaign_id: CampaignId,
        qty: Qty,
    ) -> Result<Option<OrderIntent>, KernelError> {
        let Some(c) = state.campaigns.get(&campaign_id) else {
            return Ok(None);
        };
        let qty = qty.min(crate::kernel::takeover::reduce_limit(state, campaign_id));
        if qty.0 <= 0 {
            return Ok(None);
        }
        Ok(Some(OrderIntent::seal(OrderIntentBody {
            recipe: c.pin.entry_recipe.clone(),
            package: c.pin.package.clone(),
            campaign_id,
            layer_id: LayerId(0),
            symbol: c.symbol,
            side: c.side,
            qty,
            reduce_only: true,
            approval_id: None,
            limit_policy: None,
            created_at: self.at,
        })?))
    }

    /// The ⑩ requests of one management effect.
    fn push_manage_request(
        &self,
        state: &DecisionState,
        effect: ManageEffect,
        requests: &mut Vec<EffectRequest>,
        plans: &mut Vec<Plan>,
    ) -> Result<(), KernelError> {
        match effect {
            ManageEffect::CancelIncreases {
                campaign_id,
                source,
            } => {
                for order in state
                    .orders
                    .values()
                    .filter(|o| o.campaign_id == campaign_id)
                {
                    requests.push(EffectRequest::CancelIncrease {
                        campaign_id,
                        intent_hash: order.order.intent_hash(),
                    });
                    plans.push(Plan::Cancel {
                        source: source.clone(),
                    });
                }
            }
            ManageEffect::Exit {
                campaign_id,
                qty,
                reason,
            } => {
                if !state
                    .exits
                    .iter()
                    .any(|exit| exit.campaign_id == campaign_id)
                    && let Some(order) = self.build_reduce_intent(state, campaign_id, qty)?
                {
                    requests.push(EffectRequest::Reduce { order });
                    plans.push(Plan::Exit { reason });
                }
            }
            ManageEffect::Tactical {
                campaign_id,
                qty,
                limit_px,
            } => {
                let same = state
                    .tactical
                    .get(&campaign_id)
                    .is_some_and(|t| t.qty == qty && t.limit_px == limit_px);
                if !same && let Some(order) = self.build_reduce_intent(state, campaign_id, qty)? {
                    requests.push(EffectRequest::Reduce { order });
                    plans.push(Plan::Tactical { limit_px });
                }
            }
            ManageEffect::Rearm { campaign_id } => {
                if let Some(c) = state.campaigns.get(&campaign_id)
                    && let Some(protection) = c.protection
                {
                    requests.push(EffectRequest::ProtectionRearm {
                        campaign_id,
                        stop: protection.realtime_stop,
                        qty: c.inventory(),
                    });
                    plans.push(Plan::Rearm);
                }
            }
        }
        Ok(())
    }

    /// Requests of the step in the module order.
    fn build_requests(
        &self,
        state: &DecisionState,
        manage: Vec<ManageEffect>,
        approved: Vec<ApprovedEntry>,
    ) -> Result<(Vec<EffectRequest>, Vec<Plan>), KernelError> {
        let (mut requests, mut plans) = (Vec::new(), Vec::new());
        for effect in manage {
            self.push_manage_request(state, effect, &mut requests, &mut plans)?;
        }
        for entry in approved {
            plans.push(Plan::Increase(Box::new(ApprovedEntryMeta {
                margin_source: entry.margin_source,
                approval_intent_hash: entry.approval.intent_hash(),
                campaign_id: entry.campaign_id,
                symbol: entry.symbol,
                kind: entry.kind,
                retest_zone: entry.retest_zone,
                layer_id: entry.layer_id,
                reservation_id: entry.reservation_id,
                u_px: entry.u_px,
                emergency_px: entry.emergency_px,
            })));
            requests.push(EffectRequest::Increase {
                order: entry.order,
                approval: entry.approval,
            });
        }
        Ok((requests, plans))
    }

    /// ⑩ (module docs).
    pub(crate) fn apply_effects(
        &mut self,
        state: &mut DecisionState,
        lanes: &[SymbolLane<'_>],
        mut manage: Vec<ManageEffect>,
        approved: Vec<ApprovedEntry>,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        // Native effects have already changed actual inventory. Protection acknowledgement must
        // continue when a symbol's optional management is frozen by missing market inputs.
        for campaign in state.campaigns.values().filter(|c| c.inventory().0 > 0) {
            let campaign_id = campaign.campaign_id;
            if campaign.closed.is_some()
                || state.protection_takeovers.contains_key(&campaign_id)
                || state.opposite_holds.contains(&campaign.symbol)
                || campaign.step_facts.realtime_stop_filled
                || campaign.step_facts.unfilled_protection_breach
            {
                // v61 review #3: the residual of a profit-side `E_rt` fill closes as the stop fill
                // itself (TRAIL_STOP); every other mandatory residual exit stays EMERGENCY.
                let only_stop = campaign.step_facts.realtime_stop_filled
                    && campaign.closed.is_none()
                    && !state.protection_takeovers.contains_key(&campaign_id)
                    && !state.opposite_holds.contains(&campaign.symbol)
                    && !campaign.step_facts.unfilled_protection_breach;
                let reason = if only_stop {
                    crate::kernel::protection::read_stop_exit_reason(
                        campaign,
                        self.config.policies.scenario.trail_stop_reason,
                    )
                } else {
                    crypto_domain::campaign::ExitReason::Emergency
                };
                let exit = ManageEffect::Exit {
                    campaign_id,
                    qty: campaign.inventory(),
                    reason: Some(reason),
                };
                // Emergency precedence: an optional TACTICAL/partial exit must not consume the
                // gate's reduction share before the mandatory full residual exit.
                manage.retain(|effect| match effect {
                    ManageEffect::Tactical {
                        campaign_id: owner, ..
                    } => *owner != campaign_id,
                    ManageEffect::Exit {
                        campaign_id: owner, ..
                    } => *owner != campaign_id || *effect == exit,
                    _ => true,
                });
                if !manage.contains(&exit) {
                    manage.push(exit);
                }
                let cancels = manage.iter().any(|effect| {
                    matches!(effect, ManageEffect::CancelIncreases { campaign_id: owner, .. }
                        if *owner == campaign_id)
                });
                if !cancels {
                    manage.push(ManageEffect::CancelIncreases {
                        campaign_id,
                        source: "EXIT:MANDATORY_RESIDUAL".to_string(),
                    });
                }
            }
            if (state
                .debt
                .debt(campaign_id)
                .map_err(effect_error)?
                .is_some()
                || campaign.step_facts.realtime_stop_filled)
                && !manage.contains(&ManageEffect::Rearm { campaign_id })
            {
                manage.push(ManageEffect::Rearm { campaign_id });
            }
        }
        // Opposite inventories share one net-side intent. It replaces both per-campaign stops
        // and optional reductions; the shadow gate and fill consumer both clamp actual net.
        manage.retain(|effect| match effect {
            ManageEffect::Exit { campaign_id, .. } => {
                let c = &state.campaigns[campaign_id];
                !state.opposite_holds.contains(&c.symbol)
                    || crate::kernel::takeover::net_owner(state, c.symbol) == Some(*campaign_id)
            }
            ManageEffect::Tactical { campaign_id, .. } => !state
                .opposite_holds
                .contains(&state.campaigns[campaign_id].symbol),
            _ => true,
        });
        let (requests, plans) = self.build_requests(state, manage, approved)?;
        if requests.is_empty() {
            return Ok(());
        }
        let exposures: BTreeMap<CampaignId, CampaignExposure> = state
            .campaigns
            .values()
            .filter(|c| c.is_open() || c.inventory().0 > 0)
            .map(|c| {
                (
                    c.campaign_id,
                    CampaignExposure {
                        symbol: c.symbol,
                        side: c.side,
                        inventory: c.inventory(),
                        realtime_stop: c.protection.map_or(NO_LINE, |p| p.realtime_stop),
                    },
                )
            })
            .collect();
        let budgets = state
            .campaigns
            .iter()
            .map(|(id, c)| (*id, c.budget.clone()))
            .collect();
        let authority = state.authority.clone();
        let mut spent = state.spent.clone();
        let ctx = EffectContext {
            authority: &authority,
            budgets: &budgets,
            exposures: &exposures,
            now: self.at,
        };
        let verdicts = effect_gate(requests, &ctx, &mut spent);
        state.spent = spent;
        let mut plans: Vec<Option<Plan>> = plans.into_iter().map(Some).collect();
        for verdict in verdicts {
            let plan = plans[verdict.request_index].take();
            self.apply_verdict(state, lanes, plan, verdict.outcome, work)?;
        }
        Ok(())
    }

    /// An admitted reduce-only intent: a pending exit, or the campaign's resting TACTICAL.
    fn apply_admitted_reduce(
        &self,
        state: &mut DecisionState,
        order: OrderIntent,
        qty: Qty,
        plan: Plan,
    ) {
        let campaign_id = order.body.campaign_id;
        let symbol = order.body.symbol;
        match plan {
            Plan::Exit { reason } => {
                state.tactical.remove(&campaign_id);
                state.exits.push(PendingExit {
                    intent: order,
                    campaign_id,
                    symbol,
                    qty,
                    reason,
                });
            }
            Plan::Tactical { limit_px } => {
                state.tactical.insert(
                    campaign_id,
                    TacticalOrder {
                        intent: order,
                        campaign_id,
                        symbol,
                        limit_px,
                        qty,
                        posted_at: self.at,
                    },
                );
            }
            Plan::Cancel { .. } | Plan::Rearm | Plan::Increase(_) => {}
        }
    }

    fn apply_verdict(
        &mut self,
        state: &mut DecisionState,
        lanes: &[SymbolLane<'_>],
        plan: Option<Plan>,
        outcome: EffectOutcome,
        work: &mut StepWork,
    ) -> Result<(), KernelError> {
        let Some(plan) = plan else {
            return Ok(());
        };
        match (outcome, plan) {
            (EffectOutcome::Admitted(AdmittedEffect::CancelIncrease { intent_hash, .. }), plan) => {
                if let Some(order) = state.orders.get_mut(&intent_hash)
                    && !order.pending_cancel
                {
                    order.pending_cancel = true;
                    // `fill:ORDER_CANCEL:Upstream(Exit)` names every pending cancel; this counter
                    // keeps who asked for it (2026-10-21: block cancels read as "Exit").
                    if let Plan::Cancel { source } = &plan {
                        self.bump_drop("cancel", &format!("INCREASE:{source}"));
                    }
                }
                Ok(())
            }
            (EffectOutcome::Admitted(AdmittedEffect::Reduce { order, qty }), plan) => {
                if state.opposite_holds.contains(&order.body.symbol) {
                    work.push(
                        crypto_domain::transition::DurableTransitionKind::ProtectionNetExit,
                        self.at,
                        &crate::kernel::takeover::ProtectionNetExitPayload {
                            intent: order.clone(),
                            qty,
                        },
                    )?;
                }
                self.apply_admitted_reduce(state, order, qty, plan);
                Ok(())
            }
            (
                EffectOutcome::Admitted(AdmittedEffect::ProtectionRearm {
                    campaign_id, qty, ..
                }),
                _,
            ) => self.apply_rearm(state, campaign_id, qty, work),
            (
                EffectOutcome::Admitted(AdmittedEffect::Increase {
                    order, kill_epoch, ..
                }),
                Plan::Increase(meta),
            ) => self.post_increase(state, lanes, order, kill_epoch, &meta, work),
            (EffectOutcome::NoOp(reason), _) => {
                self.bump_drop("effect", &format!("NOOP:{reason:?}"));
                Ok(())
            }
            (EffectOutcome::Refused(refusal), Plan::Increase(meta)) => {
                self.bump_drop("effect", &format!("REFUSED:{refusal:?}"));
                if let Some(c) = state.campaigns.get(&meta.campaign_id) {
                    self.record_approval_judgment(
                        c.card_id,
                        crypto_scenario::bundle::readiness::Judgment::refused(format!(
                            "EFFECT_REFUSED:{refusal:?}"
                        )),
                    );
                }
                let reason = ReleaseReason::Cancelled;
                self.release_reservation(state, &meta, reason, "EFFECT_REFUSED", work)
            }
            (EffectOutcome::Refused(refusal), _) => {
                self.bump_drop("effect", &format!("REFUSED:{refusal:?}"));
                Ok(())
            }
            _ => Ok(()),
        }
    }
}
