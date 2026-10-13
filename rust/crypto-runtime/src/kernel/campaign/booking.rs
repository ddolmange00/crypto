//! Booking of shadow fills into a campaign (STRATEGY §9 EXEC-00 3 · EXEC-04; §6 MGMT-05 · MGMT-06;
//! T10 T21 T130): the campaign ledger (`crypto_campaign::accounting`), the BUILD budget, the
//! protection debt book, the protection lines at the first fill and the durable transitions
//! `FillObserved` · `CampaignOpened` · `ProtectionArmed` · `CampaignClosed`.
//!
//! Decisions (canon silent):
//! - **First fill arms protection** at `E_rt` = the stage order's E (SC-CORE E formula, the line
//!   the stage was sized with), `S_close` none (MGMT-05 "첫 structural ratchet 전 없음"), mark
//!   source S4 (replay mark), status PENDING until the effect gate acknowledges the re-arm.
//! - A later stage fill keeps the current `E_rt` (no retreat; a deeper E of a later stage is not
//!   adopted — the more protective line stays).
//! - **The protection book opens at the minute of the first fill** (`crypto_shadow::protection`
//!   module decision).
//! - A campaign whose inventory reaches 0 after a reduce closes with the reduce's exit reason;
//!   in the same step, before `CampaignClosed` (EXEC-04 "증가 주문 취소 먼저"), every working stage
//!   order of the campaign is cancelled (`ShadowOrderCanceled`, cause `CAMPAIGN_CLOSED:<reason>`),
//!   its pending exits, TACTICAL order and pending `E_rt` are dropped, and its remaining BUILD
//!   reservations are released (`ReleaseReason::Cancelled`). Checked original native receipts
//!   may reconcile a released grant after closure. Closure, entry pin and plans remain terminal;
//!   actual inventory receives common protection and a mandatory reduce, never a fresh grant.
use crypto_campaign::accounting::{FillTarget, LedgerFill, Liquidity, ReduceCause, ReduceScope};
use crypto_campaign::reservation::ReleaseReason;
use crypto_domain::campaign::{BuildPhase, ExitReason, LayerKind};
use crypto_domain::ids::CampaignId;
use crypto_domain::num::{Dur, Px, Ts};
use crypto_domain::scenario::EntryStage;
use crypto_domain::shadow::{
    MarkSource, ProtectionState, ProtectionStateFields, ProtectionStatus, ShadowFill, StopLine,
};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_scenario::book::FillFact;
use crypto_shadow::protection::ProtectionBook;

use crate::kernel::payload::{CampaignPayload, FillPayload, OrderClosedPayload, ProtectionPayload};
use crate::kernel::state::{CampaignState, DecisionState, StageOrder};
use crate::kernel::{KernelError, StepWork};

fn campaign_error(detail: impl ToString) -> KernelError {
    KernelError::Campaign(detail.to_string())
}

pub(crate) fn build_phase(campaign: &CampaignState) -> BuildPhase {
    let planned = campaign.planned.len();
    match campaign.stages_filled.len() {
        0 | 1 if campaign.stages_filled.contains(&EntryStage::Scout) => BuildPhase::ScoutOnly,
        n if n >= planned => BuildPhase::Built,
        _ => BuildPhase::Building,
    }
}

pub(crate) fn build_protection_payload(
    campaign: &CampaignState,
    state: &ProtectionState,
) -> ProtectionPayload {
    ProtectionPayload {
        symbol: campaign.symbol,
        campaign_id: campaign.campaign_id,
        side: campaign.side,
        realtime_stop_e8: state.realtime_stop.px.0,
        realtime_version: state.realtime_stop.version,
        close_stop_e8: state.close_stop.map(|line| line.px.0),
        close_version: state.close_stop.map(|line| line.version),
        status: state.status,
        mark_source: state.mark_source,
        minute_open_us: None,
        fill_e8: None,
        late: false,
        evicted: None,
    }
}

