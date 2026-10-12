//! Card readiness and tags (STRATEGY §5 SC-CORE 생성 조건 ⑤ · 카드 필드 태그 · 「창·결손에서의
//! 진입」 table; §3 OBS-05 "TF 간 상태 충돌"; PLAN I26 C50-05, T42c · T94 · T106). No IO.
//!
//! Readiness (⑤ and the gap table): D1, 4H and 1H bars must be READY (D1 MISSING/STALE →
//! NOT_READY; sTF GAPPED → "신규 0", T94; 4H is the flow of every card, STATE-04). TEXT/LLM
//! FALLBACK is an alert only and never a readiness input (D-41, T106). 15m/5m not READY → SCOUT
//! impossible, the card starts at CONFIRMATION and is tagged GAPPED. 1m / BOOK / FUNDING not READY
//! → the card is tagged `M1_MISSING` / `BOOK_MISSING` / `FUNDING_ESTIMATED` from the capability
//! state itself
//! ([`evaluate_capability_tags`]; T42 "카드 태그 기록"; a gap is a tag, never a 0, I13), the same
//! state that routes SCOUT and pricing, so tags and routing never disagree. The cost inputs the
//! capability does not admit drop out of `slip` / `fund_rate`; a READY capability without its
//! cost input (or a cost input under a not-READY capability) is a book diagnostic
//! (`book::CostInputMismatch`), never a silent choice.
//!
//! Decisions (canon silent):
//! - Only `READY` counts as ready; every other `CapabilityState` (DEGRADED, RECOVERING, …) is not.
//! - `TF_CONFLICT` reads branch firings of the same `level_id` on the other sTF (OBS-05 "같은
//!   level_id라도"): a REJECTION firing (LEVEL_HELD · BREAK_FAIL) or an ACCEPTANCE firing (ACCEPT)
//!   whose `available_at` lies within the last `card.tf_conflict_bars` bars of the new card's sTF
//!   — boundary inclusive, `[decision_at − 24·sTF, decision_at]`, the conservative reading (more
//!   SECONDARY) — and whose branch is the other branch than the card's. Firings come from LevelEvents, not from
//!   cards, so a firing counts even where the other sTF had no card (its gate may have failed).
//!   A 15m firing never tags a 1H or 4H card (D-50: enabling the 15m lane must not move 1H · 4H
//!   decisions, and a 15m resolution is noise at their scale); a 15m card reads 1H · 4H firings.
//! - `EVENT_WINDOW` = `decision_at` inside a caller-supplied macro window `[start, end)` (the
//!   calendar and the D-30 minutes are the runtime's input; the canon's boot failure on a missing
//!   calendar is the runtime's too).
//! - `GAPPED` also marks a card whose track reported CAPABILITY_GAP (L20) or whose sTF step input
//!   is gapped; `LATE` marks a card decided on a late (re-delivered) sTF bar.
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::capability::CapabilityState;
use crypto_domain::ids::LevelId;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::scenario::{Branch, CardTag};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;

/// Per-symbol capability states the book reads (OBS-01 per-symbol states). A timeframe absent
/// from `bars` is MISSING.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SymbolCapabilities {
    pub bars: BTreeMap<Tf, CapabilityState>,
    pub book: CapabilityState,
    pub funding: CapabilityState,
}

impl SymbolCapabilities {
    pub fn is_bar_ready(&self, tf: Tf) -> bool {
        self.bars.get(&tf) == Some(&CapabilityState::Ready)
    }

    pub fn is_book_ready(&self) -> bool {
        self.book == CapabilityState::Ready
    }

    pub fn is_funding_ready(&self) -> bool {
        self.funding == CapabilityState::Ready
    }
}

/// Why no card may be created (⑤, T94).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum NotReadyCause {
    /// D1, 4H or 1H bars not READY.
    Bars(Tf),
    /// No LSM state for the event's track (the map did not hand the book the track).
    TrackState,
    /// No trend context for the card's sTF (⑦ alignment / rank not computable).
    TrendContext,
}

/// Readiness of one symbol for new cards.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Readiness {
    /// 15m and 5m READY: SCOUT triggers are possible.
    pub scout_triggers: bool,
}

/// ⑤ and the gap table rows for D1 / sTF / 15m·5m (module doc).
pub fn evaluate_readiness(caps: &SymbolCapabilities) -> Result<Readiness, NotReadyCause> {
    for tf in [Tf::D1, Tf::H4, Tf::H1] {
        if !caps.is_bar_ready(tf) {
            return Err(NotReadyCause::Bars(tf));
        }
    }
    Ok(Readiness {
        scout_triggers: caps.is_bar_ready(Tf::M15) && caps.is_bar_ready(Tf::M5),
    })
}

/// A level resolved into a branch on one sTF (from LEVEL_HELD · BREAK_FAIL · ACCEPT).
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, serde::Serialize, serde::Deserialize,
)]
pub struct BranchFiring {
    pub symbol: Symbol,
    pub level_id: LevelId,
    pub stf: Tf,
    pub branch: Branch,
    pub available_at: Ts,
}

/// `TF_CONFLICT` for a new card (module decision).
pub fn is_tf_conflict(
    history: &[BranchFiring],
    card: (Symbol, LevelId, Tf, Branch),
    decision_at: Ts,
    window: Dur,
) -> bool {
    let (symbol, level_id, stf, branch) = card;
    let since = decision_at.0.saturating_sub(window.0);
    history.iter().any(|firing| {
        firing.symbol == symbol
            && firing.level_id == level_id
            && firing.stf != stf
            && (firing.stf != Tf::M15 || stf == Tf::M15)
            && firing.branch != branch
            && firing.available_at.0 >= since
            && firing.available_at <= decision_at
    })
}

/// A scheduled macro release window `[start, end)` (D-30; the minutes are the runtime's input).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct MacroWindow {
    pub start: Ts,
    pub end: Ts,
}

pub fn is_in_event_window(windows: &[MacroWindow], at: Ts) -> bool {
    windows
        .iter()
        .any(|window| window.start <= at && at < window.end)
}

/// Capability tags of a symbol (module doc).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CapabilityTags {
    pub m1_missing: bool,
    pub book_missing: bool,
    pub funding_estimated: bool,
}

pub fn evaluate_capability_tags(caps: &SymbolCapabilities) -> CapabilityTags {
    CapabilityTags {
        m1_missing: !caps.is_bar_ready(Tf::M1),
        book_missing: !caps.is_book_ready(),
        funding_estimated: !caps.is_funding_ready(),
    }
}

/// Tag inputs of one card at creation or revision.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TagInputs {
    pub tf_conflict: bool,
    pub event_window: bool,
    pub gapped: bool,
    pub late: bool,
    pub role_uncertain: bool,
    pub capability: CapabilityTags,
}

/// The card's `tags[]`.
pub fn build_tags(inputs: &TagInputs) -> BTreeSet<CardTag> {
    let flags = [
        (inputs.tf_conflict, CardTag::TfConflict),
        (inputs.event_window, CardTag::EventWindow),
        (inputs.gapped, CardTag::Gapped),
        (inputs.late, CardTag::Late),
        (inputs.role_uncertain, CardTag::RoleUncertain),
        (inputs.capability.m1_missing, CardTag::M1Missing),
        (inputs.capability.book_missing, CardTag::BookMissing),
        (
            inputs.capability.funding_estimated,
            CardTag::FundingEstimated,
        ),
    ];
    flags
        .into_iter()
        .filter_map(|(set, tag)| set.then_some(tag))
        .collect()
}
