//! Trigger grammar on confirmed trigger-TF bars (STRATEGY §5 PB-CORE 「공통 트리거 문법」 · SC-CORE
//! 「진입 단계 × 카드」 · 「창·결손에서의 진입」 · SC-SB/SX/RB/RF SCOUT rows; PLAN I27 C50-06,
//! T06 · T10 · T11 · T18 · T95). Pure and deterministic, integer `Px`. No IO.
//!
//! [`qualify_stage`] answers, for one card ([`CardContext`], built by the book) at one decision
//! barrier: does `stage` have its qualifying event now? A hit is a domain `TriggerEvent` (price basis
//! = bar, `available_at ≥` the deciding bar's close, `consume_key`) with the stage time box. The
//! grammar tuple of every implemented trigger (a = ABOVE / support rows; a = BELOW mirrors):
//!
//! | trigger (stage · card) | pre-state | anchor · basis | order / horizon | validity | failure | key bar |
//! |---|---|---|---|---|---|---|
//! | 5m R(bar) (SCOUT SB-R/F · RF-R/F) | sTF TESTING | frozen `[lo, hi]` · 5m bar | latest 5m bar of the episode | 3 5m bars | sTF RISK / pair (T11) | 5m |
//! | 1m SWEEP_RECLAIM / SWEEP_RETURN (same) | sTF TESTING, 1m READY | `lo` (`hi`) · 1m bar | 1m low < lo, first 1m close > lo within `trig.sweep_reclaim_bars` | 3 5m bars | same | 1m |
//! | 5m RECLAIM (SCOUT SB-S · RF-U) | sTF BROKEN_PROV | `lo` (`hi`) · 5m bar | first 5m close back after the sTF break | 3 5m bars | pair (T11) | 5m |
//! | 15m CLOSE_BREAK + departure_ok (SCOUT RB-R · SX-A) | sTF TESTING / BROKEN_PROV, not GAP_THROUGH | `hi + ε_trig` · 15m bar | previous 15m close not beyond; then `lsm.sep_1m` 1m bars (1m MISSING: 5m) wholly past the retest band | until TRIGGERED · BREAK_FAIL · TTL | 15m close back to mid before departure; sTF HELD / BREAK_FAIL / BREAK_VOID | 15m |
//! | TRIGGERED LevelEvent (CONFIRMATION) | SB·RF HELD ∨ BREAK_FAIL, RB·SX ACCEPT | sTF event | the event | 1 sTF bar | pair / RISK (T11) | sTF |
//! | new k_trail swing (CONVICTION) | TRIGGERED | pivot > I, close in build zone · sTF bar | pivot confirmed by the latest sTF close | 1 sTF bar | RISK / pair (T11) | sTF |
//!
//! Degradations (창·결손에서의 진입): sTF GAPPED → no stage (T94); 15m or 5m GAPPED → no SCOUT
//! (the card starts at CONFIRMATION); 1m MISSING → SCOUT from 5m events only, RB/SX `departure_ok`
//! from `lsm.sep_5m` 5m bars ([`TriggerHit::degraded`]); CONVICTION reads sTF bars only and is
//! unaffected. BOOK MISSING is an intent matter (`crate::intent`).
//!
//! Consumption ([`TriggerLedger`]): evaluating the same bars again yields the same event and key;
//! consuming it twice is a no-op (T06), and an entry is never removed (T18). An expired time box
//! is not consumable. Invalidation first (T11): an invalidating sTF event on the card's track decided
//! on a bar closing no earlier than the trigger bar refuses the hit. [`evaluate_same_bar_order`] is
//! the T10 rule for fills and stops inside one bar.
//!
//! Decisions (canon silent):
//! - **Consume key without `card_id`.** Key = digest of (track, sTF, episode, touch, card kind,
//!   event, trigger TF, bar close). T18 forbids reusing a past trigger after a stop "새 사건 필요":
//!   a replacement card (new `card_id`) on the same episode must not re-consume the old event, so
//!   the key names the market event and the card kind, not the card.
//! - **Latest bar only.** SB/RF triggers are read on the latest bar of each slice (the event of this
//!   barrier); older bars are not replayed into new hits (no retroactive entry, I15 · T93). RB/SX
//!   search the episode's 15m bars because their box lasts until TRIGGERED / BREAK_FAIL / TTL.
//! - **Sweep window counts the sweep bar as bar 1**: the reclaim close lies within bars
//!   `[sweep, sweep + trig.sweep_reclaim_bars − 1]`, and must be the first close back (the bar swept
//!   itself or the bar before closed ≤ lo), so a run of closes above lo is one event, not five.
//! - **5m R(bar)** is the PB-CORE REJECT shape evaluated on a 5m bar with `lsm.shape_k`.
//! - **RECLAIM (SB-S / RF-U) is a crossing**: previous 5m close ≤ lo, current > lo, in a bar opening
//!   after the sTF break close ("선행 이탈 없이 단순 밴드 안 가격" is the forbidden substitute).
//! - **departure_ok for RB/SX SCOUT is computed here** from bars after the 15m break (SC-CORE note
//!   "돌파 뒤 확정 1m 봉 3개"), not read from the sTF `LsmState.departure_ok`, which counts from
//!   the sTF break (L11) and does not exist while the sTF is still TESTING. The hit's
//!   `available_at` is the later of the break bar and the departure bar.
//! - **Time boxes start at the first boundary at or after `available_at`** (a partly elapsed bar is
//!   not counted); the end is exclusive.
//! - **CONVICTION "새 HL"** = the `mgmt.k_trail` pivot low confirmed by the latest sTF close, after
//!   TRIGGERED, strictly above the previous pivot low and above I (short: pivot high below the
//!   previous and below I). "현재가" is that confirming sTF close (the barrier price).
//! - **CONVICTION event** = `NEW_SWING_CONFIRMED` (PB-CORE row added 2026-09-26, lead decision),
//!   distinct from `PULLBACK_RESUME` (the PYRAMID ② close through the correction's LH / HL).
//! - **Invalidators** (stage table 취소 조건): SB · RF, and RB · SX after ACCEPT, stop on CLOSE_BREAK
//!   (RISK) and ACCEPT (pair); RB · SX before ACCEPT stop on HELD, BREAK_FAIL, BREAK_VOID; every card
//!   on LEVEL_EXPIRE. Window, kill, TTL and mark-through-E cancels belong to the book / intent.
mod ambiguity;
mod confirm;
mod context;
mod ledger;
mod policy;
mod scout;
mod series;

