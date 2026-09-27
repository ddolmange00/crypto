//! `crypto-runtime liqmap dump` (PLAN I38-b C90-17): the liquidation map (map producer 7,
//! `crypto_map::liquidation`) as a decision would read it at every `--every` grid instant in
//! `[--from, --to)`, over the lake's `bars_1m` · `open_interest_hist_1m` · `positioning_1m` (and the
//! `hyperliquid` venue's `hl_asset_ctx_1m` where collected). One JSONL line per instant: display
//! bins (`--bin-buckets` map buckets merged, long / short notional), the strongest long-side and
//! short-side bins within ±`--span-pct` of the reference price, and the map's coverage; then a
//! summary line. The same reader and PIT rule as the replay (`replay::context::liquidation`), so a
//! desk heat map drawn from these lines shows what the kernel read. `D_ESTIMATED`: an estimate, not
//! a liquidation ledger.
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::time::Instant;

use crypto_domain::num::{Dur, Ts};
use crypto_map::liquidation::LiqMapSnapshot;
use crypto_store::holdout::HoldoutLedger;
use serde::Serialize;

use super::{DumpError, DumpSource, JsonlWriter, LakeMonths, compute_elapsed_ms};
use crate::replay::context::load_liq_series;

pub const LIQMAP_DUMP_SCHEMA: &str = "crypto.v3.liqmap_dump.v1";
pub const LIQMAP_DUMP_SUMMARY_SCHEMA: &str = "crypto.v3.liqmap_dump.summary.v1";

/// Inputs of `liqmap dump`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LiqMapDumpCommand {
    pub source: DumpSource,
    pub out: PathBuf,
    /// Grid of the snapshots (default 1H = the book step of 1H cards).
    pub every: Dur,
    /// Map buckets merged into one display bin.
    pub bin_buckets: i64,
    /// Strongest bins listed per side.
    pub top: usize,
    /// Half-width of the listed range around the reference price (percent).
    pub span_pct: i64,
    /// First instant a map can exist from (the history start the holdout ledger allows).
    pub history_start: Ts,
}

/// `[lo_e8, hi_e8, long_liq_e8, short_liq_e8]` (money as decimal strings, §5-6 `i128`).
type Bin = (i64, i64, String, String);

#[derive(Debug, Serialize)]
struct LiqMapLine {
    schema: &'static str,
    symbol: &'static str,
    at_us: i64,
    available_at_us: i64,
    epoch_us: i64,
    bucket_width_e8: i64,
    ref_px_e8: Option<i64>,
    oi_coverage_ppm: i64,
    intervals: u32,
    intervals_with_venue: u32,
    total_long_e8: String,
    total_short_e8: String,
    bins: Vec<Bin>,
    top_long: Vec<Bin>,
    top_short: Vec<Bin>,
}

/// Counts of one `liqmap dump` (the summary line).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct LiqMapDumpSummary {
    pub schema: &'static str,
    pub symbol: String,
    pub lines: u64,
    /// Instants before one epoch of inputs existed (no map read).
    pub without_map: u64,
    pub bars: u64,
    pub oi_snapshots: u64,
    pub top_snapshots: u64,
    pub hyperliquid_samples: u64,
    pub elapsed_ms: u64,
}

fn build_bins(snapshot: &LiqMapSnapshot, merge: i64) -> Vec<(i64, i64, i128, i128)> {
    let width = snapshot.bucket_width.0.max(1) * merge.max(1);
    let mut bins: BTreeMap<i64, (i128, i128)> = BTreeMap::new();
    for bucket in &snapshot.buckets {
        let entry = bins.entry(bucket.lo.0.div_euclid(width)).or_default();
        entry.0 += bucket.long_liq.0;
        entry.1 += bucket.short_liq.0;
    }
    bins.into_iter()
        .map(|(k, (l, s))| (k * width, (k + 1) * width, l, s))
        .collect()
}

fn to_bin(bin: &(i64, i64, i128, i128)) -> Bin {
    (bin.0, bin.1, bin.2.to_string(), bin.3.to_string())
}

