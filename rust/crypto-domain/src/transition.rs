//! Durable transition kinds (ARCHITECTURE.md §2 `DurableTransition` · §6-1). No IO.
//!
//! The ledger is append-only and every kind below is durable. `BarrierClosed` is a Tape record,
//! not a ledger transition. Payload encoding and the ledger lane of each kind belong to the ledger
//! work (PLAN I32); the canon gives no `kind_rank` order yet.
use serde::{Deserialize, Serialize};

use crate::ids::{Digest32, EventId};
use crate::symbol::Symbol;

/// §6-1 list, in its order.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum DurableTransitionKind {
    MapRevision,
    LevelEvent,
    TrendRevision,
    BarRevised,
    ScenarioCreated,
    ScenarioRevised,
    ScenarioPromoted,
    ScenarioInvalidated,
    ScenarioExpired,
    ScenarioReplaced,
    TriggerObserved,
    EntryIntent,
    CapitalReserved,
    CapitalReleased,
    OrderIntent,
    ShadowOrderCreated,
    ShadowOrderAmended,
    ShadowOrderCanceled,
    /// Original native producer, ownership and first grant release at terminal removal.
    ShadowOrderSourceArchived,
    FillObserved,
    /// First immutable funding selection and its campaign postings, including zero exposure.
    FundingSettled,
    /// Economic inventory correction under the immutable first settlement conditions.
    FundingCorrected,
    /// Accounting cannot advance without the missing original economic interval.
    FundingReconciliationHeld,
    FundingReconciliationReleased,
    ProtectionTakenOver,
    ProtectionNetHeld,
    ProtectionNetExit,
    /// P1 confirmation of one barrier's source/cursor, accounting and protection effects.
    AccountingBoundary,
    ProtectionArmed,
    ProtectionMoved,
    ProtectionTriggered,
    ProtectionSourceChanged,
    ManageIntent,
    CampaignOpened,
    CampaignClosed,
    /// TERDIEN V3 breakout lane event (session 20261026 §40; `crypto-runtime` kernel::breakout).
    BreakoutLane,
    CapabilityDegraded,
    CapabilityRecovered,
    AuthorityChanged,
    PackageActivation,
    /// Typed regime/create assessment of a candidate, including denied candidates.
    PackageEvaluated,
    EventQuarantined,
    HumanOverride,
    RetentionApplied,
    Checkpoint,
    SegmentOpened,
    SegmentSealed,
}

/// Same event panicked three times: the symbol's scenario/campaign reducers freeze, protection
/// and alerts continue, and the fact enters the replay hash (§5-9, T104).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EventQuarantined {
    pub event_id: EventId,
    pub symbol: Symbol,
    pub panic_hash: Digest32,
}
