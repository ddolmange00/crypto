//! `crypto-runtime bars dump` (C30-04 oracle input, `super` module docs): every derived `--tf`
//! interval whose close lies in `[--from, --to)`, as the bar SSOT materializes it from the lake's
//! 1m bars (FINALIZED or GAPPED; a GAPPED interval without any minute has null prices). Under
//! NO_TRADE (Kraken) an interval without any trade has no record, so it has no line. An interval
//! re-emitted as a bar revision prints again with its higher `revision` (the last line wins).
//! Reads only the minutes of the requested intervals; each unread span prints one error line.
use std::path::PathBuf;
use std::time::Instant;

use crypto_data::bars::{BarStatus, DERIVED_TFS, DerivedInterval};
use crypto_domain::num::Ts;
use crypto_domain::time::Tf;
use crypto_store::holdout::HoldoutLedger;
use crypto_store::lake::venue_name;
use serde::Serialize;

use super::book::BarBook;
use super::{
    DumpError, DumpSource, JsonlWriter, LakeMonths, MonthPart, UnreadLine, compute_elapsed_ms,
    split_months,
};

pub const BARS_DUMP_SCHEMA: &str = "crypto.v3.bars_dump.v1";
pub const BARS_DUMP_ERROR_SCHEMA: &str = "crypto.v3.bars_dump.error.v1";
pub const BARS_DUMP_SUMMARY_SCHEMA: &str = "crypto.v3.bars_dump.summary.v1";

/// Inputs of `bars dump`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BarsDumpCommand {
    pub source: DumpSource,
    /// One of `DERIVED_TFS` (M5 … MO1).
    pub tf: Tf,
    pub out: PathBuf,
}

/// One derived interval.
#[derive(Debug, Serialize)]
struct BarLine {
    schema: &'static str,
    venue: &'static str,
    symbol: &'static str,
    tf: Tf,
    open_time_us: i64,
    close_time_us: i64,
    status: BarStatus,
    open_e8: Option<i64>,
    high_e8: Option<i64>,
    low_e8: Option<i64>,
    close_e8: Option<i64>,
    /// Decimal string of the i128 e8 volume.
    volume_e8: Option<String>,
    present_minutes: u32,
    expected_minutes: u32,
    revision: u32,
}

/// Counts of one `bars dump` (the summary line).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct BarsDumpSummary {
    pub schema: &'static str,
    pub venue: &'static str,
    pub symbol: &'static str,
    pub tf: Option<Tf>,
    pub from_us: i64,
    pub to_us: i64,
    /// Interval lines written.
    pub lines: u64,
    pub finalized: u64,
    pub gapped: u64,
    /// GAPPED intervals without any source minute (null prices).
    pub gapped_without_bar: u64,
    /// Error lines (unread spans).
    pub errors: u64,
    pub elapsed_ms: u64,
}

/// Runs `bars dump` and writes `command.out` (summary line last).
pub fn execute_bars_dump(command: &BarsDumpCommand) -> Result<BarsDumpSummary, DumpError> {
    let started = Instant::now();
    let source = &command.source;
    source.validate_range()?;
    let tf = command.tf;
    if !DERIVED_TFS.contains(&tf) {
        return Err(DumpError::Argument {
            name: "tf",
            value: format!("{tf:?}"),
            rule: "a derived timeframe (M5 M15 H1 H4 D1 W1 MO1)",
        });
    }
    // Requested intervals: closes in [from, to) = opens in [read_start, read_end).
    let read_start = tf.bar_open(Ts(source.from_us - 1))?;
    let read_end = tf.bar_open(Ts(source.to_us - 1))?;
    let ledger = HoldoutLedger::load(&source.ledger)?;
    let lake = LakeMonths::open(source, &ledger)?;
    let mut book = BarBook::new(source.venue, source.symbol)?;
    let mut writer = JsonlWriter::create(&command.out)?;
    let mut summary = BarsDumpSummary {
        schema: BARS_DUMP_SUMMARY_SCHEMA,
        venue: venue_name(source.venue),
        symbol: source.symbol.code(),
        tf: Some(tf),
        from_us: source.from_us,
        to_us: source.to_us,
        ..BarsDumpSummary::default()
    };
    for (t0, t1) in split_months(read_start.0, read_end.0)? {
        for part in lake.read_window(t0, t1)? {
            match part {
                MonthPart::Rows(rows) => book.apply_rows(&rows)?,
                MonthPart::Unread(span) => {
                    writer.write_line(&UnreadLine {
                        schema: BARS_DUMP_ERROR_SCHEMA,
                        venue: summary.venue,
                        symbol: summary.symbol,
                        tf,
                        t0_us: span.t0_us,
                        t1_us: span.t1_us,
                        kind: span.kind,
                        error: &span.reason,
                    })?;
                    summary.errors += 1;
                    book.record_unread(span)?;
                }
            }
        }
        for record in book.materialize_through(Ts(t1))? {
            write_interval(&mut writer, &book, &record, &mut summary)?;
        }
    }
    summary.elapsed_ms = compute_elapsed_ms(started);
    writer.write_line(&summary)?;
    writer.finish()?;
    Ok(summary)
}

/// `bars dump venue=<v> symbol=<s> tf=<tf> from_us=<n> to_us=<n> lines=<n> finalized=<n>
/// gapped=<n> errors=<n> elapsed_ms=<n> out=<path>`.
pub fn build_bars_dump_line(summary: &BarsDumpSummary, out: &std::path::Path) -> String {
    let tf = summary
        .tf
        .map_or_else(|| "none".to_string(), |tf| format!("{tf:?}"));
    format!(
        "bars dump venue={} symbol={} tf={} from_us={} to_us={} lines={} finalized={} gapped={} errors={} elapsed_ms={} out={}",
        summary.venue,
        summary.symbol,
        tf,
        summary.from_us,
        summary.to_us,
        summary.lines,
        summary.finalized,
        summary.gapped,
        summary.errors,
        summary.elapsed_ms,
        out.display()
    )
}

/// Writes `record` when it is a requested interval that meets no unread span.
fn write_interval(
    writer: &mut JsonlWriter,
    book: &BarBook,
    record: &DerivedInterval,
    summary: &mut BarsDumpSummary,
) -> Result<(), DumpError> {
    let (tf, open) = (record.tf(), record.open_time());
    let close = tf.bar_close(open)?;
    let requested = Some(tf) == summary.tf && summary.from_us <= close.0 && close.0 < summary.to_us;
    if !requested || book.find_unread(open.0, close.0, true).is_some() {
        return Ok(());
    }
    let bar = record.bar();
    let coverage = record.coverage();
    writer.write_line(&BarLine {
        schema: BARS_DUMP_SCHEMA,
        venue: summary.venue,
        symbol: summary.symbol,
        tf,
        open_time_us: open.0,
        close_time_us: close.0,
        status: record.status(),
        open_e8: bar.map(|bar| bar.open.0),
        high_e8: bar.map(|bar| bar.high.0),
        low_e8: bar.map(|bar| bar.low.0),
        close_e8: bar.map(|bar| bar.close.0),
        volume_e8: bar.map(|bar| bar.volume.0.to_string()),
        present_minutes: coverage.present,
        expected_minutes: coverage.expected,
        revision: record.revision(),
    })?;
    summary.lines += 1;
    match (record.status(), bar) {
        (BarStatus::Finalized, _) => summary.finalized += 1,
        (_, Some(_)) => summary.gapped += 1,
        (_, None) => {
            summary.gapped += 1;
            summary.gapped_without_bar += 1;
        }
    }
    Ok(())
}
