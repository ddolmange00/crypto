//! Effect gate: the single boundary where a decision becomes a shadow effect (PLAN I31; STRATEGY §8
//! RISK-06 "검사와 소진이 한 효과 경계 … 위험 축소는 신규 엣지 적격성에 막히지 않지만 잔량·신원·전체
//! 포트폴리오 영향은 검사한다. kill은 신규 위험을 막으며 기존 보호와 필요한 정리를 가두지 않는다" · RISK-00
//! 5; §9 EXEC-04 EXIT 내부 순서 · D-27 one-way · D-31 taker 진입 0; ARCHITECTURE §1-3 row
//! `effect_gate` (runtime step ⑩) · §5-5; T19 T44 T99 T130). Pure. No IO.
//!
//! [`effect_gate`] takes the step's requests and applies them in the EXIT inner order — cancel
//! increases → reduce-only exits → protection re-arm → new increases — keeping the input order
//! within a class (the runtime passes symbol_rank × campaign order):
//! - **cancel** of a working increase: always admitted (risk-reducing);
//! - **reduce-only exit**: never needs a certificate and is never blocked by kill; its intent is
//!   effected once (T19: no second exit from a retried intent), its side must be the campaign's,
//!   and its quantity is clamped to the inventory left after earlier reduces in the batch — zero
//!   inventory is a no-op (T130: a close rule after the step-③ stop fill);
//! - **protection re-arm**: exempt from kill (risk-reducing) but never loosens: the line must be
//!   the one in force or its one-step no-retreat ratchet (`StopLine::ratchet`: long higher, short
//!   lower, version + 1 — CAS on the version); a looser line is refused
//!   ([`GateRefusal::StopRetreat`]), any other version is stale ([`GateRefusal::StaleStop`])
//!   (AGENTS §8, MGMT-05 "no-retreat는 모든 stop source의 공통 불변식"). The quantity is clamped
//!   to the inventory left; the admitted quantity is the coverage the runtime acknowledges
//!   (`ProtectionDebtBook::record_protection_ack`);
//! - **increase**: post-only only (D-31), refused for a campaign exiting in the same batch (T99,
//!   one decision) and against open opposite inventory of the symbol (D-27 one-way); then
//!   `ApprovedOrderIntent::admit` checks and spends the certificate in one step — kill epoch
//!   (T44), authority mode, expiry, order match, open reservation, spent intent (T19).
//!
//! Decisions (canon silent):
//! - Reduce-only order intents are recorded in the same [`SpentIntents`] set as economic
//!   increase intents (digests do not collide; recovery restores both from `ShadowOrderCreated`
//!   rows).
//! - A reduce-only intent's `side` is the side of the inventory it reduces.
//! - A no-op reduce is still recorded as effected (the decision happened; a retry must not exit a
//!   later inventory).
//! - Structural refusals (unknown budget, one-way, same-batch exit, not post-only) drop the
//!   certificate unspent: it is single-use and cannot be cloned; a new approval is needed.
use std::collections::{BTreeMap, BTreeSet};

use crypto_campaign::approval::{
    AdmittedIncrease, ApprovedOrderIntent, EffectRefusal, SpentIntents,
};
use crypto_campaign::reservation::CampaignBudget;
use crypto_domain::authority::AuthorityState;
use crypto_domain::ids::{CampaignId, Digest32};
use crypto_domain::num::{Qty, Ts};
use crypto_domain::shadow::{OrderIntent, StopLine};
use crypto_domain::symbol::{Side, Symbol};

/// One requested effect of the step.
#[derive(Debug)]
pub enum EffectRequest {
    CancelIncrease {
        campaign_id: CampaignId,
        intent_hash: Digest32,
    },
    Reduce {
        order: OrderIntent,
    },
    ProtectionRearm {
        campaign_id: CampaignId,
        stop: StopLine,
        qty: Qty,
    },
    Increase {
        order: OrderIntent,
        approval: ApprovedOrderIntent,
    },
}

impl EffectRequest {
    /// EXEC-04 EXIT inner order rank.
    fn class_rank(&self) -> u8 {
        match self {
            EffectRequest::CancelIncrease { .. } => 0,
            EffectRequest::Reduce { .. } => 1,
            EffectRequest::ProtectionRearm { .. } => 2,
            EffectRequest::Increase { .. } => 3,
        }
    }
}

/// Open inventory of a campaign.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CampaignExposure {
    pub symbol: Symbol,
    pub side: Side,
    pub inventory: Qty,
    /// `E_rt` line in force (the no-retreat / CAS reference of a re-arm).
    pub realtime_stop: StopLine,
}

/// Shared one-way predicate for admission and protection of already booked inventory.
pub fn has_opposite_inventory(
    mut inventory: impl Iterator<Item = (Symbol, Side, Qty)>,
    symbol: Symbol,
    side: Side,
) -> bool {
    inventory.any(|(s, direction, qty)| s == symbol && direction != side && qty.0 > 0)
}

