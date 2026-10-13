//! Working orders and their retained native receipts, including pending reductions.
use super::*;

impl Kernel<'_> {
    pub(super) fn append_order_projection(
        &self,
        rows: &mut Rows,
        source: &str,
    ) -> Result<(), ReadModelError> {
        for order in self.state.orders.values() {
            let intent = order.order.intent();
            let hash = intent.intent_hash.to_hex();
            let id = order.campaign_id.to_string();
            let symbol = format!("{:?}", order.symbol);
            let campaign = self.state.campaigns.get(&order.campaign_id);
            let original = order.margin_source;
            let certificate = campaign
                .and_then(|c| c.margin_sources.as_ref())
                .and_then(|book| book.execution_terms.get(&order.reservation_id));
            let unfilled = order
                .order
                .target()
                .checked_sub(order.order.booked())
                .map_err(refuse)?;
            append(
                rows,
                "orders",
                json!({"key":hash,"intent_hash":hash,"kind":"ORDER","symbol":symbol,"campaign_id":id,"side":format!("{:?}",intent.body.side),"qty_e8":intent.body.qty.0.to_string(),"card_id":campaign.map(|c|c.card_id.to_string()),"grant_qty_e8":intent.body.qty.0.to_string(),"current_target_e8":order.order.target().0.to_string(),"booked_qty_e8":order.order.booked().0.to_string(),"unfilled_qty_e8":unfilled.0.to_string(),"remaining_qty_e8":if order.order.is_terminal(){"0".into()}else{unfilled.0.to_string()},"original_emergency_e8":original.map(|v|v.emergency_px.0.to_string()),"original_u_e8":original.map(|v|v.u_px.0.to_string()),"original_leverage":original.map(|v|u64::from(v.leverage)),"current_emergency_e8":order.order.emergency_px().0.to_string(),"current_u_e8":order.u_px.0.to_string(),"execution_certified_at_us":certificate.map(|v|v.certified_at.0),"execution_terms_basis":if certificate.is_some_and(|v|v.touch){"CERTIFIED_TOUCH"}else if certificate.is_some(){"CERTIFIED_T97"}else if original.is_some(){"ORIGINAL_GRANT"}else{"NATIVE_ORDER_ONLY"},"reason":if original.is_none(){Some("ORIGINAL_MARGIN_GRANT_TERMS_MISSING")}else{None},"limit_e8":order.order.resting_px().map(|v|v.0.to_string()),"state":format!("{:?}",order.order.state()),"reduce_only":intent.body.reduce_only,"created_at_us":intent.body.created_at.0,"package_id":intent.body.package.as_ref().map(|v|v.key.id.to_string()),"package_version":intent.body.package.as_ref().map(|v|v.key.version.to_string()),"layer_id":order.layer_id.0.to_string(),"reservation_id":order.reservation_id.0.to_string(),"pending_cancel":order.pending_cancel,"consumed_fills":order.consumed_fills as u64,"source_ref":source}),
            )?;
            for (ordinal, fill) in order
                .order
                .fills()
                .iter()
                .enumerate()
                .skip(order.order.fills().len().saturating_sub(200))
            {
                append(
                    rows,
                    "orders",
                    json!({"key":format!("{hash}:fill:{ordinal}"),"intent_hash":hash,"kind":"FILL","campaign_id":id,"symbol":symbol,"ordinal":ordinal as u64,"qty_e8":fill.qty.0.to_string(),"fill_price_e8":fill.px.0.to_string(),"fee_e16":fill.fee.0.to_string(),"filled_at_us":fill.filled_at.0,"late":fill.late,"arm":format!("{:?}",fill.arm),"source_ref":source}),
                )?;
            }
        }
        for exit in &self.state.exits {
            append(
                rows,
                "orders",
                json!({"key":exit.intent.intent_hash.to_hex(),"intent_hash":exit.intent.intent_hash.to_hex(),"kind":"ORDER","symbol":format!("{:?}",exit.symbol),"campaign_id":exit.campaign_id.to_string(),"side":format!("{:?}",exit.intent.body.side),"qty_e8":exit.qty.0.to_string(),"state":"REDUCE_PENDING","reduce_only":true,"created_at_us":exit.intent.body.created_at.0,"source_ref":source}),
            )?;
        }
        for order in self.state.tactical.values() {
            append(
                rows,
                "orders",
                json!({"key":order.intent.intent_hash.to_hex(),"intent_hash":order.intent.intent_hash.to_hex(),"kind":"ORDER","symbol":format!("{:?}",order.symbol),"campaign_id":order.campaign_id.to_string(),"side":format!("{:?}",order.intent.body.side),"qty_e8":order.qty.0.to_string(),"limit_e8":order.limit_px.0.to_string(),"state":"TACTICAL_RESTING","reduce_only":true,"created_at_us":order.posted_at.0,"source_ref":source}),
            )?;
        }
        Ok(())
    }
}
