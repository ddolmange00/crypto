//! One symbol window of the scenario replay (module docs of [`super`]): map replay + the 1H and 4H
//! LSM lanes (and a 15m lane when the run's sTFs hold 15m, STRATEGY D-50) + the ScenarioBook,
//! stepped at every close of the finest manifest sTF.
//!
//! Step order at a grid close `T`: the 1m bars of the interval closing at `T` go to the outcome
//! tracker, the sweeps and every lane (intrabar LSM rows); then each lane whose sTF closes at `T`
//! applies its close (one producer snapshot shared by both lanes, `FactsMemo`); then one book
//! step with an `StfStep` per closed lane holding a view set: its LevelEvents since its last close,
//! the view set in force, the card-sTF trend context, LSM states, approach origins, leg and sweeps
//! (`inputs`). A lane whose sTF does not close at `T` keeps its events for its own close (a 4H card
//! is decided at 4H closes).
//!
//! Decisions (canon silent), besides `inputs`:
//! - A lane close that did not apply (map error, GAPPED bar, LSM refusal) still hands its events
//!   and the view set in force to the book with `gapped = true` (T94: no new card; triggers and
//!   expiries still run).
//! - A track the LSM expired at the close that has events in the step is handed with its final
//!   (EXPIRED) state as the LSM book returns it (`LsmCloseStep::expired`; the book requires a state
//!   for every track with events).
//! - BTC context for alts (T69 · T74): the BTC window run first records one `BtcZoneState` per BTC
//!   LevelEvent (view grade, track `a` and phase after the step, event `available_at`); an alt step
//!   at `T` receives the prefix with `available_at ≤ T`. Without a BTC window in the manifest the
//!   alts get none.
//! - `map_revision` = the count of closes whose map was applied so far in the window.
use std::collections::BTreeMap;
use std::time::Instant;

use crypto_domain::bar::Bar;
use crypto_domain::ids::{Digest32, LevelTrackId};
use crypto_domain::level::{LevelEvent, LsmState};
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::alignment::BtcZoneState;
use crypto_map::lsm::LsmBook;
use crypto_map::policy::{LsmPolicy, MapPolicy, TrendPolicy};
use crypto_map::views::ViewSet;
use crypto_scenario::book::{CostInputs, ScenarioBook};
use crypto_scenario::cards::policy::ScenarioPolicy;

use super::context::{
    ContextSeries, ContextSwitches, CrossVenueContext, MacroContext, OptionsContext, TextContext,
};
use super::inputs::{FiveMinuteBars, RECENT_MINUTES, SweepBook};
use super::lines::{ERROR_SCHEMA, ErrorLine, FunnelLine, RevisionLine, WindowCounts};
use super::outcome::{OutcomeLine, OutcomeTracker};
use crate::dump::book::BarBook;
use crate::dump::lsm::{LsmLane, LsmRunSettings, MinuteFeed};
use crate::dump::map_close::MapSettings;
use crate::dump::map_close::compute_warm_up_months;
use crate::dump::{DumpError, split_months};

pub mod aux_snapshot;
pub mod book_snapshot;
pub mod borrowed_history_snapshot;
mod changes;
pub mod evaluated_context;
mod history;
pub mod history_snapshot;
mod kernel_api;
mod snapshot_identity;
mod step;

pub use kernel_api::LaneView;
pub use step::{BookContext, ScenarioInputIssue, UnavailableScenarioInput};

