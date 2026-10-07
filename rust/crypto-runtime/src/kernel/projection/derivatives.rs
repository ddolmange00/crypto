//! PIT source facts and existing context-owner readings; never advance the liquidation cursor.
use super::*;
use crate::kernel::event::{EventPayload, LiquidationFact};

impl Kernel<'_> {
    pub(super) fn append_derivatives_projection(
        &self,
        rows: &mut Rows,
        at: Ts,
    ) -> Result<(), ReadModelError> {
        for lane in &self.lanes {
            let symbol = format!("{:?}", lane.symbol());
            if let Some(entry) = lane
                .driver
                .live_funding_sources()
                .filter(|v| v.admitted_cut <= at && v.event.envelope.available_at <= at)
                .last()
            {
                let event = &entry.event;
                append(
                    rows,
                    "derivs",
                    json!({"key":format!("{symbol}:funding"),"symbol":symbol,"kind":"FUNDING_RATE","rate_e8":event.fact.rate.0.to_string(),"available_at_us":event.envelope.available_at.0,"source_at_us":event.fact.funding_time.0,"received_at_us":event.envelope.received_at.0,"admitted_cut_us":entry.admitted_cut.0,"provenance":format!("{:?}",event.envelope.provenance),"source_ref":event.envelope.event_id.0.to_hex(),"status":"ADMITTED_SOURCE_FACT"}),
                )?;
            } else {
                missing(
                    rows,
                    &symbol,
                    "FUNDING_RATE",
                    "NO_NATIVE_FUNDING_SOURCE_AT_CUT",
                )?;
            }
            if let Some(entry) = lane
                .driver
                .live_positioning_sources()
                .filter(|v| v.admitted_cut <= at && v.event.envelope.available_at <= at)
                .last()
            {
                let event = &entry.event;
                append(
                    rows,
                    "derivs",
                    json!({"key":format!("{symbol}:positioning"),"symbol":symbol,"kind":"POSITIONING","value_e8":event.fact.crowd.0.to_string(),"secondary_e8":event.fact.top.0.to_string(),"available_at_us":event.envelope.available_at.0,"source_at_us":event.fact.snapshot_at.0,"received_at_us":event.envelope.received_at.0,"admitted_cut_us":entry.admitted_cut.0,"provenance":format!("{:?}",event.envelope.provenance),"source_ref":event.envelope.event_id.0.to_hex(),"status":"ADMITTED_SOURCE_FACT"}),
                )?;
            } else {
                missing(
                    rows,
                    &symbol,
                    "POSITIONING",
                    "NO_NATIVE_POSITIONING_SOURCE_AT_CUT",
                )?;
            }
            self.append_liquidation_sources(rows, lane, &symbol, at)?;
            let trade_minutes = lane
                .driver
                .live_trade_sources()
                .filter(|v| v.admitted_cut <= at && v.event.envelope.available_at <= at)
                .collect::<Vec<_>>();
            for entry in trade_minutes
                .iter()
                .skip(trade_minutes.len().saturating_sub(200))
            {
                let event = &entry.event;
                let stats = event.fact.stats;
                append(
                    rows,
                    "derivs",
                    json!({"key":format!("{symbol}:trade-minute:{}",event.fact.open_time.0),"symbol":symbol,"kind":"TRADE_MINUTE","taker_buy_e8":stats.map(|v|v.taker_buy.0.to_string()),"taker_sell_e8":stats.map(|v|v.taker_sell.0.to_string()),"first_trade_id":stats.and_then(|v|v.agg_ids).map(|v|v.first.to_string()),"last_trade_id":stats.and_then(|v|v.agg_ids).map(|v|v.last.to_string()),"source_at_us":event.fact.open_time.0,"available_at_us":event.envelope.available_at.0,"received_at_us":event.envelope.received_at.0,"admitted_cut_us":entry.admitted_cut.0,"provenance":format!("{:?}",event.envelope.provenance),"source_ref":event.envelope.event_id.0.to_hex(),"status":if stats.is_some(){"COMPLETE_MINUTE"}else{"GAPPED_MINUTE"}}),
                )?;
            }
            let evidence = lane
                .driver
                .market
                .evidence(at, &self.config.policies.market_input);
            for event in evidence.trades.iter().rev().take(200).rev() {
                if let crate::replay::market_input::MarketFact::Trade(fact) = event.fact {
                    append(
                        rows,
                        "derivs",
                        json!({"key":format!("{symbol}:trade:{}",fact.agg_trade_id),"symbol":symbol,"kind":"TRADE_PRINT","price_e8":fact.price.0.to_string(),"qty_e8":fact.qty.0.to_string(),"value":if fact.buyer_is_maker {"SELL"} else {"BUY"},"source_at_us":fact.trade_time.0,"received_at_us":fact.received_at.0,"available_at_us":event.envelope.available_at.0,"provenance":format!("{:?}",event.envelope.provenance),"source_ref":event.envelope.event_id.0.to_hex(),"status":"RECORDED_PRINT"}),
                    )?;
                }
            }
            for view in lane.lanes() {
                if let Some((assessed, records)) = lane.driver.management_providers(view.stf) {
                    if assessed > at {
                        return Err(refuse("future materialized provider evidence"));
                    }
                    for (ordinal, record) in records.iter().enumerate() {
                        append(
                            rows,
                            "derivs",
                            json!({"key":format!("{symbol}:{:?}:provider:{ordinal}",view.stf),"symbol":symbol,"kind":format!("PROVIDER_{:?}",record.provider),"tf":format!("{:?}",view.stf),"ordinal":ordinal as u64,"value":format!("{:?}:{:?}",record.card_side,record.verdict),"status":if record.unknown_cause.is_some(){"UNKNOWN"}else{"ASSESSED"},"reason":record.unknown_cause.map(|v|format!("{v:?}")).or_else(||record.silent_reason.map(|v|format!("{v:?}"))),"available_at_us":assessed.0,"source_ref":record.legacy_source}),
                        )?;
                    }
                }
            }
        }
        Ok(())
    }

    fn append_liquidation_sources(
        &self,
        rows: &mut Rows,
        lane: &SymbolLane<'_>,
        symbol: &str,
        at: Ts,
    ) -> Result<(), ReadModelError> {
        let mut latest = BTreeMap::new();
        for entry in lane
            .driver
            .live_liquidation_sources()
            .filter(|v| v.admitted_cut <= at && v.envelope.available_at <= at)
        {
            if let EventPayload::Liquidation(fact) = entry.body {
                latest.insert(fact.key().0, (entry, fact));
            }
        }
        for (entry, fact) in latest.values() {
            let (kind, value, secondary, rate) = match fact {
                LiquidationFact::Minute {
                    quote_volume,
                    taker_buy_quote,
                    ..
                } => (
                    "LIQ_MAP_MINUTE",
                    quote_volume.0.to_string(),
                    Some(taker_buy_quote.0.to_string()),
                    None,
                ),
                LiquidationFact::OpenInterest { open_interest, .. } => {
                    ("OPEN_INTEREST", open_interest.0.to_string(), None, None)
                }
                LiquidationFact::Hyperliquid {
                    open_interest,
                    max_leverage,
                    ..
                } => (
                    "HYPERLIQUID_OI",
                    open_interest.0.to_string(),
                    None,
                    Some(max_leverage.to_string()),
                ),
            };
            append(
                rows,
                "derivs",
                json!({"key":format!("{symbol}:{kind}"),"symbol":symbol,"kind":kind,"value_e8":value,"secondary_e8":secondary,"value":rate,"source_at_us":entry.envelope.source_event_time.map(|v|v.0),"received_at_us":entry.envelope.received_at.0,"available_at_us":entry.envelope.available_at.0,"admitted_cut_us":entry.admitted_cut.0,"provenance":format!("{:?}",entry.envelope.provenance),"source_ref":entry.envelope.event_id.0.to_hex(),"status":"ADMITTED_MAP_SOURCE_FACT"}),
            )?;
        }
        Ok(())
    }
}
fn missing(rows: &mut Rows, symbol: &str, kind: &str, reason: &str) -> Result<(), ReadModelError> {
    append(
        rows,
        "derivs",
        json!({"key":format!("{symbol}:missing:{kind}"),"symbol":symbol,"kind":kind,"status":"UNSUPPORTED","reason":reason}),
    )
}
