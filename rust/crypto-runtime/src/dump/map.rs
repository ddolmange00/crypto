//! `crypto-runtime map dump` (C30-05~09 evidence, `super` module docs): one line per sTF bar close
//! `T` in `[--from, --to)` ([`super::map_close`]: views, active levels, `--members`, error lines),
//! `map.*` at the §12 initial values. The lake months from `S_T` of the first close to the last
//! close are streamed once; after a month is materialized, the closes it completes are computed
//! with one producer replay per history start ([`super::map_close::ReplayGroup`]: the closes of one
//! month share `S_T`), and bars no later close reads are dropped. A close on a month boundary
//! starts the next month's history, so it is computed with that month, after the next month is
//! materialized (its line is the same: it reads only bars closed by it, and the next month's
//! unread spans start at or after it). The summary carries the C30-07 perf evidence: the wall time
//! of every computed close (error lines excluded; a replay load is not part of the close that
//! triggered it and is reported apart: `replay_loads`, `replay_load_ms`), nearest-rank p50 / p99
//! (release build, the lead's run).
//!
//! `--tick` is the floor of the period-level width (OBS-03 #3, `max(tick, 0.25 × ATR_TF)`); no v3
//! instrument history exists yet, so it defaults to the e8 grid unit (1e-8), which binds only
//! when `0.25 × ATR_TF` is below it, and the summary line records it (`tick_e8`).
use std::path::{Path, PathBuf};
use std::time::Instant;

use crypto_domain::level::is_scenario_tf;
use crypto_domain::num::{Px, Ts};
use crypto_domain::time::Tf;
use crypto_map::policy::{LsmPolicy, MapPolicy};
use crypto_store::holdout::HoldoutLedger;
use crypto_store::lake::venue_name;
use serde::Serialize;

use super::book::BarBook;
use super::map_close::{
    FactsSource, GroupReport, MapLine, MapSettings, ReplayGroup, build_map_line_from,
    compute_elapsed_us, compute_history_start, compute_m15_history_start, compute_warm_up_months,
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
    /// Wall time of the computed closes (error lines excluded, replay loads excluded), nearest
    /// rank.
    pub per_close_us_p50: Option<u64>,
    pub per_close_us_p99: Option<u64>,
    /// Producer replays loaded (one per history start whose closes needed facts) and their total
    /// wall time.
    pub replay_loads: u64,
    pub replay_load_ms: u64,
}

/// The closes of `[from, to)` on the `stf` grid: `(first, last)`, empty when `first > last`.
pub fn compute_close_range(source: &DumpSource, stf: Tf) -> Result<(Ts, Ts), DumpError> {
    source.validate_range()?;
    if !is_scenario_tf(stf) {
        let (name, value, rule) = ("stf", format!("{stf:?}"), "M15, H1 or H4");
        return Err(DumpError::Argument { name, value, rule });
    }
    let first_close = stf.bar_close(stf.bar_open(Ts(source.from_us - 1))?)?;
    let last_close = stf.bar_open(Ts(source.to_us - 1))?;
    Ok((first_close, last_close))
}

/// Runs `map dump` and writes `command.out` (summary line last).
pub fn execute_map_dump(command: &MapDumpCommand) -> Result<MapDumpSummary, DumpError> {
    let started = Instant::now();
    let source = &command.source;
    let closes = compute_close_range(source, command.stf)?;
    let policy = MapPolicy::v3_initial();
    let settings = MapSettings {
        venue: source.venue,
        symbol: source.symbol,
        stf: command.stf,
        tick: command.tick,
        warm_up_months: compute_warm_up_months(&policy),
        policy: &policy,
        with_members: command.with_members,
        lsm_eps_k: LsmPolicy::v3_initial().eps_k,
    };
    let history_start = compute_history_start(closes.0, settings.warm_up_months)?;
    let mut summary = MapDumpSummary {
        schema: MAP_DUMP_SUMMARY_SCHEMA,
        venue: venue_name(source.venue),
        symbol: source.symbol.code(),
        stf: command.stf,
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
        replay_loads: 0,
        replay_load_ms: 0,
    };
    let ledger = HoldoutLedger::load(&source.ledger)?;
    let lake = LakeMonths::open(source, &ledger)?;
    let mut sink = DumpSink {
        writer: JsonlWriter::create(&command.out)?,
        summary: &mut summary,
        timings: Vec::new(),
        load_us: 0,
    };
    compute_map_closes(&lake, &settings, closes, &mut sink)?;
    let DumpSink {
        mut writer,
        mut timings,
        load_us,
        ..
    } = sink;
    timings.sort();
    summary.per_close_us_p50 = compute_nearest_rank(&timings, 50);
    summary.per_close_us_p99 = compute_nearest_rank(&timings, 99);
    summary.replay_load_ms = load_us / 1_000;
    summary.elapsed_ms = compute_elapsed_ms(started);
    writer.write_line(&summary)?;
    writer.finish()?;
    Ok(summary)
}

/// Receiver of the closes and groups [`compute_map_closes`] computes.
pub trait MapCloseSink {
    /// One close in time order; `stage_us` = wall time of its map (a replay load excluded).
    fn record_close(&mut self, line: &MapLine, stage_us: u64) -> Result<(), DumpError>;
    /// One group after its last close; `load_us` = wall time of its replay load, if it loaded.
    fn record_group(&mut self, report: &GroupReport, load_us: Option<u64>)
    -> Result<(), DumpError>;
}