pub(crate) fn build_campaign_payload(
    campaign: &CampaignState,
    exit: Option<ExitReason>,
) -> Result<CampaignPayload, KernelError> {
    Ok(CampaignPayload {
        entry_card_revision: campaign.pin.card_revision,
        current_management_scenario_revision: campaign.current_management_scenario_revision,
        entry_recipe: campaign.pin.entry_recipe.clone(),
        package: campaign.pin.package.clone(),
        symbol: campaign.symbol,
        campaign_id: campaign.campaign_id,
        card_id: campaign.card_id,
        side: campaign.side,
        stf: campaign.stf,
        alignment: campaign.alignment,
        rank: campaign.rank,
        r0_plan_e16: campaign.r0_plan.0.to_string(),
        build: build_phase(campaign),
        realized_e16: campaign
            .ledger
            .realized()
            .map_err(campaign_error)?
            .0
            .to_string(),
        fees_e16: campaign.ledger.fees_paid().0.to_string(),
        funding_e16: campaign
            .ledger
            .funding_paid()
            .map_err(campaign_error)?
            .0
            .to_string(),
        exit,
    })
}

fn build_fill_payload(
    campaign: &CampaignState,
    fill: &ShadowFill,
    reduce: bool,
    cause: &str,
    layer_kind: Option<LayerKind>,
    posting: LedgerFill<'_>,
) -> FillPayload {
    FillPayload {
        accounting: Some(crate::kernel::payload::FillAccountingSource {
            fill: *fill,
            target: posting.target,
            liquidity: posting.liquidity,
            pin: campaign.pin.clone(),
        }),
        symbol: campaign.symbol,
        campaign_id: campaign.campaign_id,
        intent_hash: fill.intent_hash.to_hex(),
        side: campaign.side,
        reduce,
        cause: cause.to_string(),
        qty_e8: fill.qty.0,
        px_e8: fill.px.0,
        arm: fill.arm,
        fee_e16: fill.fee.0.to_string(),
        filled_at_us: fill.filled_at.0,
        inventory_after_e8: campaign.inventory().0,
        layer_kind,
    }
}

/// A risk-increasing stage fill of `order` (module docs).
pub(crate) fn book_stage_fill(
    state: &mut DecisionState,
    order: &StageOrder,
    fill: &ShadowFill,
    ambiguous: bool,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let held = state.funding_holds.contains_key(&order.campaign_id);
    let sources = if held {
        Vec::new()
    } else {
        crate::kernel::funding::correction::prepare_inventory_change(
            state,
            order.campaign_id,
            fill,
            at,
        )?
    };
    book_stage_inventory(state, order, fill, ambiguous, at, work)?;
    crate::kernel::funding::correction::apply_inventory_corrections(
        state,
        order.campaign_id,
        fill,
        &sources,
        at,
        work,
    )
}

