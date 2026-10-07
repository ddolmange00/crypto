//! Restore already-produced receipts of removed orders into the existing consumer.
//! No producer tick, order posting, new grant, campaign reopening or market-input stream.
use crypto_domain::fingerprint::RunKey;
use crypto_domain::ids::canonical_digest;
use crypto_domain::num::{Money, Qty, Ts};
use crypto_shadow::order_source::WorkingOrderSource;

use super::{OrderRemoval, TerminalOrderSource, source_error};
use crate::kernel::KernelError;
use crate::kernel::state::{CampaignState, DecisionState, StageOrder};

impl TerminalOrderSource {
    /// Recovery assembly of a still-retained original campaign. The returned removed order
    /// carries unconsumed receipts into `book_pending_native_fills` on the next regular step.
    /// A closed campaign remains closed; its source cannot tick, grant, or reopen strategy.
    /// Callers read the committed archive first; this does not make an archive a checkpoint.
    /// A newer cumulative settlement needs its newer committed archive, never a guessed cursor.
    pub fn restore_recorded_stage_order(
        &self,
        updated: &WorkingOrderSource,
        campaign: &CampaignState,
        run_key: RunKey,
        known_at: Ts,
    ) -> Result<Option<StageOrder>, KernelError> {
        let original = self.body();
        let stage = &original.stage;
        if original.run_key != run_key || updated.fields().captured_at > known_at {
            return Err(source_error(
                "restoration run or knowledge boundary differs",
            ));
        }
        if let OrderRemoval::CampaignClosed(reason) = original.removal
            && campaign.closed != Some(reason)
        {
            return Err(source_error(
                "campaign-close source needs protection-only reconciliation",
            ));
        }
        if original.campaign.closed.is_some() && campaign.closed != original.campaign.closed {
            return Err(source_error("original closure changed or reopened"));
        }
        if campaign.closed.is_some()
            && ((campaign.inventory().0 != 0 && original.campaign.closed != campaign.closed)
                || campaign.protection.is_none()
                || (campaign.opened_at.is_none()
                    && campaign.ledger.layers().map_err(source_error)?.is_empty())
                || campaign.protection_book.is_none())
        {
            return Err(source_error(
                "closed campaign needs protection-only reconciliation",
            ));
        }
        validate_campaign(self, campaign)?;
        if original.archived_at > updated.fields().captured_at {
            // A capture older than the committed archive can only repeat what that archive already
            // holds: same-source re-delivery has no effect (plan §1-14-7 B2); anything else is stale.
            return if updated.fields().fills == original.native.fields().fills {
                Ok(None)
            } else {
                Err(source_error(
                    "restoration capture predates the committed archive",
                ))
            };
        }
        let order = restore_extension(
            &original.native,
            updated,
            campaign.closed.is_some() || original.removal == OrderRemoval::FundingReconciled,
        )?;
        if updated.fields().fills.len() == stage.consumed_fills {
            return Ok(None);
        }
        Ok(Some(StageOrder {
            margin_source: stage.margin_source,
            terminal_source_id: Some(self.source_id()),
            order,
            approval_intent_hash: stage.approval_intent_hash,
            consumed_fills: stage.consumed_fills,
            campaign_id: stage.campaign_id,
            symbol: stage.symbol,
            kind: stage.kind,
            retest_zone: stage.retest_zone,
            layer_id: stage.layer_id,
            reservation_id: stage.reservation_id,
            u_px: stage.u_px,
            sweep_extreme: stage.sweep_extreme,
            pending_cancel: stage.pending_cancel,
            posted_at: stage.posted_at,
        }))
    }
}

impl DecisionState {
    /// Assemble verified original receipts into recovery state before restoring the kernel.
    /// The ordinary step books them; this method changes no reservation, cash or protection.
    /// Caller must supply the committed source read from the verified original run ledger.
    pub fn restore_terminal_native_order(
        &mut self,
        source: &TerminalOrderSource,
        updated: &WorkingOrderSource,
        run_key: RunKey,
        known_at: Ts,
    ) -> Result<bool, KernelError> {
        self.restore_terminal_order_inner(source, updated, run_key, known_at, None)
    }

    /// Recovery assembly with the original run's policies, required for an unfilled orphan.
    pub fn restore_terminal_protection_order(
        &mut self,
        source: &TerminalOrderSource,
        updated: &WorkingOrderSource,
        config: &crate::kernel::KernelConfig,
        known_at: Ts,
    ) -> Result<bool, KernelError> {
        self.restore_terminal_order_inner(source, updated, config.run_key, known_at, Some(config))
    }

