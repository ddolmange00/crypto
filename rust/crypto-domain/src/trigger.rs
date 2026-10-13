//! Trigger, entry intent and thesis signal contracts (ARCHITECTURE.md §2 `TriggerEvent` ·
//! `EntryIntent` · `ThesisSignal`; STRATEGY §5 PB-CORE 공통 트리거 문법 · SC-CORE 단계표 ·
//! 논지 = 짝 발화; §9 EXEC-00 · EXEC-01). No IO.
use serde::{Deserialize, Serialize};

use crate::bar::BarRef;
use crate::error::{ContractError, ensure};
use crate::ids::{CampaignId, CardId, Digest32, EpisodeId, RecipeId, ViewId, canonical_digest};
use crate::level::LevelEventKey;
use crate::num::{Px, Ts};
use crate::scenario::{EntryStage, ZoneBand};
use crate::symbol::{Side, Symbol};
use crate::time::Tf;

/// Hash tag of [`EntryIntentBody`] (§5-6 tag form `crypto.v3.<Object>.v<N>`).
pub const ENTRY_INTENT_TAG: &str = "crypto.v3.EntryIntent.v1";

/// Trigger grammar events (PB-CORE 공통 트리거 문법 table, every name in its 사건 column).
/// `NEW_SWING_CONFIRMED` (sTF new HL / LH confirmed with `mgmt.k_trail` beyond I) is the CONVICTION
/// qualifier of the SC-CORE stage table; `PULLBACK_RESUME` is the close through the correction's
/// internal LH / HL (PYRAMID ②). The E_rt breach is a protection concept, not a trigger.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum TriggerEventKind {
    LevelApproach,
    LevelLeave,
    Touch,
    CloseBreak,
    GapThrough,
    Accept,
    RetestHold,
    RetestReject,
    Reject,
    SweepReclaim,
    SweepReturn,
    Depart,
    Reclaim,
    BreakFail,
    BreakVoid,
    TestTimeout,
    PullbackResume,
    NewSwingConfirmed,
    Invalidate,
    Stale,
    Expire,
}

/// Price basis a trigger used (EXEC-01: observed bar price for setup and confirmed-bar events,
/// the designated mid for cost, bid/ask with depth for simulated execution, mark for equity and
/// liquidation). The canon names the four bases but not their codes.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum PriceBasis {
    Bar,
    Mid,
    Book,
    Mark,
}

/// Order ambiguity recorded instead of assuming the best path (T10); `ORDER_AMBIGUOUS` is the
/// only named case (same-1m-bar fill/stop order, SCR re-run over one).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Ambiguity {
    OrderAmbiguous,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TriggerEventFields {
    pub card_id: CardId,
    pub recipe_id: RecipeId,
    pub event: TriggerEventKind,
    pub trigger_tf: Tf,
    pub bar_ref: BarRef,
    pub price_basis: PriceBasis,
    pub available_at: Ts,
    pub consume_key: Digest32,
    pub ambiguity: Option<Ambiguity>,
}

fn check_trigger_event(fields: &TriggerEventFields) -> Result<(), ContractError> {
    const OBJECT: &str = "TriggerEvent";
    ensure(
        fields.bar_ref.tf == fields.trigger_tf,
        OBJECT,
        "bar_ref is a trigger_tf bar",
    )?;
    ensure(
        fields.available_at >= fields.bar_ref.close_time,
        OBJECT,
        "available_at >= close of the trigger bar",
    )
}

validated_contract!(
    /// Trigger observation of a card; consumed once per `consume_key`.
    #[derive(Debug, Clone, PartialEq, Eq)]
    TriggerEvent,
    TriggerEventFields,
    check_trigger_event
);

