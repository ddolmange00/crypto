//! `crypto-runtime lsm dump` (PLAN I24 C40-10 FX-0918-A LevelEvent timetable evidence; STRATEGY §3
//! OBS-05, §4 STATE-01~03): the level state machine driven over the lake the way the kernel runtime
//! will drive it, one JSONL line per `LevelEvent`, one close line per sTF close `T` in
//! `[--from, --to)` (the close's trend context, or the error that kept the close from the LSM), and
//! the summary line.
//!
//! History (decided here): ONE producer replay for the whole run over a FIXED history start —
//! `--history-from`, default the MO1 open [`compute_warm_up_months`] months before the month of the
//! first close (`map dump`'s `S_T` of that close). LSM tracks follow `view_id`s (re-keyed only to
//! an overlapping successor view, `crypto_map::lsm` track continuity), and a view id is derived
//! from the zone identity of the history the producers read; `map dump` slides `S_T`
//! monthly (identities may change at a month boundary), which would expire and re-create every
//! track at the boundary. The kernel driver must not slide the history start, so neither does this
//! dump: identities are stable through the whole run, and a close's map equals `map dump`'s only
//! while both read the same start (the month of the first close).
//!
//! Driving order per sTF close `T` (the `crypto_map::lsm` module doc): the confirmed 1m bars of the
//! interval closing at `T`, in time order, go through `LsmBook::apply_intrabar_bar` against the view
//! set of the last applied close (before the first applied close there is no view set and no track,
//! so they are not applied); then the close: facts at `T` (the replay) → `build_card_views` (A_s =
//! Wilder ATR14 of the sTF bars, reference = the sTF close, `Mo1Status` and churn as `map dump`,
//! `role_uncertain` = the LSM's views marked by L21) → `LsmBook::apply_stf_close` with the view set
//! built at `T`. `available_at` = the deciding bar's close (historical replay, PIT). A GAPPED or
//! missing sTF bar is `StfClose::Gapped` (L20, CAPABILITY_GAP) and an error line. A FINALIZED sTF
//! bar holds all its minutes (one GAP minute makes it GAPPED, crypto-data), so its range source is
//! the 1m bars (`RangeSource::Intrabar`); only when none of its 1m bars was applied (the first close)
//! the sTF range is used (`RangeSource::StfBar`).
//!
//! Decisions (canon silent), besides those of [`lines`]:
//! - A close whose map fails (history meets an unread span, NOT_READY, no `A_s`, a kernel refusal)
//!   with a FINALIZED sTF bar is an error line and is not applied to the LSM (a close without its
//!   view set cannot run the close rows); the 1m bars of the next interval still run against the
//!   last applied view set, which is the revision in force.
//! - An LSM refusal (an ordering or input error) is reported in the close line's `error` and the
//!   book is left as it was (the book commits all tracks or none).
//! - The bars of the whole history are materialized before the first close (the replay needs them;
//!   every read is truncated at `T`, so nothing after `T` is seen), and the run's 1m bars are read a
//!   second time, month by month.
use std::path::{Path, PathBuf};
use std::time::Instant;

use crypto_data::barrier::BarrierPolicy;
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::level::LevelEvent;
use crypto_domain::num::{Dur, Px, Ts, Vol};
use crypto_domain::time::Tf;
use crypto_map::policy::{LsmPolicy, MapPolicy, TrendPolicy};
use crypto_map::views::ViewSet;
use crypto_store::holdout::HoldoutLedger;
use crypto_store::lake::{BarRow, venue_name};
use serde::Serialize;

use super::book::BarBook;
use super::map::compute_close_range;
use super::map_close::{
    FactsSource, MapSettings, ReplayGroup, compute_history_start, compute_warm_up_months,
};
use super::{
    DumpError, DumpSource, JsonlWriter, LakeMonths, MonthPart, compute_elapsed_ms, split_months,
};

mod lane;
mod lines;