fn build_line(
    command: &LiqMapDumpCommand,
    snapshot: &LiqMapSnapshot,
    ref_px: Option<i64>,
) -> LiqMapLine {
    let bins = build_bins(snapshot, command.bin_buckets);
    let near = |bin: &&(i64, i64, i128, i128)| {
        ref_px.is_none_or(|px| {
            let span = i128::from(px) * i128::from(command.span_pct) / 100;
            (i128::from(bin.0) - i128::from(px)).abs() <= span
        })
    };
    let mut long: Vec<&(i64, i64, i128, i128)> = bins.iter().filter(near).collect();
    long.sort_by(|a, b| b.2.cmp(&a.2).then(a.0.cmp(&b.0)));
    let mut short: Vec<&(i64, i64, i128, i128)> = bins.iter().filter(near).collect();
    short.sort_by(|a, b| b.3.cmp(&a.3).then(a.0.cmp(&b.0)));
    let total = |pick: fn(&(i64, i64, i128, i128)) -> i128| -> String {
        bins.iter().map(pick).sum::<i128>().to_string()
    };
    LiqMapLine {
        schema: LIQMAP_DUMP_SCHEMA,
        symbol: snapshot.symbol.code(),
        at_us: snapshot.at.0,
        available_at_us: snapshot.available_at.0,
        epoch_us: snapshot.epoch.0,
        bucket_width_e8: snapshot.bucket_width.0,
        ref_px_e8: ref_px,
        oi_coverage_ppm: snapshot.oi_coverage_ppm(),
        intervals: snapshot.intervals,
        intervals_with_venue: snapshot.intervals_with_venue,
        total_long_e8: total(|b| b.2),
        total_short_e8: total(|b| b.3),
        top_long: long.iter().take(command.top).map(|b| to_bin(b)).collect(),
        top_short: short.iter().take(command.top).map(|b| to_bin(b)).collect(),
        bins: bins.iter().map(to_bin).collect(),
    }
}

/// Runs the dump (module docs).
pub fn execute_liqmap_dump(command: &LiqMapDumpCommand) -> Result<LiqMapDumpSummary, DumpError> {
    let started = Instant::now();
    let ledger = HoldoutLedger::load(&command.source.ledger)?;
    let lake = LakeMonths::open(&command.source, &ledger)?;
    let (from, to) = (command.source.from_us, command.source.to_us);
    let series = load_liq_series(&lake, from, to, command.history_start.0)?;
    let (bars, oi, top, hyperliquid) = series.counts();
    let mut runner = series.build_runner(command.source.symbol)?;
    let mut writer = JsonlWriter::create(&command.out)?;
    let mut summary = LiqMapDumpSummary {
        schema: LIQMAP_DUMP_SUMMARY_SCHEMA,
        symbol: command.source.symbol.code().to_string(),
        bars: bars as u64,
        oi_snapshots: oi as u64,
        top_snapshots: top as u64,
        hyperliquid_samples: hyperliquid as u64,
        ..LiqMapDumpSummary::default()
    };
    let step = command.every.0.max(Dur::MINUTE.0);
    let mut at = from;
    while at < to {
        let snapshot = runner
            .read_snapshot(Ts(at))
            .map_err(|error| DumpError::Context {
                symbol: command.source.symbol,
                at_us: at,
                detail: error.to_string(),
            })?;
        match snapshot {
            Some(snapshot) => {
                let ref_px = series_ref_px(&series.inputs.minutes, Ts(at));
                writer.write_line(&build_line(command, &snapshot, ref_px))?;
                summary.lines += 1;
            }
            None => summary.without_map += 1,
        }
        at += step;
    }
    summary.elapsed_ms = compute_elapsed_ms(started);
    writer.write_line(&summary)?;
    writer.finish()?;
    Ok(summary)
}

/// VWAP of the last 1m bar admitted by `at` (the display reference price).
fn series_ref_px(minutes: &[crypto_map::liquidation::LiqMinute], at: Ts) -> Option<i64> {
    let end = minutes.partition_point(|m| m.admitted_at <= at);
    let minute = minutes.get(end.checked_sub(1)?)?;
    let volume = minute.volume.0;
    (volume > 0)
        .then(|| i64::try_from(minute.quote_volume.0 * 100_000_000 / volume).ok())
        .flatten()
}

/// `liqmap dump lines=<n> without_map=<n> bars=<n> oi=<n> top=<n> hyperliquid=<n> elapsed_ms=<n> out=<p>`.
pub fn build_liqmap_dump_line(summary: &LiqMapDumpSummary, out: &std::path::Path) -> String {
    format!(
        "liqmap dump symbol={} lines={} without_map={} bars={} oi={} top={} hyperliquid={} elapsed_ms={} out={}",
        summary.symbol,
        summary.lines,
        summary.without_map,
        summary.bars,
        summary.oi_snapshots,
        summary.top_snapshots,
        summary.hyperliquid_samples,
        summary.elapsed_ms,
        out.display()
    )
}
