//! Calendar, daily observations and measured surprise rows retain their original source instants.
use super::*;

impl Kernel<'_> {
    pub(super) fn append_macro_source_rows(
        &self,
        rows: &mut Rows,
        lane: &SymbolLane<'_>,
        at: Ts,
    ) -> Result<(), ReadModelError> {
        let context = lane.driver.macro_context();
        if let Some(calendar) = &context.calendar {
            let kst = at.0.saturating_add(9 * Dur::HOUR.0);
            let day = kst.div_euclid(Dur::DAY.0);
            let start = (day - (day + 3).rem_euclid(7))
                .saturating_mul(Dur::DAY.0)
                .saturating_sub(9 * Dur::HOUR.0);
            let end = start.saturating_add(42 * Dur::DAY.0);
            append(
                rows,
                "interpretation",
                json!({"key":"raw:calendar:coverage","kind":"CALENDAR_COVERAGE","scope":"ORIGINAL_SOURCE_ROWS","coverage_start_us":calendar.coverage.0.0,"coverage_end_us":calendar.coverage.1.0,"window_start_us":start,"window_end_us":end,"source_ref":calendar.digest.to_hex(),"status":"RECORDED_COVERAGE","reason":"ONLY_SCHEDULE_ROWS_ORIGINALLY_AVAILABLE_BY_CUT;NO_CONSENSUS_OR_PREVIOUS_VALUE_IN_NATIVE_OWNER"}),
            )?;
            for event in calendar
                .events
                .iter()
                .filter(|event| {
                    event.available_at <= at
                        && event.release_at.0 >= start
                        && event.release_at.0 < end
                })
                .take(RAW_ROWS)
            {
                append(
                    rows,
                    "interpretation",
                    json!({"key":format!("raw:calendar:{}:{}",event.kind.code(),event.release_at.0),"kind":"CALENDAR_EVENT","event":event.kind.code(),"release_at_us":event.release_at.0,"available_at_us":event.available_at.0,"scope":"ORIGINAL_SOURCE_ROWS","source_ref":calendar.digest.to_hex(),"status":"KNOWN_SCHEDULE","reason":"CONSENSUS_AND_PREVIOUS_VALUE_NOT_RETAINED_IN_NATIVE_OWNER"}),
                )?;
            }
        } else {
            append_raw_missing(rows, "CALENDAR_COVERAGE", "NO_ORIGINAL_CALENDAR_OWNER")?;
        }
        if let Some(daily) = &context.daily {
            for (series, observations) in [
                ("SP500", &daily.set.sp500),
                ("VIXCLS", &daily.set.vix),
                ("DGS10", &daily.set.ust10y),
                ("BROAD_DOLLAR", &daily.set.dollar),
            ] {
                let end = observations.partition_point(|row| row.available_at <= at);
                let selected = observations[..end]
                    .iter()
                    .rev()
                    .filter(|row| row.day <= at)
                    .take(RAW_ROWS)
                    .collect::<Vec<_>>();
                for row in selected.into_iter().rev() {
                    append(
                        rows,
                        "interpretation",
                        json!({"key":format!("raw:daily:{series}:{}",row.day.0),"kind":"MACRO_DAILY","series":series,"source_at_us":row.day.0,"available_at_us":row.available_at.0,"value_e8":row.value.to_string(),"segment":row.segment,"scope":"ORIGINAL_SOURCE_ROWS","source_ref":daily.digest.to_hex(),"status":"FIRST_RELEASE_OBSERVATION"}),
                    )?;
                }
            }
        } else {
            append_raw_missing(rows, "MACRO_DAILY", "NO_ORIGINAL_DAILY_MACRO_OWNER")?;
        }
        if let Some(surprise) = &context.surprise {
            let end = surprise.rows.partition_point(|row| row.release_at <= at);
            for row in surprise.rows[..end].iter().rev().take(SURPRISE_ROWS).rev() {
                append(
                    rows,
                    "interpretation",
                    json!({"key":format!("raw:surprise:{}",row.release_at.0),"kind":"MACRO_SURPRISE_HISTORY","event":row.kind.code(),"release_at_us":row.release_at.0,"available_at_us":row.release_at.0,"z_e8":row.z_e8.to_string(),"direction":format!("{:?}",row.direction),"scope":"ORIGINAL_SOURCE_ROWS","source_ref":surprise.digest.to_hex(),"status":"MEASURED_SOURCE_ROW","reason":"MARKET_IMPLIED_EXPECTATION;SURVEY_CONSENSUS_ACTUAL_AND_IMPLIED_LEVELS_NOT_RETAINED"}),
                )?;
            }
        } else {
            append_raw_missing(
                rows,
                "MACRO_SURPRISE_HISTORY",
                "NO_MEASURED_ORIGINAL_SURPRISE_OWNER",
            )?;
        }
        Ok(())
    }
}