pub use lane::{InjectedZone, LaneClose, LsmLane, MapInjection};
pub use lines::{
    CloseParts, LsmCloseLine, LsmEventLine, TrendLine, TrendReport, TrendRequest, build_event_line,
    compute_trend, read_trend_bars,
};

pub const LSM_DUMP_SUMMARY_SCHEMA: &str = "crypto.v3.lsm_dump.summary.v1";

/// Inputs of `lsm dump`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LsmDumpCommand {
    pub source: DumpSource,
    /// H1 or H4.
    pub stf: Tf,
    pub out: PathBuf,
    /// Instrument tick: period-level width floor and the LSM ε floor (`map dump --tick`).
    pub tick: Px,
    /// Fixed history start (module docs); `None` = the default.
    pub history_from_us: Option<i64>,
}

/// Counts of one run.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
pub struct LsmCounts {
    pub closes: u64,
    /// Close lines with an error.
    pub errors: u64,
    pub events: u64,
}

/// The summary line.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct LsmDumpSummary {
    pub schema: &'static str,
    pub venue: &'static str,
    pub symbol: &'static str,
    pub stf: Tf,
    pub from_us: i64,
    pub to_us: i64,
    pub history_start_us: i64,
    pub tick_e8: i64,
    #[serde(flatten)]
    pub counts: LsmCounts,
    pub elapsed_ms: u64,
}

/// Policies and the fixed history start of one run.
#[derive(Debug, Clone, Copy)]
pub struct LsmRunSettings<'p> {
    pub map: MapSettings<'p>,
    pub lsm: &'p LsmPolicy,
    pub trend: &'p TrendPolicy,
    pub history_start: Ts,
}

/// Confirmed 1m bars of the run, read window by window in time order.
pub trait MinuteFeed {
    /// The 1m bars opening in `[t0, t1)`, ascending (missing minutes are absent).
    fn read_minutes(&mut self, t0: i64, t1: i64) -> Result<Vec<Bar>, DumpError>;
}

/// The lake's 1m series as the minute feed.
pub struct LakeMinutes<'l, 'g> {
    lake: &'l LakeMonths<'g>,
    source: SeriesId,
}

impl<'l, 'g> LakeMinutes<'l, 'g> {
    pub fn new(lake: &'l LakeMonths<'g>, source: &DumpSource) -> LakeMinutes<'l, 'g> {
        let source = SeriesId {
            venue: source.venue,
            symbol: source.symbol,
            origin: SeriesOrigin::Native,
        };
        LakeMinutes { lake, source }
    }
}

impl MinuteFeed for LakeMinutes<'_, '_> {
    fn read_minutes(&mut self, t0: i64, t1: i64) -> Result<Vec<Bar>, DumpError> {
        let mut bars = Vec::new();
        for part in self.lake.read_window(t0, t1)? {
            if let MonthPart::Rows(rows) = part {
                for row in &rows {
                    bars.push(build_minute_bar(self.source, row)?);
                }
            }
        }
        Ok(bars)
    }
}

/// A lake row (`bar_ohlcv.v1`) as a finalized native 1m bar (as `BarBook::apply_rows`).
fn build_minute_bar(source: SeriesId, row: &BarRow) -> Result<Bar, DumpError> {
    validate_replay_publication(row)?;
    let revision = u32::try_from(row.revision).map_err(|_| DumpError::Revision {
        open_time_us: row.open_time_us,
        revision: row.revision,
    })?;
    Ok(Bar::try_from(BarFields {
        series_id: source,
        tf: Tf::M1,
        open_time: Ts(row.open_time_us),
        open: Px(row.open_e8),
        high: Px(row.high_e8),
        low: Px(row.low_e8),
        close: Px(row.close_e8),
        volume: Vol(row.volume_e8),
        finalized: true,
        bar_source_revision: revision,
        late: false,
    })?)
}

