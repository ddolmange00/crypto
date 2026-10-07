//! Original slow rows are bounded and PIT-filtered, without deriving a new stance.
use super::*;

impl Kernel<'_> {
    pub(super) fn append_slow_source_rows(
        &self,
        rows: &mut Rows,
        at: Ts,
    ) -> Result<(), ReadModelError> {
        let Some(first) = self.lanes.first() else {
            return Ok(());
        };
        let slow = &first.driver.macro_context().data_axes;
        if let Some(context) = &slow.sentiment {
            for row in context
                .rows
                .iter()
                .rev()
                .filter(|row| row.at_us <= at.0 && row.available_at_us <= at.0)
                .take(RAW_ROWS)
                .collect::<Vec<_>>()
                .into_iter()
                .rev()
            {
                append(
                    rows,
                    "interpretation",
                    json!({"key":format!("raw:sentiment:{}",row.at_us),"kind":"SENTIMENT_SOURCE","axis":"SENTIMENT","value_e8":(i64::from(row.value)*crypto_domain::num::E8).to_string(),"source_at_us":row.at_us,"available_at_us":row.available_at_us,"scope":"ORIGINAL_SOURCE_ROWS","source_ref":context.digest.to_hex(),"status":"RECORDED_SOURCE_VALUE"}),
                )?;
            }
        } else {
            append_raw_missing(
                rows,
                "SENTIMENT_SOURCE",
                "SENTIMENT_SOURCE_DISABLED_OR_MISSING",
            )?;
        }
        if let Some(context) = &slow.liquidity {
            for row in context
                .rows
                .iter()
                .rev()
                .filter(|row| row.at_us <= at.0 && row.available_at_us <= at.0)
                .take(RAW_ROWS)
                .collect::<Vec<_>>()
                .into_iter()
                .rev()
            {
                append(
                    rows,
                    "interpretation",
                    json!({"key":format!("raw:liquidity:{}",row.at_us),"kind":"STABLECOIN_SOURCE","axis":"STABLECOIN_LIQUIDITY","value_e8":row.total_circulating_usd_e8.0.to_string(),"source_at_us":row.at_us,"available_at_us":row.available_at_us,"scope":"ORIGINAL_SOURCE_ROWS","source_ref":context.digest.to_hex(),"status":"RECORDED_SOURCE_VALUE"}),
                )?;
            }
        } else {
            append_raw_missing(
                rows,
                "STABLECOIN_SOURCE",
                "LIQUIDITY_SOURCE_DISABLED_OR_MISSING",
            )?;
        }
        for lane in &self.lanes {
            let symbol = lane.symbol();
            let slow = &lane.driver.macro_context().data_axes;
            if let Some(context) = &slow.cot {
                for row in context
                    .rows(symbol)
                    .iter()
                    .rev()
                    .filter(|row| row.release_at_us <= at.0 && row.available_at_us <= at.0)
                    .take(RAW_ROWS)
                    .collect::<Vec<_>>()
                    .into_iter()
                    .rev()
                {
                    append(
                        rows,
                        "interpretation",
                        json!({"key":format!("raw:cot:{symbol:?}:{}",row.release_at_us),"symbol":format!("{symbol:?}"),"kind":"COT_SOURCE","axis":"COT","value_e8":row.net_oi_e8.map(|v|v.to_string()),"source_at_us":row.as_of_us,"release_at_us":row.release_at_us,"available_at_us":row.available_at_us,"scope":"ORIGINAL_SOURCE_ROWS","source_ref":"native:CotContext.rows","status":if row.net_oi_e8.is_some(){"COMPLETE_WEEK"}else{"INCOMPLETE_WEEK"},"reason":if row.net_oi_e8.is_none(){Some("MISSING_MARKET_OR_OPEN_INTEREST")}else{None}}),
                    )?;
                }
            }
            if let Some(context) = &lane.driver.cross_venue_context().oi_aggregate {
                for row in context
                    .rows(symbol)
                    .iter()
                    .rev()
                    .filter(|row| row.at_us <= at.0 && row.available_at_us <= at.0)
                    .take(RAW_ROWS)
                    .collect::<Vec<_>>()
                    .into_iter()
                    .rev()
                {
                    append(
                        rows,
                        "derivs",
                        json!({"key":format!("raw:oi-aggregate:{symbol:?}:{}",row.at_us),"symbol":format!("{symbol:?}"),"kind":"OI_AGGREGATE_SOURCE","value_e8":row.aggregate_single_base_e8.map(|v|v.to_string()),"rate_e8":row.weighted_funding_per_hour_e8.map(|v|v.to_string()),"source_at_us":row.at_us,"available_at_us":row.available_at_us,"complete":row.complete,"venues_expected":joined_source(&row.venues_expected)?,"venues_present":joined_source(&row.venues_present)?,"funding_venues":joined_source(&row.weighted_funding_venues)?,"scope":"ORIGINAL_SOURCE_ROWS","source_ref":"native:OiAggregateContext.rows","status":if row.complete{"COMPLETE_HOUR"}else{"INCOMPLETE_HOUR"}}),
                    )?;
                }
            }
        }
        append(
            rows,
            "interpretation",
            json!({"key":"raw:missing:cnn-sentiment","kind":"CNN_SENTIMENT_SOURCE","scope":"ORIGINAL_SOURCE_ROWS","status":"UNSUPPORTED","reason":"SOURCE_NOT_CONNECTED"}),
        )
    }
}
