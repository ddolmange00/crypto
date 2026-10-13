//! Campaign, layer and management-decision contracts (ARCHITECTURE.md §2 · §5-10 포지션 pin;
//! STRATEGY §6 MGMT-00 · MGMT-01 · MGMT-06). No IO.
use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};

use crate::error::{ContractError, ensure};
use crate::ids::{CampaignId, CardId, Digest32, LayerId, RecipeVersion, Revision, ViewId};
use crate::num::{Money, Px, Qty, Ts};
use crate::scenario::EntryStage;
use crate::shadow::ProtectionState;
use crate::symbol::{Side, Symbol};

/// Campaign lifecycle (MGMT-01: PLANNED / WORKING / OPEN / REDUCING / CLOSED / INVALIDATED).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum CampaignLifecycle {
    Planned,
    Working,
    Open,
    Reducing,
    Closed,
    Invalidated,
}

/// Build axis of management (MGMT-00: SCOUT_ONLY · BUILDING · BUILT · PYRAMIDED(n)).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum BuildPhase {
    ScoutOnly,
    Building,
    Built,
    Pyramided(u8),
}

/// Position pin fixed when the campaign opens (ARCHITECTURE.md §5-10: map_revision · card
/// revision · recipe versions · 정책 버전 · config_hash · release_bundle_id). A new package never
/// changes an open campaign; only an explicit migration does.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CampaignPin {
    /// Full bundle identity; None decodes historical/primitive records, never new runtime entry.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub package: Option<Box<crate::strategy_activation::PackagePin>>,
    /// Actual recipe of the first approved entry, distinct from the allowed recipe set.
    /// None preserves historical decoding and grants no recipe-management authority.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub entry_recipe: Option<RecipeVersion>,
    pub card_id: CardId,
    pub card_revision: Revision,
    pub map_revision: Revision,
    pub recipe_versions: Vec<RecipeVersion>,
    pub policy_version: String,
    pub config_hash: Digest32,
    pub release_bundle_id: Digest32,
}

/// What a layer filled: a BUILD stage or PYRAMID ①/② (MGMT-03).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum LayerKind {
    Build(EntryStage),
    Pyramid(u8),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LayerFields {
    pub layer_id: LayerId,
    pub kind: LayerKind,
    pub qty: Qty,
    pub avg_px: Px,
    /// `u(P)` per unit: `|P − E| + slip + f_m·P + f_t·E` in price units (RISK-00 1).
    pub u_px: Px,
    pub filled_at: Ts,
}

fn check_layer(fields: &LayerFields) -> Result<(), ContractError> {
    const OBJECT: &str = "Layer";
    ensure(
        fields.qty.0 > 0,
        OBJECT,
        "qty > 0 (filled quantity only, T15)",
    )?;
    ensure(fields.avg_px.0 > 0, OBJECT, "avg_px > 0")?;
    ensure(fields.u_px.0 > 0, OBJECT, "u(P) > 0")?;
    ensure(
        !matches!(fields.kind, LayerKind::Pyramid(n) if n == 0 || n > 2),
        OBJECT,
        "PYRAMID layer is 1 or 2 (n < 2 before the add, MGMT-03)",
    )
}

validated_contract!(
    /// Filled layer; `R_filled` sums `q · u(P)` over the BUILD layers (PYRAMID risk is separate).
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    Layer,
    LayerFields,
    check_layer
);

impl Layer {
    /// `q_i · u_i` (Money e16).
    pub fn risk(&self) -> Money {
        Money::notional(self.u_px, self.qty)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PromotionRecord {
    pub at: Ts,
    pub from_revision: Revision,
    pub to_revision: Revision,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CampaignFields {
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub side: Side,
    pub lifecycle: CampaignLifecycle,
    /// Entry pin, permanent for the campaign.
    pub entry_card_pin: CampaignPin,
    /// Changed only by an explicit scenario revision (PROMOTE / REPLAN).
    pub current_management_scenario_revision: Revision,
    /// Plan 1R, fixed for the whole campaign (RISK-00 1).
    pub r0_plan: Money,
    /// `R_filled = Σ q_i · u_i` over the BUILD layers, `≤ R0_plan` (RISK-00 1, T36). PYRAMID layer
    /// risk is kept apart: it is bounded by the MGMT-03 layer cap and the campaign emergency-loss
    /// line against `E_rt` (I7), not summed here (`crypto-campaign::reservation` module doc).
    pub r_filled: Money,
    pub build_state: BuildPhase,
    pub layers: Vec<Layer>,
    pub realized: Money,
    pub unrealized: Money,
    pub protection: ProtectionState,
    pub cost_budget: Money,
    pub cost_spent: Money,
    pub promotion_history: Vec<PromotionRecord>,
    /// MGMT-01 R7 latch: runner 0, PROMOTE and PYRAMID forbidden.
    pub htf_reversal_latch: bool,
}

fn check_campaign(fields: &CampaignFields) -> Result<(), ContractError> {
    const OBJECT: &str = "Campaign";
    ensure(fields.r0_plan.0 > 0, OBJECT, "R0_plan > 0")?;
    ensure(
        fields.r_filled.0 >= 0 && fields.r_filled <= fields.r0_plan,
        OBJECT,
        "0 <= R_filled <= R0_plan (RISK-00 1, T36)",
    )?;
    let mut build_risk = Money(0);
    for layer in fields
        .layers
        .iter()
        .filter(|layer| matches!(layer.kind, LayerKind::Build(_)))
    {
        build_risk = build_risk.checked_add(layer.risk())?;
    }
    ensure(
        build_risk == fields.r_filled,
        OBJECT,
        "R_filled = Σ q_i · u_i over filled BUILD layers (PYRAMID risk is separate)",
    )?;
    ensure(
        fields.protection.campaign_id == fields.campaign_id
            && fields.protection.side == fields.side,
        OBJECT,
        "protection belongs to this campaign and side",
    )?;
    ensure(
        fields.cost_budget.0 >= 0 && fields.cost_spent.0 >= 0,
        OBJECT,
        "cost budget and spend are not negative",
    )
}

validated_contract!(
    /// Campaign state (entry pin and management revision kept apart, MGMT-06).
    #[derive(Debug, Clone, PartialEq, Eq)]
    Campaign,
    CampaignFields,
    check_campaign
);

/// Previous-step summary scenario::arbitrate reads (never a live campaign reference, T137).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CampaignView {
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub side: Side,
    pub lifecycle: CampaignLifecycle,
    pub entry_card_pin: CampaignPin,
    pub entry_view: ViewId,
    pub target_view: ViewId,
    pub layer_count: u32,
    pub total_qty: Qty,
}

/// Thesis health layers (MGMT-00).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ThesisHealth {
    EmergencyFail,
    HardInvalidation,
    ThesisDegrade,
    ContinuationProof,
}

/// Management target event (MGMT-00 T 사건; `REJECT` = REJECT(HELD), `NEAR_REJECT` = T1_NEAR_REJECT).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum TEvent {
    None,
    Approach,
    NearReject,
    Touch,
    Reject,
    CloseBreak,
    Accept,
    RetestHold,
    BreakFail,
    Expire,
    Leave,
}