/// Borrowed historical books cannot replay delayed publications or later corrections: they
/// materialize the whole source before stepping. Enforce the declared replay.pit.v1 close
/// barrier model before discarding publication metadata, rather than admit unsupported rows
/// into an earlier cut. Native owned resident history retains its separate arrival path.
fn validate_replay_publication(row: &BarRow) -> Result<(), DumpError> {
    let close = Ts(row.open_time_us).checked_add(Dur::MINUTE)?;
    let deadline = close.checked_add(BarrierPolicy::INITIAL.barrier_timeout)?;
    if row.revision != 0 || row.available_at_us < close.0 || row.available_at_us > deadline.0 {
        return Err(DumpError::History(format!(
            "replay.pit.v1 rejects bar open={} revision={} available_at={}; expected revision 0 published in [{}, {}]; delayed/corrected bars require admission-aware owned history",
            row.open_time_us, row.revision, row.available_at_us, close.0, deadline.0
        )));
    }
    Ok(())
}

/// Runs `lsm dump` and writes `command.out` (summary line last).
pub fn execute_lsm_dump(command: &LsmDumpCommand) -> Result<LsmDumpSummary, DumpError> {
    let started = Instant::now();
    let source = &command.source;
    let closes = compute_close_range(source, command.stf)?;
    let (map_policy, lsm_policy) = (MapPolicy::v3_initial(), LsmPolicy::v3_initial());
    let trend_policy = TrendPolicy::v3_initial();
    let map = MapSettings {
        venue: source.venue,
        symbol: source.symbol,
        stf: command.stf,
        tick: command.tick,
        warm_up_months: compute_warm_up_months(&map_policy),
        policy: &map_policy,
        with_members: false,
        lsm_eps_k: lsm_policy.eps_k,
    };
    let history_start = match command.history_from_us {
        Some(from_us) => Ts(from_us),
        None => compute_history_start(closes.0, map.warm_up_months)?,
    };
    if history_start.0 >= source.from_us {
        return Err(DumpError::Argument {
            name: "history-from",
            value: history_start.0.to_string(),
            rule: "before --from",
        });
    }
    let run = LsmRunSettings {
        map,
        lsm: &lsm_policy,
        trend: &trend_policy,
        history_start,
    };
    let ledger = HoldoutLedger::load(&source.ledger)?;
    let lake = LakeMonths::open(source, &ledger)?;
    let mut writer = JsonlWriter::create(&command.out)?;
    // A 15m lane (D-50) reads 15m bars over the dump's whole history (a diagnostic range).
    let m15_from = (command.stf == Tf::M15).then_some(history_start);
    let book = load_replay_history_book(&lake, source, (history_start, closes.1), m15_from)?;
    let mut minutes = LakeMinutes::new(&lake, source);
    let counts = compute_lsm_closes(&book, &run, closes, &mut minutes, &mut writer)?;
    let summary = LsmDumpSummary {
        schema: LSM_DUMP_SUMMARY_SCHEMA,
        venue: venue_name(source.venue),
        symbol: source.symbol.code(),
        stf: command.stf,
        from_us: source.from_us,
        to_us: source.to_us,
        history_start_us: history_start.0,
        tick_e8: command.tick.0,
        counts,
        elapsed_ms: compute_elapsed_ms(started),
    };
    writer.write_line(&summary)?;
    writer.finish()?;
    Ok(summary)
}

/// The bar book of `[history_start, last_close]`, every month materialized, nothing trimmed;
/// with `m15_from` it also keeps the 15m bars opening at or after it (15m sTF, D-50,
/// `super::book` module docs).
pub fn load_history_book(
    lake: &LakeMonths<'_>,
    source: &DumpSource,
    range: (Ts, Ts),
    m15_from: Option<Ts>,
) -> Result<BarBook, DumpError> {
    materialize_history_book(lake, source, range, m15_from, false)
}

