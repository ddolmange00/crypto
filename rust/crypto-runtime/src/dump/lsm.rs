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

use crypto_domain::bar::{Bar, BarFields, BarRef, BarRefFields, SeriesId, SeriesOrigin};
use crypto_domain::level::LevelEvent;
use crypto_domain::num::{Px, Ts, Vol};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_map::lsm::{LevelTrack, LsmBook, LsmContext, RangeSource, StfClose};
use crypto_map::policy::{LsmPolicy, MapPolicy, TrendPolicy};
use crypto_map::views::ViewSet;
use crypto_store::holdout::HoldoutLedger;
use crypto_store::lake::{BarRow, venue_name};
use serde::Serialize;

use super::book::BarBook;
use super::map::compute_close_range;
use super::map_close::{
    CloseRequest, FactsSource, MapClose, MapSettings, ReplayGroup, compute_history_start,
    compute_map_close, compute_warm_up_months, find_stf_bar,
};
use super::{
    DumpError, DumpSource, JsonlWriter, LakeMonths, MonthPart, compute_elapsed_ms, split_months,
};

mod lines;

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
    let book = load_history_book(&lake, source, history_start, closes.1)?;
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

/// The bar book of `[history_start, last_close]`, every month materialized, nothing trimmed.
pub fn load_history_book(
    lake: &LakeMonths<'_>,
    source: &DumpSource,
    history_start: Ts,
    last_close: Ts,
) -> Result<BarBook, DumpError> {
    let mut book = BarBook::new(source.venue, source.symbol)?;
    for (t0, t1) in split_months(history_start.0, last_close.0)? {
        for part in lake.read_window(t0, t1)? {
            match part {
                MonthPart::Rows(rows) => book.apply_rows(&rows)?,
                MonthPart::Unread(span) => book.record_unread(span)?,
            }
        }
        book.materialize_through(Ts(t1))?;
    }
    Ok(book)
}

/// One sTF's level state machine driven over the map (module docs "Driving order"): the LSM book
/// and the view set in force. `lsm dump` drives one lane; the scenario replay drives the 1H and 4H
/// lanes of a symbol side by side on one producer replay.
pub struct LsmLane {
    pub lsm: LsmBook,
    /// View set of the last applied close (the revision in force).
    pub views: Option<ViewSet>,
}

/// What one sTF close did to a lane.
pub struct LaneClose<'b> {
    /// The FINALIZED sTF bar closing at the close (`None` = GAPPED or missing).
    pub stf_bar: Option<&'b Bar>,
    /// The map built at the close when the LSM applied it (commit it with [`LsmLane::commit`]).
    pub map: Option<MapClose>,
    pub events: Vec<LevelEvent>,
    /// Final states of the tracks the close expired (`LsmCloseStep::expired`).
    pub expired: Vec<LevelTrack>,
    /// Why the close has no map (the error line text).
    pub error: Option<String>,
    /// LSM refusals of the close (module decision).
    pub refusals: Vec<String>,
}

impl LsmLane {
    pub fn create(symbol: Symbol, stf: Tf) -> Result<LsmLane, DumpError> {
        Ok(LsmLane {
            lsm: LsmBook::create(symbol, stf).map_err(lines::refuse_lsm)?,
            views: None,
        })
    }

    /// One confirmed 1m bar against the view set in force (none before the first applied close);
    /// an LSM refusal is its text.
    pub fn apply_minute(
        &mut self,
        bar: &Bar,
        tick: Px,
        policy: &LsmPolicy,
    ) -> Result<Vec<LevelEvent>, String> {
        let Some(views) = &self.views else {
            return Ok(Vec::new());
        };
        let available_at = bar.close_time().map_err(|error| error.to_string())?;
        let ctx = LsmContext { tick, available_at };
        self.lsm
            .apply_intrabar_bar(views, bar, &ctx, policy)
            .map_err(|error| format!("1m {}: {error}", bar.open_time.0))
    }

    /// One sTF close of `settings.map.stf` (module docs): the map at `close` over the fixed history
    /// with the producer facts of `facts`, then the LSM close rows. `fed` = a 1m bar of this sTF
    /// bar went through [`LsmLane::apply_minute`].
    pub fn apply_close<'b>(
        &mut self,
        book: &'b BarBook,
        settings: &LsmRunSettings<'_>,
        (close, fed): (Ts, bool),
        facts: &mut FactsSource<'_, '_>,
    ) -> Result<LaneClose<'b>, DumpError> {
        let map = &settings.map;
        let stf_bar = find_stf_bar(book, map.stf, close).map_err(lines::refuse_map)?;
        let role_uncertain = self.lsm.read_role_uncertain_views();
        let request = CloseRequest {
            decision_at: close,
            history_start: settings.history_start,
            role_uncertain: &role_uncertain,
        };
        let computed = compute_map_close(book, map, &request, stf_bar, facts);
        let ctx = LsmContext {
            tick: map.tick,
            available_at: close,
        };
        let mut out = LaneClose {
            stf_bar,
            map: None,
            events: Vec::new(),
            expired: Vec::new(),
            error: None,
            refusals: Vec::new(),
        };
        match (stf_bar, computed) {
            (Some(bar), Ok(map_close)) => {
                let range_source = if fed {
                    RangeSource::Intrabar
                } else {
                    RangeSource::StfBar
                };
                let step = StfClose::Closed { bar, range_source };
                let views = Some(&map_close.card.views);
                match self.lsm.apply_stf_close(step, views, &ctx, settings.lsm) {
                    Ok(step) => {
                        out.events = step.events;
                        out.expired = step.expired;
                        out.map = Some(map_close);
                    }
                    Err(refusal) => out.refusals.push(format!("close: {refusal}")),
                }
            }
            (None, computed) => {
                let bar_ref = BarRef::try_from(BarRefFields {
                    symbol: map.symbol,
                    tf: map.stf,
                    open_time: map.stf.bar_open(Ts(close.0 - 1))?,
                    close_time: close,
                })?;
                let step = StfClose::Gapped { bar_ref };
                match self.lsm.apply_stf_close(step, None, &ctx, settings.lsm) {
                    Ok(step) => {
                        out.events = step.events;
                        out.expired = step.expired;
                    }
                    Err(refusal) => out.refusals.push(format!("close: {refusal}")),
                }
                out.error = computed.err().map(|e| e.to_string());
            }
            (Some(_), Err(map_error)) => out.error = Some(map_error.to_string()),
        }
        Ok(out)
    }

    /// The applied close's view set becomes the revision in force.
    pub fn commit(&mut self, map: MapClose) {
        self.views = Some(map.card.views);
    }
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