/// The `map dump` file.
struct DumpSink<'s> {
    writer: JsonlWriter,
    summary: &'s mut MapDumpSummary,
    timings: Vec<u64>,
    load_us: u64,
}

impl MapCloseSink for DumpSink<'_> {
    fn record_close(&mut self, line: &MapLine, stage_us: u64) -> Result<(), DumpError> {
        self.summary.lines += 1;
        match line.error {
            Some(_) => self.summary.errors += 1,
            None => self.timings.push(stage_us),
        }
        self.writer.write_line(line)
    }

    fn record_group(
        &mut self,
        report: &GroupReport,
        load_us: Option<u64>,
    ) -> Result<(), DumpError> {
        if report.loaded {
            self.summary.replay_loads += 1;
        }
        self.load_us = self.load_us.saturating_add(load_us.unwrap_or(0));
        Ok(())
    }
}

/// Streams the months from `S_T` of the first close to the last close and computes every close
/// of `[first_close, last_close]` after the month completing it is materialized, one replay group
/// per history start (module docs).
pub fn compute_map_closes(
    lake: &LakeMonths<'_>,
    settings: &MapSettings<'_>,
    (first_close, last_close): (Ts, Ts),
    sink: &mut dyn MapCloseSink,
) -> Result<(), DumpError> {
    // A 15m card (D-50) keeps 15m bars from its `A_s` window before the first close.
    let stfs = [settings.stf];
    let m15_from = compute_m15_history_start(&stfs, settings.policy, first_close, 0)?;
    let mut book = match m15_from {
        Some(from) => BarBook::create_with_m15(settings.venue, settings.symbol, from)?,
        None => BarBook::new(settings.venue, settings.symbol)?,
    };
    if first_close > last_close {
        return Ok(());
    }
    let history_start = compute_history_start(first_close, settings.warm_up_months)?;
    let mut next = first_close;
    for (t0, t1) in split_months(history_start.0, last_close.0)? {
        for part in lake.read_window(t0, t1)? {
            match part {
                MonthPart::Rows(rows) => book.apply_rows(&rows)?,
                MonthPart::Unread(span) => book.record_unread(span)?,
            }
        }
        book.materialize_through(Ts(t1))?;
        // A non-final window ends on a month boundary: its close there waits for its month.
        let mut due = Vec::new();
        while next <= last_close && (next.0 < t1 || t1 == last_close.0) {
            due.push(next);
            next = settings.stf.bar_close(next)?;
        }
        for group in split_history_groups(&due, settings.warm_up_months)? {
            compute_group(&book, settings, group, sink)?;
        }
        book.trim_before(compute_history_start(Ts(t1), settings.warm_up_months)?);
    }
    Ok(())
}

/// Runs of `closes` sharing one history start `S_T`.
fn split_history_groups(closes: &[Ts], warm_up_months: u32) -> Result<Vec<&[Ts]>, DumpError> {
    let mut groups = Vec::new();
    let mut first = 0;
    for index in 1..=closes.len() {
        let same = match (closes.get(first), closes.get(index)) {
            (Some(a), Some(b)) => {
                compute_history_start(*a, warm_up_months)?
                    == compute_history_start(*b, warm_up_months)?
            }
            _ => false,
        };
        if !same {
            groups.extend(closes.get(first..index).filter(|group| !group.is_empty()));
            first = index;
        }
    }
    Ok(groups)
}

fn compute_group(
    book: &BarBook,
    settings: &MapSettings<'_>,
    closes: &[Ts],
    sink: &mut dyn MapCloseSink,
) -> Result<(), DumpError> {
    let (Some(first), Some(last)) = (closes.first(), closes.last()) else {
        return Ok(());
    };
    let start = compute_history_start(*first, settings.warm_up_months)?;
    let mut group = ReplayGroup::new(book, settings, start, *last);
    let mut load_us = None;
    for close in closes {
        let clock = Instant::now();
        let line = build_map_line_from(book, settings, *close, &mut FactsSource::Group(&mut group));
        let elapsed = compute_elapsed_us(clock);
        let loaded = group.take_load_us();
        load_us = load_us.or(loaded);
        sink.record_close(&line, elapsed.saturating_sub(loaded.unwrap_or(0)))?;
    }
    sink.record_group(&group.report(), load_us)
}

/// Nearest-rank percentile of ascending `sorted`; `None` when empty.
pub fn compute_nearest_rank(sorted: &[u64], percent: usize) -> Option<u64> {
    let rank = (sorted.len() * percent).div_ceil(100);
    rank.checked_sub(1)
        .and_then(|index| sorted.get(index))
        .copied()
}

/// `map dump venue=<v> symbol=<s> stf=<tf> from_us=<n> to_us=<n> lines=<n> errors=<n>
/// elapsed_ms=<n> per_close_us_p50=<n|none> per_close_us_p99=<n|none> replay_loads=<n>
/// replay_load_ms=<n> out=<path>`.
pub fn build_map_dump_line(summary: &MapDumpSummary, out: &Path) -> String {
    let text = |value: Option<u64>| value.map_or_else(|| "none".to_string(), |v| v.to_string());
    format!(
        "map dump venue={} symbol={} stf={:?} from_us={} to_us={} lines={} errors={} elapsed_ms={} per_close_us_p50={} per_close_us_p99={} replay_loads={} replay_load_ms={} out={}",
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
        summary.replay_loads,
        summary.replay_load_ms,
        out.display()
    )
}
