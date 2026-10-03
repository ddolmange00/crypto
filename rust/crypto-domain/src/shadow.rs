//! Shadow order, fill and protection contracts (ARCHITECTURE.md §2 `OrderIntent` / `ShadowOrder` /
//! `ShadowFill` · `ProtectionState` · §5-2 no-retreat; STRATEGY §6 MGMT-05 · §9 EXEC-00 · EXEC-04).
//! No IO; shadow-only, no venue order capability.
use serde::{Deserialize, Serialize};

use crate::envelope::Provenance;
use crate::error::{ContractError, ensure};
use crate::ids::{ApprovalId, CampaignId, Digest32, LayerId, canonical_digest};
use crate::num::{Money, Px, Qty, Ts, Vol};
use crate::symbol::{Side, Symbol};
use crate::trigger::LimitPolicy;

/// Hash tag of [`OrderIntentBody`].
pub const ORDER_INTENT_TAG: &str = "crypto.v3.OrderIntent.v1";

/// Order state machine (EXEC-04: INTENT_DURABLE → APPROVED → SUBMIT_PENDING → ACK/WORKING →
/// PARTIAL/FILLED/CANCEL_PENDING/CANCELED/REJECTED/EXPIRED → RECONCILED).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum OrderState {
    IntentDurable,
    Approved,
    SubmitPending,
    Ack,
    Working,
    Partial,
    Filled,
    CancelPending,
    Canceled,
    Rejected,
    Expired,
    Reconciled,
}

/// Deterministic fill arm (EXEC-00 3: TOB · trade-through · queue model).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum FillArm {
    Tob,
    TradeThrough,
    Queue,
}

/// Counterfactual path recorded per decision (EXEC-00 3 역사실: maker / taker-style shadow / no
/// trade).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum CounterfactualPath {
    Maker,
    Taker,
    NoTrade,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Counterfactual {
    pub path: CounterfactualPath,
    pub pnl: Money,
}

/// Content of an order intent; `intent_hash` is its canonical digest.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OrderIntentBody {
    /// Full bundle identity; None decodes historical/primitive records, never new runtime entry.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub package: Option<Box<crate::strategy_activation::PackagePin>>,
    /// Exact BUILD winner or the campaign's pinned owner for PYRAMID. Historical None is
    /// decoded unchanged; the runtime validates this binding before a new shadow increase.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub recipe: Option<crate::ids::RecipeVersion>,
    pub campaign_id: CampaignId,
    pub layer_id: LayerId,
    pub symbol: Symbol,
    pub side: Side,
    pub qty: Qty,
    pub reduce_only: bool,
    /// Required for risk increase (campaign approval → shadow); risk reduction needs none.
    pub approval_id: Option<ApprovalId>,
    pub limit_policy: Option<LimitPolicy>,
    pub created_at: Ts,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OrderIntentFields {
    pub body: OrderIntentBody,
    pub intent_hash: Digest32,
}

fn check_order_intent(fields: &OrderIntentFields) -> Result<(), ContractError> {
    const OBJECT: &str = "OrderIntent";
    let body = &fields.body;
    ensure(body.qty.0 > 0, OBJECT, "qty > 0")?;
    ensure(
        body.reduce_only || body.approval_id.is_some(),
        OBJECT,
        "a risk-increasing order carries its approval (ARCHITECTURE.md §1 risk increase path)",
    )?;
    ensure(
        body.limit_policy
            .is_none_or(|policy| policy.side == body.side),
        OBJECT,
        "limit policy side = order side",
    )?;
    ensure(
        canonical_digest(ORDER_INTENT_TAG, body)? == fields.intent_hash,
        OBJECT,
        "intent_hash = canonical digest of the body",
    )
}

validated_contract!(
    /// Campaign → shadow order intent; the idempotency key is its content digest.
    #[derive(Debug, Clone, PartialEq, Eq)]
    OrderIntent,
    OrderIntentFields,
    check_order_intent
);