/// Decision rows R0~R19 (MGMT-01, first-match).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum ManageRule {
    R0,
    R1,
    R2,
    R3,
    R4,
    R5,
    R6,
    R7,
    R8,
    R9,
    R10,
    R11,
    R12,
    R13,
    R14,
    R15,
    R16,
    R17,
    R18,
    R19,
}

/// Actions named in the MGMT-01 행동 묶음 column. `HOLD` and `ADD_BLOCK` are markers, not
/// effects; `REARM` is the R4 protection re-arm.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ManageAction {
    Reconcile,
    Cancel,
    Exit,
    Reduce,
    Rearm,
    AdjustProtection,
    Replan,
    Promote,
    Pyramid,
    Build,
    Hold,
    AddBlock,
}

/// `THESIS{…}` detail (MGMT-06).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ThesisDeath {
    AcceptAgainst,
    BreakFail,
    PairHeld,
    RetestReject,
    RetestHoldAgainst,
}

/// `T1_BREAK_FAIL{HALF|ALL}` (MGMT-06).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum RunnerPortion {
    Half,
    All,
}

/// `CHECKPOINT{REDUCE|EXIT}` (MGMT-06).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum CheckpointOutcome {
    Reduce,
    Exit,
}

/// Exit reasons, closed (MGMT-06 청산 사유). `HTF_REVERSAL` exists only for ablation arm ⑰; the
/// policy R7 reason `HTF_REVERSAL_DEGRADE` is not an exit reason.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ExitReason {
    KillFlatten,
    Emergency,
    Margin,
    Thesis(ThesisDeath),
    StructureStop,
    ScoutUnconfirmed,
    TacticalTp,
    T1NearReject,
    T1RejectRunner,
    /// `T1_FULL(AGAINST)`.
    T1Full,
    T1BreakFail(RunnerPortion),
    PyramidRetestFail,
    Checkpoint(CheckpointOutcome),
    HtfReversal,
    /// D-62 ①: an `E_rt` fill while `S_close` sits beyond the average entry on the profit side —
    /// a trailing take-profit, told apart from the loss-side `EMERGENCY`.
    TrailStop,
}

/// Exit reason plus the recovery suffix `_LATE` (MGMT-06; EXEC-00 6).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExitCause {
    pub reason: ExitReason,
    pub late: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ManageIntentFields {
    pub campaign_id: CampaignId,
    pub rule: ManageRule,
    pub actions: BTreeSet<ManageAction>,
    /// Set iff the bundle exits or reduces.
    pub exit: Option<ExitCause>,
    /// Set iff the bundle reduces (an EXIT closes the whole inventory).
    pub reduce_qty: Option<Qty>,
    pub decided_at: Ts,
}

fn check_manage_intent(fields: &ManageIntentFields) -> Result<(), ContractError> {
    const OBJECT: &str = "ManageIntent";
    use ManageAction as A;
    let has = |action| fields.actions.contains(&action);
    let reduces = has(A::Exit) || has(A::Reduce);
    ensure(
        !fields.actions.is_empty(),
        OBJECT,
        "one decision bundle per evaluation",
    )?;
    ensure(
        !(reduces && (has(A::Build) || has(A::Pyramid))),
        OBJECT,
        "a reducing bundle carries no increase (MGMT-01)",
    )?;
    ensure(
        !(has(A::Hold) && reduces),
        OBJECT,
        "HOLD keeps inventory: no EXIT or REDUCE with it",
    )?;
    ensure(
        fields.exit.is_some() == reduces,
        OBJECT,
        "exit cause is set iff the bundle exits or reduces",
    )?;
    ensure(
        fields.reduce_qty.is_some() == has(A::Reduce)
            && fields.reduce_qty.is_none_or(|qty| qty.0 > 0),
        OBJECT,
        "reduce_qty (> 0) is set iff the bundle reduces",
    )
}

validated_contract!(
    /// One decision bundle per evaluation (MGMT-01); `DecisionBundle` in ARCHITECTURE.md §2.
    #[derive(Debug, Clone, PartialEq, Eq)]
    ManageIntent,
    ManageIntentFields,
    check_manage_intent
);

/// ARCHITECTURE.md §2 names the same object `ManageIntent / DecisionBundle`.
pub type DecisionBundle = ManageIntent;