/// Policies and fixed inputs of one symbol window.
#[derive(Debug, Clone, Copy)]
pub struct ReplaySettings<'a> {
    pub venue: Venue,
    pub symbol: Symbol,
    pub tick: Px,
    pub map: &'a MapPolicy,
    pub lsm: &'a LsmPolicy,
    pub trend: &'a TrendPolicy,
    pub scenario: &'a ScenarioPolicy,
    /// Ascending; the first is the step grid.
    pub stfs: &'a [Tf],
    pub history_start: Ts,
    pub trend_bars: usize,
    pub config_hash: Digest32,
    /// The symbol's context rows (`super::context`; empty = no context streams read).
    pub context: &'a ContextSeries,
    pub switches: ContextSwitches,
    /// The run's macro inputs (`super::context::macro_ctx`; `EMPTY_MACRO` = none read).
    pub macro_ctx: &'a MacroContext,
    /// The run's TEXT classification outbox (`super::context::text_ctx`; `EMPTY_TEXT` = none read, PLAN I38-d).
    pub text_ctx: &'a TextContext,
    /// The run's Deribit options inputs (`super::context::options_ctx`; `EMPTY_OPTIONS` = none read, PLAN I38-e).
    pub options_ctx: &'a OptionsContext,
    /// The run's cross-venue premium inputs (`super::context::cross_venue_ctx`; `EMPTY_CROSS_VENUE` = none read,
    /// PLAN I38-e).
    pub cross_venue_ctx: &'a CrossVenueContext,
}

/// Receiver of the replay's lines and step timings.
pub trait ReplaySink {
    /// A requested closed lane could not enter the successful book step. Observation only.
    fn observe_scenario_unavailable(
        &mut self,
        _at: Ts,
        _symbol: Symbol,
        _late: bool,
        _input: &UnavailableScenarioInput,
    ) {
    }
    /// Successful native book evaluation, including an empty candidate set. Observation only.
    fn observe_scenario_creation(
        &mut self,
        _at: Ts,
        _symbol: Symbol,
        _stfs: &[crypto_scenario::book::StfStep<'_>],
        _out: &crypto_scenario::book::StepOutput,
    ) {
    }
    fn write_package_decision(
        &mut self,
        line: &crypto_scenario::book::PackageDecisionRecord,
    ) -> Result<(), DumpError>;
    fn write_package_review(
        &mut self,
        line: &crypto_scenario::book::PackageReviewRecord,
    ) -> Result<(), DumpError>;
    fn write_revision(&mut self, line: &RevisionLine) -> Result<(), DumpError>;
    fn write_funnel(&mut self, line: &FunnelLine) -> Result<(), DumpError>;
    fn write_error(&mut self, line: &ErrorLine) -> Result<(), DumpError>;
    /// Wall time of one grid close (1m bars of its interval, lane closes, book step) and of the
    /// producer replay load inside it (excluded from `step_us`).
    fn record_step(&mut self, step_us: u64, load_us: Option<u64>);
    /// The book after a grid close, outside the timed span of [`ReplaySink::record_step`]
    /// (`perf step --stage campaign` times its campaign path here). No-op by default.
    fn inspect_step(&mut self, _step: &StepView<'_>) -> Result<(), DumpError> {
        Ok(())
    }
}

/// Read-only view of the driver after one grid close (the book and the inputs a campaign step
/// reads).
pub struct StepView<'s> {
    pub decision_at: Ts,
    pub symbol: Symbol,
    pub book: &'s ScenarioBook,
    /// The step's cost inputs (the book priced its cards with them).
    pub costs: CostInputs,
    pub scenario: &'s ScenarioPolicy,
    pub lsm: &'s LsmPolicy,
    pub tick: Px,
    /// The window's bar book (sTF bars of the close).
    pub bars: &'s BarBook,
    /// The confirmed 1m bars of the interval closing at `decision_at`, ascending.
    pub minutes: &'s [Bar],
    /// Each lane's LSM book after the close.
    pub lanes: Vec<(Tf, &'s LsmBook)>,
    /// `decision_at` lies in a D-30 macro window (risk increase 0: the campaign probe posts nothing).
    pub event_window: bool,
}

/// One sTF lane of the driver.
struct Lane<'a> {
    /// One bounded, confirmed observation; a failed close replaces it with missing.
    trend: Option<crypto_scenario::bundle::facts::TrendObservation>,
    stf: Tf,
    lane: LsmLane,
    settings: LsmRunSettings<'a>,
    /// Events since the lane's last close (handed to the book at its next close).
    pending: Vec<LevelEvent>,
    fed: bool,
    /// Final states of the tracks the lane's last close expired (from the LSM book).
    dropped: BTreeMap<LevelTrackId, LsmState>,
}

