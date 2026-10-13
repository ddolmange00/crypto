//! Payload objects of the kernel's durable transitions (ARCHITECTURE §6-1 kinds; §5-6 canonical
//! subset). Some domain objects carry statistics (`f64`); their payloads are the projections below
//! with prices as e8 integers and statistics dropped. Ids are the domain id types, which serialize
//! as 16 lowercase hex digits (lead decision 2026-09-27) — the replay lines' convention
//! (`crate::replay::lines`), whose revision line is the payload of the `Scenario*` kinds.
use crypto_domain::campaign::{BuildPhase, ExitReason, LayerKind, ManageAction, ManageRule};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::{CampaignId, CardId, EpisodeId, LevelTrackId, ReservationId, TouchId};
use crypto_domain::level::{HeldShape, LevelEvent, LevelEventKind, LsmRow};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{FillArm, MarkSource, ProtectionStatus};
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, Rank};
use serde::Serialize;

pub use super::funding::correction::{FundingCorrectionPayload, FundingHold};

use crate::replay::lines::view_ref;

pub const LEVEL_EVENT_SCHEMA: &str = "crypto.v3.kernel.level_event.v1";

pub const FUNDING_SETTLED_SCHEMA: &str = "crypto.v3.kernel.funding_settled.v1";

/// One durable selection even when no campaign was exposed. Money uses e16 text, not JSON i128.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingSettledPayload {
    pub schema: String,
    pub source: crypto_domain::funding::FundingSource,
    pub postings: Vec<FundingPosting>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingPosting {
    pub campaign_id: CampaignId,
    pub pin: crypto_domain::campaign::CampaignPin,
    pub side: Side,
    pub inventory_e8: i64,
    pub notional_e16: String,
    pub amount_e16: String,
}

/// `LevelEvent` (§6-1).
#[derive(Debug, Clone, Serialize)]
pub struct LevelEventPayload {
    pub schema: &'static str,
    pub symbol: Symbol,
    pub stf: Tf,
    pub track_id: LevelTrackId,
    pub view: String,
    pub kind: LevelEventKind,
    pub lsm_row: LsmRow,
    pub held_shape: Option<HeldShape>,
    pub gapped: bool,
    pub retest_hold: bool,
    pub retest: bool,
    pub episode_id: EpisodeId,
    pub touch_id: Option<TouchId>,
    pub bar_open_us: i64,
    pub bar_close_us: i64,
    pub available_at_us: i64,
}

pub fn build_level_event_payload(symbol: Symbol, event: &LevelEvent) -> LevelEventPayload {
    LevelEventPayload {
        schema: LEVEL_EVENT_SCHEMA,
        symbol,
        stf: event.stf,
        track_id: event.track_id,
        view: view_ref(event.view_id),
        kind: event.kind,
        lsm_row: event.lsm_row,
        held_shape: event.held_shape,
        gapped: event.gapped,
        retest_hold: event.retest_hold,
        retest: event.retest,
        episode_id: event.episode_id,
        touch_id: event.touch_id,
        bar_open_us: event.bar_ref.open_time.0,
        bar_close_us: event.bar_ref.close_time.0,
        available_at_us: event.available_at.0,
    }
}

/// `MapRevision` (§6-1): the view set a lane close applied.
#[derive(Debug, Clone, Serialize)]
pub struct MapRevisionPayload {
    pub symbol: Symbol,
    pub stf: Tf,
    /// Count of applied closes of the symbol so far (card `pin.map_revision`).
    pub map_revision: u64,
    /// `(view, lo_e8, hi_e8)` in view-id order.
    pub views: Vec<(String, i64, i64)>,
}

/// `CapabilityDegraded` / `CapabilityRecovered` (§6-1).
#[derive(Debug, Clone, Serialize)]
pub struct CapabilityPayload {
    pub symbol: Option<Symbol>,
    pub capability: Capability,
    pub state: CapabilityState,
}

/// `EventQuarantined` (§5-9, T104) with 16-hex / 64-hex ids.
#[derive(Debug, Clone, Serialize)]
pub struct QuarantinePayload {
    pub event_id: String,
    pub symbol: Symbol,
    pub panic_hash: String,
    pub panics: u8,
}

/// `OrderIntent` / `ShadowOrderCreated` of a risk-increasing stage order.
#[derive(Debug, Clone, Serialize)]
pub struct OrderPayload {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub recipe: Option<crypto_domain::ids::RecipeVersion>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub package: Option<Box<crypto_domain::strategy_activation::PackagePin>>,
    pub symbol: Symbol,
    pub campaign_id: CampaignId,
    /// The stage's card (`None` for a risk-reducing order).
    pub card_id: Option<CardId>,
    pub intent_hash: String,
    pub side: Side,
    pub stage: Option<EntryStage>,
    /// BUILD stage or PYRAMID layer of a risk-increasing order (`None` for a reduce).
    pub layer_kind: Option<LayerKind>,
    pub reduce_only: bool,
    pub qty_e8: i64,
    pub limit_e8: Option<i64>,
    pub emergency_e8: i64,
    pub time_box_end_us: Option<i64>,
    pub kill_epoch: u64,
}

