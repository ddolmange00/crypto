//! Microstructure features, SCOUT routing under capability gaps and their evidence items (STRATEGY
//! §3 OBS-07 · OBS-01 capability registry; §5 SC-CORE 「창·결손에서의 진입」 · 진입 단계 × 카드 ·
//! SC-SB/SX/RB/RF 보조 증거; §9 EXEC-00 체결 3-arm; §14-0 발화·미세구조 row; ARCHITECTURE §3-3 R9 ·
//! R10; PLAN I28 C60-01 · C60-02, T03c · T42 · T136). Pure and deterministic, integer only. No IO.
//!
//! **C60-01 — six features.** Each returns [`FeatureState::Ready`] or a typed [`NotReady`]
//! (MISSING / STALE / GAPPED / RECOVERING / DEGRADED), never a laundered 0 or a neutral value (I13):
//!
//! | feature | input | reading |
//! |---|---|---|
//! | CVD | R9 [`TradeRollup1m`] (taker buy/sell per 1m) | [`FlowSplit`] of Σ(buy − sell): prior vs recent part of the flow window |
//! | taker share | same | [`TakerTotals`] over the flow window |
//! | OFI | R10 [`BookRollup1m`] (built by [`OfiRollupBuilder`] from coherent book revisions) | [`OfiReading`]: [`FlowSplit`] of Σ OFI |
//! | absorption | book + trade rollups, card zone | [`ZoneDefense`]: aggression traded into the tested side vs its displayed depth |
//! | reload | same | [`ZoneDefense`]: the tested side's displayed depth rebuilt after it was hit |
//! | 1m sweep | 1m bars (R1) | [`SweepEvent`]: the trigger grammar's SWEEP_RECLAIM / SWEEP_RETURN (`crate::trigger`) |
//!
//! OFI is a 1m rollup and nothing raw is kept (ARCHITECTURE §3-3 R10 "원시 0, OFI 롤업 영구"): the
//! builder holds the last coherent top of book and one open minute, and emits only sealed minutes.
//! A sequence gap (`pu ≠ last u`, Arm A `market_data/orderbook.py:178-184`) or an out-of-order
//! revision drops the book base: diffs no longer chain, the minute is GAPPED, later minutes are
//! RECOVERING until a snapshot revision re-bases the book, and the snapshot's own minute is still
//! GAPPED (partial). A book feature is READY only when every minute it reads was coherent from start
//! to end, and all its book values come from one coherent revision per minute (OBS-07, T03).
//!
//! **C60-02 — SCOUT routing.** [`evaluate_scout_route`] turns the symbol's capabilities into the
//! [`ScoutRoute`] the trigger feed and the entry intent consume (「창·결손에서의 진입」 table, S-16):
//!
//! | capabilities | SCOUT | stage price | fill arms |
//! |---|---|---|---|
//! | all READY | 5m R(bar) ∨ 1m SWEEP_RECLAIM / RETURN | peg `min(best_bid, cap, p*)` | TOB · trade-through · queue |
//! | 1m MISSING | 5m events only | peg | TOB · trade-through · queue |
//! | BOOK MISSING | 1m SWEEP_RECLAIM allowed | fixed `min(cap, p*)` | TOB · trade-through |
//! | 1m and BOOK MISSING | 5m events only | fixed | TOB · trade-through |
//! | 15m or 5m not READY | none, CONFIRMATION first | per BOOK | per BOOK |
//!
//! CONVICTION reads sTF bars only and is evaluated normally in every row (T42 개정 · T136). The rules
//! themselves are already enforced where they act: `trigger::qualify_stage` reads 5m events only when
//! `feed.m1` is MISSING and refuses SCOUT when 15m or 5m is MISSING; `intent::build_entry_intent`
//! prices a fixed edge when `quote` is `None`; `book::create` drops SCOUT from `stages` when
//! `tags::evaluate_readiness` reports no SCOUT triggers. The route is the single place that maps
//! capabilities onto those inputs ([`ScoutRoute::m1`] · [`ScoutRoute::m5`] · [`ScoutRoute::m15`]
//! → `TriggerFeed`, [`ScoutRoute::stage_quote`] → `IntentRequest::quote`, [`ScoutRoute::fill_arms`]
//! → the shadow fill model).
//!
//! **Evidence.** [`evaluate_micro_evidence`] gives one [`MicroEvidence`] per feature for the card
//! side (SUPPORTING / CONFLICTING / SILENT / UNKNOWN, the `crate::evidence` verdicts) and
//! [`split_micro_evidence`] files them into `supporting_evidence` / `conflicting_evidence`. They are
//! records only: no size, score or probability (I14), and no SCOUT permission (the stage table's
//! SCOUT events are 5m R(bar) and the 1m sweep; SAF-19 keeps flow tags out of SCOUT permission).
//!
//! Decisions (canon silent):
//! - **Not-ready mapping.** Capability `MISSING → MISSING`, `STALE → STALE`, `GAPPED → GAPPED`,
//!   `RECOVERING → RECOVERING`, `DEGRADED · CONFLICTED · OUT_OF_ORDER → DEGRADED`. The capability is
//!   read first; then the data: no visible record or a history shorter than the window → MISSING,
//!   newest visible minute not the one closing at `decision_at` → STALE, a hole in the minutes, an
//!   aggTrade id discontinuity or a GAPPED minute → GAPPED, a RECOVERING minute → RECOVERING (the
//!   newest non-coherent minute of the window decides between the last two).
//! - **Minute bucket = source event time**, sealed minutes carry `available_at = max(minute close,
//!   the instant that sealed them)`; a feature sees a rollup only once `available_at ≤ decision_at`
//!   (PIT, I1). A minute without revisions while the book is coherent is a real zero-OFI minute (the
//!   book did not change), not a gap.
//! - **Flow window** = the 15 1m bars STRATEGY §4 "접근 성격" reads for taker ratios; its **recent
//!   part** = the SCOUT 1m window `trig.sweep_reclaim_bars` (5). "CVD/OFI 반전" = the prior part's
//!   sum and the recent part's sum have opposite strict signs; the direction is the recent sign.
//! - **Taker 우위** = a strict majority of taker volume (`micro.taker_dominance` 0.5): RF3's flow
//!   flip is a sign test (`RF3_crowd_fade_scalp/detectors.py:266-283`) and the canon lists no taker
//!   threshold (STRATEGY §23-4 "미수집: … CVD/taker 임계값").
//! - **Absorption / reload** have no Arm A implementation (`setup/weights.py:98` only names an
//!   "absorption" evidence cluster); the definitions in [`ZoneDefense`] follow the usual order-flow
//!   reading (aggressive volume traded into a level beyond its displayed depth while the level holds;
//!   the displayed depth re-posted after being hit — Break & Protect "돌파 후 호가 재적재", §5 사건 문법 번역표
//!   row 7·8). Depth = the top-20 displayed quantity of the R7 snapshot at the minute's last
//!   coherent revision. The tested side comes from the book mid at the window start against the
//!   zone edges (above `hi` → bids, below `lo` → asks, inside → the card's approach side), so an RB
//!   retest above the flipped zone reads the bids; "held" = every window minute closes with the
//!   tested best price not through the far edge (bid `≥ lo`, ask `≤ hi`), the sTF break area.
//! - **1m sweep** is read through `trigger::qualify_stage` on a probe copy of the card (SB-R for
//!   a = ABOVE, RF-R for a = BELOW, phase TESTING, empty 5m/15m slices), so the sweep has one
//!   definition; see [`evaluate_sweep`].
//! - **Queue arm** needs BOOK and TRADE READY: EXEC-00 3-arm "큐 모형(aggTrades READY 구간만)".
mod evidence;
mod features;
mod policy;
mod rollup;
mod route;
mod sweep;