fn book_stage_inventory(
    state: &mut DecisionState,
    order: &StageOrder,
    fill: &ShadowFill,
    ambiguous: bool,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let protection_only = state.protection_takeovers.contains_key(&order.campaign_id)
        || state.funding_holds.contains_key(&order.campaign_id)
        || state
            .terminal_pending
            .contains_key(&order.order.intent_hash());
    let campaign = state
        .campaigns
        .get_mut(&order.campaign_id)
        .ok_or_else(|| campaign_error("stage fill of an unknown campaign"))?;
    let closed = campaign.closed.is_some();
    if closed
        && campaign
            .budget
            .released_reservation(order.reservation_id)
            .is_none()
    {
        return Err(campaign_error("stage fill of a closed campaign"));
    }
    let posting = LedgerFill {
        fill,
        target: FillTarget::Increase {
            layer_id: order.layer_id,
            kind: order.kind,
            u_px: order.u_px,
        },
        liquidity: Liquidity::Maker,
        decision_mid: None,
    };
    if campaign
        .ledger
        .inventory_history_floor()
        .is_some_and(|floor| fill.filled_at < floor)
    {
        campaign.ledger.record_protection_increase(posting, at)
    } else {
        campaign.ledger.record_fill(posting)
    }
    .map_err(campaign_error)?;
    if campaign
        .budget
        .released_reservation(order.reservation_id)
        .is_some()
    {
        let layer = campaign
            .ledger
            .layer(order.layer_id)
            .ok_or_else(|| campaign_error("native fill layer vanished"))?;
        let settled = campaign
            .budget
            .reconcile_released_fill(
                order.reservation_id,
                order.approval_intent_hash,
                layer.filled_qty,
                layer.filled_risk,
            )
            .map_err(campaign_error)?;
        if settled != crypto_domain::num::Money::notional(order.u_px, fill.qty) {
            return Err(campaign_error(
                "native fill risk differs from released settlement",
            ));
        }
    } else {
        campaign
            .budget
            .record_fill(order.reservation_id, fill.qty, order.u_px)
            .map_err(campaign_error)?;
    }
    campaign
        .budget
        .record_cost(fill.fee)
        .map_err(campaign_error)?;
    state
        .debt
        .record_entry_fill(order.campaign_id, fill.qty, at)
        .map_err(campaign_error)?;
    if closed || protection_only {
        if closed {
            state.fees_closed = state
                .fees_closed
                .checked_add(fill.fee)
                .map_err(campaign_error)?;
        }
        if campaign.protection.is_none() {
            arm_protection(
                campaign,
                order.order.emergency_px(),
                fill.filled_at,
                at,
                work,
            )?;
        }
        work.push(
            K::FillObserved,
            at,
            &build_fill_payload(
                campaign,
                fill,
                false,
                if closed {
                    "CLOSED_NATIVE_RECONCILIATION"
                } else {
                    "PROTECTION_ONLY_NATIVE"
                },
                Some(order.kind),
                posting,
            ),
        )?;
        crate::kernel::takeover::record_takeover(
            state,
            order.campaign_id,
            at,
            if closed {
                "CLOSED_NATIVE"
            } else {
                "TERMINAL_OR_HELD_NATIVE"
            },
            work,
        )?;
        return Ok(());
    }
    match order.kind {
        LayerKind::Build(stage) => {
            campaign.stages_filled.insert(stage);
        }
        LayerKind::Pyramid(layer) => {
            // MGMT-02 "ACCEPT 뒤 리테스트 봉": the filled ① layer is judged at the retest closes.
            if let Some(zone) = order.retest_zone {
                campaign.mgmt.pyramid_retest = Some((layer, zone));
            }
        }
    }
    campaign.step_facts.layer_filled = true;
    campaign.fill_unmanaged = true;
    let cause = match (order.kind, ambiguous) {
        (LayerKind::Pyramid(_), true) => "PYRAMID_ORDER_AMBIGUOUS",
        (LayerKind::Pyramid(_), false) => "PYRAMID",
        (LayerKind::Build(_), true) => "STAGE_ORDER_AMBIGUOUS",
        (LayerKind::Build(_), false) => "STAGE",
    };
    work.push(
        K::FillObserved,
        at,
        &build_fill_payload(campaign, fill, false, cause, Some(order.kind), posting),
    )?;
    if let LayerKind::Build(stage) = order.kind {
        state
            .pending_fill_facts
            .entry(order.symbol)
            .or_default()
            .push(FillFact {
                card_id: campaign.card_id,
                stage,
                at: fill.filled_at,
            });
    }
    if campaign.opened_at.is_none() {
        open_campaign(
            campaign,
            order.order.emergency_px(),
            fill.filled_at,
            at,
            work,
        )?;
    }
    crate::kernel::commitment::refresh(campaign)
}

fn open_campaign(
    campaign: &mut CampaignState,
    emergency: Px,
    filled_at: Ts,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    campaign.opened_at = Some(filled_at);
    work.push(
        K::CampaignOpened,
        at,
        &build_campaign_payload(campaign, None)?,
    )?;
    arm_protection(campaign, emergency, filled_at, at, work)
}

fn arm_protection(
    campaign: &mut CampaignState,
    emergency: Px,
    filled_at: Ts,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let protection = ProtectionState::try_from(ProtectionStateFields {
        campaign_id: campaign.campaign_id,
        side: campaign.side,
        close_stop: None,
        realtime_stop: StopLine {
            px: emergency,
            version: 1,
        },
        reduce_only: true,
        status: ProtectionStatus::Pending,
        mark_source: MarkSource::Last1m,
    })?;
    let first_minute = Ts(filled_at.0 - Dur::MINUTE.0);
    campaign.protection_book = Some(
        ProtectionBook::open(campaign.campaign_id, first_minute, protection.realtime_stop)
            .map_err(|e| KernelError::Protection(e.to_string()))?,
    );
    work.push(
        K::ProtectionArmed,
        at,
        &build_protection_payload(campaign, &protection),
    )?;
    campaign.record_protection_status(protection.status, at);
    campaign.protection = Some(protection);
    Ok(())
}