/// `ShadowOrderCanceled` (cancel, expiry, kill) of a working order.
#[derive(Debug, Clone, Serialize)]
pub struct OrderClosedPayload {
    pub source_id: crypto_domain::ids::Digest32,
    pub symbol: Symbol,
    pub campaign_id: CampaignId,
    pub intent_hash: String,
    pub cause: String,
    pub booked_e8: i64,
}

/// `FillObserved` (§6-1).
#[derive(Debug, Clone, Serialize, serde::Deserialize)]
pub struct FillPayload {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub accounting: Option<FillAccountingSource>,
    pub symbol: Symbol,
    pub campaign_id: CampaignId,
    pub intent_hash: String,
    pub side: Side,
    pub reduce: bool,
    pub cause: String,
    pub qty_e8: i64,
    pub px_e8: i64,
    pub arm: FillArm,
    pub fee_e16: String,
    pub filled_at_us: i64,
    pub inventory_after_e8: i64,
    /// The layer an increase fill opened (`None` for a reduce).
    pub layer_kind: Option<LayerKind>,
}

/// Immutable original receipt and allocation context for I43 held-interval reconstruction.
#[derive(Debug, Clone, Serialize, serde::Deserialize)]
pub struct FillAccountingSource {
    pub fill: crypto_domain::shadow::ShadowFill,
    pub target: crypto_campaign::accounting::FillTarget,
    pub liquidity: crypto_campaign::accounting::Liquidity,
    pub pin: crypto_domain::campaign::CampaignPin,
}

/// `CampaignOpened` / `CampaignClosed` (§6-1).
#[derive(Debug, Clone, Serialize)]
pub struct CampaignPayload {
    pub entry_card_revision: crypto_domain::ids::Revision,
    pub current_management_scenario_revision: crypto_domain::ids::Revision,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub entry_recipe: Option<crypto_domain::ids::RecipeVersion>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub package: Option<Box<crypto_domain::strategy_activation::PackagePin>>,
    pub symbol: Symbol,
    pub campaign_id: CampaignId,
    pub card_id: CardId,
    pub side: Side,
    pub stf: Tf,
    pub alignment: Alignment,
    pub rank: Rank,
    pub r0_plan_e16: String,
    pub build: BuildPhase,
    pub realized_e16: String,
    pub fees_e16: String,
    /// Σ signed funding booked on the campaign (`super::funding`; paid > 0).
    pub funding_e16: String,
    pub exit: Option<ExitReason>,
}

/// `ProtectionArmed` / `ProtectionMoved` / `ProtectionTriggered` / `ProtectionSourceChanged`.
#[derive(Debug, Clone, Serialize)]
pub struct ProtectionPayload {
    pub symbol: Symbol,
    pub campaign_id: CampaignId,
    pub side: Side,
    pub realtime_stop_e8: i64,
    pub realtime_version: u64,
    pub close_stop_e8: Option<i64>,
    pub close_version: Option<u64>,
    pub status: ProtectionStatus,
    pub mark_source: MarkSource,
    /// ProtectionTriggered: the breached minute and the fill price.
    pub minute_open_us: Option<i64>,
    pub fill_e8: Option<i64>,
    pub late: bool,
    /// Protection backlog eviction alert (absent otherwise).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub evicted: Option<EvictionPayload>,
}

/// Unjudged protection minutes evicted from the backlog (never judged).
#[derive(Debug, Clone, Copy, Serialize)]
pub struct EvictionPayload {
    pub first_open_us: i64,
    pub last_open_us: i64,
    pub minutes: u64,
}

/// `ManageIntent` (§6-1): the decision bundle of one evaluation.
#[derive(Debug, Clone, Serialize)]
pub struct ManagePayload {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub scenario_change_request: Option<crypto_domain::scenario::ScenarioChangeRequest>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub scenario_change_revision: Option<crypto_domain::ids::Revision>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub scenario_change_refusal: Option<String>,
    pub symbol: Symbol,
    pub campaign_id: CampaignId,
    pub rule: ManageRule,
    pub reason: String,
    pub actions: Vec<ManageAction>,
    pub exit: Option<ExitReason>,
    pub reduce_e8: Option<i64>,
    pub limit_e8: Option<i64>,
    pub close_stop_candidate_e8: Option<i64>,
    pub decided_at_us: i64,
}

/// `TriggerObserved` / `EntryIntent` (§6-1): a stage's qualifying trigger and its posting.
#[derive(Debug, Clone, Serialize)]
pub struct EntryPayload {
    pub symbol: Symbol,
    pub card_id: CardId,
    pub stage: EntryStage,
    pub decision: String,
    pub trigger_close_us: i64,
    pub limit_e8: Option<i64>,
    pub emergency_e8: Option<i64>,
    pub qty_e8: Option<i64>,
    /// D-74: the stage's entry score (playbook, regime, every feature, tilt, p, expected R, tier);
    /// absent with the score layer off, so earlier records keep their bytes.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub score: Option<crypto_scenario::score::ScoreReading>,
}

/// `CapitalReserved` / `CapitalReleased` (§6-1).
#[derive(Debug, Clone, Serialize)]
pub struct CapitalPayload {
    pub symbol: Symbol,
    pub campaign_id: CampaignId,
    pub kind: LayerKind,
    pub reservation_id: ReservationId,
    pub qty_e8: i64,
    pub u_e8: i64,
    pub reason: String,
}