/// A reduce must never cross zero or increase absolute symbol exposure, including recovery
/// states with opposite campaign inventories. No virtual offsetting or accounting transfer.
pub fn calculate_reduce_limit(
    inventory: impl Iterator<Item = (Symbol, Side, Qty)> + Clone,
    symbol: Symbol,
    side: Side,
    own: Qty,
) -> Qty {
    if !has_opposite_inventory(inventory.clone(), symbol, side) {
        return own;
    }
    let net: i128 = inventory
        .filter(|(s, _, _)| *s == symbol)
        .map(|(_, direction, qty)| {
            if direction == side {
                i128::from(qty.0)
            } else {
                -i128::from(qty.0)
            }
        })
        .sum();
    Qty(net.max(0).min(i128::from(own.0)) as i64)
}

/// State the gate reads.
#[derive(Debug, Clone, Copy)]
pub struct EffectContext<'a> {
    pub authority: &'a AuthorityState,
    /// Campaign budgets with their open reservations (for `admit`).
    pub budgets: &'a BTreeMap<CampaignId, CampaignBudget>,
    /// Inventory after step ③ (protection fills applied).
    pub exposures: &'a BTreeMap<CampaignId, CampaignExposure>,
    pub now: Ts,
}

/// An admitted effect.
#[derive(Debug, PartialEq, Eq)]
pub enum AdmittedEffect {
    CancelIncrease {
        campaign_id: CampaignId,
        intent_hash: Digest32,
    },
    Reduce {
        order: OrderIntent,
        /// Quantity clamped to the inventory left.
        qty: Qty,
    },
    ProtectionRearm {
        campaign_id: CampaignId,
        stop: StopLine,
        /// Coverage to acknowledge (clamped to the inventory left).
        qty: Qty,
    },
    Increase {
        order: OrderIntent,
        admitted: AdmittedIncrease,
        /// Kill epoch of the approval (the working order is cancelled when it changes).
        kill_epoch: u64,
    },
}

/// Why a request produced no effect without being refused.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum NoOpReason {
    /// Nothing left to reduce or protect (T130).
    NoInventory,
    /// The reduce-only intent was already effected (T19).
    AlreadyEffected,
}

/// Why a request was refused.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum GateRefusal {
    /// Certificate check (`ApprovedOrderIntent::admit`).
    Effect(EffectRefusal),
    /// A reduce request whose intent is not reduce-only.
    NotReduceOnly,
    /// An increase without a post-only limit policy (D-31 taker entry 0).
    NotPostOnly,
    UnknownCampaign,
    /// The order side is not the campaign's inventory side.
    SideMismatch,
    /// D-27: the symbol holds inventory in the opposite direction.
    OppositeInventory,
    /// EXEC-04 / T99: the campaign exits in this batch.
    ExitInSameStep,
    /// A re-arm looser than the line in force (no-retreat).
    StopRetreat {
        current: StopLine,
        proposed: StopLine,
    },
    /// A re-arm whose version is neither the line in force nor its next ratchet (CAS).
    StaleStop {
        current: StopLine,
        proposed: StopLine,
    },
}

/// Outcome of one request.
#[derive(Debug, PartialEq, Eq)]
pub enum EffectOutcome {
    Admitted(AdmittedEffect),
    NoOp(NoOpReason),
    Refused(GateRefusal),
}

/// Outcome of the request at `request_index` of the input; verdicts come in application order.
#[derive(Debug, PartialEq, Eq)]
pub struct EffectVerdict {
    pub request_index: usize,
    pub outcome: EffectOutcome,
}

struct Gate<'a, 'b> {
    ctx: &'a EffectContext<'a>,
    spent: &'b mut SpentIntents,
    remaining: BTreeMap<CampaignId, Qty>,
    exiting: BTreeSet<CampaignId>,
}

impl Gate<'_, '_> {
    fn remaining(&self, campaign_id: CampaignId) -> Option<Qty> {
        self.remaining.get(&campaign_id).copied()
    }

    fn apply_reduce(&mut self, order: OrderIntent) -> EffectOutcome {
        let body = &order.body;
        if !body.reduce_only {
            return EffectOutcome::Refused(GateRefusal::NotReduceOnly);
        }
        let Some(exposure) = self.ctx.exposures.get(&body.campaign_id) else {
            return EffectOutcome::Refused(GateRefusal::UnknownCampaign);
        };
        if exposure.side != body.side || exposure.symbol != body.symbol {
            return EffectOutcome::Refused(GateRefusal::SideMismatch);
        }
        if self.spent.contains(&order.intent_hash) {
            return EffectOutcome::NoOp(NoOpReason::AlreadyEffected);
        }
        self.spent.record_spent(order.intent_hash);
        let left = self.remaining(body.campaign_id).unwrap_or(Qty(0));
        let limit = calculate_reduce_limit(
            self.ctx
                .exposures
                .iter()
                .map(|(id, e)| (e.symbol, e.side, self.remaining(*id).unwrap_or(Qty(0)))),
            body.symbol,
            body.side,
            left,
        );
        let qty = body.qty.min(limit);
        if qty.0 == 0 {
            return EffectOutcome::NoOp(NoOpReason::NoInventory);
        }
        self.remaining.insert(body.campaign_id, Qty(left.0 - qty.0));
        self.exiting.insert(body.campaign_id);
        EffectOutcome::Admitted(AdmittedEffect::Reduce { order, qty })
    }