use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;
use crypto_domain::level::LevelEvent;
use crypto_domain::num::{NumError, Px, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::time::{Tf, TimeError};
use crypto_domain::trigger::TriggerEvent;
use crypto_map::lsm::LsmError;

pub use ambiguity::{SameBarOrder, SameBarReach, evaluate_same_bar_order};
pub use context::{CardContext, TrackFacts};
pub use ledger::{Consumption, ScoutKey, TriggerLedger, TriggerLedgerSnapshot};
pub use policy::{
    ConfirmationPricing, EntryPolicy, EntryRules, SideSlotPolicy, validate_entry_policy,
    validate_entry_rules,
};
pub use series::{CONSUME_KEY_TAG, ConsumeKeyFields, compute_consume_key};

/// Why a trigger evaluation was refused (malformed input, never a market outcome).
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum TriggerError {
    #[error("entry policy: {rule}")]
    Policy { rule: &'static str },
    #[error("trigger input: {rule}")]
    Input { rule: &'static str },
    #[error(transparent)]
    Lsm(#[from] LsmError),
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Time(#[from] TimeError),
    #[error(transparent)]
    Contract(#[from] ContractError),
}

fn input_error(rule: &'static str) -> TriggerError {
    TriggerError::Input { rule }
}

/// A confirmed bar and the instant it became available (≥ its close; live = receipt, replay = PIT).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TriggerBar {
    pub bar: Bar,
    pub available_at: Ts,
}

/// Capability of one bar feed (창·결손에서의 진입: GAPPED, MISSING and STALE all read `Missing`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum FeedStatus {
    Ready,
    Missing,
}

/// Bars of one timeframe up to the decision barrier (a READY slice is contiguous, oldest first).
#[derive(Debug, Clone, Copy)]
pub struct FeedSlice<'a> {
    pub status: FeedStatus,
    pub bars: &'a [TriggerBar],
}

/// Trigger-TF and sTF feeds of the card's symbol. Slices should reach back to the episode start
/// (the RB/SX search reads the whole episode; one bar before it gives the pre-state) and, for the
/// sTF, far enough for two `mgmt.k_trail` pivots.
#[derive(Debug, Clone, Copy)]
pub struct TriggerFeed<'a> {
    pub m1: FeedSlice<'a>,
    pub m5: FeedSlice<'a>,
    pub m15: FeedSlice<'a>,
    /// Card sTF bars.
    pub stf: FeedSlice<'a>,
    /// `A_trig` = Wilder ATR14 of the confirmed 15m bars (§3 척도); `None` → no ε_trig.
    pub atr_15m_f64: Option<f64>,
}

/// Everything one stage evaluation reads besides the card and the policy.
#[derive(Debug, Clone, Copy)]
pub struct StageInputs<'a> {
    pub decision_at: Ts,
    pub feed: TriggerFeed<'a>,
    /// The card's TRIGGERED `LevelEvent` (CONFIRMATION).
    pub triggered_by: Option<&'a LevelEvent>,
    /// The card track's `LevelEvent`s near the barrier (T11 invalidation first).
    pub level_events: &'a [LevelEvent],
}

/// A qualifying trigger of one stage.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TriggerHit {
    pub stage: EntryStage,
    pub event: TriggerEvent,
    /// Exclusive end of the stage time box; `None` = until TRIGGERED · BREAK_FAIL · TTL (RB/SX
    /// SCOUT). The intent also stops at the card TTL.
    pub valid_until: Option<Ts>,
    /// `departure_ok` was read from 5m bars because 1m is MISSING (card tag).
    pub degraded: bool,
    /// D-96 ⓑ: middle `(high + low) / 2` of the qualifying bar (CONFIRMATION · CONVICTION) — the
    /// `RETRACE` cap; `None` for SCOUT.
    pub retrace_px: Option<Px>,
}

