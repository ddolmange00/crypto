//! `RiskApproval` / `ApprovedOrderIntent`: the one-shot certificate of a risk increase (STRATEGY
//! §8 RISK-00 5 승인 증서 · RISK-06; ARCHITECTURE §2 row `CapitalRequest / Grant / Denial ·
//! RiskApproval`: crate-owned, constructor visible only inside `approval`, no `Deserialize`; T19
//! T44). No IO.
//!
//! Only this module's sibling `gate::approve_risk_increase` mints a [`RiskApproval`] (the
//! constructor is `pub(super)`, stricter than the ARCHITECTURE §2 `pub(crate)`). Fields are
//! private, there is no `Deserialize`, `Clone` or `Default`, so a certificate cannot be forged,
//! read back from text, or duplicated in memory. [`ApprovedOrderIntent::admit`] is the check and the
//! spend in one effect boundary (RISK-06 "검사와 소진이 한 효과 경계"): the kill epoch still equals
//! the approval's, authority is CLEAR, the approval has not expired, the order matches the
//! approval, the reservation behind it is still open in the campaign budget (a stage released as
//! SKIPPED / expired / cancelled / killed after the approval books nothing), and its economic
//! intent was never spent. Risk-reducing orders need no certificate and
//! never come here (domain `OrderIntent` "risk reduction needs none"; RISK-00 5 "reduce-only는
//! 통과한다").
//!
//! Decisions (canon silent):
//! - The spent key is the economic intent (`CapitalRequest.intent_hash`), not the approval: two
//!   approvals minted for one intent (replay, recovery) still give one effect (T19).
//! - `approval_id` = the first 8 bytes (big-endian) of `canonical_digest(APPROVAL_ID_TAG,
//!   (intent_hash, reservation_id, kill_epoch))`, the full `u64`, so the same approval inputs name
//!   the same id on replay (ids are 16-hex strings in canonical JSON, lead decision 2026-09-27).
//! - An order may ask for less than the approved quantity, never more.
mod snapshot;
pub use snapshot::SpentIntentsSnapshot;

use std::collections::BTreeSet;

use serde::Serialize;

use crypto_domain::authority::{AuthorityState, KillMode};
use crypto_domain::capital::DenialReason;
use crypto_domain::error::ContractError;
use crypto_domain::ids::{
    ApprovalId, CampaignId, Digest32, LayerId, ReservationId, Revision, canonical_digest,
};
use crypto_domain::num::{Px, Qty, Ts};
use crypto_domain::shadow::OrderIntent;
use crypto_domain::symbol::{Side, Symbol};

use crate::reservation::CampaignBudget;

/// Hash tag of the approval id derivation.
pub const APPROVAL_ID_TAG: &str = "crypto.v3.RiskApproval.id.v1";

/// Deterministic approval id (module doc).
fn derive_approval_id(
    intent_hash: Digest32,
    reservation_id: ReservationId,
    kill_epoch: u64,
) -> Result<ApprovalId, ContractError> {
    let digest = canonical_digest(APPROVAL_ID_TAG, &(intent_hash, reservation_id, kill_epoch))?;
    let mut head = [0u8; 8];
    head.copy_from_slice(&digest.0[..8]);
    Ok(ApprovalId(u64::from_be_bytes(head)))
}

/// Fields shared by the approval and the order intent it becomes.
#[derive(Debug, PartialEq, Eq, Serialize)]
struct Binding {
    approval_id: ApprovalId,
    intent_hash: Digest32,
    kill_epoch: u64,
    reservation_id: ReservationId,
    campaign_id: CampaignId,
    layer_id: LayerId,
    symbol: Symbol,
    side: Side,
    qty: Qty,
    limit_px: Px,
    expiry: Ts,
}

/// One-shot approval of a risk increase, bound to intent, reservation, kill epoch, portfolio
/// revision and expiry (RISK-06). Serializable for the ledger; never deserializable.
#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct RiskApproval {
    binding: Binding,
    portfolio_revision: Revision,
    approved_at: Ts,
}

