use super::*;

pub(super) fn bounds(
    s: &DecisionStateSnapshot,
    at: Ts,
    limits: CampaignSnapshotLimits,
) -> Result<(), KernelError> {
    s.retention_audit.validate().map_err(refused)?;
    let mut count = [
        s.capabilities.len(),
        s.campaigns.len(),
        s.orders.len(),
        s.exits.len(),
        s.tactical.len(),
        s.trigger_ledgers.len(),
        s.pending_fill_facts.len(),
        s.funding_settled.len(),
        s.funding_sources.len(),
        s.funding_holds.len(),
        s.terminal_pending.len(),
        s.protection_takeovers.len(),
        s.opposite_holds.len(),
        s.funding_releases.len(),
        s.level_bans.len(),
        s.pending_carry.len(),
        s.arbitration_refused.len(),
    ]
    .into_iter()
    .try_fold(0usize, |n, k| n.checked_add(k));
    for campaign in &s.campaigns {
        if let Some(book) = &campaign.margin_sources {
            count = count
                .and_then(|n| n.checked_add(book.sources.len()))
                .and_then(|n| n.checked_add(book.execution_terms.len()));
        }
    }
    require(
        count.is_some_and(|n| n <= limits.max_entries)
            && limits.max_entries > 0
            && s.pending_fill_facts
                .iter()
                .all(|(_, facts)| facts.len() <= limits.max_entries)
            && s.opposite_holds.windows(2).all(|w| w[0] < w[1])
            && s.pending_carry.iter().all(|(_, p)| {
                p.carry.0 > 0 && p.r0_plan.0 > 0 && p.carry <= p.r0_plan && p.recorded_at <= at
            })
            && s.arbitration_refused.iter().all(|(_, since)| *since <= at),
        "decision owner allocation/order bounds",
    )?;
    require(
        s.authority.available_at <= at
            && s.authority.tripped_at <= at
            && s.authority.reason.len() <= limits.max_string_bytes
            && s.last_inbox_seq.is_none_or(|seq| seq > 0),
        "authority time/text or inbox cursor invalid",
    )?;
    require(
        s.fees_closed.0 >= 0
            && s.terminal_pending
                .iter()
                .all(|(_, p)| p.reason.len() <= limits.max_string_bytes)
            && s.funding_holds
                .iter()
                .all(|(_, h)| h.reason.len() <= limits.max_string_bytes)
            && s.protection_takeovers
                .iter()
                .all(|(_, p)| p.reason.len() <= limits.max_string_bytes),
        "invalid cost/hold allocation",
    )
}

pub(super) fn state(s: &DecisionState, config: &KernelConfig, at: Ts) -> Result<(), KernelError> {
    for c in s.campaigns.values() {
        require(
            c.margin_sources
                .as_ref()
                .is_none_or(|book| book.source_limit == config.policies.margin_source_limit),
            "campaign margin source quota differs from native policy",
        )?;
        if let Some(book) = &c.margin_sources {
            for (id, terms) in &book.execution_terms {
                let source = book
                    .sources
                    .get(id)
                    .ok_or_else(|| refused("certified terms have no original source"))?;
                require(terms.certified_at <= at, "future execution certificate")?;
                crate::kernel::commitment::validate_liquidation(c, source, terms, config)?;
            }
        }
        require(
            c.opened_at.is_some()
                || c.protection.is_none()
                || s.protection_takeovers.contains_key(&c.campaign_id),
            "unopened protection is missing its takeover owner",
        )?;
    }
    let mut grants = BTreeSet::new();
    let mut layers = BTreeSet::new();
    for (key, o) in &s.orders {
        require(
            grants.insert((o.campaign_id, o.reservation_id))
                && layers.insert((o.campaign_id, o.layer_id)),
            "multiple order owners share a reservation/layer",
        )?;
        orders::validate_stage(*key, o, s, at)?;
    }
    let mut exits = BTreeSet::new();
    for o in &s.exits {
        require(
            exits.insert(o.campaign_id),
            "multiple pending exits for one campaign",
        )?;
        orders::validate_reduce(&o.intent, o.campaign_id, o.symbol, o.qty, s, at)?;
    }
    for (id, o) in &s.tactical {
        require(
            *id == o.campaign_id
                && o.posted_at == o.intent.body.created_at
                && o.limit_px.0 > 0
                && !exits.contains(id),
            "tactical owner/time/price or pending exit conflict",
        )?;
        orders::validate_reduce(&o.intent, o.campaign_id, o.symbol, o.qty, s, at)?;
    }
    for c in s.campaigns.values().filter(|c| {
        c.is_open()
            && !s.protection_takeovers.contains_key(&c.campaign_id)
            && !s.opposite_holds.contains(&c.symbol)
            && !s
                .orders
                .values()
                .any(|o| o.campaign_id == c.campaign_id && o.terminal_source_id.is_some())
    }) {
        if let Some(pin) = &c.pin.package {
            s.package_registry.fetch_pinned(pin).map_err(refused)?;
        }
    }
    for facts in s.pending_fill_facts.values() {
        require(
            facts.iter().all(|f| f.at <= at),
            "future pending scenario fill fact",
        )?;
    }
    require(
        s.funding_settled.len() == s.funding_sources.len(),
        "funding latest selection missing",
    )?;
    for (symbol, source) in &s.funding_sources {
        require(
            source.symbol == *symbol
                && source.run_key == config.run_key
                && source.decided_at <= at
                && s.funding_settled.get(symbol) == Some(&source.settlement_at),
            "funding latest owner/cursor differs",
        )?;
    }
    let history = s.funding_history.capture_snapshot();
    require(
        history.symbols.len() == s.funding_settled.len()
            && history.symbols.iter().all(|h| {
                s.funding_settled.get(&h.symbol) == Some(&h.through)
                    && h.sources.last().is_none_or(|source| {
                        s.funding_sources
                            .get(&h.symbol)
                            .is_some_and(|latest| latest.source_id == source.source_id)
                    })
            }),
        "funding history/latest coverage differs",
    )?;
    for (id, h) in &s.funding_holds {
        require(
            *id == h.campaign_id
                && h.economic_at <= at
                && s.campaigns.get(id).is_some_and(|c| c.symbol == h.symbol),
            "funding hold campaign/time differs",
        )?;
    }
    for (id, t) in &s.protection_takeovers {
        let c = s
            .campaigns
            .get(id)
            .ok_or_else(|| refused("protection takeover owner absent"))?;
        require(
            t.pin == c.pin && t.r0_plan == c.r0_plan && t.taken_at <= at && t.last_stop.px.0 > 0,
            "protection takeover original pin/risk/time differs",
        )?;
    }
    Ok(())
}