    fn apply_rearm(&mut self, campaign_id: CampaignId, stop: StopLine, qty: Qty) -> EffectOutcome {
        let Some(exposure) = self.ctx.exposures.get(&campaign_id) else {
            return EffectOutcome::Refused(GateRefusal::UnknownCampaign);
        };
        if let Some(refusal) = evaluate_rearm_line(exposure, stop) {
            return EffectOutcome::Refused(refusal);
        }
        // Admission of a reduce-only intent is not its fill. Protection covers the actual
        // exposure until receipts reduce it; pending reductions only share the reduce limit.
        let covered = qty.min(exposure.inventory);
        if covered.0 <= 0 {
            return EffectOutcome::NoOp(NoOpReason::NoInventory);
        }
        EffectOutcome::Admitted(AdmittedEffect::ProtectionRearm {
            campaign_id,
            stop,
            qty: covered,
        })
    }

    fn has_opposite_inventory(&self, symbol: Symbol, side: Side) -> bool {
        has_opposite_inventory(
            self.ctx
                .exposures
                .iter()
                .map(|(id, e)| (e.symbol, e.side, self.remaining(*id).unwrap_or(Qty(0)))),
            symbol,
            side,
        )
    }

    fn apply_increase(
        &mut self,
        order: OrderIntent,
        approval: ApprovedOrderIntent,
    ) -> EffectOutcome {
        let body = &order.body;
        if !body.limit_policy.is_some_and(|policy| policy.post_only) {
            return EffectOutcome::Refused(GateRefusal::NotPostOnly);
        }
        if self.exiting.contains(&body.campaign_id) {
            return EffectOutcome::Refused(GateRefusal::ExitInSameStep);
        }
        if self.has_opposite_inventory(body.symbol, body.side) {
            return EffectOutcome::Refused(GateRefusal::OppositeInventory);
        }
        let Some(budget) = self.ctx.budgets.get(&body.campaign_id) else {
            return EffectOutcome::Refused(GateRefusal::UnknownCampaign);
        };
        let kill_epoch = approval.kill_epoch();
        match approval.admit(&order, self.ctx.authority, budget, self.spent, self.ctx.now) {
            Ok(admitted) => EffectOutcome::Admitted(AdmittedEffect::Increase {
                order,
                admitted,
                kill_epoch,
            }),
            Err(refusal) => EffectOutcome::Refused(GateRefusal::Effect(refusal)),
        }
    }
}

/// No-retreat + CAS of a re-arm against the line in force (module doc); `None` = allowed.
fn evaluate_rearm_line(exposure: &CampaignExposure, proposed: StopLine) -> Option<GateRefusal> {
    let current = exposure.realtime_stop;
    if proposed == current {
        return None;
    }
    let looser = match exposure.side {
        Side::Long => proposed.px < current.px,
        Side::Short => proposed.px > current.px,
    };
    if looser {
        return Some(GateRefusal::StopRetreat { current, proposed });
    }
    match current.ratchet(exposure.side, proposed.px, current.version) {
        Ok(next) if next == proposed => None,
        _ => Some(GateRefusal::StaleStop { current, proposed }),
    }
}

/// Runtime step ⑩: applies `requests` in the EXIT inner order (module doc). `spent` is the
/// effected-intent set (restored from the ledger on recovery).
pub fn effect_gate(
    requests: Vec<EffectRequest>,
    ctx: &EffectContext<'_>,
    spent: &mut SpentIntents,
) -> Vec<EffectVerdict> {
    let mut ordered: Vec<(u8, usize, EffectRequest)> = requests
        .into_iter()
        .enumerate()
        .map(|(index, request)| (request.class_rank(), index, request))
        .collect();
    ordered.sort_by_key(|(rank, index, _)| (*rank, *index));
    let mut gate = Gate {
        ctx,
        spent,
        remaining: ctx
            .exposures
            .iter()
            .map(|(campaign_id, exposure)| (*campaign_id, exposure.inventory))
            .collect(),
        exiting: BTreeSet::new(),
    };
    ordered
        .into_iter()
        .map(|(_, request_index, request)| {
            let outcome = gate.apply(request);
            EffectVerdict {
                request_index,
                outcome,
            }
        })
        .collect()
}

impl Gate<'_, '_> {
    fn apply(&mut self, request: EffectRequest) -> EffectOutcome {
        match request {
            EffectRequest::CancelIncrease {
                campaign_id,
                intent_hash,
            } => EffectOutcome::Admitted(AdmittedEffect::CancelIncrease {
                campaign_id,
                intent_hash,
            }),
            EffectRequest::Reduce { order } => self.apply_reduce(order),
            EffectRequest::ProtectionRearm {
                campaign_id,
                stop,
                qty,
            } => self.apply_rearm(campaign_id, stop, qty),
            EffectRequest::Increase { order, approval } => self.apply_increase(order, approval),
        }
    }
}
