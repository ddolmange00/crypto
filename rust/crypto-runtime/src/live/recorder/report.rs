//! Report of `record --run` (PLAN I34-a C80-11 evidence: the measured bytes/day that replaces the
//! B_v3 assumptions). One JSON document (schema `crypto.v3.record_run.v1`) and a short text
//! summary. Extrapolated bytes/day = created bytes × 1 day / wall duration of the run.
use std::collections::BTreeMap;
use std::fmt::Write as _;

use crypto_domain::capability::CapabilityState;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::time::civil_from_days;
use crypto_store::ledger::Watermark;
use serde_json::{Value, json};

use super::core::RecorderCounters;
use super::sink::SinkCounters;
use super::start::{RecordRunReport, RowBytes, StopReason, WatermarkSample};
use crate::live::census::CensusSource;

pub const RECORD_RUN_SCHEMA: &str = "crypto.v3.record_run.v1";

/// What the run does not do (reported with every run).
const NOT_WIRED: [&str; 3] = [
    "ledger capability rows (row a): durable transitions are counted only",
    "automatic lake ingest of staged jobs (row g -> row f): run `crypto-runtime lake ingest`",
    "Tape seal (row h -> data/lake/tape): no seal job yet",
];

/// `2026-09-27T12:34:56Z` (µs dropped); an instant outside the calendar prints its µs.
pub fn build_utc_text(at: Ts) -> String {
    let days = at.0.div_euclid(Dur::DAY.0);
    let second_of_day = at.0.rem_euclid(Dur::DAY.0) / Dur::SECOND.0;
    match civil_from_days(days) {
        Ok((year, month, day)) => format!(
            "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
            second_of_day / 3600,
            second_of_day / 60 % 60,
            second_of_day % 60
        ),
        Err(_) => format!("{}us", at.0),
    }
}

pub fn build_stop_reason_text(reason: StopReason) -> String {
    match reason {
        StopReason::DurationElapsed => "DURATION_ELAPSED".to_string(),
        StopReason::StopFile => "STOP_FILE".to_string(),
        StopReason::Interrupted => "INTERRUPTED".to_string(),
        StopReason::Watermark(step) => format!("WATERMARK_{step:?}"),
        StopReason::RecorderEnded => "RECORDER_ENDED".to_string(),
    }
}

fn build_source_text(source: CensusSource) -> String {
    match source {
        CensusSource::Ws(kind) => format!("ws:{}", kind.stream_suffix()),
        CensusSource::Rest(endpoint) => format!("rest:{}", endpoint.path()),
        CensusSource::Hyperliquid(kind) => format!("hyperliquid:{}", kind.body()),
    }
}

/// Wall duration of the run in µs (at least 1, so the extrapolation never divides by 0).
pub fn compute_wall_us(report: &RecordRunReport) -> i64 {
    report.ended_at.0.saturating_sub(report.started_at.0).max(1)
}

/// `bytes` × 1 day / `wall_us`.
pub fn estimate_bytes_per_day(bytes: u64, wall_us: i64) -> u64 {
    let wall = u128::try_from(wall_us.max(1)).unwrap_or(1);
    let day = u128::try_from(Dur::DAY.0).unwrap_or(0);
    u64::try_from(u128::from(bytes) * day / wall).unwrap_or(u64::MAX)
}

fn build_row_json(row: &RowBytes, wall_us: i64) -> Value {
    json!({
        "row": row.row,
        "root": row.root.display().to_string(),
        "before_bytes": row.before_bytes,
        "after_bytes": row.after_bytes,
        "created_bytes": row.created_bytes,
        "files_written": row.files_written,
        "bytes_per_day": estimate_bytes_per_day(row.created_bytes, wall_us),
    })
}

fn build_recorder_json(counters: &RecorderCounters) -> Value {
    let frames: BTreeMap<String, u64> = counters
        .frames
        .iter()
        .map(|(source, count)| (build_source_text(*source), *count))
        .collect();
    let rest_failures: BTreeMap<&str, u64> = counters
        .rest_failures
        .iter()
        .map(|(endpoint, count)| (endpoint.path(), *count))
        .collect();
    json!({
        "frames": frames,
        "decode_errors": counters.decode_errors,
        "rest_failures": rest_failures,
        "ws_connects": counters.ws_connects,
        "ws_ends": counters.ws_ends,
        "ws_connect_failures": counters.ws_connect_failures,
        "bars": counters.bars,
        "marks": counters.marks,
        "trade_minutes": counters.trade_minutes,
        "open_interest_rows": counters.open_interest_rows,
        "premium_rows": counters.premium_rows,
        "tape_records": counters.tape_records,
        "tape_failures": counters.tape_failures,
        "trade_gaps": counters.trade_gaps,
        "depth_gaps": counters.depth_gaps,
        "durable_transitions": counters.durable_transitions,
        "context_rows": counters.context_rows,
        "hl_failures": counters.hl_failures,
        "positioning_unpaired": counters.positioning_unpaired,
    })
}

fn build_sink_json(counters: &SinkCounters) -> Value {
    json!({
        "tape_records": counters.tape_records,
        "jobs_staged": counters.jobs_staged,
        "jobs_already_staged": counters.jobs_already_staged,
        "rows_staged": counters.rows_staged,
        "rows_dropped_watermark": counters.rows_dropped_watermark,
        "rows_dropped_error": counters.rows_dropped_error,
    })
}

