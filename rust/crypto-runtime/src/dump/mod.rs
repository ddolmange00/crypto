//! `crypto-runtime bars dump` · `map dump` (PLAN I23 C30-04~C30-09 evidence exports: oracle and
//! Python parity, revision replay, perf, density, FX-0918-A). JSONL, UTF-8, one object per line,
//! `\n`; the last line is the summary, so a file without it is incomplete (the run failed, exit 2).
//!
//! Reads (review L-05): the lake is read only through [`LakeReader`] guarded by the real holdout
//! ledger, one UTC month at a time — never a whole-history `Vec` of rows; each month's rows are
//! folded into the bar SSOT ([`book::BarBook`], `crypto_data::bars`, retention after every
//! materialization) and dropped. Every read selects the revisions available at `--to` (the lake's
//! PIT selection at the end of the range); `--from` and `--to` lie on the 1-minute grid, so every
//! minute of an interval closing before `--to` is available by `--to` (publish lags are below a
//! minute: Binance 250 ms, Kraken 0). The dumps are historical exports: a correction published
//! after a close but by `--to` would be visible at that close (the lake holds revision 0 only).
//!
//! Unread spans, never a silent skip: a part of a month outside the collected coverage
//! (`BEFORE_COVERAGE` before its first instant, `NOT_COLLECTED` elsewhere) or refused by the
//! holdout guard (`REFUSED`: a FINAL_LOCK window, T27′) is not read. `bars dump` prints an error
//! line per unread span and no bar line for an interval meeting one; `map dump` prints an error
//! line for every close whose history meets a `NOT_COLLECTED` or `REFUSED` span (a
//! `BEFORE_COVERAGE` span only shortens the history, like the start of the market).
use std::fs::File;
use std::io::{self, BufWriter, Write};
use std::path::{Path, PathBuf};
use std::time::Instant;