/// Plain values a new approval is minted from (crate-internal).
pub(super) struct ApprovalTerms {
    pub intent_hash: Digest32,
    pub kill_epoch: u64,
    pub reservation_id: ReservationId,
    pub campaign_id: CampaignId,
    pub layer_id: LayerId,
    pub symbol: Symbol,
    pub side: Side,
    pub qty: Qty,
    pub limit_px: Px,
    pub expiry: Ts,
    pub portfolio_revision: Revision,
    pub approved_at: Ts,
}

impl RiskApproval {
    pub(super) fn new(terms: ApprovalTerms) -> Result<RiskApproval, ContractError> {
        Ok(RiskApproval {
            binding: Binding {
                approval_id: derive_approval_id(
                    terms.intent_hash,
                    terms.reservation_id,
                    terms.kill_epoch,
                )?,
                intent_hash: terms.intent_hash,
                kill_epoch: terms.kill_epoch,
                reservation_id: terms.reservation_id,
                campaign_id: terms.campaign_id,
                layer_id: terms.layer_id,
                symbol: terms.symbol,
                side: terms.side,
                qty: terms.qty,
                limit_px: terms.limit_px,
                expiry: terms.expiry,
            },
            portfolio_revision: terms.portfolio_revision,
            approved_at: terms.approved_at,
        })
    }

    pub fn approval_id(&self) -> ApprovalId {
        self.binding.approval_id
    }
    pub fn intent_hash(&self) -> Digest32 {
        self.binding.intent_hash
    }
    pub fn kill_epoch(&self) -> u64 {
        self.binding.kill_epoch
    }
    pub fn reservation_id(&self) -> ReservationId {
        self.binding.reservation_id
    }
    pub fn qty(&self) -> Qty {
        self.binding.qty
    }
    pub fn expiry(&self) -> Ts {
        self.binding.expiry
    }
    pub fn portfolio_revision(&self) -> Revision {
        self.portfolio_revision
    }
    pub fn approved_at(&self) -> Ts {
        self.approved_at
    }

    /// The shadow input `ApprovedOrderIntent{intent_hash, kill_epoch, expiry, reservation_id}`
    /// (RISK-00 5, I16); consumes the approval.
    pub fn into_order_intent(self) -> ApprovedOrderIntent {
        ApprovedOrderIntent {
            binding: self.binding,
        }
    }
}

/// The only risk-increasing input shadow accepts (RISK-00 5, I16). Not constructible outside
/// this crate, not deserializable, not clonable.
#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct ApprovedOrderIntent {
    binding: Binding,
}

/// Economic intents that already produced an effect (restored from the ledger on recovery).
/// Adding entries can only refuse more, so the set is freely writable.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct SpentIntents {
    spent: BTreeSet<Digest32>,
}

impl SpentIntents {
    pub fn new() -> SpentIntents {
        SpentIntents::default()
    }
    pub fn contains(&self, intent_hash: &Digest32) -> bool {
        self.spent.contains(intent_hash)
    }
    /// Marks an intent spent (recovery replays `ShadowOrderCreated` rows through this).
    pub fn record_spent(&mut self, intent_hash: Digest32) {
        self.spent.insert(intent_hash);
    }
}

/// Why an approved intent produced no effect.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum EffectRefusal {
    /// The order is reduce-only, carries another approval id, or differs in campaign, layer,
    /// symbol, side, or asks more than the approved quantity.
    #[error("order does not match the approval")]
    OrderMismatch,
    /// T19: the economic intent already produced an effect.
    #[error("intent already spent")]
    IntentSpent,
    /// The reservation behind the approval is no longer open (released after the approval) or
    /// belongs to another campaign budget.
    #[error("reservation {reservation_id:?} is not open")]
    ReservationNotOpen { reservation_id: ReservationId },
    #[error("approval expired at {expiry:?} (now {now:?})")]
    Expired { expiry: Ts, now: Ts },
    /// T44: `kill_epoch` rose after the approval.
    #[error("kill epoch {approved} is stale (current {current})")]
    StaleKillEpoch { approved: u64, current: u64 },
    /// Authority blocks new risk (`KillEntries` / `KillFlatten`).
    #[error("authority refuses new risk: {0:?}")]
    Kill(DenialReason),
}

