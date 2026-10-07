use super::*;
use crate::kernel::terminal_source::StageOrderOrigin;
use crypto_shadow::order_source::WorkingOrderSource;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StageOrderSnapshot {
    pub native: WorkingOrderSource,
    pub stage: StageOrderOrigin,
}

impl StageOrderSnapshot {
    pub(super) fn capture(o: &StageOrder, c: &CampaignState, at: Ts) -> Result<Self, KernelError> {
        Ok(Self {
            native: o.order.capture_source(at)?,
            stage: StageOrderOrigin {
                margin_source: o.margin_source,
                execution_terms: c
                    .margin_sources
                    .as_ref()
                    .and_then(|book| book.execution_terms.get(&o.reservation_id))
                    .copied(),
                terminal_source_id: o.terminal_source_id,
                approval_intent_hash: o.approval_intent_hash,
                consumed_fills: o.consumed_fills,
                campaign_id: o.campaign_id,
                symbol: o.symbol,
                kind: o.kind,
                retest_zone: o.retest_zone,
                layer_id: o.layer_id,
                reservation_id: o.reservation_id,
                u_px: o.u_px,
                sweep_extreme: o.sweep_extreme,
                pending_cancel: o.pending_cancel,
                posted_at: o.posted_at,
            },
        })
    }

