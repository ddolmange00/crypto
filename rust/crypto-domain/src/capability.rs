//! Capability registry and mask (ARCHITECTURE.md §2 `CapabilityMask`; STRATEGY §3 OBS-01 · OBS-07). No IO.
use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

/// Capability registry (STRATEGY §3 OBS-01). `TEXT` is the OBS-07 TEXT/LLM row; `TAPE` and
/// `STORAGE` are the `CapabilityDegraded(STORAGE·TAPE)` subjects (ARCHITECTURE.md §6-1). The
/// OBS-01 family `OPTIONS_*` is research-only (R06/R09, ARCHITECTURE.md §3-3) and has no kernel
/// capability here.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Capability {
    Trade,
    #[serde(rename = "OHLCV_1M")]
    Ohlcv1m,
    OrderbookL2,
    BookTicker,
    Mark,
    Funding,
    OpenInterest,
    Basis,
    LiquidationPrints,
    MacroEvent,
    CrossAsset,
    Text,
    Tape,
    Storage,
}

/// Per-symbol capability state (STRATEGY §3 OBS-01). A gap is a tag, never a laundered 0.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum CapabilityState {
    Ready,
    Missing,
    Stale,
    Gapped,
    OutOfOrder,
    Conflicted,
    Degraded,
    Recovering,
}

/// State kept in the run-level mask (ARCHITECTURE.md §2: READY / DEGRADED / MISSING).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum MaskState {
    Ready,
    Degraded,
    Missing,
}

/// Capability mask of a run (RunKey input, ARCHITECTURE.md §5-7). A capability absent from the
/// map is not asserted either way; consumers treat it as MISSING.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CapabilityMask {
    pub entries: BTreeMap<Capability, MaskState>,
}

impl CapabilityMask {
    pub fn state(&self, capability: Capability) -> MaskState {
        self.entries
            .get(&capability)
            .copied()
            .unwrap_or(MaskState::Missing)
    }
}