/// Effect admitted by [`ApprovedOrderIntent::admit`]; the intent is now spent.
#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct AdmittedIncrease {
    approval_id: ApprovalId,
    intent_hash: Digest32,
    reservation_id: ReservationId,
    qty: Qty,
    limit_px: Px,
}

impl AdmittedIncrease {
    pub fn approval_id(&self) -> ApprovalId {
        self.approval_id
    }
    pub fn intent_hash(&self) -> Digest32 {
        self.intent_hash
    }
    pub fn reservation_id(&self) -> ReservationId {
        self.reservation_id
    }
    pub fn qty(&self) -> Qty {
        self.qty
    }
    pub fn limit_px(&self) -> Px {
        self.limit_px
    }
}

/// Authority refusal of new risk, as the named denial code (RISK-00 5).
pub(super) fn kill_denial(mode: KillMode) -> Option<DenialReason> {
    match mode {
        KillMode::Clear => None,
        KillMode::Entries => Some(DenialReason::KillEntries),
        KillMode::Flatten => Some(DenialReason::KillFlatten),
    }
}

impl ApprovedOrderIntent {
    pub fn approval_id(&self) -> ApprovalId {
        self.binding.approval_id
    }
    pub fn intent_hash(&self) -> Digest32 {
        self.binding.intent_hash
    }
    pub fn kill_epoch(&self) -> u64 {
        self.binding.kill_epoch
    }
    pub fn expiry(&self) -> Ts {
        self.binding.expiry
    }
    pub fn reservation_id(&self) -> ReservationId {
        self.binding.reservation_id
    }

    /// Check and spend at the effect boundary (module doc); consumes the certificate either way.
    pub fn admit(
        self,
        order: &OrderIntent,
        authority: &AuthorityState,
        budget: &CampaignBudget,
        spent: &mut SpentIntents,
        now: Ts,
    ) -> Result<AdmittedIncrease, EffectRefusal> {
        let binding = &self.binding;
        let body = &order.body;
        let matches = !body.reduce_only
            && body.approval_id == Some(binding.approval_id)
            && body.campaign_id == binding.campaign_id
            && body.layer_id == binding.layer_id
            && body.symbol == binding.symbol
            && body.side == binding.side
            && body.qty <= binding.qty;
        if !matches {
            return Err(EffectRefusal::OrderMismatch);
        }
        if spent.contains(&binding.intent_hash) {
            return Err(EffectRefusal::IntentSpent);
        }
        let reservation_open = budget.campaign_id() == binding.campaign_id
            && budget.open_reservations().any(|reservation| {
                reservation.reservation_id == binding.reservation_id
                    && reservation.layer_id == binding.layer_id
            });
        if !reservation_open {
            return Err(EffectRefusal::ReservationNotOpen {
                reservation_id: binding.reservation_id,
            });
        }
        if now > binding.expiry {
            return Err(EffectRefusal::Expired {
                expiry: binding.expiry,
                now,
            });
        }
        if authority.kill_epoch != binding.kill_epoch {
            return Err(EffectRefusal::StaleKillEpoch {
                approved: binding.kill_epoch,
                current: authority.kill_epoch,
            });
        }
        if let Some(reason) = kill_denial(authority.mode) {
            return Err(EffectRefusal::Kill(reason));
        }
        spent.record_spent(binding.intent_hash);
        Ok(AdmittedIncrease {
            approval_id: binding.approval_id,
            intent_hash: binding.intent_hash,
            reservation_id: binding.reservation_id,
            qty: body.qty,
            limit_px: binding.limit_px,
        })
    }
}
