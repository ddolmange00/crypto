//! I43 E: an event-driven P1 fence, not a full-state checkpoint. All P0/P1 rows of its
//! barrier precede it in ledger order, including after lane reordering or a split commit.
//! The fence binds their canonical wire digests to the end-of-barrier decision digest,
//! original registry and native source/cursor witnesses. P2/P3 may still be queued.
//!
//! Before this row commits the working projection is speculative. Its digest is not a
//! recoverable checkpoint: I44 still needs every owner object, lane/book, retained input,
//! source proof, cursor, queued row and the verified physical seq AND chain ordinal.
//! A committed P0 or P1 prefix without this fence remains durable evidence; replay must
//! match it, never append it again. No persistence metadata enters the decision digest.
mod inventory;
mod reader;
pub use inventory::HeldInventory;

use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::{CampaignId, Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_store::ledger::{LedgerLane, lane_of};
use serde::{Deserialize, Serialize};

use super::state::{DecisionState, StageOrder};
use super::{KernelError, StepWork};
use crate::chain::DurableTransition;

pub const BOUNDARY_SCHEMA: &str = "crypto.v3.AccountingBoundary.v1";
const EFFECTS_TAG: &str = "crypto.v3.AccountingEffects.v1";
const NATIVE_TAG: &str = "crypto.v3.NativeConsumptionSource.v1";
const PENDING_TAG: &str = "crypto.v3.PendingTerminalSources.v1";

/// One successful use of the existing native consumer, including an order removed later
/// in the same step. The original receipt/allocation is in FillObserved; the terminal
/// archive (when selected) remains independently addressable and immutable.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NativeConsumption {
    pub campaign_id: CampaignId,
    pub intent_hash: Digest32,
    pub terminal_source_id: Option<Digest32>,
    pub native_source_digest: Digest32,
    pub from: usize,
    pub through: usize,
}

impl NativeConsumption {
    pub(crate) fn capture(order: &StageOrder, from: usize, at: Ts) -> Result<Self, KernelError> {
        let source = order.order.capture_source(at).map_err(boundary_error)?;
        Ok(Self {
            campaign_id: order.campaign_id,
            intent_hash: order.order.intent_hash(),
            terminal_source_id: order.terminal_source_id,
            native_source_digest: canonical_digest(NATIVE_TAG, &source)?,
            from,
            through: order.consumed_fills,
        })
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AccountingBoundary {
    pub schema: String,
    pub run_key: RunKey,
    pub decision_at: Ts,
    pub effects_count: usize,
    pub effects_digest: Digest32,
    /// Existing DecisionSummary digest: includes funding history/holds/release proofs,
    /// campaign books/costs, protection ownership/net holds, orders and consume cursors.
    /// It describes the projection at decision_at, not a later state after the queue drains.
    pub decision_digest: Digest32,
    pub registry_digest: Digest32,
    pub native_consumptions: Vec<NativeConsumption>,
    pub pending_sources_digest: Digest32,
    /// Both original books remain owned while |net| is reduced. These totals are a recovery
    /// reconciliation target, never virtual offset fills or a substitute for I44 owner state.
    pub opposite_inventory: Vec<HeldInventory>,
}

impl AccountingBoundary {
    pub fn digest(&self) -> Result<Digest32, KernelError> {
        canonical_digest(BOUNDARY_SCHEMA, self).map_err(Into::into)
    }

    pub(super) fn decode(row: &DurableTransition) -> Result<Self, KernelError> {
        let value: Self = serde_json::from_value(row.payload.clone()).map_err(boundary_error)?;
        if row.kind != K::AccountingBoundary
            || value.schema != BOUNDARY_SCHEMA
            || value.decision_at != row.available_at
            || value
                .native_consumptions
                .iter()
                .any(|c| c.from >= c.through)
        {
            return Err(boundary_error("invalid accounting boundary"));
        }
        Ok(value)
    }
}

/// Chain ordinal, not SQLite row seq (automatic checkpoint pointers are unchained).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct ConfirmedAccountingBoundary {
    pub chain_seq: u64,
    pub chain_head: Digest32,
    pub boundary_id: Digest32,
    pub decision_at: Ts,
    pub decision_digest: Digest32,
    pub registry_digest: Digest32,
}

/// The committed prefix and the unconfirmed queued interval. WriterSink acknowledges
/// durable rows; genesis recovery matches those rows; sinkless replay has a logical prefix.
/// A hard failure preserves the committed prefix and the instance cannot resume.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LedgerConfirmation {
    pub chain_seq: u64,
    pub chain_head: Digest32,
    pub accounting: Option<ConfirmedAccountingBoundary>,
    pub queued_rows: usize,
    pub pending_boundaries: usize,
    pub first_pending_at: Option<Ts>,
    pub last_pending_at: Option<Ts>,
    pub failed: Option<String>,
}

pub(super) fn boundary_error(detail: impl ToString) -> KernelError {
    KernelError::Ledger(format!("accounting boundary: {}", detail.to_string()))
}

pub(super) fn pending_digest(state: &DecisionState) -> Result<Digest32, KernelError> {
    canonical_digest(PENDING_TAG, &state.terminal_pending).map_err(Into::into)
}

/// Do not hash all campaign histories on quiet ticks or repeat a permanent hold each tick.
/// Source/fill/funding/protection/registry changes, or a changed pending-source set, fence
/// their complete P0/P1 effect group through the existing bounded writer/CAS path.
pub(super) fn needs_boundary(work: &StepWork) -> bool {
    work.transitions.iter().any(|row| is_effect(row.kind))
}

pub(super) fn build_boundary(
    state: &DecisionState,
    run_key: RunKey,
    at: Ts,
    pending_sources_digest: Digest32,
    work: &StepWork,
) -> Result<AccountingBoundary, KernelError> {
    let mut effects: Vec<_> = work
        .transitions
        .iter()
        .filter(|r| is_effect(r.kind))
        .collect();
    effects.sort_by_key(|r| lane_of(r.kind));
    let digests = effects
        .iter()
        .map(|r| r.digest())
        .collect::<Result<Vec<_>, _>>()?;
    Ok(AccountingBoundary {
        schema: BOUNDARY_SCHEMA.into(),
        run_key,
        decision_at: at,
        effects_count: digests.len(),
        effects_digest: canonical_digest(EFFECTS_TAG, &digests)?,
        decision_digest: canonical_digest(
            crate::recovery::DECISION_SUMMARY_TAG,
            &state.build_summary(),
        )?,
        registry_digest: state
            .package_registry
            .state_hash()
            .map_err(boundary_error)?,
        native_consumptions: work.native_consumptions.clone(),
        pending_sources_digest,
        opposite_inventory: inventory::capture_opposite_inventory(state)?,
    })
}

pub(super) fn is_effect(kind: K) -> bool {
    kind != K::AccountingBoundary && lane_of(kind) <= LedgerLane::P1
}
