//! One symbol window of the scenario replay (module docs of [`super`]): map replay + the 1H and 4H
//! LSM lanes + the ScenarioBook, stepped at every close of the finest manifest sTF.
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
use crypto_domain::ids::{Digest32, LevelTrackId, Revision};
use crypto_domain::level::{LevelEvent, LsmState};
use crypto_domain::num::{Px, Ts};
use crypto_domain::scenario::CardKind;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::alignment::BtcZoneState;
use crypto_map::policy::{LsmPolicy, MapPolicy, TrendPolicy};
use crypto_map::views::ViewSet;
use crypto_scenario::book::{ScenarioBook, StepInput, StepOutput, StfStep, SymbolStep};
use crypto_scenario::cards::policy::ScenarioPolicy;

use super::inputs::{
    RECENT_MINUTES, SweepBook, build_capabilities, build_costs, build_leg, build_origins,
};
use super::lines::{ERROR_SCHEMA, ErrorLine, FunnelLine, RevisionLine, WindowCounts};
use super::lines::{build_funnel_line, build_revision_line};
use super::outcome::{OutcomeLine, OutcomeTracker};
use crate::dump::book::BarBook;
use crate::dump::lsm::{
    LsmLane, LsmRunSettings, MinuteFeed, TrendRequest, compute_trend, read_trend_bars,
};
use crate::dump::map_close::compute_warm_up_months;
use crate::dump::map_close::{FactsMemo, FactsSource, MapSettings, ReplayGroup};
use crate::dump::{DumpError, split_months};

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
}

/// Receiver of the replay's lines and step timings.
pub trait ReplaySink {
    fn write_revision(&mut self, line: &RevisionLine) -> Result<(), DumpError>;
    fn write_funnel(&mut self, line: &FunnelLine) -> Result<(), DumpError>;
    fn write_error(&mut self, line: &ErrorLine) -> Result<(), DumpError>;
    /// Wall time of one grid close (1m bars of its interval, lane closes, book step) and of the
    /// producer replay load inside it (excluded from `step_us`).
    fn record_step(&mut self, step_us: u64, load_us: Option<u64>);
}

/// One sTF lane of the driver.
struct Lane<'a> {
    stf: Tf,
    lane: LsmLane,
    settings: LsmRunSettings<'a>,
    /// Events since the lane's last close (handed to the book at its next close).
    pending: Vec<LevelEvent>,
    fed: bool,
    /// Final states of the tracks the lane's last close expired (from the LSM book).
    dropped: BTreeMap<LevelTrackId, LsmState>,
}

/// One closed lane's book input parts.
struct StepParts {
    index: usize,
    trend: Option<crypto_domain::trend::TrendContext>,
    states: Vec<LsmState>,
    events: Vec<LevelEvent>,
    origins: Vec<crypto_scenario::book::ProvisionalOrigin>,
    leg: Option<crypto_map::targets::ConfirmedLeg>,
    sweeps: Vec<crypto_scenario::book::TrackSweep>,
    gapped: bool,
}