/// Why a stage has no qualifying event now.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum NoTrigger {
    /// sTF bar GAPPED: no new stage (T94).
    StfGapped,
    /// 15m or 5m GAPPED: no SCOUT, CONFIRMATION first.
    ScoutFeedGapped,
    /// No usable ATR_15m for ε_trig.
    TriggerAtrMissing,
    /// SX-C / RB-C are disabled (D-31, T33).
    VariantDisabled,
    /// GAP_THROUGH episode: no breakout SCOUT (T95).
    GappedEpisode,
    PhaseNotEligible,
    NotTriggered,
    NoQualifyingEvent,
    /// The time box ended at or before the barrier.
    Expired,
    /// An invalidating sTF event beat the trigger (T11).
    Invalidated,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Qualification {
    Qualified(TriggerHit),
    NotQualified(NoTrigger),
}

type Found = Result<TriggerHit, NoTrigger>;

fn validate_feed(feed: &TriggerFeed<'_>, stf: Tf, decision_at: Ts) -> Result<(), TriggerError> {
    series::validate_series(&feed.m1, Tf::M1, decision_at)?;
    series::validate_series(&feed.m5, Tf::M5, decision_at)?;
    series::validate_series(&feed.m15, Tf::M15, decision_at)?;
    series::validate_series(&feed.stf, stf, decision_at)
}

/// Qualifying event of `stage` for `ctx` at `inputs.decision_at` (module doc).
pub fn qualify_stage(
    ctx: &CardContext,
    stage: EntryStage,
    inputs: &StageInputs<'_>,
    policy: &EntryRules<'_>,
) -> Result<Qualification, TriggerError> {
    validate_entry_rules(policy)?;
    ctx.validate()?;
    validate_feed(&inputs.feed, ctx.stf, inputs.decision_at)?;
    if inputs.feed.stf.status == FeedStatus::Missing {
        return Ok(Qualification::NotQualified(NoTrigger::StfGapped));
    }
    let found = match stage {
        EntryStage::Scout => scout::qualify_scout(ctx, inputs, policy)?,
        EntryStage::Confirmation => confirm::qualify_confirmation(ctx, inputs, policy)?,
        EntryStage::Conviction => confirm::qualify_conviction(ctx, inputs, policy)?,
    };
    let hit = match found {
        Ok(hit) => hit,
        Err(reason) => return Ok(Qualification::NotQualified(reason)),
    };
    if hit.valid_until.is_some_and(|end| inputs.decision_at >= end) {
        return Ok(Qualification::NotQualified(NoTrigger::Expired));
    }
    if confirm::is_invalidated_since(ctx, &hit.event, inputs) {
        return Ok(Qualification::NotQualified(NoTrigger::Invalidated));
    }
    Ok(Qualification::Qualified(hit))
}