/// The driver of one symbol window.
pub struct ScenarioDriver<'a> {
    pub(crate) live_funding: super::context::live_funding::FundingTail,
    pub(crate) live_positioning: super::context::live_positioning::PositioningTail,
    pub(crate) live_liquidation: super::context::live_liquidation::LiquidationTail,
    pub(crate) live_trades: super::context::live_trades::TradeTail,
    pub(crate) market: super::market_input::MarketInputState,
    pub(crate) market_policy: super::market_input::MarketInputPolicy,
    history: history::DriverHistory<'a>,
    settings: ReplaySettings<'a>,
    lanes: Vec<Lane<'a>>,
    scenario: ScenarioBook,
    sweeps: SweepBook,
    recent: Vec<Bar>,
    five: FiveMinuteBars,
    outcomes: OutcomeTracker,
    btc_in: &'a [BtcZoneState],
    btc_out: Vec<BtcZoneState>,
    map_revision: u64,
    last_px: Option<Px>,
    last_data: Option<Ts>,
    counts: WindowCounts,
    /// Kernel mode: every LevelEvent produced is also kept here until drained (`kernel_api`).
    record_fresh: bool,
    fresh: Vec<LevelEvent>,
    /// Map producer 7 runner (`super::context::liquidation`); `None` with the switch off.
    liq: Option<crypto_map::liquidation::LiqMapRunner>,
    /// Bounded actual RF producer answers at the last book close (at most six records).
    management_providers: BTreeMap<Tf, (Ts, Vec<crypto_scenario::evidence::EvidenceRecord>)>,
    evaluated_context: Option<evaluated_context::EvaluatedContext>,
}

impl<'a> ScenarioDriver<'a> {
    /// The window's context rows (the kernel's funding settlements read the same series the
    /// cost gates read, `crate::kernel::funding`).
    pub fn context(&self) -> &'a ContextSeries {
        self.settings.context
    }

    /// The window's fixed history start (`ReplaySettings::history_start`).
    pub fn history_start(&self) -> Ts {
        self.settings.history_start
    }
}

fn is_close_of(tf: Tf, at: Ts) -> Result<bool, DumpError> {
    Ok(tf.bar_close(tf.bar_open(Ts(at.0 - 1))?)? == at)
}

