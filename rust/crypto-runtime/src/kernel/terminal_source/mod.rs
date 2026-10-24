//! Same append-only P1 ledger owns removed native sources; no unbounded terminal-order map.
//! Native terminal state and campaign-close removal are distinct. Reading/restoring provenance
//! never reopens a campaign, grants risk or accepts an arbitrary external fill.
mod origin;
mod orphan;
mod restore;
pub use origin::CampaignOrderOrigin;

use crypto_campaign::reservation::ReleasedReservationSource;
use crypto_domain::campaign::{ExitReason, LayerKind};
use crypto_domain::error::ContractError;
use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::{CampaignId, Digest32, LayerId, ReservationId, canonical_digest};
use crypto_domain::num::{Dur, Money, Px, Qty, Ts};
use crypto_domain::scenario::ZoneBand;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_shadow::order_source::WorkingOrderSource;
use crypto_store::ledger::LedgerReader;
use serde::{Deserialize, Deserializer, Serialize};

use super::state::{DecisionState, StageOrder};
use super::{KernelError, StepWork};

pub const TERMINAL_SOURCE_SCHEMA: &str = "crypto.v3.TerminalOrderSource.v1";
pub const TERMINAL_SOURCE_TAG: &str = "crypto.v3.TerminalOrderSource.v1";

