//! Exact last evaluated price buckets. No runner advance, density classification or top-k ranking.
use super::*;

/// # unverified initial: presentation bound within the existing 50k-row / 8MiB readmodel budget.
const MAX_BUCKET_ROWS: usize = 2_000;

impl Kernel<'_> {
    pub(super) fn append_liquidation_reading(
        &self,
        rows: &mut Rows,
        symbol: &str,
        evaluated: Option<&EvaluatedContext>,
    ) -> Result<(), ReadModelError> {
        let Some(snapshot) = evaluated.and_then(|v| v.liquidation.as_ref()) else {
            return append_evaluated(rows, "derivs", symbol, "LIQ_MAP", evaluated, unavailable());
        };
        let assessed = evaluated.ok_or_else(|| refuse("liquidation assessment missing"))?;
        if snapshot.at > assessed.assessed_at
            || snapshot.available_at > snapshot.at
            || format!("{:?}", snapshot.symbol) != symbol
        {
            return Err(refuse("retained liquidation source/cut/owner differs"));
        }
        let visible = snapshot.buckets.len().min(MAX_BUCKET_ROWS);
        append_evaluated(
            rows,
            "derivs",
            symbol,
            "LIQ_MAP",
            evaluated,
            json!({
                "source_at_us":snapshot.at.0,"available_at_us":snapshot.available_at.0,"epoch_us":snapshot.epoch.0,
                "bucket_width_e8":snapshot.bucket_width.0.to_string(),"intervals":snapshot.intervals,
                "intervals_with_oi":snapshot.intervals_with_oi,"intervals_with_venue":snapshot.intervals_with_venue,
                "total_rows":snapshot.buckets.len() as u64,"visible_rows":visible as u64,"provenance":"D_ESTIMATED",
                "status":if visible < snapshot.buckets.len(){"TRUNCATED"}else{"ASSESSED"},
                "reason":if visible < snapshot.buckets.len(){Some("LIQ_BUCKETS_TRUNCATED_TO_PROJECTION_BUDGET")}else{None},
            }),
        )?;
        for (ordinal, bucket) in snapshot.buckets.iter().take(MAX_BUCKET_ROWS).enumerate() {
            // The liquidation owner uses Money as USD e8; campaign accounting uses Money e16.
            append(
                rows,
                "derivs",
                json!({
                    "key":format!("{symbol}:evaluated:LIQ_BUCKET:{ordinal}"),"symbol":symbol,"kind":"LIQ_BUCKET",
                    "ordinal":ordinal as u64,"lo_e8":bucket.lo.0.to_string(),"hi_e8":bucket.hi.0.to_string(),
                    "long_liq_e8":bucket.long_liq.0.to_string(),"short_liq_e8":bucket.short_liq.0.to_string(),
                    "assessed_at_us":assessed.assessed_at.0,"source_at_us":snapshot.at.0,"available_at_us":snapshot.available_at.0,
                    "evidence_fed":assessed.evidence_fed,"scope":"LAST_NATIVE_BOOK_ASSESSMENT","provenance":"D_ESTIMATED",
                    "source_ref":"native:driver.last_evaluated_context.liquidation","status":"ASSESSED",
                }),
            )?;
        }
        append_evaluated(
            rows,
            "derivs",
            symbol,
            "LIQ_TIME_GRID",
            evaluated,
            json!({"status":"UNSUPPORTED","reason":"PRICE_BUCKET_SNAPSHOT_ONLY;TIME_GRID_INTENSITY_AND_TOP3_NOT_RETAINED"}),
        )
    }
}
