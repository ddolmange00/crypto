//! Step ⑨ entries: open card → stage trigger → entry intent → sizing → feasibility → one
//! `allocate` over the step's candidates → BUILD reservation → approval → the effect request
//! (STRATEGY §5 SC-CORE 「진입 단계 × 카드」 · PB-CORE 트리거 문법; §8 RISK-00 · RISK-03 · RISK-06; §9
//! EXEC-00 1 · 2; ARCHITECTURE §1-3 rows `qualify` · `size_stage` · `allocate` · §5-5 ⑨; T06 T33
//! T44 T67 T68 T83 T93 T127).
//!
//! Per open card of a non-frozen symbol (card-id order), the first planned stage that is not
//! filled, not working and still open in the campaign budget is qualified
//! (`crypto_scenario::trigger::qualify_stage`) and, when it qualifies, priced and posted by
//! `crypto_scenario::intent::build_entry_intent` (the trigger is consumed there; a room-gate miss
//! at the actual limit is SKIPPED, T67). A posted intent becomes a `CapitalRequest` at its limit
//! and the card's E, sized (`crypto_campaign::sizing::size_stage_with`) and checked for
//! liquidation feasibility; the step's candidates go through one `allocate` with the joint
//! same-symbol line. An admitted candidate reserves its stage (`CampaignBudget::reserve_stage`),
//! gets its `CapitalGrant` at the current kill epoch and `approve_risk_increase`; the approval is
//! handed to ⑩ with the sealed post-only `OrderIntent`. Under genesis `KILL_ENTRIES` every
//! approval is refused (T127) and the reservation is released.
//!
//! Decisions (canon silent), besides the C60-10 probe's (spec, cost terms, ids):
//! - **Recipe** = first qualified, program-eligible candidate in the pinned declaration order.
//!   False/Unknown/no trigger permits the next candidate; common event consumption spans recipes.
//!   A card without a full package pin cannot increase risk. Five separate readiness judgments
//!   preserve compatibility, wired programs, decision inputs, common approval and research state.
//!   Activation alone does not grant permission; unsupported declarations keep explicit refusals.
//! - **Stage E** = the card's current `emergency_px` (the book re-prices it at TOUCH binding);
//!   `T1_near` = the gate's tick-aligned one.
//! - **BOOK MISSING** in replay: no quote, fixed edge (EXEC-00 BOOK row).
//! - **`campaign_id` = `card_id`** (same `u64`): a card opens at most one campaign and its id is
//!   already the replay-stable content digest of the card identity (`crypto_scenario::pairing`), so
//!   the campaign inherits a unique id. Ids are 16-hex strings on the wire (lead decision
//!   2026-09-27), so the full `u64` range digests without the former `>> 1` shift.
//! - **Equity snapshot** = init + realized (closed and open campaigns) − fees − funding + min(0,
//!   unrealized at the symbol's mark, else its last 1m close; ⚠-14) (`compute_equity_snapshot`),
//!   once per step.
//! - **D-53 SCOUT ladder**: a posted SCOUT becomes up to `card.scout_ladder` legs
//!   (`crypto_scenario::intent::build_scout_ladder`; AGAINST cards one leg). Every leg is its own
//!   candidate — own `CapitalRequest` (same `s_stage`, intent hash with the leg index), own layer,
//!   own reservation (`CampaignBudget::reserve_stage_leg`, leg share of the stage budget), own
//!   grant, approval and post-only order — so the effect gate's spent-intent guard, the one order
//!   per `(campaign, reservation)` / `(campaign, layer)` rule and every cancel (TRIGGERED, mark
//!   through E, TTL, kill, card RISK) apply per leg. Leg 1 keeps today's intent hash and layer;
//!   leg 1 below the venue minimums falls back to today's one-leg SCOUT; a deeper leg that cannot
//!   be sized, allocated or reserved is dropped (its share is not carried, T83) and only counted —
//!   the card's readiness judgments speak for leg 1.
use crypto_campaign::approval::ApprovedOrderIntent;
use crypto_campaign::feasibility::MarginClaim;
use crypto_campaign::reservation::{LadderSlot, PyramidFacts};
use crypto_campaign::sizing::SizedStage;
use crypto_domain::campaign::LayerKind;
use crypto_domain::capital::CapitalRequest;
use crypto_domain::ids::{CampaignId, CardId, LayerId, ReservationId};
use crypto_domain::level::EpisodeGeom;
use crypto_domain::num::{Money, Px, Ts};
use crypto_domain::scenario::{EntryStage, ScenarioCard, ZoneBand};
use crypto_domain::shadow::OrderIntent;
use crypto_domain::symbol::Symbol;
use crypto_domain::trigger::{EntryIntent, LimitPolicy};
use crypto_scenario::risk_geometry::CostTerms;