/// A reduce-only fill of `campaign_id` (exit, TACTICAL, or the `E_rt` stop).
#[allow(clippy::too_many_arguments)]
pub(crate) fn book_reduce_fill(
    state: &mut DecisionState,
    campaign_id: CampaignId,
    fill: &ShadowFill,
    cause: ReduceCause,
    liquidity: Liquidity,
    reason: Option<ExitReason>,
    at: Ts,
    work: &mut StepWork,
) -> Result<bool, KernelError> {
    let Some(sources) = crate::kernel::funding::correction::assess_inventory_change(
        state,
        campaign_id,
        fill,
        at,
        work,
    )?
    else {
        return Ok(false);
    };
    book_prepared_reduce_fill(
        state,
        campaign_id,
        fill,
        cause,
        liquidity,
        reason,
        &sources,
        at,
        work,
    )?;
    Ok(true)
}

/// Book the exact preparation already accepted by the caller, without reassessing a hold.
#[allow(clippy::too_many_arguments)]
pub(crate) fn book_prepared_reduce_fill(
    state: &mut DecisionState,
    campaign_id: CampaignId,
    fill: &ShadowFill,
    cause: ReduceCause,
    liquidity: Liquidity,
    reason: Option<ExitReason>,
    sources: &[crypto_domain::funding::FundingSource],
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    book_reduce_inventory(state, campaign_id, fill, cause, liquidity, reason, at, work)?;
    crate::kernel::funding::correction::apply_inventory_corrections(
        state,
        campaign_id,
        fill,
        sources,
        at,
        work,
    )?;
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn book_reduce_inventory(
    state: &mut DecisionState,
    campaign_id: CampaignId,
    fill: &ShadowFill,
    cause: ReduceCause,
    liquidity: Liquidity,
    reason: Option<ExitReason>,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let campaign = state
        .campaigns
        .get_mut(&campaign_id)
        .ok_or_else(|| campaign_error("reduce fill of an unknown campaign"))?;
    let closed_realized = campaign
        .closed
        .map(|_| campaign.ledger.realized())
        .transpose()
        .map_err(campaign_error)?;
    let posting = LedgerFill {
        fill,
        target: FillTarget::Reduce {
            scope: ReduceScope::Through(fill.filled_at),
            cause,
        },
        liquidity,
        decision_mid: None,
    };
    campaign
        .ledger
        .record_fill(posting)
        .map_err(campaign_error)?;
    campaign
        .budget
        .record_cost(fill.fee)
        .map_err(campaign_error)?;
    match cause {
        ReduceCause::ProtectionStop => state.debt.record_protection_fill(campaign_id, fill.qty, at),
        ReduceCause::Voluntary => state.debt.record_reduce_fill(campaign_id, fill.qty, at),
    }
    .map_err(campaign_error)?;
    let label = reason.map_or_else(|| "REDUCE".to_string(), |r| format!("{r:?}"));
    work.push(
        K::FillObserved,
        at,
        &build_fill_payload(campaign, fill, true, &label, None, posting),
    )?;
    if let Some(before) = closed_realized {
        let delta = campaign
            .ledger
            .realized()
            .map_err(campaign_error)?
            .checked_sub(before)
            .map_err(campaign_error)?;
        state.realized_closed = state
            .realized_closed
            .checked_add(delta)
            .map_err(campaign_error)?;
        state.fees_closed = state
            .fees_closed
            .checked_add(fill.fee)
            .map_err(campaign_error)?;
    }
    if campaign.inventory().0 == 0 {
        close_campaign(
            state,
            campaign_id,
            reason.unwrap_or(ExitReason::TacticalTp),
            at,
            work,
        )?;
    }
    crate::kernel::takeover::update_protection_claim(state, campaign_id)?;
    Ok(())
}

/// Closes a flat campaign (module docs).
pub(crate) fn close_campaign(
    state: &mut DecisionState,
    campaign_id: CampaignId,
    reason: ExitReason,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    // Known inventory may become flat, but unresolved native/cost history cannot be finalized.
    if state.funding_holds.contains_key(&campaign_id) {
        return Ok(());
    }
    let campaign = state
        .campaigns
        .get_mut(&campaign_id)
        .ok_or_else(|| campaign_error("close of an unknown campaign"))?;
    if campaign.closed.is_some() {
        return Ok(());
    }
    cancel_campaign_orders(state, campaign_id, reason, at, work)?;
    let campaign = state
        .campaigns
        .get_mut(&campaign_id)
        .ok_or_else(|| campaign_error("close of an unknown campaign"))?;
    campaign
        .budget
        .release_all(ReleaseReason::Cancelled)
        .map_err(campaign_error)?;
    campaign.closed = Some(reason);
    campaign.pending_stop = None;
    crate::kernel::commitment::refresh(campaign)?;
    let realized = campaign.ledger.realized().map_err(campaign_error)?;
    let fees = campaign.ledger.fees_paid();
    let funding = campaign.ledger.funding_paid().map_err(campaign_error)?;
    work.push(
        K::CampaignClosed,
        at,
        &build_campaign_payload(campaign, Some(reason))?,
    )?;
    state.realized_closed = state
        .realized_closed
        .checked_add(realized)
        .map_err(campaign_error)?;
    state.fees_closed = state
        .fees_closed
        .checked_add(fees)
        .map_err(campaign_error)?;
    state.funding_closed = state
        .funding_closed
        .checked_add(funding)
        .map_err(campaign_error)?;
    state.tactical.remove(&campaign_id);
    state.exits.retain(|exit| exit.campaign_id != campaign_id);
    Ok(())
}

/// Cancels every working stage order of a closing campaign (module docs).
fn cancel_campaign_orders(
    state: &mut DecisionState,
    campaign_id: CampaignId,
    reason: ExitReason,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let keys: Vec<_> = state
        .orders
        .iter()
        .filter(|(_, order)| order.campaign_id == campaign_id)
        .map(|(key, _)| *key)
        .collect();
    cancel_archived_orders(
        state,
        keys,
        crate::kernel::terminal_source::OrderRemoval::CampaignClosed(reason),
        &format!("CAMPAIGN_CLOSED:{reason:?}"),
        at,
        work,
    )
}

/// Same removal/release/archive boundary as campaign closure. Already-produced receipts must
/// be consumed first; the verified release checks that condition before any state changes.
pub(crate) fn cancel_reconciled_orders(
    state: &mut DecisionState,
    campaign_id: CampaignId,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    let keys = state
        .orders
        .iter()
        .filter(|(_, o)| o.campaign_id == campaign_id)
        .map(|(key, _)| *key)
        .collect();
    cancel_archived_orders(
        state,
        keys,
        crate::kernel::terminal_source::OrderRemoval::FundingReconciled,
        "FUNDING_RECONCILED",
        at,
        work,
    )
}

fn cancel_archived_orders(
    state: &mut DecisionState,
    keys: Vec<crypto_domain::ids::Digest32>,
    removal: crate::kernel::terminal_source::OrderRemoval,
    cause: &str,
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    for key in keys {
        let Some(order) = state.orders.get(&key).cloned() else {
            continue;
        };
        let campaign_id = order.campaign_id;
        let campaign = state
            .campaigns
            .get_mut(&campaign_id)
            .ok_or_else(|| campaign_error("original closing campaign missing"))?;
        if campaign
            .budget
            .released_reservation(order.reservation_id)
            .is_none()
        {
            campaign
                .budget
                .release(order.reservation_id, ReleaseReason::Cancelled)
                .map_err(campaign_error)?;
        }
        crate::kernel::commitment::refresh(campaign)?;
        let source_id =
            crate::kernel::terminal_source::archive_stage_order(state, &order, at, removal, work)?;
        state.orders.remove(&key);
        state.terminal_pending.remove(&key);
        work.push(
            K::ShadowOrderCanceled,
            at,
            &OrderClosedPayload {
                source_id,
                symbol: order.symbol,
                campaign_id,
                intent_hash: order.order.intent_hash().to_hex(),
                cause: cause.into(),
                booked_e8: order.order.booked().0,
            },
        )?;
    }
    Ok(())
}