    pub(super) fn restore(
        self,
        at: Ts,
        limits: CampaignSnapshotLimits,
        campaigns: &BTreeMap<CampaignId, CampaignState>,
    ) -> Result<StageOrder, KernelError> {
        let f = self.native.fields();
        require(
            f.captured_at == at
                && f.fills.len() <= limits.max_entries
                && f.arm_fills.len() <= limits.max_entries
                && self.stage.consumed_fills <= f.fills.len(),
            "native order cut/prefix/allocation bounds",
        )?;
        let s = self.stage;
        let campaign = campaigns
            .get(&s.campaign_id)
            .ok_or_else(|| refused("snapshot order campaign absent"))?;
        require(
            s.execution_terms.as_ref()
                == campaign
                    .margin_sources
                    .as_ref()
                    .and_then(|book| book.execution_terms.get(&s.reservation_id)),
            "order certified execution owner differs from campaign book",
        )?;
        if let Some(source) = s.margin_source {
            crate::kernel::commitment::validate_native_terms(
                &source,
                s.execution_terms.as_ref(),
                f,
                s.u_px,
            )
            .map_err(refused)?;
        } else {
            require(
                s.execution_terms.is_none(),
                "legacy order invented execution terms",
            )?;
        }
        Ok(StageOrder {
            margin_source: s.margin_source,
            order: self.native.restore_order(),
            terminal_source_id: s.terminal_source_id,
            approval_intent_hash: s.approval_intent_hash,
            consumed_fills: s.consumed_fills,
            campaign_id: s.campaign_id,
            symbol: s.symbol,
            kind: s.kind,
            retest_zone: s.retest_zone,
            layer_id: s.layer_id,
            reservation_id: s.reservation_id,
            u_px: s.u_px,
            sweep_extreme: s.sweep_extreme,
            pending_cancel: s.pending_cancel,
            posted_at: s.posted_at,
        })
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PendingExitSnapshot {
    pub intent: OrderIntent,
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub qty: Qty,
    pub reason: Option<ExitReason>,
}
impl PendingExitSnapshot {
    pub(super) fn capture(o: &PendingExit) -> Self {
        Self {
            intent: o.intent.clone(),
            campaign_id: o.campaign_id,
            symbol: o.symbol,
            qty: o.qty,
            reason: o.reason,
        }
    }
    pub(super) fn restore(self) -> PendingExit {
        PendingExit {
            intent: self.intent,
            campaign_id: self.campaign_id,
            symbol: self.symbol,
            qty: self.qty,
            reason: self.reason,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TacticalOrderSnapshot {
    pub intent: OrderIntent,
    pub campaign_id: CampaignId,
    pub symbol: Symbol,
    pub qty: Qty,
    pub limit_px: Px,
    pub posted_at: Ts,
}
impl TacticalOrderSnapshot {
    pub(super) fn capture(o: &TacticalOrder) -> Self {
        Self {
            intent: o.intent.clone(),
            campaign_id: o.campaign_id,
            symbol: o.symbol,
            qty: o.qty,
            limit_px: o.limit_px,
            posted_at: o.posted_at,
        }
    }
    pub(super) fn restore(self) -> TacticalOrder {
        TacticalOrder {
            intent: self.intent,
            campaign_id: self.campaign_id,
            symbol: self.symbol,
            qty: self.qty,
            limit_px: self.limit_px,
            posted_at: self.posted_at,
        }
    }
}

pub(super) fn validate_stage(
    key: Digest32,
    o: &StageOrder,
    state: &DecisionState,
    at: Ts,
) -> Result<(), KernelError> {
    let native = o.order.capture_source(at)?;
    let f = native.fields();
    let b = &f.intent.body;
    let c = state
        .campaigns
        .get(&o.campaign_id)
        .ok_or_else(|| refused("order campaign absent"))?;
    require(
        key == f.intent.intent_hash
            && b.campaign_id == c.campaign_id
            && b.symbol == c.symbol
            && o.symbol == c.symbol
            && b.side == c.side
            && b.layer_id == o.layer_id
            && b.package == c.pin.package
            && o.posted_at == b.created_at
            && o.u_px.0 > 0
            && o.sweep_extreme.0 > 0
            && f.kill_epoch > 0
            && f.kill_epoch <= state.authority.kill_epoch
            && o.retest_zone.is_none_or(|z| z.lo.0 > 0 && z.lo <= z.hi),
        "order owner/pin/time/geometry differs",
    )?;
    if o.terminal_source_id.is_some() {
        require(
            c.budget.read_released_source(o.reservation_id).is_some()
                && b.recipe == c.pin.entry_recipe,
            "terminal original release/recipe absent",
        )?;
    } else if let Some(pin) = &b.package {
        let recipe = b
            .recipe
            .as_ref()
            .ok_or_else(|| refused("order recipe absent"))?;
        let bundle = state.package_registry.fetch_pinned(pin).map_err(refused)?;
        crypto_scenario::bundle::binding::validate_increase_recipe(
            bundle.ir(),
            &c.pin,
            recipe,
            o.kind,
        )
        .map_err(refused)?;
    } else {
        require(b.recipe == c.pin.entry_recipe, "legacy recipe differs")?;
    }
    let (approval, target) = c
        .budget
        .reservation_source(o.reservation_id)
        .ok_or_else(|| refused("order original grant absent"))?;
    require(
        approval == o.approval_intent_hash
            && b.qty <= target
            && (o.terminal_source_id.is_some() || state.spent.contains(&approval)),
        "order grant identity/quantity or consumed approval differs",
    )?;
    require(
        o.margin_source.is_some() == c.margin_sources.is_some(),
        "order margin provenance presence differs",
    )?;
    if let Some(source) = o.margin_source {
        require(
            source.reservation_id == o.reservation_id
                && source.layer_id == o.layer_id
                && source.approval_intent_hash == o.approval_intent_hash
                && source.target_qty == target
                && source.kind == o.kind
                && c.margin_sources
                    .as_ref()
                    .and_then(|book| book.sources.get(&o.reservation_id))
                    == Some(&source),
            "order original margin source differs",
        )?;
        let terms = c
            .margin_sources
            .as_ref()
            .and_then(|book| book.execution_terms.get(&o.reservation_id));
        crate::kernel::commitment::validate_native_terms(&source, terms, f, o.u_px)
            .map_err(refused)?;
    }
    let (reservation, filled_qty, filled_risk) =
        if let Some(released) = c.budget.read_released_source(o.reservation_id) {
            (
                released.first_release.reservation,
                released.filled_qty,
                released.filled_risk,
            )
        } else {
            let r = c
                .budget
                .open_reservations()
                .find(|r| r.reservation_id == o.reservation_id)
                .ok_or_else(|| refused("order reservation absent"))?;
            (*r, r.filled_qty, r.filled_risk)
        };
    let prefix = f
        .fills
        .get(..o.consumed_fills)
        .ok_or_else(|| refused("order consumption beyond native prefix"))?;
    let consumed = prefix
        .iter()
        .try_fold(Qty(0), |qty, f| qty.checked_add(f.qty))
        .map_err(refused)?;
    require(
        reservation.layer_id == o.layer_id
            && reservation.kind == o.kind
            && filled_qty == consumed
            && filled_risk == Money::notional(o.u_px, consumed),
        "native consumed prefix differs from original settlement",
    )?;
    let notional = prefix
        .iter()
        .try_fold(Money(0), |n, f| n.checked_add(Money::notional(f.px, f.qty)))
        .map_err(refused)?;
    require(
        match c.ledger.layer(o.layer_id) {
            Some(layer) => {
                layer.kind == o.kind
                    && layer.u_px == o.u_px
                    && layer.filled_qty == consumed
                    && layer.filled_risk == filled_risk
                    && layer.entry_notional == notional
                    && prefix
                        .last()
                        .is_some_and(|f| f.filled_at == layer.last_filled_at)
            }
            None => consumed == Qty(0) && notional == Money(0),
        },
        "native consumed prefix differs from cumulative layer",
    )?;
    Ok(())
}

pub(super) fn validate_reduce(
    o: &OrderIntent,
    campaign_id: CampaignId,
    symbol: Symbol,
    qty: Qty,
    state: &DecisionState,
    at: Ts,
) -> Result<(), KernelError> {
    let c = state
        .campaigns
        .get(&campaign_id)
        .ok_or_else(|| refused("reduce campaign absent"))?;
    let b = &o.body;
    require(
        b.reduce_only
            && b.approval_id.is_none()
            && b.limit_policy.is_none()
            && b.campaign_id == campaign_id
            && b.symbol == symbol
            && symbol == c.symbol
            && b.side == c.side
            && b.package == c.pin.package
            && b.recipe == c.pin.entry_recipe
            && b.layer_id == LayerId(0)
            && b.created_at <= at
            && qty.0 > 0
            && qty <= b.qty
            && state.spent.contains(&o.intent_hash),
        "pending reduce owner/quantity/consumption differs",
    )
}
