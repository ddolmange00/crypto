//! The last successful book step's retained readings, without selecting or evaluating inputs.
use super::*;
use crate::replay::driver::evaluated_context::EvaluatedContext;

mod liquidation;

fn append_evaluated(
    rows: &mut Rows,
    axis: &'static str,
    symbol: &str,
    kind: &str,
    evaluated: Option<&EvaluatedContext>,
    fields: Value,
) -> Result<(), ReadModelError> {
    let mut row = object(fields)?;
    row.insert("key".into(), json!(format!("{symbol}:evaluated:{kind}")));
    row.insert("symbol".into(), json!(symbol));
    row.insert("kind".into(), json!(kind));
    row.insert("scope".into(), json!("LAST_NATIVE_BOOK_ASSESSMENT"));
    row.insert(
        "assessed_at_us".into(),
        json!(evaluated.map(|v| v.assessed_at.0)),
    );
    row.insert(
        "evidence_fed".into(),
        json!(evaluated.map(|v| v.evidence_fed)),
    );
    row.entry("source_ref")
        .or_insert_with(|| json!("native:driver.last_evaluated_context"));
    row.entry("status").or_insert_with(|| json!("ASSESSED"));
    if let Some(available) = row.get("available_at_us").and_then(Value::as_i64)
        && evaluated.is_none_or(|v| available > v.assessed_at.0)
    {
        return Err(refuse("future source in retained evaluated context"));
    }
    append(rows, axis, Value::Object(row))
}

fn unavailable() -> Value {
    json!({"status":"MISSING","reason":"NATIVE_READING_DISABLED_OR_MISSING_AT_ASSESSMENT"})
}

fn append_selected_quotes(
    rows: &mut Rows,
    symbol: &str,
    index: usize,
    evaluated: &EvaluatedContext,
    envelope: &crypto_domain::semantic::ClassificationEnvelopeV1,
) -> Result<(), ReadModelError> {
    let Some(body) = envelope.classification.as_ref() else {
        return Ok(());
    };
    if body.evidence_quotes.len() > crypto_domain::semantic::MAX_EVIDENCE_QUOTES {
        return Err(refuse("selected native text exceeds quote contract"));
    }
    for (ordinal, quote) in body.evidence_quotes.iter().enumerate() {
        append(
            rows,
            "interpretation",
            json!({
                "key":format!("{symbol}:evaluated:TEXT_SELECTED:{index}:quote:{ordinal}"),"symbol":symbol,"kind":"TEXT_SELECTED_QUOTE",
                "input_hash":envelope.input_hash.to_hex(),"ordinal":ordinal as u64,"evidence_quote":super::briefing::source_text(quote)?,
                "available_at_us":envelope.available_at.0,"assessed_at_us":evaluated.assessed_at.0,"evidence_fed":evaluated.evidence_fed,
                "source_ref":format!("raw:text:{index}"),"scope":"LAST_NATIVE_BOOK_ASSESSMENT","status":"RECORDED_QUOTE",
            }),
        )?;
    }
    Ok(())
}