use crypto_data::bars::BarError;
use crypto_domain::error::ContractError;
use crypto_domain::num::{Dur, NumError, Px, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::{Tf, TimeError, days_from_civil};
use crypto_map::members::MemberError;
use crypto_store::holdout::{HoldoutError, HoldoutLedger};
use crypto_store::lake::{
    BarRow, LakeError, LakeReader, LakeRow, LakeStream, load_venue_manifest, parse_venue,
    venue_name,
};
use serde::Serialize;

pub mod bars;
pub mod book;
pub mod facts;
pub mod liqmap;
pub mod lsm;
pub mod map;
pub mod map_close;

/// Why a dump was refused or failed (exit 2).
#[derive(Debug, thiserror::Error)]
pub enum DumpError {
    #[error("bar history: {0}")]
    History(String),
    #[error("--{name} {value:?}: {rule}")]
    Argument {
        name: &'static str,
        value: String,
        rule: &'static str,
    },
    #[error(transparent)]
    Holdout(#[from] HoldoutError),
    #[error(transparent)]
    Lake(#[from] LakeError),
    #[error(transparent)]
    Bar(#[from] BarError),
    #[error(transparent)]
    Contract(#[from] ContractError),
    #[error(transparent)]
    Time(#[from] TimeError),
    #[error(transparent)]
    Num(#[from] NumError),
    #[error(transparent)]
    Member(#[from] MemberError),
    #[error("lake row {open_time_us}: revision {revision} is negative")]
    Revision { open_time_us: i64, revision: i32 },
    #[error("io at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: io::Error,
    },
    #[error("json: {0}")]
    Json(#[from] serde_json::Error),
    /// A context input the scenario crate refused (PLAN I38-a, `replay::context`).
    #[error("context of {symbol} at {at_us}: {detail}")]
    Context {
        symbol: Symbol,
        at_us: i64,
        detail: String,
    },
}

/// Lake series and read range shared by both dumps.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DumpSource {
    pub venue: Venue,
    pub symbol: Symbol,
    pub lake_root: PathBuf,
    /// Holdout ledger (the read guard, `crypto_store::holdout`).
    pub ledger: PathBuf,
    /// `[from, to)` in µs since the UTC epoch, both on the 1-minute grid, `from < to`.
    pub from_us: i64,
    pub to_us: i64,
}

impl DumpSource {
    fn validate_range(&self) -> Result<(), DumpError> {
        if self.from_us >= self.to_us {
            return Err(DumpError::Argument {
                name: "to",
                value: self.to_us.to_string(),
                rule: "--from must be before --to",
            });
        }
        Ok(())
    }
}

/// `YYYY-MM-DDTHH:MM:SSZ` (or `+00:00`) on the 1-minute grid → µs since the UTC epoch.
pub fn parse_minute_instant(name: &'static str, text: &str) -> Result<i64, DumpError> {
    let refuse = |rule| DumpError::Argument {
        name,
        value: text.to_string(),
        rule,
    };
    let body = text
        .strip_suffix('Z')
        .or_else(|| text.strip_suffix("+00:00"))
        .ok_or_else(|| refuse("RFC 3339 in UTC (ends with Z or +00:00)"))?;
    let shape = body.len() == 19
        && body.char_indices().all(|(index, c)| match index {
            4 | 7 => c == '-',
            10 => c == 'T',
            13 | 16 => c == ':',
            _ => c.is_ascii_digit(),
        });
    let field = |range: std::ops::Range<usize>| body.get(range).and_then(|s| s.parse::<u32>().ok());
    let fields = (
        field(0..4),
        field(5..7),
        field(8..10),
        field(11..13),
        field(14..16),
    );
    let (Some(year), Some(month), Some(day), Some(hour), Some(minute)) = fields else {
        return Err(refuse("YYYY-MM-DDTHH:MM:SS"));
    };
    if !shape || hour > 23 || minute > 59 {
        return Err(refuse("YYYY-MM-DDTHH:MM:SS"));
    }
    if field(17..19) != Some(0) {
        return Err(refuse("on the 1-minute grid (seconds 00)"));
    }
    let days = days_from_civil(i64::from(year), month, day)
        .map_err(|_| refuse("a proleptic Gregorian date"))?;
    let minutes = days * 1_440 + i64::from(hour) * 60 + i64::from(minute);
    Ok(Dur::MINUTE.checked_mul(minutes)?.0)
}

pub fn parse_venue_arg(text: &str) -> Result<Venue, DumpError> {
    parse_venue(text).ok_or_else(|| DumpError::Argument {
        name: "venue",
        value: text.to_string(),
        rule: "binance_um or kraken",
    })
}

pub fn parse_symbol_arg(text: &str) -> Result<Symbol, DumpError> {
    Symbol::parse(text).map_err(|_| DumpError::Argument {
        name: "symbol",
        value: text.to_string(),
        rule: "one of BTC ETH SOL XRP BNB",
    })
}

/// A timeframe named as `Tf` serializes it (`M5` … `MO1`), limited to `allowed`.
pub fn parse_tf_arg(name: &'static str, text: &str, allowed: &[Tf]) -> Result<Tf, DumpError> {
    let refuse = || DumpError::Argument {
        name,
        value: text.to_string(),
        rule: "a timeframe of this command (M5 M15 H1 H4 D1 W1 MO1; map/lsm: M15 H1 H4)",
    };
    let tf: Tf = serde_json::from_value(serde_json::Value::String(text.to_string()))
        .map_err(|_| refuse())?;
    allowed.contains(&tf).then_some(tf).ok_or_else(refuse)
}

/// A positive decimal price (`"0.1"`).
pub fn parse_tick_arg(text: &str) -> Result<Px, DumpError> {
    let refuse = || DumpError::Argument {
        name: "tick",
        value: text.to_string(),
        rule: "a positive decimal price",
    };
    let tick = Px::from_decimal_str(text).map_err(|_| refuse())?;
    (tick.0 > 0).then_some(tick).ok_or_else(refuse)
}

/// Wall-clock milliseconds since `started` (runtime timing, never a kernel input), saturated at
/// `u64::MAX`.
pub fn compute_elapsed_ms(started: Instant) -> u64 {
    u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX)
}

/// `[t0, t1)` cut at UTC month boundaries.
pub fn split_months(t0: i64, t1: i64) -> Result<Vec<(i64, i64)>, DumpError> {
    let mut windows = Vec::new();
    let mut cursor = t0;
    while cursor < t1 {
        let next = Tf::MO1.bar_close(Tf::MO1.bar_open(Ts(cursor))?)?.0.min(t1);
        windows.push((cursor, next));
        cursor = next;
    }
    Ok(windows)
}

/// Why a span of the read range was not read (module docs).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum UnreadKind {
    BeforeCoverage,
    NotCollected,
    Refused,
}

/// A span `[t0_us, t1_us)` that was not read, and why.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UnreadSpan {
    pub t0_us: i64,
    pub t1_us: i64,
    pub kind: UnreadKind,
    pub reason: String,
}

/// One part of a monthly read.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MonthPart {
    /// PIT rows of a collected part, in `open_time` order.
    Rows(Vec<BarRow>),
    Unread(UnreadSpan),
}

/// Rows of a context stream and the collected spans `[t0, t1)` they were read from.
pub type CollectedRows<R> = (Vec<R>, Vec<(i64, i64)>);

/// Guarded reader of one `(venue, symbol)` bars_1m series (and, when the lake holds a
/// `hyperliquid` manifest, of the symbol's Hyperliquid context series, PLAN I38-b).
pub struct LakeMonths<'g> {
    reader: LakeReader<'g>,
    hyperliquid: Option<LakeReader<'g>>,
    symbol: Symbol,
    /// Revisions available at `--to` (module docs).
    decision_at_us: i64,
    /// Collected spans (union of the applied job windows), ascending, not empty.
    coverage: Vec<(i64, i64)>,
}

impl<'g> LakeMonths<'g> {
    /// Opens the venue manifest with `ledger` as the read guard; a symbol without a bars_1m series
    /// is refused.
    pub fn open(source: &DumpSource, ledger: &'g HoldoutLedger) -> Result<Self, DumpError> {
        let reader = LakeReader::open(&source.lake_root, source.venue, ledger)?;
        let coverage = reader.coverage(source.symbol, LakeStream::Bars1m);
        if coverage.is_empty() {
            return Err(DumpError::Lake(LakeError::SeriesMissing {
                venue: venue_name(source.venue).to_string(),
                symbol: source.symbol,
                stream: LakeStream::Bars1m.name().to_string(),
                generation: reader.generation(),
            }));
        }
        let hyperliquid = match load_venue_manifest(&source.lake_root, Venue::Hyperliquid)? {
            Some(_) => Some(LakeReader::open(
                &source.lake_root,
                Venue::Hyperliquid,
                ledger,
            )?),
            None => None,
        };
        Ok(Self {
            reader,
            hyperliquid,
            symbol: source.symbol,
            decision_at_us: source.to_us,
            coverage,
        })
    }

    /// The lake root of the venue manifest this window reads.
    pub fn lake_root(&self) -> &std::path::Path {
        self.reader.lake_root()
    }

    /// The parts of `[t0, t1)`: collected parts read through the guard, the rest unread.
    pub fn read_window(&self, t0: i64, t1: i64) -> Result<Vec<MonthPart>, DumpError> {
        let mut parts = Vec::new();
        let mut cursor = t0;
        for &(start, end) in &self.coverage {
            if end <= cursor {
                continue;
            }
            if start >= t1 {
                break;
            }
            if start > cursor {
                parts.push(MonthPart::Unread(self.build_uncollected(cursor, start)));
            }
            let (from, until) = (cursor.max(start), end.min(t1));
            parts.push(self.read_collected(from, until)?);
            cursor = until;
        }
        if cursor < t1 {
            parts.push(MonthPart::Unread(self.build_uncollected(cursor, t1)));
        }
        Ok(parts)
    }

    /// Rows of `R::STREAM` (a context stream, PLAN I38-a) inside `[t0, t1)` on every collected
    /// span of that series, with the spans read (revisions available at `--to`). A span the
    /// holdout guard refuses, or a symbol without the series, is simply not read: the context
    /// reader then reports the capability MISSING there, never a laundered value.
    pub fn read_collected_rows<R: LakeRow>(
        &self,
        t0: i64,
        t1: i64,
    ) -> Result<CollectedRows<R>, DumpError> {
        self.read_rows_from(&self.reader, t0, t1)
    }

    /// [`LakeMonths::read_collected_rows`] on the `hyperliquid` venue (R13, PLAN I38-b): empty
    /// when the lake has no Hyperliquid manifest (forward-only data, MISSING before collection).
    pub fn read_hyperliquid_rows<R: LakeRow>(
        &self,
        t0: i64,
        t1: i64,
    ) -> Result<CollectedRows<R>, DumpError> {
        match &self.hyperliquid {
            Some(reader) => self.read_rows_from(reader, t0, t1),
            None => Ok((Vec::new(), Vec::new())),
        }
    }

    fn read_rows_from<R: LakeRow>(
        &self,
        reader: &LakeReader<'g>,
        t0: i64,
        t1: i64,
    ) -> Result<CollectedRows<R>, DumpError> {
        let mut rows = Vec::new();
        let mut spans = Vec::new();
        for (start, end) in reader.coverage(self.symbol, R::STREAM) {
            let (from, until) = (start.max(t0), end.min(t1));
            if from >= until {
                continue;
            }
            match reader.read_rows::<R>(self.symbol, from, until, self.decision_at_us) {
                Ok(read) => {
                    rows.extend(read.rows);
                    spans.push((from, until));
                }
                Err(LakeError::ReadRefused { .. }) => {}
                Err(error) => return Err(error.into()),
            }
        }
        Ok((rows, spans))
    }

    fn build_uncollected(&self, t0_us: i64, t1_us: i64) -> UnreadSpan {
        let first = self.coverage.first().map_or(i64::MAX, |(start, _)| *start);
        let (kind, reason) = if t1_us <= first {
            let reason = format!("not collected: the lake coverage starts at {first}");
            (UnreadKind::BeforeCoverage, reason)
        } else {
            let reason = "not collected: outside every applied job window".to_string();
            (UnreadKind::NotCollected, reason)
        };
        UnreadSpan {
            t0_us,
            t1_us,
            kind,
            reason,
        }
    }

    fn read_collected(&self, t0_us: i64, t1_us: i64) -> Result<MonthPart, DumpError> {
        match self
            .reader
            .read_bars(self.symbol, t0_us, t1_us, self.decision_at_us)
        {
            Ok(read) => Ok(MonthPart::Rows(read.rows)),
            Err(error @ LakeError::ReadRefused { .. }) => Ok(MonthPart::Unread(UnreadSpan {
                t0_us,
                t1_us,
                kind: UnreadKind::Refused,
                reason: error.to_string(),
            })),
            Err(error) => Err(error.into()),
        }
    }
}

/// JSONL output file (created or truncated).
pub struct JsonlWriter {
    path: PathBuf,
    out: BufWriter<File>,
}

impl JsonlWriter {
    /// Creates an owned output without replacing any existing research evidence.
    pub fn create_new(path: &Path) -> Result<Self, DumpError> {
        let file = File::options()
            .write(true)
            .create_new(true)
            .open(path)
            .map_err(|source| DumpError::Io {
                path: path.to_path_buf(),
                source,
            })?;
        Ok(Self {
            path: path.to_path_buf(),
            out: BufWriter::new(file),
        })
    }

    pub fn create(path: &Path) -> Result<Self, DumpError> {
        let file = File::create(path).map_err(|source| DumpError::Io {
            path: path.to_path_buf(),
            source,
        })?;
        Ok(Self {
            path: path.to_path_buf(),
            out: BufWriter::new(file),
        })
    }

    /// One compact JSON object and `\n`.
    pub fn write_line<T: Serialize>(&mut self, line: &T) -> Result<(), DumpError> {
        serde_json::to_writer(&mut self.out, line)?;
        self.out.write_all(b"\n").map_err(|source| DumpError::Io {
            path: self.path.clone(),
            source,
        })
    }

    pub fn finish(mut self) -> Result<(), DumpError> {
        self.out.flush().map_err(|source| DumpError::Io {
            path: self.path.clone(),
            source,
        })
    }
}

/// Error line of an unread span (`bars dump`).
#[derive(Debug, Serialize)]
pub struct UnreadLine<'a> {
    pub schema: &'static str,
    pub venue: &'static str,
    pub symbol: &'static str,
    pub tf: Tf,
    pub t0_us: i64,
    pub t1_us: i64,
    pub kind: UnreadKind,
    pub error: &'a str,
}