/// Post-only limit policy of a stage or add (EXEC-00 2·3): peg to the best quote inside
/// `min(cap, p*)` (long) / `max(floor, p*_short)` (short); a missing BOOK means a fixed price at
/// that bound (`peg_to_best = false`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LimitPolicy {
    pub side: Side,
    pub post_only: bool,
    pub peg_to_best: bool,
    /// Long cap / short floor (zone edge ± 0.15·A_s, build zone edge …).
    pub cap_px: Px,
    /// Room-limit price p* (long) / p*_short (short).
    pub room_limit_px: Px,
    pub time_box_end: Ts,
    /// D-57 ② touch peg (CONFIRMATION · CONVICTION under `entry.confirmation_pricing = TOUCH`):
    /// the order pegs to the best quote itself (long best_bid, short best_ask; without a BOOK one
    /// tick inside the last trade), not bounded by `cap_px` or p*; the caller re-runs the room
    /// gate at every peg price and cancels the stage when it fails. Absent (`false`) on every
    /// zone-capped intent, so their sealed bytes are unchanged.
    #[serde(default, skip_serializing_if = "is_false")]
    pub touch_peg: bool,
}

fn is_false(value: &bool) -> bool {
    !*value
}

impl LimitPolicy {
    /// Worst allowed order price: long `min(cap, p*)`, short `max(floor, p*_short)` (I17).
    pub fn price_bound(&self) -> Px {
        match self.side {
            Side::Long => self.cap_px.min(self.room_limit_px),
            Side::Short => self.cap_px.max(self.room_limit_px),
        }
    }
}

/// Content of an entry intent; `intent_hash` is its canonical digest.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EntryIntentBody {
    /// Full bundle identity; None decodes historical/primitive records, never new runtime entry.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub package: Option<Box<crate::strategy_activation::PackagePin>>,
    pub card_id: CardId,
    pub symbol: Symbol,
    pub stage: EntryStage,
    pub side: Side,
    pub zone_band: ZoneBand,
    pub limit_policy: LimitPolicy,
    pub expiry: Ts,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EntryIntentFields {
    pub body: EntryIntentBody,
    pub intent_hash: Digest32,
}

fn check_entry_intent(fields: &EntryIntentFields) -> Result<(), ContractError> {
    const OBJECT: &str = "EntryIntent";
    let body = &fields.body;
    ensure(
        body.limit_policy.side == body.side,
        OBJECT,
        "limit policy side = intent side",
    )?;
    ensure(
        body.zone_band.lo <= body.zone_band.hi,
        OBJECT,
        "zone band lo <= hi",
    )?;
    ensure(
        canonical_digest(ENTRY_INTENT_TAG, body)? == fields.intent_hash,
        OBJECT,
        "intent_hash = canonical digest of the body (idempotency key = content, N6)",
    )
}

validated_contract!(
    /// Scenario → campaign entry intent (stage = SC-CORE 단계표 closed enum).
    #[derive(Debug, Clone, PartialEq, Eq)]
    EntryIntent,
    EntryIntentFields,
    check_entry_intent
);

impl EntryIntent {
    /// Seals `body` with its content digest.
    pub fn seal(body: EntryIntentBody) -> Result<EntryIntent, ContractError> {
        let intent_hash = canonical_digest(ENTRY_INTENT_TAG, &body)?;
        EntryIntent::try_from(EntryIntentFields { body, intent_hash })
    }
}

/// `ThesisSignal.kind` (SC-CORE 논지 = 짝 발화: pair fired = thesis death; RISK = one opposite
/// BEYOND close; RISK_CLEARED = BREAK_FAIL back to mid).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ThesisSignalKind {
    PairFired,
    Risk,
    RiskCleared,
}

/// Pinned geometry reference: the first-fill episode the thesis is judged on.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PinnedEpisode {
    pub view_id: ViewId,
    pub stf: Tf,
    pub episode_id: EpisodeId,
}

/// crypto-scenario::thesis → crypto-campaign::thesis_health.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ThesisSignal {
    pub campaign_id: CampaignId,
    pub kind: ThesisSignalKind,
    pub level_event: LevelEventKey,
    pub pinned_episode: PinnedEpisode,
}