use crate::kernel::KernelError;
use crate::kernel::state::TargetPin;

mod approve;
pub mod arbitration;
pub(crate) mod external;
mod indicators;
mod package;
pub mod pyramid;
pub(crate) mod readiness;
mod sizing;
mod trigger;

/// Hash tag of a stage request's economic intent.
pub const STAGE_INTENT_TAG: &str = "crypto.v3.kernel.stage_intent.v1";
/// Hash tag of a deeper D-53 SCOUT ladder leg's economic intent (`(card, stage, leg, at)`; leg 1
/// keeps [`STAGE_INTENT_TAG`]).
pub const STAGE_LADDER_INTENT_TAG: &str = "crypto.v3.kernel.stage_ladder_intent.v1";
/// Layer id base of deeper SCOUT ladder legs (`base + leg index`): BUILD stages are 1..=3 and
/// PYRAMID layers `10 + n` (`pyramid.rs`), so a ladder leg never shares a layer.
pub(crate) const SCOUT_LADDER_LAYER_BASE: u64 = 20;

pub(crate) fn campaign_id_of(card_id: CardId) -> CampaignId {
    CampaignId(card_id.0)
}

fn campaign_error(detail: impl ToString) -> KernelError {
    KernelError::Campaign(detail.to_string())
}

/// What a PYRAMID candidate reserves beside its leg (`reservation::pyramid_limit`).
pub(crate) struct PyramidReservation {
    pub facts: PyramidFacts,
    pub funding: Money,
    pub campaign_loss_after: Money,
    /// ①: the flipped zone the layer rests in.
    pub retest_zone: Option<ZoneBand>,
}

/// One posted BUILD stage or planned PYRAMID layer competing for capital (one path, MGMT-03).
pub(crate) struct EntryCandidate {
    pub recipe: crypto_domain::ids::RecipeVersion,
    pub card: ScenarioCard,
    pub kind: LayerKind,
    pub limit_policy: LimitPolicy,
    pub request: CapitalRequest,
    pub sized: SizedStage,
    pub claim: MarginClaim,
    /// `L*` of the single-leg feasibility grant (the margin re-check at mark reads the max).
    pub leverage: u32,
    pub r0_plan: Money,
    pub terms: CostTerms,
    pub a_s: f64,
    pub grant_expiry: Ts,
    pub target: Option<TargetPin>,
    pub geometry: EpisodeGeom,
    /// `Some` for a PYRAMID layer (`pyramid` module).
    pub pyramid: Option<PyramidReservation>,
    /// D-73: a counter-trend CONFIRMATION opening its campaign carries the planned SCOUT budget.
    pub confirm_only_carry: bool,
    /// D-53 SCOUT ladder slot of a BUILD leg ([`LadderSlot::SINGLE`] otherwise).
    pub ladder: LadderSlot,
    /// D-8 ⓐ: the stage's entry-score expected R (e8), the first allocation key (`None` for
    /// PYRAMID and the unscored arms).
    pub expected_r_e8: Option<i64>,
}

/// A stage the intent builder posted, with the episode geometry of its trigger context.
#[derive(Clone)]
pub(crate) struct PostedStage {
    pub recipe: crypto_domain::ids::RecipeVersion,
    pub intent: EntryIntent,
    pub stage: EntryStage,
    pub card: ScenarioCard,
    pub terms: CostTerms,
    pub limit_px: Px,
    pub geometry: EpisodeGeom,
    /// D-53 SCOUT ladder leg ([`LadderSlot::SINGLE`] for every other stage and the one-leg arm).
    pub ladder: LadderSlot,
    /// D-54 size tier of the qualified stage; scales R0_plan when this stage opens the campaign.
    pub score_tier: crypto_scenario::score::SizeTier,
    /// D-73: a counter-trend CONFIRMATION whose SCOUT was withheld; opening the campaign, it
    /// carries the planned SCOUT budget once.
    pub confirm_only_carry: bool,
    /// D-8 ⓐ: the qualified stage's entry-score expected R (e8); `None` when unscored.
    pub expected_r_e8: Option<i64>,
}

/// An approved increase for ⑩.
pub(crate) struct ApprovedEntry {
    pub margin_source: crate::kernel::commitment::GrantedMarginSource,
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub kind: LayerKind,
    pub retest_zone: Option<ZoneBand>,
    pub layer_id: LayerId,
    pub reservation_id: ReservationId,
    pub u_px: Px,
    pub emergency_px: Px,
    pub order: OrderIntent,
    pub approval: ApprovedOrderIntent,
}
