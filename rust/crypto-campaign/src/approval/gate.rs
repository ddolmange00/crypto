//! Risk-increase approval gate (STRATEGY §8 RISK-00 5 · RISK-06; §6-3 권한 부팅 규칙; §15 D83
//! 위험 증가 거절 축; golden `add_risk_gate`; T43 T44 T127). No IO.
//!
//! [`approve_risk_increase`] turns a granted, reserved request into a [`RiskApproval`] or lists
//! every refusal (the why-not record, like the Arm A gate D83 it ports). Axes: authority mode
//! (genesis = KILL_ENTRIES, so nothing opens before an applied KILL_CLEAR, T127), kill epoch of the
//! grant, protection debt anywhere, recovery reconciliation, portfolio revision the request was
//! sized on, validity window, intent already spent, and an open reservation behind the grant.
//! Risk reduction is never gated here (it needs no approval).
//!
//! Decisions (canon silent):
//! - Refusals the canon names without a `DenialReason` (protection debt, unreconciled state,
//!   stale revision, spent intent, window, missing reservation, stale epoch) are
//!   [`ApprovalRefusal`] variants; only the authority modes map to `KILL_ENTRIES` /
//!   `KILL_FLATTEN` ([`ApprovalRefusal::denial_reason`]).
//! - The validity window is `requested_at ≤ now ≤ grant.expiry` (a request from the future is
//!   refused like an expired one; D83 `intent_stale` reads both ends).
use crypto_domain::authority::AuthorityState;
use crypto_domain::capital::{CapitalGrant, CapitalRequest, DenialReason};
use crypto_domain::error::ContractError;
use crypto_domain::ids::{CampaignId, ReservationId, Revision};
use crypto_domain::num::{NumError, Ts};

use super::certificate::{ApprovalTerms, RiskApproval, SpentIntents, kill_denial};
use crate::protection_debt::ProtectionDebtBook;
use crate::reservation::CampaignBudget;

/// State the gate reads at step ⑨.
#[derive(Debug, Clone, Copy)]
pub struct IncreaseContext<'a> {
    pub authority: &'a AuthorityState,
    pub protection: &'a ProtectionDebtBook,
    pub budget: &'a CampaignBudget,
    pub spent: &'a SpentIntents,
    /// Recovery reconciliation finished (ARCHITECTURE §6-4 "정합 전 신규 위험 0"; D83 unknown
    /// orders).
    pub reconciled: bool,
    /// Portfolio revision the request was sized on, and the current one (RISK-06
    /// `portfolio_revision`; D83 stale position version).
    pub sized_revision: Revision,
    pub current_revision: Revision,
    pub now: Ts,
}

/// One reason a risk increase was not approved.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ApprovalRefusal {
    /// Request and grant disagree on campaign, layer or intent, or the budget is another
    /// campaign's.
    GrantMismatch,
    /// KILL_ENTRIES (genesis included) or KILL_FLATTEN.
    Authority(DenialReason),
    /// The grant was minted under an older kill epoch (T44).
    StaleKillEpoch {
        granted: u64,
        current: u64,
    },
    /// Open protection debt (listed campaigns).
    ProtectionDebt {
        campaigns: Vec<CampaignId>,
    },
    Unreconciled,
    StaleRevision {
        sized: Revision,
        current: Revision,
    },
    OutsideValidity {
        requested_at: Ts,
        expiry: Ts,
        now: Ts,
    },
    /// T19: the economic intent already produced an effect.
    IntentSpent,
    /// The grant's reservation is not open in the campaign budget (released, killed, unknown).
    ReservationNotOpen {
        reservation_id: ReservationId,
    },
}

impl ApprovalRefusal {
    /// The named denial code, where the canon has one.
    pub fn denial_reason(&self) -> Option<DenialReason> {
        match self {
            ApprovalRefusal::Authority(reason) => Some(*reason),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ApprovalError {
    /// Every refusal, in the order of the axes in the module doc.
    #[error("risk increase refused: {0:?}")]
    Refused(Vec<ApprovalRefusal>),
    #[error(transparent)]
    Contract(#[from] ContractError),
    #[error(transparent)]
    Num(#[from] NumError),
}

/// Approves a granted risk increase or lists every refusal (module doc).
pub fn approve_risk_increase(
    request: &CapitalRequest,
    grant: &CapitalGrant,
    ctx: &IncreaseContext<'_>,
) -> Result<RiskApproval, ApprovalError> {
    let refusals = evaluate_refusals(request, grant, ctx)?;
    if !refusals.is_empty() {
        return Err(ApprovalError::Refused(refusals));
    }
    Ok(RiskApproval::new(ApprovalTerms {
        intent_hash: grant.intent_hash,
        kill_epoch: grant.kill_epoch,
        reservation_id: grant.reservation_id,
        campaign_id: grant.campaign_id,
        layer_id: grant.layer_id,
        symbol: request.symbol,
        side: request.side,
        qty: grant.qty,
        limit_px: request.limit_px,
        expiry: grant.expiry,
        portfolio_revision: ctx.current_revision,
        approved_at: ctx.now,
    })?)
}

fn evaluate_refusals(
    request: &CapitalRequest,
    grant: &CapitalGrant,
    ctx: &IncreaseContext<'_>,
) -> Result<Vec<ApprovalRefusal>, NumError> {
    let mut refusals = Vec::new();
    if request.campaign_id != grant.campaign_id
        || request.layer_id != grant.layer_id
        || request.intent_hash != grant.intent_hash
        || ctx.budget.campaign_id() != grant.campaign_id
    {
        refusals.push(ApprovalRefusal::GrantMismatch);
    }
    if let Some(reason) = kill_denial(ctx.authority.mode) {
        refusals.push(ApprovalRefusal::Authority(reason));
    }
    if grant.kill_epoch != ctx.authority.kill_epoch {
        refusals.push(ApprovalRefusal::StaleKillEpoch {
            granted: grant.kill_epoch,
            current: ctx.authority.kill_epoch,
        });
    }
    if let Err(block) = ctx.protection.evaluate_risk_increase()? {
        refusals.push(ApprovalRefusal::ProtectionDebt {
            campaigns: block.debts.iter().map(|debt| debt.campaign_id).collect(),
        });
    }
    if !ctx.reconciled {
        refusals.push(ApprovalRefusal::Unreconciled);
    }
    if ctx.sized_revision != ctx.current_revision {
        refusals.push(ApprovalRefusal::StaleRevision {
            sized: ctx.sized_revision,
            current: ctx.current_revision,
        });
    }
    if ctx.now < request.requested_at || ctx.now > grant.expiry {
        refusals.push(ApprovalRefusal::OutsideValidity {
            requested_at: request.requested_at,
            expiry: grant.expiry,
            now: ctx.now,
        });
    }
    if ctx.spent.contains(&grant.intent_hash) {
        refusals.push(ApprovalRefusal::IntentSpent);
    }
    let reservation_open = ctx.budget.open_reservations().any(|reservation| {
        reservation.reservation_id == grant.reservation_id && reservation.layer_id == grant.layer_id
    });
    if !reservation_open {
        refusals.push(ApprovalRefusal::ReservationNotOpen {
            reservation_id: grant.reservation_id,
        });
    }
    Ok(refusals)
}
