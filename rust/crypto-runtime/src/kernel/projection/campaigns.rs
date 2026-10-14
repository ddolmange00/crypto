//! Accounting comes from CampaignLedger; a layer summary never masquerades as an individual fill.
use super::*;
use crypto_domain::num::Money;

impl Kernel<'_> {
    pub(super) fn append_campaign_projection(
        &self,
        rows: &mut Rows,
        ledger_ref: &str,
    ) -> Result<(), ReadModelError> {
        for campaign in self.state.campaigns.values() {
            let id = campaign.campaign_id.to_string();
            let symbol = format!("{:?}", campaign.symbol);
            let mark = self
                .lanes
                .iter()
                .find(|lane| lane.symbol() == campaign.symbol)
                .and_then(|lane| lane.feed.m1.bars.last())
                .map(|bar| bar.bar.close);
            let realized = campaign.ledger.realized().map_err(refuse)?;
            let funding = campaign.ledger.funding_paid().map_err(refuse)?;
            let net = campaign.ledger.compute_wallet_delta().map_err(refuse)?;
            let unrealized = mark
                .map(|mark| campaign.ledger.unrealized(mark))
                .transpose()
                .map_err(refuse)?;
            let delta = mark
                .map(|mark| campaign.ledger.compute_equity_delta(mark))
                .transpose()
                .map_err(refuse)?;
            let status = campaign
                .closed
                .as_ref()
                .map_or_else(|| "OPEN".into(), |reason| format!("CLOSED:{reason:?}"));
            let mut row = object(
                json!({"key":id,"campaign_id":id,"card_id":campaign.card_id.to_string(),"kind":"SUMMARY","symbol":symbol,"side":format!("{:?}",campaign.side),"tf":format!("{:?}",campaign.stf),"qty_e8":campaign.inventory().0.to_string(),"average_e8":campaign.ledger.open_average().map_err(refuse)?.map(|v|v.0.to_string()),"realtime_stop_e8":campaign.protection.as_ref().map(|v|v.realtime_stop.px.0.to_string()),"close_stop_e8":campaign.protection.as_ref().and_then(|v|v.close_stop).map(|v|v.px.0.to_string()),
                "realized_e16":realized.0.to_string(),"fees_e16":campaign.ledger.fees_paid().0.to_string(),"funding_e16":funding.0.to_string(),"net_e16":net.0.to_string(),"unrealized_e16":unrealized.map(|v|v.0.to_string()),"equity_delta_e16":delta.map(|v|v.0.to_string()),"mark_e8":mark.map(|v|v.0.to_string()),"recipe":campaign.pin.entry_recipe.as_ref().map(|v|format!("{}@{}",v.recipe_id.0,v.version)),"status":status,"management_reason":campaign.mgmt.package_refusal,"opened_at_us":campaign.opened_at.map(|v|v.0),"source_ref":ledger_ref,"card_revision":campaign.pin.card_revision.0,"management_revision":campaign.current_management_scenario_revision.0,
                "target_lo_e8":campaign.target.map(|v|v.zone.lo).or(campaign.mgmt.blue_sky.map(|v|v.px)).map(|v|v.0.to_string()),"target_hi_e8":campaign.target.map(|v|v.zone.hi).or(campaign.mgmt.blue_sky.map(|v|v.px)).map(|v|v.0.to_string()),"target_reached":campaign.mgmt.target_reached,"thesis_dead":campaign.thesis.as_ref().map(|v|v.dead),"thesis_risk_active":campaign.thesis.as_ref().map(|v|v.risk_active),"thesis_phase":campaign.thesis.as_ref().map(|v|format!("{:?}",v.track.state.phase)),"thesis_source":campaign.thesis.as_ref().and_then(|v|v.last_event.as_ref()).map(|v|format!("{:?}",v.idempotency_key())),"last_proof_at_us":campaign.mgmt.last_proof_at.map(|v|v.0),"leverage":u64::from(campaign.mgmt.leverage),"pending_stop_e8":campaign.pending_stop.map(|v|v.px.0.to_string()),"pending_stop_from_us":campaign.pending_stop.map(|v|v.effective_from.0),"history_scope":"RETAINED_LAYERS_AND_LAST_200_EVENTS_PER_KIND;FULL_MANAGEMENT_AND_EXIT_FILL_HISTORY_NOT_RETAINED"}),
            )?;
            package_columns(&mut row, campaign.pin.package.as_deref());
            append(rows, "campaigns", Value::Object(row))?;
            retained_entry::append_rows(rows, campaign, ledger_ref)?;
            self.append_campaign_history(rows, campaign, ledger_ref)?;
            self.append_campaign_capital(
                rows, campaign, mark, realized, funding, net, &status, ledger_ref,
            )?;
            if let Some(reason) = &campaign.mgmt.package_refusal {
                append(
                    rows,
                    "whynot",
                    json!({"key":format!("campaign:{id}"),"kind":"MANAGEMENT_REFUSAL","campaign_id":id,"symbol":symbol,"package_id":campaign.pin.package.as_ref().map(|v|v.key.id.to_string()),"reason":reason,"at_us":self.state.last_decision_at.map(|v|v.0),"source_ref":ledger_ref}),
                )?;
            }
        }
        let at = self
            .state
            .last_decision_at
            .ok_or_else(|| refuse("missing completed cut"))?;
        let equity = super::super::campaign::StepCampaign::new(self.config, at, &[])
            .compute_equity(&self.state, &self.lanes)
            .map_err(refuse)?;
        append(
            rows,
            "capital",
            json!({"key":"common-equity","kind":"EQUITY","equity_e16":equity.0.to_string(),"status":"NATIVE_EQUITY_AT_COMPLETED_CUT","source_ref":ledger_ref}),
        )?;
        append(
            rows,
            "capital",
            json!({"key":"closed-accounting","kind":"CLOSED_ACCOUNTING","realized_e16":self.state.realized_closed.0.to_string(),"fees_e16":self.state.fees_closed.0.to_string(),"funding_e16":self.state.funding_closed.0.to_string(),"status":"CLOSED_ACCOUNTING","source_ref":ledger_ref}),
        )?;
        Ok(())
    }

    fn append_campaign_history(
        &self,
        rows: &mut Rows,
        campaign: &super::super::state::CampaignState,
        source: &str,
    ) -> Result<(), ReadModelError> {
        let id = campaign.campaign_id.to_string();
        let symbol = format!("{:?}", campaign.symbol);
        if let Some(at) = campaign.opened_at {
            append(
                rows,
                "campaigns",
                json!({"key":format!("{id}:opened"),"campaign_id":id,"symbol":symbol,"kind":"EVENT","event":"OPENED","event_at_us":at.0,"source_ref":source}),
            )?;
        }
        for (ordinal, layer) in campaign.ledger.layer_books().enumerate() {
            append(
                rows,
                "campaigns",
                json!({"key":format!("{id}:layer:{}",layer.layer_id.0),"campaign_id":id,"symbol":symbol,"kind":"LAYER","event":"LAYER_CUMULATIVE","ordinal":ordinal as u64,"event_at_us":layer.last_filled_at.0,"layer_id":layer.layer_id.0.to_string(),"layer_kind":format!("{:?}",layer.kind),"filled_qty_e8":layer.filled_qty.0.to_string(),"filled_risk_e16":layer.filled_risk.0.to_string(),"entry_notional_e16":layer.entry_notional.0.to_string(),"entry_average_e8":layer.entry_average(campaign.side).map_err(refuse)?.0.to_string(),"qty_e8":layer.open_qty.0.to_string(),"open_basis_e16":layer.open_basis.0.to_string(),"realized_e16":layer.realized.0.to_string(),"source_ref":source}),
            )?;
        }
        let funding = campaign.ledger.funding_entries();
        for (ordinal, item) in funding
            .iter()
            .enumerate()
            .skip(funding.len().saturating_sub(200))
        {
            append(
                rows,
                "campaigns",
                json!({"key":format!("{id}:funding:{ordinal}"),"campaign_id":id,"symbol":symbol,"kind":"FUNDING","event":"FUNDING_SETTLED","ordinal":ordinal as u64,"event_at_us":item.at.0,"funding_e16":item.amount.0.to_string(),"funding_rate_e8":item.rate.0.to_string(),"mark_e8":item.mark.0.to_string(),"qty_e8":item.inventory.0.to_string(),"notional_e16":item.notional.0.to_string(),"funding_basis":format!("{:?}",item.basis),"source_ref":item.source_id.map_or_else(||source.into(),|v|v.to_hex())}),
            )?;
        }
        for (ordinal, item) in campaign
            .stop_lines
            .iter()
            .enumerate()
            .skip(campaign.stop_lines.len().saturating_sub(200))
        {
            append(
                rows,
                "campaigns",
                json!({"key":format!("{id}:stop:{}",item.line.version),"campaign_id":id,"symbol":symbol,"kind":"STOP","event":"REALTIME_STOP_EFFECTIVE","ordinal":ordinal as u64,"event_at_us":item.effective_from.0,"price_e8":item.line.px.0.to_string(),"stop_version":item.line.version,"source_ref":source}),
            )?;
        }
        for (ordinal, item) in campaign
            .mgmt
            .promotions
            .iter()
            .enumerate()
            .skip(campaign.mgmt.promotions.len().saturating_sub(200))
        {
            append(
                rows,
                "campaigns",
                json!({"key":format!("{id}:promotion:{ordinal}"),"campaign_id":id,"symbol":symbol,"kind":"PROMOTION","event":"PROMOTED","ordinal":ordinal as u64,"event_at_us":item.at.0,"from_revision":item.from_revision.0,"to_revision":item.to_revision.0,"source_ref":source}),
            )?;
        }
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    fn append_campaign_capital(
        &self,
        rows: &mut Rows,
        campaign: &super::super::state::CampaignState,
        mark: Option<Px>,
        realized: Money,
        funding: Money,
        net: Money,
        status: &str,
        source: &str,
    ) -> Result<(), ReadModelError> {
        let id = campaign.campaign_id.to_string();
        let symbol = format!("{:?}", campaign.symbol);
        append(
            rows,
            "capital",
            json!({"key":id,"campaign_id":id,"symbol":symbol,"kind":"CAMPAIGN","planned_risk_e16":campaign.r0_plan.0.to_string(),"filled_risk_e16":campaign.budget.r_filled().0.to_string(),"outstanding_risk_e16":campaign.budget.outstanding_risk().map_err(refuse)?.0.to_string(),"cost_spent_e16":campaign.budget.cost_spent().0.to_string(),"cost_budget_e16":campaign.budget.cost_budget().map_err(refuse)?.0.to_string(),"realized_e16":realized.0.to_string(),"fees_e16":campaign.ledger.fees_paid().0.to_string(),"funding_e16":funding.0.to_string(),"net_e16":net.0.to_string(),"mark_e8":mark.map(|v|v.0.to_string()),"qty_e8":campaign.inventory().0.to_string(),"notional_e16":mark.map(|v|Money::notional(v,campaign.inventory()).0.to_string()),"status":status,"source_ref":source}),
        )?;
        for (ordinal, claim) in campaign.claims.iter().enumerate() {
            append(
                rows,
                "capital",
                json!({"key":format!("{id}:claim:{ordinal}"),"kind":"CLAIM","campaign_id":id,"symbol":symbol,"ordinal":ordinal as u64,"margin_e16":claim.margin.0.to_string(),"expected_fees_e16":claim.expected_fees.0.to_string(),"claim_total_e16":claim.total().map_err(refuse)?.0.to_string(),"status":"COMMITTED","source_ref":source}),
            )?;
        }
        for reservation in campaign.budget.open_reservations() {
            append(
                rows,
                "capital",
                json!({"key":format!("{id}:reservation:{}",reservation.reservation_id.0),"kind":"RESERVATION","campaign_id":id,"symbol":symbol,"reservation_id":reservation.reservation_id.0.to_string(),"layer_id":reservation.layer_id.0.to_string(),"layer_kind":format!("{:?}",reservation.kind),"reserved_risk_e16":reservation.reserved_risk.0.to_string(),"filled_risk_e16":reservation.filled_risk.0.to_string(),"outstanding_risk_e16":reservation.unfilled_risk().map_err(refuse)?.0.to_string(),"qty_e8":reservation.filled_qty.0.to_string(),"status":"RESERVED","source_ref":source}),
            )?;
        }
        Ok(())
    }
}