use serde::{Deserialize, Serialize};

use crypto_domain::capability::CapabilityState;
use crypto_domain::error::ContractError;
use crypto_domain::num::NumError;
use crypto_domain::time::TimeError;

use crate::trigger::TriggerError;

pub use evidence::{
    MicroEvidence, MicroEvidenceLists, MicroFeature, MicroSilence, OneMinuteBars,
    evaluate_flow_evidence, evaluate_micro_evidence, split_micro_evidence,
};
pub use features::{
    BookSide, FlowSplit, MicroInputs, OfiReading, TakerTotals, ZoneDefense, compute_cvd,
    compute_ofi, compute_taker_totals, compute_zone_defense,
};
pub use policy::{MicroPolicy, validate_micro_policy};
pub use rollup::{
    AggIdRange, BookMinute, BookMinuteStats, BookRevision, BookRollup1m, BookTop, OfiRollupBuilder,
    RevisionKind, TapeMinute, TradeMinuteStats, TradeRollup1m, compute_ofi_increment,
};
pub use route::{ScoutRoute, ScoutTiming, StagePricing, evaluate_scout_route};
pub use sweep::{SweepEvent, evaluate_sweep};

/// Why a feature has no READY value (OBS-01 states a feature can be in; module decision).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum NotReady {
    Missing,
    Stale,
    Gapped,
    Recovering,
    Degraded,
}

impl NotReady {
    /// The not-ready state of a capability; `None` for READY.
    pub fn from_capability(state: CapabilityState) -> Option<NotReady> {
        match state {
            CapabilityState::Ready => None,
            CapabilityState::Missing => Some(NotReady::Missing),
            CapabilityState::Stale => Some(NotReady::Stale),
            CapabilityState::Gapped => Some(NotReady::Gapped),
            CapabilityState::Recovering => Some(NotReady::Recovering),
            CapabilityState::Degraded
            | CapabilityState::Conflicted
            | CapabilityState::OutOfOrder => Some(NotReady::Degraded),
        }
    }
}

/// A feature value or why there is none.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FeatureState<T> {
    Ready(T),
    NotReady(NotReady),
}

/// Malformed input or policy (never a market outcome).
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum MicroError {
    #[error("micro policy: {rule}")]
    Policy { rule: &'static str },
    #[error("micro input: {rule}")]
    Input { rule: &'static str },
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Time(#[from] TimeError),
    #[error(transparent)]
    Contract(#[from] ContractError),
    #[error(transparent)]
    Trigger(#[from] TriggerError),
}

fn input_error(rule: &'static str) -> MicroError {
    MicroError::Input { rule }
}