impl Kernel<'_> {
    pub(super) fn append_context_projection(
        &self,
        rows: &mut Rows,
        at: Ts,
    ) -> Result<(), ReadModelError> {
        for lane in &self.lanes {
            let symbol = format!("{:?}", lane.symbol());
            let evaluated = lane.driver.last_evaluated_context();
            if evaluated.is_some_and(|v| v.assessed_at > at) {
                return Err(refuse("future retained native book assessment"));
            }
            append_evaluated(
                rows,
                "interpretation",
                &symbol,
                "EVALUATED_CONTEXT",
                evaluated,
                if evaluated.is_some() {
                    json!({"status":"ASSESSED"})
                } else {
                    json!({"status":"MISSING","reason":"NO_SUCCESSFUL_NATIVE_BOOK_STEP_RETAINED"})
                },
            )?;
            self.append_macro_readings(rows, &symbol, evaluated)?;
            self.append_options_readings(rows, &symbol, evaluated)?;
            self.append_liquidation_reading(rows, &symbol, evaluated)?;
            self.append_slow_readings(rows, &symbol, evaluated)?;
            let premium = evaluated.and_then(|v| v.cross_venue).map(|v| json!({
                "direction":format!("{:?}",v.direction),"value_e8":v.premium_vs_perp_pct_e8.to_string(),
                "available_at_us":v.available_at.0,"provenance":"C_MODELLED",
            })).unwrap_or_else(unavailable);
            append_evaluated(
                rows,
                "interpretation",
                &symbol,
                "CROSS_VENUE",
                evaluated,
                premium,
            )?;
            if let Some(envelope) = lane.driver.evaluated_text_envelope() {
                let index = evaluated
                    .and_then(|v| v.text.as_ref())
                    .ok_or_else(|| refuse("text owner binding missing"))?
                    .row_index;
                let mut fields = object(super::briefing::text_fields(
                    envelope,
                    lane.driver
                        .text_context()
                        .instrument_ids(index)
                        .unwrap_or_default(),
                )?)?;
                fields.insert("source_ref".into(), json!(format!("raw:text:{index}")));
                append_evaluated(
                    rows,
                    "interpretation",
                    &symbol,
                    "TEXT_SELECTED",
                    evaluated,
                    Value::Object(fields),
                )?;
                append_selected_quotes(
                    rows,
                    &symbol,
                    index,
                    evaluated.ok_or_else(|| refuse("text assessment missing"))?,
                    envelope,
                )?;
            } else {
                if evaluated.is_some_and(|v| v.text.is_some()) {
                    return Err(refuse(
                        "retained evaluated text no longer matches its original envelope",
                    ));
                }
                append_evaluated(
                    rows,
                    "interpretation",
                    &symbol,
                    "TEXT_SELECTED",
                    evaluated,
                    unavailable(),
                )?;
            }
        }
        Ok(())
    }

    fn append_macro_readings(
        &self,
        rows: &mut Rows,
        symbol: &str,
        evaluated: Option<&EvaluatedContext>,
    ) -> Result<(), ReadModelError> {
        let regime = evaluated.and_then(|v| v.macro_regime).map(|v| json!({
            "risk":format!("{:?}",v.risk),"above_trend":v.above_trend,"value_e8":v.vix.to_string(),
            "dollar_change_bp":v.dollar_change_bp.to_string(),"rates_change_bp":v.rates_change_bp.to_string(),
            "dollar_stress":v.dollar_stress,"rates_stress":v.rates_stress,"available_at_us":v.available_at.0,
            "provenance":"C_MODELLED",
        })).unwrap_or_else(unavailable);
        append_evaluated(
            rows,
            "interpretation",
            symbol,
            "MACRO_REGIME",
            evaluated,
            regime,
        )?;
        let surprise = evaluated.and_then(|v| v.macro_surprise).map(|v| json!({
            "event":v.kind.code(),"direction":format!("{:?}",v.direction),"z_e8":v.z_e8.to_string(),
            "available_at_us":v.available_at.0,"provenance":"C_MODELLED",
            "reason":"MARKET_IMPLIED_EXPECTATION;SURVEY_CONSENSUS_NOT_RETAINED",
        })).unwrap_or_else(unavailable);
        append_evaluated(
            rows,
            "interpretation",
            symbol,
            "MACRO_SURPRISE",
            evaluated,
            surprise,
        )
    }

    fn append_options_readings(
        &self,
        rows: &mut Rows,
        symbol: &str,
        evaluated: Option<&EvaluatedContext>,
    ) -> Result<(), ReadModelError> {
        let vol = evaluated
            .and_then(|v| v.vol_regime)
            .map(|v| {
                json!({
                    "value_e8":v.value_e8.to_string(),"percentile_e8":v.percentile_e8.to_string(),
                    "value":format!("{:?}",v.risk),"available_at_us":v.available_at.0,
                })
            })
            .unwrap_or_else(unavailable);
        append_evaluated(rows, "derivs", symbol, "DVOL", evaluated, vol)?;
        let gamma = evaluated.and_then(|v| v.gamma);
        let gex = gamma.map(|v| json!({"value_e8":v.gex_total_e8.to_string(),"source_at_us":v.snapshot_at.0,"available_at_us":v.available_at.0})).unwrap_or_else(unavailable);
        append_evaluated(rows, "derivs", symbol, "GEX", evaluated, gex)?;
        for (kind, wall) in [
            ("CALL_WALL", gamma.and_then(|v| v.call_wall)),
            ("PUT_WALL", gamma.and_then(|v| v.put_wall)),
        ] {
            let fields = wall.zip(gamma).map(|(wall,v)|json!({"price_e8":wall.0.to_string(),"source_at_us":v.snapshot_at.0,"available_at_us":v.available_at.0})).unwrap_or_else(unavailable);
            append_evaluated(rows, "derivs", symbol, kind, evaluated, fields)?;
        }
        append_evaluated(
            rows,
            "derivs",
            symbol,
            "OPTIONS_STRIKES",
            evaluated,
            json!({"status":"UNSUPPORTED","reason":"STRIKE_CHAIN_AND_MAX_PAIN_NOT_RETAINED_IN_NATIVE_OWNER"}),
        )
    }

    fn append_slow_readings(
        &self,
        rows: &mut Rows,
        symbol: &str,
        evaluated: Option<&EvaluatedContext>,
    ) -> Result<(), ReadModelError> {
        use crypto_scenario::evidence::context::ContextSourceRef;
        let frame = evaluated.and_then(|v| v.data_axes.package_evidence);
        if frame.is_some_and(|frame| evaluated.is_none_or(|v| frame.assessed_at != v.assessed_at)) {
            return Err(refuse("retained context assessment cut differs"));
        }
        for (kind, reading, assessment, source) in [
            (
                "SENTIMENT",
                evaluated.and_then(|v| v.data_axes.sentiment),
                frame.map(|v| v.sentiment),
                ContextSourceRef::FearGreed,
            ),
            (
                "STABLECOIN_LIQUIDITY",
                evaluated.and_then(|v| v.data_axes.liquidity),
                frame.map(|v| v.liquidity),
                ContextSourceRef::StablecoinLiquidity,
            ),
            (
                "COT",
                evaluated.and_then(|v| v.data_axes.cot),
                frame.map(|v| v.cot),
                ContextSourceRef::CotPositioning,
            ),
            (
                "OI_AGGREGATE",
                evaluated.and_then(|v| v.data_axes.oi_aggregate),
                frame.map(|v| v.oi_aggregate),
                ContextSourceRef::OiAggregateFunding,
            ),
        ] {
            let reading = assessment.map_or(reading, |v| v.reading);
            let mut fields = object(reading.map(|v|json!({"value_e8":v.value_e8.to_string(),"direction":format!("{:?}",v.direction),"available_at_us":v.available_at.0,"provenance":format!("{:?}",v.provenance)})).unwrap_or_else(unavailable))?;
            if let Some(assessment) = assessment {
                fields.insert("source_ref".into(), json!(source));
                fields.insert(
                    "source_at_us".into(),
                    json!(assessment.source_at.map(|v| v.0)),
                );
                fields.insert(
                    "available_at_us".into(),
                    json!(assessment.available_at.map(|v| v.0)),
                );
                fields.insert(
                    "expires_at_us".into(),
                    json!(assessment.valid_until.map(|v| v.0)),
                );
                fields.insert("reason".into(), json!(assessment.unknown_reason));
            }
            append_evaluated(
                rows,
                "interpretation",
                symbol,
                kind,
                evaluated,
                Value::Object(fields),
            )?;
        }
        Ok(())
    }
}