fn ensure(holds: bool, object: &'static str, rule: &'static str) -> Result<(), ContractError> {
    if holds {
        Ok(())
    } else {
        Err(ContractError::Invariant { object, rule })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum OrderRemoval {
    NativeTerminal,
    CampaignClosed(ExitReason),
    /// Explicit cancellation of frozen stages after verified funding reconciliation.
    FundingReconciled,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StageOrderOrigin {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub margin_source: Option<crate::kernel::commitment::GrantedMarginSource>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub execution_terms: Option<crate::kernel::commitment::CertifiedExecutionTerms>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub terminal_source_id: Option<Digest32>,
    pub approval_intent_hash: Digest32,
    pub consumed_fills: usize,
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub kind: LayerKind,
    pub retest_zone: Option<ZoneBand>,
    pub layer_id: LayerId,
    pub reservation_id: ReservationId,
    pub u_px: Px,
    pub sweep_extreme: Px,
    pub pending_cancel: bool,
    pub posted_at: Ts,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TerminalOrderBody {
    pub schema: String,
    pub run_key: RunKey,
    pub archived_at: Ts,
    pub removal: OrderRemoval,
    pub native: WorkingOrderSource,
    pub stage: StageOrderOrigin,
    pub campaign: CampaignOrderOrigin,
    pub reservation: ReleasedReservationSource,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TerminalOrderSourceFields {
    pub source_id: Digest32,
    pub body: TerminalOrderBody,
}

#[derive(Debug, Clone, Serialize)]
#[serde(transparent)]
pub struct TerminalOrderSource(TerminalOrderSourceFields);

impl<'de> Deserialize<'de> for TerminalOrderSource {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let fields = TerminalOrderSourceFields::deserialize(deserializer)?;
        Self::try_from(fields).map_err(serde::de::Error::custom)
    }
}

impl TryFrom<TerminalOrderSourceFields> for TerminalOrderSource {
    type Error = ContractError;

    fn try_from(fields: TerminalOrderSourceFields) -> Result<Self, Self::Error> {
        validate_body(&fields.body)?;
        ensure(
            fields.source_id == canonical_digest(TERMINAL_SOURCE_TAG, &fields.body)?,
            "TerminalOrderSource",
            "source digest matches complete original evidence",
        )?;
        Ok(Self(fields))
    }
}

impl TerminalOrderSource {
    pub fn source_id(&self) -> Digest32 {
        self.0.source_id
    }
    pub fn body(&self) -> &TerminalOrderBody {
        &self.0.body
    }

    pub fn seal(body: TerminalOrderBody) -> Result<Self, ContractError> {
        let source_id = canonical_digest(TERMINAL_SOURCE_TAG, &body)?;
        Self::try_from(TerminalOrderSourceFields { source_id, body })
    }

    /// Bounded, read-only lookup of one committed source with CAS byte verification when large.
    /// Caller supplies the committed row reference and original run/order identity.
    pub fn read_at(
        reader: &LedgerReader,
        seq: u64,
        run_key: RunKey,
        intent_hash: Digest32,
    ) -> Result<Self, KernelError> {
        let row = reader
            .read_row(seq)
            .map_err(source_error)?
            .ok_or_else(|| source_error("archive row is missing"))?;
        if row.kind != K::ShadowOrderSourceArchived {
            return Err(source_error("row is not a terminal source"));
        }
        let bytes = match row.external_payload() {
            Some(reference) => reader
                .read_external_payload(&reference)
                .map_err(source_error)?,
            None => row.payload.as_bytes().to_vec(),
        };
        let source: Self = serde_json::from_slice(&bytes).map_err(source_error)?;
        if source.body().run_key != run_key
            || reader.meta().genesis != run_key
            || source.body().native.fields().intent.intent_hash != intent_hash
            || source.body().archived_at != row.available_at
        {
            return Err(source_error("archive row run/order/time differs"));
        }
        Ok(source)
    }
}

fn source_error(detail: impl ToString) -> KernelError {
    KernelError::Campaign(format!("terminal source: {}", detail.to_string()))
}

pub(crate) fn archive_stage_order(
    state: &DecisionState,
    order: &StageOrder,
    at: Ts,
    removal: OrderRemoval,
    work: &mut StepWork,
) -> Result<Digest32, KernelError> {
    let run_key = work
        .run_key
        .ok_or_else(|| source_error("kernel run identity missing"))?;
    let campaign = state
        .campaigns
        .get(&order.campaign_id)
        .ok_or_else(|| source_error("original campaign missing before removal"))?;
    if order.margin_source.is_some() != campaign.margin_sources.is_some()
        || order.margin_source.as_ref()
            != campaign
                .margin_sources
                .as_ref()
                .and_then(|book| book.sources.get(&order.reservation_id))
    {
        return Err(source_error(
            "original margin source missing or differs before removal",
        ));
    }
    let reservation = campaign
        .budget
        .read_released_source(order.reservation_id)
        .ok_or_else(|| source_error("original release missing before removal"))?;
    let source = TerminalOrderSource::seal(TerminalOrderBody {
        schema: TERMINAL_SOURCE_SCHEMA.into(),
        run_key,
        archived_at: at,
        removal,
        native: order.order.capture_source(at).map_err(source_error)?,
        stage: StageOrderOrigin {
            margin_source: order.margin_source,
            execution_terms: campaign
                .margin_sources
                .as_ref()
                .and_then(|book| book.execution_terms.get(&order.reservation_id))
                .copied(),
            terminal_source_id: order.terminal_source_id,
            approval_intent_hash: order.approval_intent_hash,
            consumed_fills: order.consumed_fills,
            campaign_id: order.campaign_id,
            symbol: order.symbol,
            kind: order.kind,
            retest_zone: order.retest_zone,
            layer_id: order.layer_id,
            reservation_id: order.reservation_id,
            u_px: order.u_px,
            sweep_extreme: order.sweep_extreme,
            pending_cancel: order.pending_cancel,
            posted_at: order.posted_at,
        },
        campaign: CampaignOrderOrigin::capture(campaign),
        reservation,
    })
    .map_err(source_error)?;
    work.push(K::ShadowOrderSourceArchived, at, &source)?;
    Ok(source.source_id())
}

fn validate_body(b: &TerminalOrderBody) -> Result<(), ContractError> {
    const OBJECT: &str = "TerminalOrderSource";
    let native = b.native.fields();
    let intent = &native.intent.body;
    let stage = &b.stage;
    let c = &b.campaign;
    let grant = &b.reservation;
    let released = &grant.first_release;
    ensure(
        b.schema == TERMINAL_SOURCE_SCHEMA && b.archived_at == native.captured_at,
        OBJECT,
        "known schema and one original capture boundary",
    )?;
    ensure(
        intent.campaign_id == stage.campaign_id
            && c.campaign_id == stage.campaign_id
            && intent.layer_id == stage.layer_id
            && intent.symbol == stage.symbol
            && c.symbol == stage.symbol
            && intent.side == c.side
            && intent.package == c.pin.package
            && intent.recipe == c.pin.entry_recipe
            && c.card.card_id == c.pin.card_id
            && c.card.symbol == c.symbol
            && c.card.side == c.side
            && c.card.scenario_tf == c.stf
            && c.card.pin.package == c.pin.package,
        OBJECT,
        "sealed order, stage and original campaign/card ownership agree",
    )?;
    ensure(
        grant.intent_hash == stage.approval_intent_hash
            && intent.qty <= grant.target_qty
            && released.reservation.reservation_id == stage.reservation_id
            && released.reservation.layer_id == stage.layer_id
            && released.reservation.kind == stage.kind
            && stage.u_px.0 > 0
            && stage.sweep_extreme.0 > 0
            && stage.posted_at == intent.created_at
            && stage.posted_at <= b.archived_at,
        OBJECT,
        "original approval, layer, reservation and pricing basis agree",
    )?;
    if let Some(source) = stage.margin_source {
        ensure(
            source.reservation_id == stage.reservation_id
                && source.layer_id == stage.layer_id
                && source.kind == stage.kind
                && source.approval_intent_hash == stage.approval_intent_hash
                && source.target_qty == grant.target_qty
                && source.limit_px.0 > 0
                && source.emergency_px.0 > 0
                && source.leverage > 0
                && source.leverage <= c.leverage
                && source.margin.0 >= 0
                && source.expected_fees.0 >= 0
                && source.claim().total().is_ok(),
            OBJECT,
            "original margin grant, pricing and leverage ownership agree",
        )?;
        crate::kernel::commitment::validate_native_terms(
            &source,
            stage.execution_terms.as_ref(),
            native,
            stage.u_px,
        )
        .map_err(|_| ContractError::Invariant {
            object: OBJECT,
            rule: "native execution terms differ from the original/certified owner",
        })?;
        if let Some(terms) = stage.execution_terms {
            ensure(
                terms.target_qty <= source.target_qty
                    && terms.target_qty.0 > 0
                    && terms.margin.0 >= 0
                    && terms.expected_fees.0 >= 0
                    && terms.margin <= source.margin
                    && terms.expected_fees <= source.expected_fees
                    && Money::notional(terms.u_px, terms.target_qty)
                        <= Money::notional(source.u_px, source.target_qty)
                    // Same rule as `commitment::validate_execution`: a D-57 ② touch re-peg
                    // re-certifies after the first fill; T97 terms never do (2026-10-21:
                    // the archive omitted the touch exception and refused that order).
                    && c.opened_at.is_none_or(|at| terms.touch || terms.certified_at <= at),
                OBJECT,
                "certified current terms preserve original capital/risk and first fill",
            )?;
        }
    } else {
        ensure(
            stage.execution_terms.is_none(),
            OBJECT,
            "legacy source cannot invent T97 terms",
        )?;
    }
    let prefix = native
        .fills
        .get(..stage.consumed_fills)
        .ok_or(ContractError::Invariant {
            object: OBJECT,
            rule: "consumed cursor is inside the native prefix",
        })?;
    let mut consumed = Qty(0);
    for fill in prefix {
        consumed = consumed.checked_add(fill.qty)?;
    }
    ensure(
        stage.consumed_fills == native.fills.len()
            && consumed == grant.filled_qty
            && grant.filled_risk == Money::notional(stage.u_px, consumed)
            && grant.filled_qty <= grant.target_qty
            && released.reservation.filled_qty.0 >= 0
            && released.reservation.filled_qty <= grant.filled_qty
            && released.reservation.filled_risk
                == Money::notional(stage.u_px, released.reservation.filled_qty)
            && released.reservation.reserved_risk.0 > 0
            && released.unfilled_risk == released.reservation.unfilled_risk()?,
        OBJECT,
        "native consumption and current settlement preserve first release",
    )?;
    ensure(
        c.r0_plan.0 > 0
            && c.card.created_at <= b.archived_at
            && c.card.revised_at <= b.archived_at
            && c.opened_at.is_none_or(|at| at <= b.archived_at)
            && c.stop_lines.iter().all(|(at, line)| {
                *at <= b.archived_at
                    || (b.archived_at.checked_add(Dur::MINUTE).ok() == Some(*at)
                        && c.protection.is_some_and(|p| p.realtime_stop == *line))
            })
            && stage
                .retest_zone
                .is_none_or(|zone| zone.lo.0 > 0 && zone.lo <= zone.hi),
        OBJECT,
        "original risk/geometry is historical; scheduled stop is the known next-boundary line",
    )?;
    ensure(
        b.removal != OrderRemoval::NativeTerminal
            || matches!(
                native.state,
                crypto_domain::shadow::OrderState::Filled
                    | crypto_domain::shadow::OrderState::Canceled
                    | crypto_domain::shadow::OrderState::Expired
            ),
        OBJECT,
        "native terminal removal really is terminal",
    )
}