    fn restore_terminal_order_inner(
        &mut self,
        source: &TerminalOrderSource,
        updated: &WorkingOrderSource,
        run_key: RunKey,
        known_at: Ts,
        config: Option<&crate::kernel::KernelConfig>,
    ) -> Result<bool, KernelError> {
        let symbol = source.body().stage.symbol;
        // An explicit hold marker survives refused assembly; cash/cursors/strategy are unchanged.
        let source_key = source.body().native.fields().intent.intent_hash;
        self.terminal_pending.entry(source_key).or_insert_with(|| {
            crate::kernel::takeover::PendingTerminalSource {
                symbol,
                reason: "RESTORE_PENDING".into(),
            }
        });
        if self.last_decision_at != Some(known_at) {
            return Err(source_error(
                "native knowledge differs from the restored state's barrier",
            ));
        }
        let stage = &source.body().stage;
        let orphan = if self.campaigns.contains_key(&stage.campaign_id) {
            None
        } else {
            Some(super::orphan::build_orphan(
                source,
                config.ok_or_else(|| {
                    source_error("orphan source needs original run configuration")
                })?,
            )?)
        };
        let campaign = self
            .campaigns
            .get(&stage.campaign_id)
            .or(orphan.as_ref())
            .ok_or_else(|| source_error("original campaign unavailable"))?;
        let Some(order) =
            source.restore_recorded_stage_order(updated, campaign, run_key, known_at)?
        else {
            self.terminal_pending.remove(&source_key);
            return Ok(false);
        };
        let key = order.order.intent_hash();
        if self.orders.contains_key(&key)
            || self.orders.values().any(|existing| {
                existing.campaign_id == order.campaign_id
                    && (existing.reservation_id == order.reservation_id
                        || existing.layer_id == order.layer_id)
            })
        {
            return Err(source_error(
                "restoration conflicts with an existing native order",
            ));
        }
        self.orders.insert(key, order);
        if let Some(c) = orphan {
            self.campaigns.insert(c.campaign_id, c);
        }
        Ok(true)
    }
}

fn restore_extension(
    original: &WorkingOrderSource,
    updated: &WorkingOrderSource,
    removed_by_closure: bool,
) -> Result<crypto_shadow::limit_policy::WorkingOrder, KernelError> {
    let prefix = &original.fields().fills;
    let next = &updated.fields().fills;
    if !next.starts_with(prefix) {
        return Err(source_error("recorded native prefix changed or regressed"));
    }
    let mut order = original.restore_order();
    for fill in &next[prefix.len()..] {
        order = order.record_late_fill(*fill).map_err(source_error)?;
    }
    if order != updated.restore_order() || (!removed_by_closure && !order.is_terminal()) {
        return Err(source_error(
            "native extension changed producer state or reopened an order",
        ));
    }
    Ok(order)
}

fn validate_campaign(
    source: &TerminalOrderSource,
    campaign: &CampaignState,
) -> Result<(), KernelError> {
    let body = source.body();
    let origin = &body.campaign;
    let stage = &body.stage;
    if let Some(original) = origin.protection {
        let current = campaign
            .protection
            .ok_or_else(|| source_error("original protection missing"))?;
        let retreat = match origin.side {
            crypto_domain::symbol::Side::Long => {
                current.realtime_stop.px < original.realtime_stop.px
            }
            crypto_domain::symbol::Side::Short => {
                current.realtime_stop.px > original.realtime_stop.px
            }
        };
        if retreat || current.realtime_stop.version < original.realtime_stop.version {
            return Err(source_error(
                "original protection line retreated or regressed",
            ));
        }
    }
    let geometry_matches =
        canonical_digest("crypto.v3.TerminalOrderGeometry.v1", &campaign.geometry)?
            == canonical_digest("crypto.v3.TerminalOrderGeometry.v1", &origin.geometry)?;
    let card_matches = canonical_digest("crypto.v3.TerminalOrderCard.v1", &campaign.card)?
        == canonical_digest("crypto.v3.TerminalOrderCard.v1", &origin.card)?;
    if campaign.campaign_id != origin.campaign_id
        || campaign.ledger.campaign_id() != origin.campaign_id
        || campaign.ledger.side() != origin.side
        || campaign.budget.campaign_id() != origin.campaign_id
        || campaign.symbol != origin.symbol
        || campaign.side != origin.side
        || campaign.stf != origin.stf
        || campaign.pin != origin.pin
        || campaign.card_id != origin.card.card_id
        || campaign.entry_view != origin.entry_view
        || !card_matches
        || !geometry_matches
        || campaign.r0_plan != origin.r0_plan
        || campaign.budget.r0_plan() != origin.r0_plan
    {
        return Err(source_error(
            "restored campaign differs from original ownership or risk",
        ));
    }
    if campaign.budget.read_released_source(stage.reservation_id) != Some(body.reservation) {
        return Err(source_error(
            "released settlement differs: use its current committed archive",
        ));
    }
    if stage.margin_source.is_some() != campaign.margin_sources.is_some()
        || stage.margin_source.as_ref()
            != campaign
                .margin_sources
                .as_ref()
                .and_then(|book| book.sources.get(&stage.reservation_id))
        || stage.execution_terms.as_ref()
            != campaign
                .margin_sources
                .as_ref()
                .and_then(|book| book.execution_terms.get(&stage.reservation_id))
    {
        return Err(source_error(
            "original margin source differs from retained grant owner",
        ));
    }
    let consumed = &body.native.fields().fills[..stage.consumed_fills];
    let notional = consumed
        .iter()
        .try_fold(Money(0), |sum, fill| {
            sum.checked_add(Money::notional(fill.px, fill.qty))
        })
        .map_err(source_error)?;
    let valid = match campaign.ledger.layer(stage.layer_id) {
        Some(layer) => {
            layer.kind == stage.kind
                && layer.u_px == stage.u_px
                && layer.filled_qty == body.reservation.filled_qty
                && layer.filled_risk == body.reservation.filled_risk
                && layer.entry_notional == notional
                && consumed
                    .last()
                    .is_some_and(|fill| fill.filled_at == layer.last_filled_at)
        }
        None => body.reservation.filled_qty == Qty(0) && notional == Money(0),
    };
    if !valid {
        return Err(source_error(
            "original consumed prefix differs from the cumulative layer",
        ));
    }
    Ok(())
}
