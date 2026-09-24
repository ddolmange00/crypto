//! `crypto-runtime map dump` (C30-05~09 evidence, `super` module docs): one line per sTF bar close
//! `T` in `[--from, --to)` ([`super::map_close`]: views, active levels, `--members`, error lines),
//! `map.*` at the §12 initial values. The lake months from `S_T` of the first close to the last
//! close are streamed once; each close's line is built after the month holding it is materialized,
//! and bars no later close reads are dropped. The summary carries the C30-07 perf evidence: the
//! wall time of every computed close (error lines excluded), nearest-rank p50 / p99 (release build,
//! the lead's run).
//!
//! `--tick` is the floor of the period-level width (OBS-03 #3, `max(tick, 0.25 × ATR_TF)`); no v3
//! instrument history exists yet, so it defaults to the e8 grid unit (1e-8), which binds only
//! when `0.25 × ATR_TF` is below it, and the summary line records it (`tick_e8`).
use std::path::{Path, PathBuf};
use std::time::Instant;

use crypto_domain::level::is_scenario_tf;
use crypto_domain::num::{Px, Ts};
use crypto_domain::time::Tf;
use crypto_map::policy::MapPolicy;
use crypto_store::holdout::HoldoutLedger;
use crypto_store::lake::venue_name;
use serde::Serialize;

use super::book::BarBook;
use super::map_close::{
    MapSettings, build_map_line, compute_history_start, compute_warm_up_months,
};
use super::{
    DumpError, DumpSource, JsonlWriter, LakeMonths, MonthPart, compute_elapsed_ms, split_months,
};

pub const MAP_DUMP_SUMMARY_SCHEMA: &str = "crypto.v3.map_dump.summary.v1";

/// Inputs of `map dump`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MapDumpCommand {
    pub source: DumpSource,
    /// H1 or H4.
    pub stf: Tf,
    pub out: PathBuf,
    pub with_members: bool,
    /// Period-level width floor (module docs).
    pub tick: Px,
}

/// Counts and timing of one `map dump` (the summary line).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct MapDumpSummary {
    pub schema: &'static str,
    pub venue: &'static str,
    pub symbol: &'static str,
    pub stf: Tf,
    pub from_us: i64,
    pub to_us: i64,
    /// `S_T` of the first close (the first minute read).
    pub history_start_us: i64,
    pub warm_up_months: u32,
    pub tick_e8: i64,
    pub members: bool,
    pub lines: u64,
    pub errors: u64,
    pub elapsed_ms: u64,
    /// Wall time of the computed closes (error lines excluded), nearest rank.
    pub per_close_us_p50: Option<u64>,
    pub per_close_us_p99: Option<u64>,
}

/// Runs `map dump` and writes `command.out` (summary line last).
pub fn execute_map_dump(command: &MapDumpCommand) -> Result<MapDumpSummary, DumpError> {
    let started = Instant::now();
    let source = &command.source;
    source.validate_range()?;
    let stf = command.stf;
    if !is_scenario_tf(stf) {
        let (name, value, rule) = ("stf", format!("{stf:?}"), "H1 or H4");
        return Err(DumpError::Argument { name, value, rule });
    }
    let policy = MapPolicy::v3_initial();
    let settings = MapSettings {
        venue: source.venue,
        symbol: source.symbol,
        stf,
        tick: command.tick,
        warm_up_months: compute_warm_up_months(&policy),
        policy: &policy,
        with_members: command.with_members,
    };
    let first_close = stf.bar_close(stf.bar_open(Ts(source.from_us - 1))?)?;
    let last_close = stf.bar_open(Ts(source.to_us - 1))?;
    let history_start = compute_history_start(first_close, settings.warm_up_months)?;
    let mut summary = MapDumpSummary {
        schema: MAP_DUMP_SUMMARY_SCHEMA,
        venue: venue_name(source.venue),
        symbol: source.symbol.code(),
        stf,
        from_us: source.from_us,
        to_us: source.to_us,
        history_start_us: history_start.0,
        warm_up_months: settings.warm_up_months,
        tick_e8: command.tick.0,
        members: command.with_members,
        lines: 0,
        errors: 0,
        elapsed_ms: 0,
        per_close_us_p50: None,
        per_close_us_p99: None,
    };
    let ledger = HoldoutLedger::load(&source.ledger)?;
    let lake = LakeMonths::open(source, &ledger)?;
    let mut writer = JsonlWriter::create(&command.out)?;
    let closes = (first_close, last_close);
    let timings = write_map_lines(&lake, &settings, closes, &mut writer, &mut summary)?;
    summary.per_close_us_p50 = compute_nearest_rank(&timings, 50);
    summary.per_close_us_p99 = compute_nearest_rank(&timings, 99);
    summary.elapsed_ms = compute_elapsed_ms(started);
    writer.write_line(&summary)?;
    writer.finish()?;
    Ok(summary)
}

