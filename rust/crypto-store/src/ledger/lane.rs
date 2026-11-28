//! Ledger priority lanes and watermark admission (ARCHITECTURE.md §6-2 lanes · §3-7 W0~W5).
//!
//! Lanes (§6-2): **P0** = Protection·Exit·OrderIntent, **P1** = Fill·Order, **P2** =
//! Card·Level·Scenario revision, **P3** = checkpoint pointer·capability events·`RetentionApplied`.
//! Kinds the §6-2 row does not name are assigned in [`lane_of`] (each with its reason).
//!
//! Admission (§3-7): at W4 "원장 P0/P1·보호·Tape만 쓰기, 나머지 중지" and at W5 (ENOSPC, after the
//! ballast release) "P0 commit" — P2/P3 rows are shed with [`super::LedgerError::LaneShed`].
//! P0/P1 rows are never gated by free space: they are written until the disk itself refuses
//! (`LedgerError::DiskFull`), which is the W5 path. Below W4 a batch holding any P2/P3 row passes
//! the StorageBudget preflight (`[preflight]` of the storage policy) first.
//!
//! Decision (canon conflict, see module docs of [`super`]): `CapabilityDegraded/Recovered` stay P3
//! for queue order but are admitted at W4/W5 without a preflight — §3-7 requires the watermark
//! step itself to be recorded as `CapabilityDegraded/Recovered{STORAGE, W<n>}`, which would be
//! impossible if W4 shed it.
use crypto_domain::transition::DurableTransitionKind as K;
use serde::{Deserialize, Serialize};

/// Ledger priority lane (§6-2); `P0` is the most urgent.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum LedgerLane {
    P0,
    P1,
    P2,
    P3,
}

/// Disk watermark step of the runtime census (ARCHITECTURE.md §3-7, `[[watermark]]` ids of
/// `config/v3/storage_policy.toml`); ordered mildest first.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum Watermark {
    W0,
    W1,
    W2,
    W3,
    W4,
    W5,
}

impl Watermark {
    /// Parses a storage policy watermark id (`"W0"`…`"W5"`).
    pub fn from_id(id: &str) -> Option<Watermark> {
        match id {
            "W0" => Some(Watermark::W0),
            "W1" => Some(Watermark::W1),
            "W2" => Some(Watermark::W2),
            "W3" => Some(Watermark::W3),
            "W4" => Some(Watermark::W4),
            "W5" => Some(Watermark::W5),
            _ => None,
        }
    }

    /// W4 and W5 write ledger P0/P1 only (§3-7).
    pub fn is_ledger_p0_p1_only(self) -> bool {
        self >= Watermark::W4
    }
}

/// Lane of a transition kind. §6-2 names: Protection* · OrderIntent · Exit (= `ManageIntent`,
/// the management decision that carries exits) → P0; Fill · Order (`ShadowOrder*`) → P1; Card ·
/// Level · Scenario revision (map, level, trend, bar revision, scenario, trigger) → P2; checkpoint
/// pointer · capability events · `RetentionApplied` → P3.
///
/// Canon-silent kinds (decisions):
/// - `AuthorityChanged`, `HumanOverride` → P0: operator safety commands (kill epoch) must be
///   durable before anything they govern;
/// - `EntryIntent`, `CapitalReserved/Released`, `CampaignOpened/Closed`, `EventQuarantined` → P1:
///   order and campaign bookkeeping tied to fills; a risk-reducing exit at W4 needs
///   `CapitalReleased`/`CampaignClosed` to be writable, and a quarantine freezes reducers the
///   replay must reproduce;
/// - `SegmentOpened/Sealed` → P3 (rotation maintenance, not implemented before I34-b).
pub const fn lane_of(kind: K) -> LedgerLane {
    match kind {
        K::ProtectionArmed
        | K::ProtectionMoved
        | K::ProtectionTriggered
        | K::ProtectionSourceChanged
        | K::OrderIntent
        | K::ManageIntent
        | K::AuthorityChanged
        | K::PackageActivation
        | K::HumanOverride => LedgerLane::P0,
        K::ShadowOrderCreated
        | K::ShadowOrderAmended
        | K::ShadowOrderCanceled
        | K::ShadowOrderSourceArchived
        | K::FillObserved
        | K::FundingSettled
        | K::FundingCorrected
        | K::FundingReconciliationHeld
        | K::FundingReconciliationReleased
        | K::ProtectionTakenOver
        | K::ProtectionNetHeld
        | K::ProtectionNetExit
        | K::AccountingBoundary
        | K::EntryIntent
        | K::CapitalReserved
        | K::CapitalReleased
        | K::CampaignOpened
        | K::CampaignClosed
        | K::BreakoutLane
        | K::EventQuarantined => LedgerLane::P1,
        K::MapRevision
        | K::PackageEvaluated
        | K::LevelEvent
        | K::TrendRevision
        | K::BarRevised
        | K::ScenarioCreated
        | K::ScenarioRevised
        | K::ScenarioPromoted
        | K::ScenarioInvalidated
        | K::ScenarioExpired
        | K::ScenarioReplaced
        | K::TriggerObserved => LedgerLane::P2,
        K::CapabilityDegraded
        | K::CapabilityRecovered
        | K::RetentionApplied
        | K::Checkpoint
        | K::SegmentOpened
        | K::SegmentSealed => LedgerLane::P3,
    }
}

/// A row of this kind is stopped at W4/W5 and needs the StorageBudget preflight below W4.
pub fn is_sheddable(kind: K) -> bool {
    matches!(lane_of(kind), LedgerLane::P2 | LedgerLane::P3)
        && !matches!(kind, K::CapabilityDegraded | K::CapabilityRecovered)
}

/// Admission of a batch at `watermark`: `Ok(true)` = the batch holds a sheddable row and must pass
/// the StorageBudget preflight, `Ok(false)` = P0/P1 (and capability) rows only, no free-space gate.
pub(crate) fn assess_admission(
    kinds: impl IntoIterator<Item = K>,
    watermark: Watermark,
) -> Result<bool, super::LedgerError> {
    let mut needs_budget = false;
    for kind in kinds {
        if !is_sheddable(kind) {
            continue;
        }
        if watermark.is_ledger_p0_p1_only() {
            return Err(super::LedgerError::LaneShed {
                kind,
                lane: lane_of(kind),
                watermark,
            });
        }
        needs_budget = true;
    }
    Ok(needs_budget)
}