impl OrderIntent {
    /// Seals `body` with its content digest.
    pub fn seal(body: OrderIntentBody) -> Result<OrderIntent, ContractError> {
        let intent_hash = canonical_digest(ORDER_INTENT_TAG, &body)?;
        OrderIntent::try_from(OrderIntentFields { body, intent_hash })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ShadowFillFields {
    pub intent_hash: Digest32,
    pub qty: Qty,
    pub px: Px,
    pub fee: Money,
    pub arm: FillArm,
    pub filled_at: Ts,
    /// Recovery back-fill (`_LATE`, EXEC-00 5·6).
    pub late: bool,
}

fn check_shadow_fill(fields: &ShadowFillFields) -> Result<(), ContractError> {
    const OBJECT: &str = "ShadowFill";
    ensure(fields.qty.0 > 0, OBJECT, "qty > 0")?;
    ensure(fields.px.0 > 0, OBJECT, "px > 0")?;
    ensure(
        fields.fee.0 >= 0,
        OBJECT,
        "fee >= 0 (paid fees round up, §5-2)",
    )
}

validated_contract!(
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    ShadowFill,
    ShadowFillFields,
    check_shadow_fill
);

/// Queue-ahead estimate of the queue arm (grade D, EXEC-00 3 LimitPricePolicy 입력).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct QueueEstimate {
    pub ahead: Vol,
    pub provenance: Provenance,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ShadowOrderFields {
    pub intent_hash: Digest32,
    pub approval_id: Option<ApprovalId>,
    pub state: OrderState,
    pub limit_policy: Option<LimitPolicy>,
    pub queue_estimate: Option<QueueEstimate>,
    pub fills: Vec<ShadowFill>,
    pub fees: Money,
    pub funding: Money,
    pub counterfactuals: Vec<Counterfactual>,
}

fn check_shadow_order(fields: &ShadowOrderFields) -> Result<(), ContractError> {
    const OBJECT: &str = "ShadowOrder";
    ensure(
        fields
            .fills
            .iter()
            .all(|fill| fill.intent_hash == fields.intent_hash),
        OBJECT,
        "every fill belongs to this intent",
    )?;
    ensure(
        fields
            .queue_estimate
            .is_none_or(|estimate| estimate.provenance == Provenance::DEstimated),
        OBJECT,
        "queue estimate is grade D_ESTIMATED",
    )
}

validated_contract!(
    #[derive(Debug, Clone, PartialEq, Eq)]
    ShadowOrder,
    ShadowOrderFields,
    check_shadow_order
);

/// Mark source tag (STRATEGY §3 OBS-01, §9 EXEC-00 5: S1 … S4).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum MarkSource {
    #[serde(rename = "MARK_WS")]
    MarkWs,
    #[serde(rename = "MARK_SAMPLED")]
    MarkSampled,
    #[serde(rename = "MARK_OFFICIAL")]
    MarkOfficial,
    #[serde(rename = "LAST_1M")]
    Last1m,
}

/// Protection status (STRATEGY MGMT-00 보조 입력: PROTECTED / PENDING / DEGRADED).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ProtectionStatus {
    Protected,
    Pending,
    Degraded,
}

/// One protection line with its own no-retreat version.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StopLine {
    pub px: Px,
    pub version: u64,
}

/// A protection move was refused (§5-2 no-retreat = aligned integer compare + revision CAS).
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum NoRetreatError {
    #[error("stop {from:?} → {to:?} retreats in the risk-increasing direction")]
    Retreat { from: Px, to: Px },
    #[error("stale stop version: expected {expected}, current {current}")]
    StaleVersion { expected: u64, current: u64 },
    #[error("stop version overflow")]
    VersionOverflow,
}

impl StopLine {
    /// Tightens to `new_px` if `expected_version` is current (CAS) and the move does not retreat
    /// (long `new >= old`, short `new <= old`). An equal price is a no-op without a version bump.
    pub fn ratchet(
        self,
        side: Side,
        new_px: Px,
        expected_version: u64,
    ) -> Result<StopLine, NoRetreatError> {
        if expected_version != self.version {
            return Err(NoRetreatError::StaleVersion {
                expected: expected_version,
                current: self.version,
            });
        }
        let retreats = match side {
            Side::Long => new_px < self.px,
            Side::Short => new_px > self.px,
        };
        if retreats {
            return Err(NoRetreatError::Retreat {
                from: self.px,
                to: new_px,
            });
        }
        if new_px == self.px {
            return Ok(self);
        }
        Ok(StopLine {
            px: new_px,
            version: self
                .version
                .checked_add(1)
                .ok_or(NoRetreatError::VersionOverflow)?,
        })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProtectionStateFields {
    pub campaign_id: CampaignId,
    pub side: Side,
    /// `S_close`: sTF close stop; none until the first structural ratchet (MGMT-05).
    pub close_stop: Option<StopLine>,
    /// `E_rt`: resident mark stop (STOP_MARKET, workingType=MARK model).
    pub realtime_stop: StopLine,
    pub reduce_only: bool,
    pub status: ProtectionStatus,
    pub mark_source: MarkSource,
}

fn check_protection_state(fields: &ProtectionStateFields) -> Result<(), ContractError> {
    ensure(
        fields.reduce_only,
        "ProtectionState",
        "protection is reduce-only",
    )
}

validated_contract!(
    /// Two protection lines, each with its own no-retreat version and CAS (MGMT-05, I6).
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    ProtectionState,
    ProtectionStateFields,
    check_protection_state
);

impl ProtectionState {
    /// `E_rt` ratchet (no-retreat + CAS on the E_rt version).
    pub fn ratchet_realtime_stop(
        &self,
        new_px: Px,
        expected_version: u64,
    ) -> Result<ProtectionState, NoRetreatError> {
        let realtime_stop = self
            .realtime_stop
            .ratchet(self.side, new_px, expected_version)?;
        Ok(ProtectionState(ProtectionStateFields {
            realtime_stop,
            ..self.0
        }))
    }

    /// `S_close` ratchet; the first line is set at version 1 (`expected_version` 0).
    pub fn ratchet_close_stop(
        &self,
        new_px: Px,
        expected_version: u64,
    ) -> Result<ProtectionState, NoRetreatError> {
        let close_stop = match self.close_stop {
            Some(line) => line.ratchet(self.side, new_px, expected_version)?,
            None if expected_version == 0 => StopLine {
                px: new_px,
                version: 1,
            },
            None => {
                return Err(NoRetreatError::StaleVersion {
                    expected: expected_version,
                    current: 0,
                });
            }
        };
        Ok(ProtectionState(ProtectionStateFields {
            close_stop: Some(close_stop),
            ..self.0
        }))
    }
}
