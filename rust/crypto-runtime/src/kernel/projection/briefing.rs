//! Bounded original context rows known at the completed cut. These are source facts, not assessments.
use super::*;
use crypto_domain::num::Dur;
use crypto_domain::semantic::ClassificationEnvelopeV1;

mod macro_rows;
mod slow_rows;

/// # unverified initial: raw UI history bounds within the existing native readmodel budget.
const RAW_ROWS: usize = 200;
const SURPRISE_ROWS: usize = 12;
const MAX_SOURCE_TEXT_BYTES: usize = 65_536;

pub(super) fn source_text(value: &str) -> Result<&str, ReadModelError> {
    if value.len() > MAX_SOURCE_TEXT_BYTES {
        return Err(refuse("context source text exceeds projection bound"));
    }
    Ok(value)
}

fn joined_source(values: &[String]) -> Result<String, ReadModelError> {
    let separators = values
        .len()
        .saturating_sub(1)
        .checked_mul(2)
        .ok_or_else(|| refuse("context source label size overflow"))?;
    let size = values
        .iter()
        .try_fold(separators, |size, value| size.checked_add(value.len()))
        .ok_or_else(|| refuse("context source text size overflow"))?;
    if size > MAX_SOURCE_TEXT_BYTES {
        return Err(refuse("context source labels exceed projection bound"));
    }
    Ok(values.join(", "))
}

pub(super) fn text_fields(
    envelope: &ClassificationEnvelopeV1,
    instrument_ids: &[String],
) -> Result<Value, ReadModelError> {
    let body = envelope.classification.as_ref();
    Ok(json!({
        "input_hash":envelope.input_hash.to_hex(),"model":source_text(&envelope.model)?,"prompt_version":source_text(&envelope.prompt_version)?,
        "generated_at_us":envelope.generated_at.0,"available_at_us":envelope.available_at.0,"expires_at_us":envelope.expires_at.0,
        "status":envelope.validation_status,"reason":envelope.fallback_reason.map(|v|format!("{v:?}")).unwrap_or_else(||"ARTICLE_HEADLINE_URL_AND_FULLTEXT_NOT_RETAINED".into()),
        "instrument_ids":joined_source(instrument_ids)?,"affected_symbols":body.map(|v|joined_source(&v.affected)).transpose()?,"statement":body.map(|v|source_text(&v.reasoning)).transpose()?,
        "event":body.map(|v|v.event_kind),"direction":body.map(|v|v.direction),"risk":body.map(|v|v.risk),"horizon":body.map(|v|v.horizon),
        "magnitude":body.map(|v|v.magnitude),"confidence_e8":body.map(|v|v.confidence.0.to_string()),"policy_tone":body.map(|v|v.policy_tone),
        "source_ref":format!("native:text-outbox:{}",envelope.input_hash.to_hex()),
    }))
}

fn append_raw_missing(rows: &mut Rows, kind: &str, reason: &str) -> Result<(), ReadModelError> {
    append(
        rows,
        "interpretation",
        json!({"key":format!("raw:missing:{kind}"),"kind":kind,"scope":"ORIGINAL_SOURCE_ROWS","status":"MISSING","reason":reason}),
    )
}

impl Kernel<'_> {
    pub(super) fn append_briefing_projection(
        &self,
        rows: &mut Rows,
        at: Ts,
    ) -> Result<(), ReadModelError> {
        let Some(lane) = self.lanes.first() else {
            return Ok(());
        };
        self.append_macro_source_rows(rows, lane, at)?;
        self.append_text_source_rows(rows, lane, at)?;
        self.append_slow_source_rows(rows, at)
    }

    fn append_text_source_rows(
        &self,
        rows: &mut Rows,
        lane: &SymbolLane<'_>,
        at: Ts,
    ) -> Result<(), ReadModelError> {
        let context = lane.driver.text_context();
        let selected = context
            .envelopes()
            .rev()
            .filter(|(_, envelope)| envelope.available_at <= at)
            .take(RAW_ROWS)
            .collect::<Vec<_>>();
        if selected.is_empty() {
            return append_raw_missing(
                rows,
                "TEXT_CLASSIFICATION",
                "NO_ORIGINAL_TEXT_OUTBOX_ROWS_AT_CUT",
            );
        }
        for (index, envelope) in selected.into_iter().rev() {
            let mut row = object(text_fields(
                envelope,
                context.instrument_ids(index).unwrap_or_default(),
            )?)?;
            row.insert("key".into(), json!(format!("raw:text:{index}")));
            row.insert("kind".into(), json!("TEXT_CLASSIFICATION"));
            row.insert("scope".into(), json!("ORIGINAL_SOURCE_ROWS"));
            row.insert("ordinal".into(), json!(index as u64));
            append(rows, "interpretation", Value::Object(row))?;
            if let Some(body) = &envelope.classification {
                for (ordinal, quote) in body.evidence_quotes.iter().enumerate() {
                    append(
                        rows,
                        "interpretation",
                        json!({"key":format!("raw:text:{index}:quote:{ordinal}"),"kind":"TEXT_QUOTE","input_hash":envelope.input_hash.to_hex(),"ordinal":ordinal as u64,"evidence_quote":source_text(quote)?,"available_at_us":envelope.available_at.0,"source_ref":format!("raw:text:{index}"),"scope":"ORIGINAL_SOURCE_ROWS","status":"RECORDED_QUOTE"}),
                    )?;
                }
            }
        }
        append(
            rows,
            "interpretation",
            json!({"key":"raw:text:article-source","kind":"NEWS_ARTICLE_SOURCE","scope":"ORIGINAL_SOURCE_ROWS","status":"UNSUPPORTED","reason":"HEADLINE_URL_FULLTEXT_AND_PUBLISHER_NOT_RETAINED_IN_NATIVE_OUTBOX"}),
        )
    }
}