/// Borrowed replay history with its original publication model checked over warmup and run.
/// A native resident seed uses load_history_book: all its selected rows are visible at the
/// seed cut, and later arrivals are applied by its owned history rather than a preloaded book.
pub fn load_replay_history_book(
    lake: &LakeMonths<'_>,
    source: &DumpSource,
    range: (Ts, Ts),
    m15_from: Option<Ts>,
) -> Result<BarBook, DumpError> {
    materialize_history_book(lake, source, range, m15_from, true)
}

fn materialize_history_book(
    lake: &LakeMonths<'_>,
    source: &DumpSource,
    (history_start, last_close): (Ts, Ts),
    m15_from: Option<Ts>,
    validate_replay: bool,
) -> Result<BarBook, DumpError> {
    let mut book = match m15_from {
        Some(from) => BarBook::create_with_m15(source.venue, source.symbol, from)?,
        None => BarBook::new(source.venue, source.symbol)?,
    };
    for (t0, t1) in split_months(history_start.0, last_close.0)? {
        for part in lake.read_window(t0, t1)? {
            match part {
                MonthPart::Rows(rows) => {
                    if validate_replay {
                        for row in &rows {
                            validate_replay_publication(row)?;
                        }
                    }
                    book.apply_rows(&rows)?;
                }
                MonthPart::Unread(span) => book.record_unread(span)?,
            }
        }
        book.materialize_through(Ts(t1))?;
    }
    Ok(book)
}

/// Mutable state of one `lsm dump` run.
struct LsmRun<'b, 'p> {
    book: &'b BarBook,
    settings: &'b LsmRunSettings<'p>,
    lane: LsmLane,
    group: ReplayGroup<'b>,
    counts: LsmCounts,
    /// Events and LSM refusals since the last close line.
    close_events: u64,
    refusals: Vec<String>,
}

/// Drives the LSM over the closes `[first_close, last_close]` of `book` (module docs) and writes
/// the event and close lines to `writer`.
pub fn compute_lsm_closes<'p>(
    book: &BarBook,
    settings: &LsmRunSettings<'p>,
    (first_close, last_close): (Ts, Ts),
    minutes: &mut dyn MinuteFeed,
    writer: &mut JsonlWriter,
) -> Result<LsmCounts, DumpError> {
    if first_close > last_close {
        return Ok(LsmCounts::default());
    }
    let map = &settings.map;
    let mut run = LsmRun {
        book,
        settings,
        lane: LsmLane::create(map.symbol, map.stf)?,
        group: ReplayGroup::new(book, map, settings.history_start, last_close),
        counts: LsmCounts::default(),
        close_events: 0,
        refusals: Vec::new(),
    };
    let first_open = map.stf.bar_open(Ts(first_close.0 - 1))?;
    let mut next = first_close;
    for (t0, t1) in split_months(first_open.0, last_close.0)? {
        let bars = minutes.read_minutes(t0, t1)?;
        let mut cursor = 0;
        while next <= last_close && next.0 <= t1 {
            let mut fed = false;
            while let Some(bar) = bars.get(cursor).filter(|bar| bar.open_time < next) {
                run.apply_minute(bar, writer)?;
                fed = true;
                cursor += 1;
            }
            run.apply_close(next, fed, writer)?;
            next = map.stf.bar_close(next)?;
        }
    }
    Ok(run.counts)
}

impl LsmRun<'_, '_> {
    fn apply_minute(&mut self, bar: &Bar, writer: &mut JsonlWriter) -> Result<(), DumpError> {
        let settings = self.settings;
        match self.lane.apply_minute(bar, settings.map.tick, settings.lsm) {
            Ok(events) => self.write_events(&events, None, writer),
            Err(refusal) => {
                self.refusals.push(refusal);
                Ok(())
            }
        }
    }