impl<'a> ScenarioDriver<'a> {
    pub fn create(
        book: &'a BarBook,
        settings: ReplaySettings<'a>,
        last_close: Ts,
        btc_in: &'a [BtcZoneState],
    ) -> Result<ScenarioDriver<'a>, DumpError> {
        let history = history::DriverHistory::borrowed(book, settings, last_close);
        Self::create_with_history(history, settings, btc_in)
    }

    /// Same driver with a bounded owned source extended only by admitted confirmed minutes.
    pub fn create_owned(
        book: BarBook,
        settings: ReplaySettings<'a>,
        seed_at: Ts,
        btc_in: &'a [BtcZoneState],
        limits: crypto_map::producers::StreamLimits,
    ) -> Result<ScenarioDriver<'a>, DumpError> {
        let history = history::DriverHistory::owned(book, settings, seed_at, limits)?;
        Self::create_with_history(history, settings, btc_in)
    }

    /// Private cold-restore assembly; its history rejects decisions until checked import.
    pub(crate) fn create_owned_restore_base(
        book: BarBook,
        settings: ReplaySettings<'a>,
        seed_at: Ts,
        limits: crypto_map::producers::StreamLimits,
    ) -> Result<ScenarioDriver<'a>, DumpError> {
        let history = history::DriverHistory::owned_restore_base(book, settings, seed_at, limits)?;
        Self::create_with_history(history, settings, &[])
    }

    fn create_with_history(
        history: history::DriverHistory<'a>,
        settings: ReplaySettings<'a>,
        btc_in: &'a [BtcZoneState],
    ) -> Result<ScenarioDriver<'a>, DumpError> {
        let map_settings = |stf: Tf| MapSettings {
            venue: settings.venue,
            symbol: settings.symbol,
            stf,
            tick: settings.tick,
            warm_up_months: compute_warm_up_months(settings.map),
            policy: settings.map,
            with_members: false,
            lsm_eps_k: settings.lsm.eps_k,
        };
        let mut lanes = Vec::new();
        for stf in settings.stfs {
            lanes.push(Lane {
                trend: None,
                stf: *stf,
                lane: LsmLane::create(settings.symbol, *stf)?,
                settings: LsmRunSettings {
                    map: map_settings(*stf),
                    lsm: settings.lsm,
                    trend: settings.trend,
                    history_start: settings.history_start,
                },
                pending: Vec::new(),
                fed: false,
                dropped: BTreeMap::new(),
            });
        }
        let liq = match (&settings.context.liquidation, settings.switches.liquidation) {
            (Some(series), true) => Some(series.build_runner(settings.symbol)?),
            (None, true) => Some(
                crypto_map::liquidation::LiqMapRunner::new(
                    settings.symbol,
                    crypto_map::liquidation::LiqMapPolicy::INITIAL,
                    crypto_map::liquidation::LiqInputs::default(),
                    Tf::M5.bar_open(settings.history_start)?,
                )
                .map_err(|e| DumpError::History(e.to_string()))?,
            ),
            _ => None,
        };
        Ok(ScenarioDriver {
            live_funding: super::context::live_funding::FundingTail::default(),
            live_positioning: super::context::live_positioning::PositioningTail::default(),
            live_liquidation: super::context::live_liquidation::LiquidationTail::default(),
            live_trades: super::context::live_trades::TradeTail::default(),
            market: super::market_input::MarketInputState::default(),
            market_policy: super::market_input::MarketInputPolicy::INITIAL,
            history,
            settings,
            lanes,
            scenario: ScenarioBook::create(),
            sweeps: SweepBook::default(),
            recent: Vec::with_capacity(RECENT_MINUTES + 1),
            five: FiveMinuteBars::new(settings.venue, settings.symbol)?,
            outcomes: OutcomeTracker::default(),
            btc_in,
            btc_out: Vec::new(),
            map_revision: 0,
            last_px: None,
            last_data: None,
            counts: WindowCounts::default(),
            record_fresh: false,
            fresh: Vec::new(),
            liq,
            management_providers: BTreeMap::new(),
            evaluated_context: None,
        })
    }

    /// Drives the grid closes `[first_close, last_close]` (module docs).
    pub fn run(
        &mut self,
        (first_close, last_close): (Ts, Ts),
        minutes: &mut dyn MinuteFeed,
        sink: &mut dyn ReplaySink,
    ) -> Result<(), DumpError> {
        if first_close > last_close {
            return Ok(());
        }
        let grid = self.settings.stfs.first().copied().unwrap_or(Tf::H1);
        let first_open = grid.bar_open(Ts(first_close.0 - 1))?;
        let mut next = first_close;
        for (t0, t1) in split_months(first_open.0, last_close.0)? {
            let bars = minutes.read_minutes(t0, t1)?;
            let mut cursor = 0;
            while next <= last_close && next.0 <= t1 {
                let clock = Instant::now();
                let interval_start = cursor;
                while let Some(bar) = bars.get(cursor).filter(|bar| bar.open_time < next) {
                    self.apply_minute(bar, sink)?;
                    cursor += 1;
                }
                self.apply_step(next, sink)?;
                let elapsed = u64::try_from(clock.elapsed().as_micros()).unwrap_or(u64::MAX);
                let load = self.history.take_load_us();
                sink.record_step(elapsed.saturating_sub(load.unwrap_or(0)), load);
                sink.inspect_step(&StepView {
                    decision_at: next,
                    symbol: self.settings.symbol,
                    book: &self.scenario,
                    costs: self.read_step_costs(next)?.0,
                    scenario: self.settings.scenario,
                    lsm: self.settings.lsm,
                    tick: self.settings.tick,
                    bars: self.history.book(),
                    minutes: &bars[interval_start..cursor],
                    lanes: self
                        .lanes
                        .iter()
                        .map(|lane| (lane.stf, &lane.lane.lsm))
                        .collect(),
                    event_window: self.settings.macro_ctx.is_event_window(next),
                })?;
                next = grid.bar_close(next)?;
            }
        }
        Ok(())
    }

    fn write_error(
        &self,
        sink: &mut dyn ReplaySink,
        (stf, at, source): (Option<Tf>, Ts, &'static str),
        error: String,
    ) -> Result<(), DumpError> {
        sink.write_error(&ErrorLine {
            schema: ERROR_SCHEMA,
            symbol: self.settings.symbol,
            stf,
            t_us: at.0,
            source,
            error,
        })
    }

    fn apply_minute(&mut self, bar: &Bar, sink: &mut dyn ReplaySink) -> Result<(), DumpError> {
        self.history.apply_minute(bar)?;
        let close = bar.close_time()?;
        if let Err(error) = self.outcomes.apply_minute(bar) {
            self.write_error(sink, (None, close, "OUTCOME"), error)?;
        }
        self.sweeps.apply_minute(bar);
        self.five.apply_minute(bar)?;
        self.recent.push(bar.clone());
        if self.recent.len() > RECENT_MINUTES {
            self.recent.remove(0);
        }
        self.last_data = Some(close);
        let (tick, lsm) = (self.settings.tick, self.settings.lsm);
        let mut refusals = Vec::new();
        for index in 0..self.lanes.len() {
            let lane = &mut self.lanes[index];
            lane.fed = true;
            match lane.lane.apply_minute(bar, tick, lsm) {
                Ok(events) => {
                    self.sweeps.record_touches(lane.stf, &events, bar);
                    self.counts.events += events.len() as u64;
                    let lane = &self.lanes[index];
                    record_btc_states(&mut self.btc_out, self.settings.symbol, lane, &events, None);
                    if self.record_fresh {
                        self.fresh.extend(events.iter().cloned());
                    }
                    self.lanes[index].pending.extend(events);
                }
                Err(refusal) => refusals.push((lane.stf, refusal)),
            }
        }
        for (stf, refusal) in refusals {
            self.counts.lsm_errors += 1;
            self.write_error(sink, (Some(stf), close, "LSM"), refusal)?;
        }
        Ok(())
    }

    /// Read-only admission capability derived from the exact original PIT history owner.
    pub fn read_seed_tail_reconstruction_ready(&self) -> bool {
        self.history.read_seed_tail_reconstruction_ready()
    }

    /// Lane closes at `at`, then one book step (module docs).
    fn apply_step(&mut self, at: Ts, sink: &mut dyn ReplaySink) -> Result<(), DumpError> {
        let closed = self.apply_lane_closes(at, sink)?;
        let btc = self.btc_in;
        let ctx = BookContext {
            campaigns: &[],
            fills: &[],
            btc,
            packages: &crypto_scenario::book::NoPackages,
            late: false,
        };
        self.apply_closed_lanes(at, closed, &ctx, sink)?;
        Ok(())
    }

    /// The lane closes at `at` (map + LSM close rows): `(lane index, applied)` per closed lane.
    fn apply_lane_closes(
        &mut self,
        at: Ts,
        sink: &mut dyn ReplaySink,
    ) -> Result<Vec<(usize, bool)>, DumpError> {
        let mut closed = Vec::new();
        let mut applied_any = false;
        for index in 0..self.lanes.len() {
            if !is_close_of(self.lanes[index].stf, at)? {
                continue;
            }
            let applied = self.apply_lane_close(index, at, sink)?;
            applied_any |= applied;
            closed.push((index, applied));
        }
        self.history.clear();
        if applied_any {
            self.map_revision += 1;
        }
        Ok(closed)
    }

    /// Trend and book input of the closed lanes, then one book step; the book output when it ran.
    fn apply_closed_lanes(
        &mut self,
        at: Ts,
        closed: Vec<(usize, bool)>,
        ctx: &BookContext<'_>,
        sink: &mut dyn ReplaySink,
    ) -> Result<Option<crypto_scenario::book::StepOutput>, DumpError> {
        let mut parts = Vec::new();
        for (index, applied) in closed {
            parts.push(self.build_parts(index, at, !applied, sink)?);
        }
        self.apply_book_step(at, parts, ctx, sink)
    }

    /// One lane close; `true` when the LSM applied it.
    fn apply_lane_close(
        &mut self,
        index: usize,
        at: Ts,
        sink: &mut dyn ReplaySink,
    ) -> Result<bool, DumpError> {
        let lane = &mut self.lanes[index];
        let (book, mut facts) = self.history.read(at)?;
        let out = lane
            .lane
            .apply_close(book, &lane.settings, (at, lane.fed), &mut facts)?;
        lane.fed = false;
        let stf = lane.stf;
        if let Some(bar) = out.stf_bar {
            self.sweeps.record_touches(stf, &out.events, bar);
            if Some(stf) == self.settings.stfs.first().copied() {
                self.last_px = Some(bar.close);
            }
        }
        self.counts.events += out.events.len() as u64;
        if self.record_fresh {
            self.fresh.extend(out.events.iter().cloned());
        }
        let built = out.map.as_ref().map(|map_close| &map_close.card.views);
        record_btc_states(
            &mut self.btc_out,
            self.settings.symbol,
            lane,
            &out.events,
            built,
        );
        lane.pending.extend(out.events);
        lane.dropped = out
            .expired
            .into_iter()
            .map(|track| (track.state.track_id, track.state))
            .collect();
        let applied = out.map.is_some();
        if let Some(map_close) = out.map {
            lane.lane.commit(map_close);
        }
        let map_error = out.error;
        let refusals = out.refusals;
        if let Some(error) = map_error {
            self.counts.map_errors += 1;
            self.write_error(sink, (Some(stf), at, "MAP"), error)?;
        }
        for refusal in refusals {
            self.counts.lsm_errors += 1;
            self.write_error(sink, (Some(stf), at, "LSM"), refusal)?;
        }
        Ok(applied)
    }

    /// The outcome lines, the window counts and the BTC states recorded (BTC windows).
    pub fn finish(self) -> (Vec<OutcomeLine>, WindowCounts, Vec<BtcZoneState>) {
        let data_end = self.last_data.unwrap_or(Ts(0));
        let lines = self.outcomes.finish(data_end);
        let mut counts = self.counts;
        counts.record_outcomes(&lines);
        (lines, counts, self.btc_out)
    }
}

/// BTC zone states of a BTC lane's events (module docs); `built` = the view set built at the close.
fn record_btc_states(
    out: &mut Vec<BtcZoneState>,
    symbol: Symbol,
    lane: &Lane<'_>,
    events: &[LevelEvent],
    built: Option<&ViewSet>,
) {
    if symbol != Symbol::BTC {
        return;
    }
    for event in events {
        let view = built
            .and_then(|set| set.read_view(event.view_id))
            .or_else(|| {
                lane.lane
                    .views
                    .as_ref()
                    .and_then(|set| set.read_view(event.view_id))
            });
        let track = lane.lane.lsm.read_track(event.view_id);
        if let (Some(view), Some(track)) = (view, track) {
            out.push(BtcZoneState {
                view_id: event.view_id,
                stf: lane.stf,
                grade: view.view.grade,
                approach: track.state.a,
                phase: track.state.phase,
                available_at: event.available_at,
            });
        }
    }
}