/// The driver of one symbol window.
pub struct ScenarioDriver<'a> {
    book: &'a BarBook,
    settings: ReplaySettings<'a>,
    lanes: Vec<Lane<'a>>,
    memo: FactsMemo<'a>,
    scenario: ScenarioBook,
    sweeps: SweepBook,
    recent: Vec<Bar>,
    outcomes: OutcomeTracker,
    btc_in: &'a [BtcZoneState],
    btc_out: Vec<BtcZoneState>,
    map_revision: u64,
    last_px: Option<Px>,
    last_data: Option<Ts>,
    counts: WindowCounts,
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
        let map_settings = |stf: Tf| MapSettings {
            venue: settings.venue,
            symbol: settings.symbol,
            stf,
            tick: settings.tick,
            warm_up_months: compute_warm_up_months(settings.map),
            policy: settings.map,
            with_members: false,
        };
        let mut lanes = Vec::new();
        for stf in settings.stfs {
            lanes.push(Lane {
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
        let grid = settings.stfs.first().copied().unwrap_or(Tf::H1);
        let group = ReplayGroup::new(
            book,
            &map_settings(grid),
            settings.history_start,
            last_close,
        );
        Ok(ScenarioDriver {
            book,
            settings,
            lanes,
            memo: FactsMemo::new(group),
            scenario: ScenarioBook::create(),
            sweeps: SweepBook::default(),
            recent: Vec::with_capacity(RECENT_MINUTES + 1),
            outcomes: OutcomeTracker::default(),
            btc_in,
            btc_out: Vec::new(),
            map_revision: 0,
            last_px: None,
            last_data: None,
            counts: WindowCounts::default(),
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
                while let Some(bar) = bars.get(cursor).filter(|bar| bar.open_time < next) {
                    self.apply_minute(bar, sink)?;
                    cursor += 1;
                }
                self.apply_step(next, sink)?;
                let elapsed = u64::try_from(clock.elapsed().as_micros()).unwrap_or(u64::MAX);
                let load = self.memo.group_mut().take_load_us();
                sink.record_step(elapsed.saturating_sub(load.unwrap_or(0)), load);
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
        let close = bar.close_time()?;
        if let Err(error) = self.outcomes.apply_minute(bar) {
            self.write_error(sink, (None, close, "OUTCOME"), error)?;
        }
        self.sweeps.apply_minute(bar);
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

    /// Lane closes at `at`, then one book step (module docs).
    fn apply_step(&mut self, at: Ts, sink: &mut dyn ReplaySink) -> Result<(), DumpError> {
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
        self.memo.clear();
        if applied_any {
            self.map_revision += 1;
        }
        let mut parts = Vec::new();
        for (index, applied) in closed {
            if let Some(part) = self.build_parts(index, at, !applied, sink)? {
                parts.push(part);
            }
        }
        self.apply_book_step(at, parts, sink)
    }

    /// One lane close; `true` when the LSM applied it.
    fn apply_lane_close(
        &mut self,
        index: usize,
        at: Ts,
        sink: &mut dyn ReplaySink,
    ) -> Result<bool, DumpError> {
        let lane = &mut self.lanes[index];
        let facts = &mut FactsSource::Memo(&mut self.memo);
        let out = lane
            .lane
            .apply_close(self.book, &lane.settings, (at, lane.fed), facts)?;
        lane.fed = false;
        let stf = lane.stf;
        if let Some(bar) = out.stf_bar {
            self.sweeps.record_touches(stf, &out.events, bar);
            if Some(stf) == self.settings.stfs.first().copied() {
                self.last_px = Some(bar.close);
            }
        }
        self.counts.events += out.events.len() as u64;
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
        if let Some(error) = out.error {
            self.counts.map_errors += 1;
            self.write_error(sink, (Some(stf), at, "MAP"), error)?;
        }
        for refusal in out.refusals {
            self.counts.lsm_errors += 1;
            self.write_error(sink, (Some(stf), at, "LSM"), refusal)?;
        }
        Ok(applied)
    }

    /// The book input parts of a closed lane with a view set in force.
    fn build_parts(
        &mut self,
        index: usize,
        at: Ts,
        gapped: bool,
        sink: &mut dyn ReplaySink,
    ) -> Result<Option<StepParts>, DumpError> {
        let settings = self.settings;
        let lane = &mut self.lanes[index];
        let events = std::mem::take(&mut lane.pending);
        let (Some(views), Some(price)) = (lane.lane.views.as_ref(), self.last_px) else {
            return Ok(None);
        };
        let request = TrendRequest {
            book: self.book,
            history_start: settings.history_start,
            map: settings.map,
            trend: settings.trend,
            stf: lane.stf,
            close: at,
            trend_bars: Some(settings.trend_bars),
        };
        let (trend, origins, leg) =
            match compute_trend(&request, Some((views, price)), &lane.lane.lsm) {
                Ok(report) => {
                    let bars = read_trend_bars(&request, lane.stf);
                    let origins = build_origins(views, &events, &report.card, bars);
                    (report.context, origins, build_leg(&report.card))
                }
                Err(error) => {
                    let stf = lane.stf;
                    self.counts.trend_errors += 1;
                    self.write_error(sink, (Some(stf), at, "TREND"), error.to_string())?;
                    (None, Vec::new(), None)
                }
            };
        let lane = &self.lanes[index];
        let mut states: Vec<LsmState> = lane
            .lane
            .lsm
            .tracks
            .iter()
            .map(|t| t.state.clone())
            .collect();
        for event in &events {
            let known = states.iter().any(|state| state.track_id == event.track_id);
            if !known && let Some(state) = lane.dropped.get(&event.track_id) {
                states.push(state.clone());
            }
        }
        let frozen: Vec<LevelTrackId> = lane
            .lane
            .lsm
            .tracks
            .iter()
            .filter(|track| track.state.geom.is_some())
            .map(|track| track.state.track_id)
            .collect();
        let stf = lane.stf;
        self.sweeps.retain_tracks(stf, &frozen);
        Ok(Some(StepParts {
            index,
            trend,
            states,
            events,
            origins,
            leg,
            sweeps: self.sweeps.read(stf),
            gapped,
        }))
    }

    fn apply_book_step(
        &mut self,
        at: Ts,
        parts: Vec<StepParts>,
        sink: &mut dyn ReplaySink,
    ) -> Result<(), DumpError> {
        let settings = self.settings;
        let mut stfs = Vec::new();
        for part in &parts {
            let Some(views) = self.lanes[part.index].lane.views.as_ref() else {
                continue;
            };
            stfs.push(build_stf_step(views, part, self.last_px));
        }
        let symbol_step = SymbolStep {
            symbol: settings.symbol,
            tick: settings.tick,
            capabilities: build_capabilities(),
            costs: build_costs(&self.recent, settings.map.atr_period),
            stfs: &stfs,
        };
        let symbols = [symbol_step];
        let btc_end = self
            .btc_in
            .partition_point(|state| state.available_at <= at);
        let recipes: BTreeMap<CardKind, Vec<crypto_domain::ids::RecipeVersion>> = BTreeMap::new();
        let input = StepInput {
            decision_at: at,
            map_revision: Revision(self.map_revision),
            config_hash: settings.config_hash,
            symbols: &symbols,
            campaigns: &[],
            fills: &[],
            btc: &self.btc_in[..btc_end],
            macro_windows: &[],
            recipes: &recipes,
        };
        self.counts.steps += 1;
        match self
            .scenario
            .apply_step(&input, settings.scenario, settings.lsm)
        {
            Ok(output) => self.write_output(&output, sink),
            Err(error) => {
                self.counts.book_errors += 1;
                self.write_error(sink, (None, at, "BOOK"), error.to_string())
            }
        }
    }

    fn write_output(
        &mut self,
        output: &StepOutput,
        sink: &mut dyn ReplaySink,
    ) -> Result<(), DumpError> {
        for record in &output.revisions {
            sink.write_revision(&build_revision_line(record))?;
        }
        for record in &output.funnel {
            sink.write_funnel(&build_funnel_line(record))?;
        }
        self.counts.revisions += output.revisions.len() as u64;
        self.counts.funnel += output.funnel.len() as u64;
        self.counts.verdicts += output.verdicts.len() as u64;
        if let Err(error) = self.outcomes.record_revisions(&output.revisions) {
            let at = output
                .revisions
                .first()
                .map_or(Ts(0), |r| r.card.revised_at);
            self.write_error(sink, (None, at, "OUTCOME"), error)?;
        }
        Ok(())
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

fn build_stf_step<'s>(views: &'s ViewSet, part: &'s StepParts, price: Option<Px>) -> StfStep<'s> {
    StfStep {
        views,
        trend: part.trend,
        lsm_states: &part.states,
        events: &part.events,
        last_px: price.unwrap_or(Px(1)),
        origins: &part.origins,
        leg: part.leg,
        sweeps: &part.sweeps,
        gapped: part.gapped,
        late: false,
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