/// Streams the months from `S_T` of the first close to the last close, writing one line per close
/// after the month holding it is materialized; returns the sorted per-close wall times (µs) of the
/// computed closes.
fn write_map_lines(
    lake: &LakeMonths<'_>,
    settings: &MapSettings<'_>,
    (first_close, last_close): (Ts, Ts),
    writer: &mut JsonlWriter,
    summary: &mut MapDumpSummary,
) -> Result<Vec<u64>, DumpError> {
    let mut book = BarBook::new(settings.venue, settings.symbol)?;
    let mut timings = Vec::new();
    if first_close > last_close {
        return Ok(timings);
    }
    let mut next = first_close;
    for (t0, t1) in split_months(summary.history_start_us, last_close.0)? {
        for part in lake.read_window(t0, t1)? {
            match part {
                MonthPart::Rows(rows) => book.apply_rows(&rows)?,
                MonthPart::Unread(span) => book.record_unread(span)?,
            }
        }
        book.materialize_through(Ts(t1))?;
        while next.0 <= t1 && next <= last_close {
            let clock = Instant::now();
            let line = build_map_line(&book, settings, next);
            let micros = u64::try_from(clock.elapsed().as_micros()).unwrap_or(u64::MAX);
            summary.lines += 1;
            match line.error {
                Some(_) => summary.errors += 1,
                None => timings.push(micros),
            }
            writer.write_line(&line)?;
            next = settings.stf.bar_close(next)?;
        }
        book.trim_before(compute_history_start(Ts(t1), settings.warm_up_months)?);
    }
    timings.sort();
    Ok(timings)
}

/// Nearest-rank percentile of ascending `sorted`; `None` when empty.
fn compute_nearest_rank(sorted: &[u64], percent: usize) -> Option<u64> {
    let rank = (sorted.len() * percent).div_ceil(100);
    rank.checked_sub(1)
        .and_then(|index| sorted.get(index))
        .copied()
}

/// `map dump venue=<v> symbol=<s> stf=<tf> from_us=<n> to_us=<n> lines=<n> errors=<n>
/// elapsed_ms=<n> per_close_us_p50=<n|none> per_close_us_p99=<n|none> out=<path>`.
pub fn build_map_dump_line(summary: &MapDumpSummary, out: &Path) -> String {
    let text = |value: Option<u64>| value.map_or_else(|| "none".to_string(), |v| v.to_string());
    format!(
        "map dump venue={} symbol={} stf={:?} from_us={} to_us={} lines={} errors={} elapsed_ms={} per_close_us_p50={} per_close_us_p99={} out={}",
        summary.venue,
        summary.symbol,
        summary.stf,
        summary.from_us,
        summary.to_us,
        summary.lines,
        summary.errors,
        summary.elapsed_ms,
        text(summary.per_close_us_p50),
        text(summary.per_close_us_p99),
        out.display()
    )
}
