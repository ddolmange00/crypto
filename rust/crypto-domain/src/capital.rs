//! Capital request / grant / denial (ARCHITECTURE.md §2; STRATEGY §5 SC-CORE · §8 RISK-00 · RISK-06). No IO.
//!
//! `RiskApproval` and `ApprovedOrderIntent` are not here: their `pub(crate)` constructors must
//! belong to the crate that mints them (crypto-campaign::approval), and a crate-private
//! constructor in crypto-domain could not be called from there.
use serde::{Deserialize, Serialize};

use crate::error::{ContractError, ensure};
use crate::ids::{CampaignId, Digest32, LayerId, ReservationId};
use crate::num::{E8, Money, Px, Qty, Rate, Ts};
use crate::symbol::{Side, Symbol, SymbolNotAllowed};

/// Named denial codes of STRATEGY §5 · §6 · §8 (closed). Refusals the canon states without a
/// code (below venue minimum T96, cost budget T40, PYRAMID risk limit T83, notional above the
/// modelled tier) are not given one here.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum DenialReason {
    /// Non-core symbol intent (§5 ⑧, RISK-00 5, T45).
    SymbolNotAllowed,
    /// Opposite-direction card while a campaign is open on the symbol (§5 충돌 해소, T70).
    OppositeCampaignOpen,
    /// Liquidation price inside the emergency line, or L* < 1 (§5, RISK-00 3, T84 · T131).
    LiqBeforeEmergency,
    /// Ranked out by the deterministic admission key (§5 배분, RISK-00 2, T73).
    CapacityRankedOut { rank: u32, remaining_margin: Money },
    /// Authority is `KILL_ENTRIES` (RISK-00 5, T43).
    KillEntries,
    /// Authority is `KILL_FLATTEN` (RISK-00 5, T88).
    KillFlatten,
    /// No mark source for the minute (EXEC-00 5, MGMT-01 R10).
    MarkUnavailable,
    /// Scheduled macro window (STATE-05, D-30).
    EventWindow,
    /// Data gap (MGMT-01 R10).
    DataGap,
    /// Room gate failed at the actual limit price (§5 여지 게이트, T67).
    RoomFail,
    /// Target below 3 × cost (§5 여지 게이트, T40).
    CostFail,
    /// I or E cannot be computed, or |entry − E| <= |entry − I| + tick (§5 ④, N11).
    IncompleteProfile,
    /// Unsupported state combination (COVER-01, MGMT-01 R10).
    UnknownUnsupported,
}

impl From<SymbolNotAllowed> for DenialReason {
    fn from(_: SymbolNotAllowed) -> Self {
        DenialReason::SymbolNotAllowed
    }
}

/// Size multipliers (RISK-00 1: `m_align`, `m_rank`; no clamp).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Multipliers {
    pub alignment: Rate,
    pub rank: Rate,
}

/// Feasibility checks a grant passed (RISK-00 3 · §5 청산 실행 가능성).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FeasibilityChecks {
    pub margin: bool,
    pub liquidation: bool,
    pub liquidity: bool,
    pub min_qty: bool,
    pub min_notional: bool,
    pub protection: bool,
    pub cost_budget: bool,
}

impl FeasibilityChecks {
    pub fn all_pass(&self) -> bool {
        self.margin
            && self.liquidation
            && self.liquidity
            && self.min_qty
            && self.min_notional
            && self.protection
            && self.cost_budget
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CapitalRequestFields {
    pub campaign_id: CampaignId,
    pub layer_id: LayerId,
    pub symbol: Symbol,
    pub side: Side,
    /// `r_fraction` of Equity_snapshot.
    pub risk_fraction: Rate,
    pub multipliers: Multipliers,
    /// `s_stage` (0.40 / 0.35 / 0.25) or the PYRAMID layer share.
    pub stage_fraction: Rate,
    pub limit_px: Px,
    pub emergency_px: Px,
    pub intent_hash: Digest32,
    pub requested_at: Ts,
}

fn check_capital_request(fields: &CapitalRequestFields) -> Result<(), ContractError> {
    const OBJECT: &str = "CapitalRequest";
    ensure(fields.risk_fraction.0 > 0, OBJECT, "risk_fraction > 0")?;
    ensure(
        fields.multipliers.alignment.0 > 0 && fields.multipliers.rank.0 > 0,
        OBJECT,
        "multipliers > 0",
    )?;
    ensure(
        fields.stage_fraction.0 > 0 && fields.stage_fraction.0 <= E8,
        OBJECT,
        "0 < stage_fraction <= 1",
    )?;
    let emergency_beyond_limit = match fields.side {
        Side::Long => fields.emergency_px < fields.limit_px,
        Side::Short => fields.emergency_px > fields.limit_px,
    };
    ensure(
        emergency_beyond_limit,
        OBJECT,
        "E lies beyond the limit price on the loss side",
    )
}

validated_contract!(
    /// One stage or add asks for capital; every stage is its own request (RISK-00 1).
    #[derive(Debug, Clone, PartialEq, Eq)]
    CapitalRequest,
    CapitalRequestFields,
    check_capital_request
);

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CapitalGrantFields {
    pub campaign_id: CampaignId,
    pub layer_id: LayerId,
    pub qty: Qty,
    pub feasibility: FeasibilityChecks,
    pub reservation_id: ReservationId,
    pub kill_epoch: u64,
    pub intent_hash: Digest32,
    pub expiry: Ts,
}

fn check_capital_grant(fields: &CapitalGrantFields) -> Result<(), ContractError> {
    const OBJECT: &str = "CapitalGrant";
    ensure(
        fields.qty.0 > 0,
        OBJECT,
        "qty > 0 (a sub-minimum leg is dropped, never raised)",
    )?;
    ensure(
        fields.feasibility.all_pass(),
        OBJECT,
        "every feasibility check passed (a failed one is a denial, not a smaller grant)",
    )?;
    ensure(fields.kill_epoch >= 1, OBJECT, "kill_epoch >= 1")
}

validated_contract!(
    /// Granted quantity bound to a reservation, the kill epoch and an expiry.
    #[derive(Debug, Clone, PartialEq, Eq)]
    CapitalGrant,
    CapitalGrantFields,
    check_capital_grant
);

/// Refused request; the card or stage is recorded for why-not, the size is never shrunk to pass.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CapitalDenial {
    pub campaign_id: CampaignId,
    pub layer_id: LayerId,
    pub intent_hash: Digest32,
    pub reason: DenialReason,
}