fn build_watermark_json(sample: &WatermarkSample) -> Value {
    json!({
        "at_us": sample.at.0,
        "at": build_utc_text(sample.at),
        "watermark": format!("{:?}", sample.watermark),
        "reasons": sample.reasons,
        "free_bytes": sample.free_bytes,
        "budget_used_bytes": sample.budget_used,
        "budget_total_bytes": sample.budget_total,
    })
}

/// Count of census entries per state (`READY`, `MISSING`, …).
fn count_states(report: &RecordRunReport) -> BTreeMap<String, u64> {
    let mut counts = BTreeMap::new();
    for (_, state) in report.end.iter().flat_map(|end| &end.census_states) {
        *counts.entry(build_state_text(*state)).or_default() += 1;
    }
    counts
}

fn build_state_text(state: CapabilityState) -> String {
    serde_json::to_value(state)
        .ok()
        .and_then(|value| value.as_str().map(str::to_string))
        .unwrap_or_else(|| format!("{state:?}"))
}

fn build_census_json(report: &RecordRunReport) -> Value {
    let Some(end) = &report.end else {
        return Value::Null;
    };
    let states: Vec<Value> = end
        .census_states
        .iter()
        .map(|(key, state)| {
            json!({
                "symbol": key.symbol.binance_um_code(),
                "source": build_source_text(key.source),
                "state": build_state_text(*state),
            })
        })
        .collect();
    json!({
        "states": states,
        "state_counts": count_states(report),
        "durable_transitions": end.counters.durable_transitions,
    })
}

/// The report document.
pub fn build_record_report_json(report: &RecordRunReport) -> Value {
    let wall_us = compute_wall_us(report);
    let created: u64 = report.rows.iter().map(|row| row.created_bytes).sum();
    let dropped: Vec<&str> = report
        .end
        .iter()
        .flat_map(|end| end.dropped_ws.iter().map(|kind| kind.stream_suffix()))
        .collect();
    json!({
        "schema": RECORD_RUN_SCHEMA,
        "capture_id": report.capture_id,
        "started_at_us": report.started_at.0,
        "started_at": build_utc_text(report.started_at),
        "ended_at_us": report.ended_at.0,
        "ended_at": build_utc_text(report.ended_at),
        "wall_seconds": wall_us / Dur::SECOND.0,
        "stop_reason": build_stop_reason_text(report.stop_reason),
        "recorder_error": report.recorder_error,
        "close_error": report.close_error,
        "bytes": report.rows.iter().map(|row| build_row_json(row, wall_us)).collect::<Vec<_>>(),
        "created_bytes_total": created,
        "bytes_per_day_total": estimate_bytes_per_day(created, wall_us),
        "extrapolation": "created bytes x 86400 s / wall seconds; rollup staging (row g) is released per UTC hour and at close, so a run of minutes overstates the per-job overhead of row g",
        "recorder_counters": report.end.as_ref().map(|end| build_recorder_json(&end.counters)),
        "sink_counters": build_sink_json(&report.sink),
        "census": build_census_json(report),
        "dropped_ws_kinds": dropped,
        "watermarks": report.watermarks.iter().map(build_watermark_json).collect::<Vec<_>>(),
        "watermark_max": report.watermarks.iter().map(|s| s.watermark).max().map(|w| format!("{w:?}")),
        "not_wired": NOT_WIRED,
    })
}

/// A few lines for the terminal.
pub fn build_record_summary_text(report: &RecordRunReport) -> String {
    let wall_us = compute_wall_us(report);
    let mut out = String::new();
    let _ = writeln!(
        out,
        "record run {} {} -> {} wall={}s stop={}",
        report.capture_id,
        build_utc_text(report.started_at),
        build_utc_text(report.ended_at),
        wall_us / Dur::SECOND.0,
        build_stop_reason_text(report.stop_reason)
    );
    for row in &report.rows {
        let _ = writeln!(
            out,
            "row {} created_bytes={} files={} bytes_per_day={}",
            row.row,
            row.created_bytes,
            row.files_written,
            estimate_bytes_per_day(row.created_bytes, wall_us)
        );
    }
    let sink = &report.sink;
    let _ = writeln!(
        out,
        "sink tape_records={} jobs_staged={} rows_staged={} rows_dropped_watermark={} rows_dropped_error={}",
        sink.tape_records,
        sink.jobs_staged,
        sink.rows_staged,
        sink.rows_dropped_watermark,
        sink.rows_dropped_error
    );
    let states: Vec<String> = count_states(report)
        .into_iter()
        .map(|(state, count)| format!("{state}={count}"))
        .collect();
    let dropped: Vec<&str> = report
        .end
        .iter()
        .flat_map(|end| end.dropped_ws.iter().map(|kind| kind.stream_suffix()))
        .collect();
    let max_step = report.watermarks.iter().map(|s| s.watermark).max();
    let _ = writeln!(
        out,
        "census {} dropped_ws=[{}] watermark_max={}",
        states.join(" "),
        dropped.join(","),
        max_step.map_or_else(|| "-".to_string(), |w: Watermark| format!("{w:?}"))
    );
    for error in [&report.recorder_error, &report.close_error]
        .into_iter()
        .flatten()
    {
        let _ = writeln!(out, "error: {error}");
    }
    out
}