    fn apply_close(
        &mut self,
        close: Ts,
        fed: bool,
        writer: &mut JsonlWriter,
    ) -> Result<(), DumpError> {
        let facts = &mut FactsSource::Group(&mut self.group);
        let mut out = self
            .lane
            .apply_close(self.book, self.settings, (close, fed), facts)?;
        let built = out.map.as_ref().map(|map_close| &map_close.card.views);
        self.write_events(&out.events, built, writer)?;
        self.refusals.append(&mut out.refusals);
        let settings = self.settings;
        let request = TrendRequest {
            book: self.book,
            history_start: settings.history_start,
            map: settings.map.policy,
            trend: settings.trend,
            stf: settings.map.stf,
            close,
            trend_bars: None,
        };
        let views = out.map.as_ref().zip(out.stf_bar);
        let views = views.map(|(map_close, bar)| (&map_close.card.views, bar.close));
        let trend = compute_trend(&request, views, &self.lane.lsm);
        let parts = CloseParts {
            close,
            stf_bar: out.stf_bar,
            applied: out.map.as_ref(),
            error: out.error.take(),
            refusals: std::mem::take(&mut self.refusals),
            events: std::mem::take(&mut self.close_events),
        };
        let line = lines::build_close_line(&self.lane.lsm, &settings.map, parts, trend);
        self.counts.closes += 1;
        if line.error.is_some() {
            self.counts.errors += 1;
        }
        writer.write_line(&line)?;
        if let Some(map_close) = out.map {
            self.lane.commit(map_close);
        }
        Ok(())
    }

    /// Event lines of one step; `built` = the view set built at this close (close steps).
    fn write_events(
        &mut self,
        events: &[LevelEvent],
        built: Option<&ViewSet>,
        writer: &mut JsonlWriter,
    ) -> Result<(), DumpError> {
        for event in events {
            let fallback = self.lane.views.as_ref();
            let line =
                build_event_line(&self.lane.lsm, &self.settings.map, event, (built, fallback));
            writer.write_line(&line)?;
        }
        let count = events.len() as u64;
        self.counts.events += count;
        self.close_events += count;
        Ok(())
    }
}

/// `lsm dump venue=<v> symbol=<s> stf=<tf> from_us=<n> to_us=<n> history_start_us=<n> closes=<n>
/// errors=<n> events=<n> elapsed_ms=<n> out=<path>`.
pub fn build_lsm_dump_line(summary: &LsmDumpSummary, out: &Path) -> String {
    let counts = summary.counts;
    format!(
        "lsm dump venue={} symbol={} stf={:?} from_us={} to_us={} history_start_us={} closes={} errors={} events={} elapsed_ms={} out={}",
        summary.venue,
        summary.symbol,
        summary.stf,
        summary.from_us,
        summary.to_us,
        summary.history_start_us,
        counts.closes,
        counts.errors,
        counts.events,
        summary.elapsed_ms,
        out.display()
    )
}

#[cfg(test)]
mod publication_tests {
    use super::*;
    use crypto_domain::symbol::{Symbol, Venue};

    #[test]
    fn a_later_revision_cannot_enter_the_close_barrier_as_original_ohlcv()
    -> Result<(), Box<dyn std::error::Error>> {
        let source = SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            origin: SeriesOrigin::Native,
        };
        let mut row = BarRow {
            open_time_us: 0,
            revision: 0,
            available_at_us: Dur::MINUTE.0 + 250_000,
            open_e8: 100_000_000,
            high_e8: 110_000_000,
            low_e8: 90_000_000,
            close_e8: 105_000_000,
            volume_e8: 1_000_000_000,
            quote_volume_e8: None,
            trade_count: None,
            taker_buy_volume_e8: None,
            taker_buy_quote_volume_e8: None,
        };
        let original = build_minute_bar(source, &row)?;
        assert_eq!(original.close, Px(row.close_e8));
        row.revision = 1;
        row.close_e8 = 95_000_000;
        let error =
            build_minute_bar(source, &row).expect_err("correction cannot be an original bar");
        assert!(error.to_string().contains("replay.pit.v1 rejects"));
        Ok(())
    }
}
