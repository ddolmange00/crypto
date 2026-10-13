//! One symbol's scenario reducers inside the kernel: steps ④ (1m bars), ⑤ (lane closes: map +
//! LSM close rows + trend) and ⑦ (book step) through the replay driver's per-stage API
//! (`crate::replay::driver::ScenarioDriver`), plus the trigger-TF series and the mark minutes the
//! later stages read. The durable transitions of the stages: `LevelEvent` per event, `MapRevision`
//! per applied lane close, `Scenario*` per card revision (payload = the replay revision line).
//!
//! Track facts for the trigger context (`crypto_scenario::trigger::TrackFacts`): per track the
//! bar close of the event that entered the current phase, the start of the running episode (its
//! TOUCH's bar open, or the close of the event that opened it) and whether the episode opened
//! with `CLOSE_BREAK[GAPPED]`.
use std::collections::BTreeMap;

pub mod snapshot;

use crypto_domain::bar::Bar;
use crypto_domain::campaign::CampaignView;
use crypto_domain::ids::LevelTrackId;
use crypto_domain::level::{LevelEvent, LevelEventKind, LsmPhase};
use crypto_domain::num::Ts;
use crypto_domain::scenario::ScenarioRevisionKind;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind;
use crypto_map::alignment::BtcZoneState;
use crypto_scenario::book::{FillFact, ScenarioBook, StepOutput};
use crypto_scenario::trigger::TrackFacts;
use crypto_shadow::protection::MarkMinute;

use super::event::{MarkOhlc, StepInputs};
use super::feed::TriggerSeries;
use super::payload::{MapRevisionPayload, build_level_event_payload};
use super::{KernelConfig, KernelError, OwnedSymbolSource, SymbolSource};
use crate::chain::DurableTransition;
use crate::dump::DumpError;
use crate::replay::driver::{
    BookContext, LaneView, ReplaySettings, ReplaySink, ScenarioDriver, StepView,
};
use crate::replay::lines::{ErrorLine, FunnelLine, RevisionLine, view_ref};

/// Collects the driver's lines of one stage.
#[derive(Debug, Default)]
pub struct LineSink {
    pub scenario_evaluations: Vec<super::scenario_observation::ScenarioEvaluation>,
    pub package_decisions: Vec<crypto_scenario::book::PackageDecisionRecord>,
    pub package_reviews: Vec<crypto_scenario::book::PackageReviewRecord>,
    pub revisions: Vec<RevisionLine>,
    pub funnel: Vec<FunnelLine>,
    pub errors: Vec<ErrorLine>,
}

impl ReplaySink for LineSink {
    fn observe_scenario_unavailable(
        &mut self,
        at: Ts,
        symbol: Symbol,
        late: bool,
        input: &crate::replay::driver::UnavailableScenarioInput,
    ) {
        super::scenario_observation::record_latest(
            &mut self.scenario_evaluations,
            super::scenario_observation::ScenarioEvaluation::unavailable(at, symbol, late, input),
        );
    }
    fn observe_scenario_creation(
        &mut self,
        at: Ts,
        symbol: Symbol,
        stfs: &[crypto_scenario::book::StfStep<'_>],
        out: &StepOutput,
    ) {
        for step in stfs {
            super::scenario_observation::record_latest(
                &mut self.scenario_evaluations,
                super::scenario_observation::ScenarioEvaluation::capture(at, symbol, step, out),
            );
        }
    }
    fn write_package_decision(
        &mut self,
        line: &crypto_scenario::book::PackageDecisionRecord,
    ) -> Result<(), DumpError> {
        self.package_decisions.push(line.clone());
        Ok(())
    }
    fn write_package_review(
        &mut self,
        line: &crypto_scenario::book::PackageReviewRecord,
    ) -> Result<(), DumpError> {
        self.package_reviews.push(line.clone());
        Ok(())
    }
    fn write_revision(&mut self, line: &RevisionLine) -> Result<(), DumpError> {
        self.revisions.push(line.clone());
        Ok(())
    }
    fn write_funnel(&mut self, line: &FunnelLine) -> Result<(), DumpError> {
        self.funnel.push(line.clone());
        Ok(())
    }
    fn write_error(&mut self, line: &ErrorLine) -> Result<(), DumpError> {
        self.errors.push(line.clone());
        Ok(())
    }
    fn record_step(&mut self, _step_us: u64, _load_us: Option<u64>) {}
    fn inspect_step(&mut self, _step: &StepView<'_>) -> Result<(), DumpError> {
        Ok(())
    }
}

/// What a symbol's ④ ⑤ ⑦ produced in one step.
#[derive(Debug, Default)]
pub struct SymbolStepOut {
    pub scenario_evaluations: Vec<super::scenario_observation::ScenarioEvaluation>,
    pub symbol: Option<Symbol>,
    pub frozen: bool,
    pub transitions: Vec<DurableTransition>,
    /// LevelEvents of the step (④ intrabar and ⑤ close rows), in emission order.
    pub events: Vec<LevelEvent>,
    /// sTFs whose lane closed at this barrier.
    pub closed_stfs: Vec<Tf>,
    /// Original economic boundary of the current deferred book step.
    pub closed_boundary: Option<Ts>,
    pub book: Option<StepOutput>,
    pub funnel: Vec<FunnelLine>,
    pub revisions: Vec<RevisionLine>,
    pub errors: Vec<ErrorLine>,
    /// The step's 1m bars (fills, thesis, triggers).
    pub minutes: Vec<Bar>,
}

impl SymbolStepOut {
    pub fn frozen(symbol: Symbol) -> SymbolStepOut {
        SymbolStepOut {
            symbol: Some(symbol),
            frozen: true,
            ..SymbolStepOut::default()
        }
    }
}

/// Phase / episode bookkeeping of one track (module docs).
#[derive(Debug, Clone, Copy)]
struct TrackRecord {
    phase: LsmPhase,
    facts: TrackFacts,
    episode: u64,
}

/// One symbol in the kernel (module docs).
pub struct SymbolLane<'a> {
    symbol: Symbol,
    pub(super) driver: ScenarioDriver<'a>,
    pub feed: TriggerSeries,
    /// Mark minutes by open time (R3, or S4 from the Tape bar), retained for the late window.
    pub marks: BTreeMap<Ts, MarkMinute>,
    closed: Vec<(usize, bool)>,
    tracks: BTreeMap<LevelTrackId, TrackRecord>,
    /// Native emissions, with an amortized stale prefix; readers use `recent_event_start`.
    recent_events: Vec<LevelEvent>,
    /// Logical retention boundary, independent of physical prefix compaction.
    recent_event_start: usize,
}

fn kind_of_revision(kind: ScenarioRevisionKind) -> DurableTransitionKind {
    match kind {
        ScenarioRevisionKind::Created => DurableTransitionKind::ScenarioCreated,
        ScenarioRevisionKind::Revised => DurableTransitionKind::ScenarioRevised,
        ScenarioRevisionKind::Promoted => DurableTransitionKind::ScenarioPromoted,
        ScenarioRevisionKind::Invalidated => DurableTransitionKind::ScenarioInvalidated,
        ScenarioRevisionKind::Expired => DurableTransitionKind::ScenarioExpired,
        ScenarioRevisionKind::Replaced => DurableTransitionKind::ScenarioReplaced,
    }
}

/// The stage fills a book step at `close` may read: those booked by then (`at ≤ close`; a
/// catch-up book step never sees a fill of a later minute of the same step).
pub fn select_known_fills(fills: &[FillFact], close: Ts) -> Vec<FillFact> {
    fills
        .iter()
        .filter(|fill| fill.at <= close)
        .copied()
        .collect()
}

/// Mark minutes kept behind the barrier: the S3 late window plus the longest protection backlog
/// the evaluator walks in one step (one day, a restart gap).
const MARK_RETENTION_US: i64 = 24 * 3_600_000_000;

impl<'a> SymbolLane<'a> {
    pub fn create(config: &'a KernelConfig, source: SymbolSource<'a>) -> Result<Self, KernelError> {
        let settings =
            Self::build_settings(config, source.symbol, source.history_start, source.context);
        let driver = ScenarioDriver::create(source.book, settings, source.last_close, &[])?;
        Self::create_with_driver(config, source.symbol, driver)
    }

    pub fn create_owned(
        config: &'a KernelConfig,
        source: OwnedSymbolSource<'a>,
    ) -> Result<Self, KernelError> {
        let settings =
            Self::build_settings(config, source.symbol, source.history_start, source.context);
        let driver = ScenarioDriver::create_owned(
            source.book,
            settings,
            source.last_close,
            &[],
            source.limits,
        )?;
        Self::create_with_driver(config, source.symbol, driver)
    }

    /// Available only to the kernel's checked full-state restore. No original producer replay.
    pub(super) fn create_owned_restore_base(
        config: &'a KernelConfig,
        source: OwnedSymbolSource<'a>,
    ) -> Result<Self, KernelError> {
        let settings =
            Self::build_settings(config, source.symbol, source.history_start, source.context);
        let driver = ScenarioDriver::create_owned_restore_base(
            source.book,
            settings,
            source.last_close,
            source.limits,
        )?;
        Self::create_with_driver(config, source.symbol, driver)
    }

    fn build_settings(
        config: &'a KernelConfig,
        symbol: Symbol,
        history_start: Ts,
        context: &'a crate::replay::context::ContextSeries,
    ) -> ReplaySettings<'a> {
        let policies = &config.policies;
        ReplaySettings {
            venue: config.venue,
            symbol,
            tick: config.tick,
            map: &policies.map,
            lsm: &policies.lsm,
            trend: &policies.trend,
            scenario: &policies.scenario,
            stfs: &config.stfs,
            history_start,
            trend_bars: config.trend_bars,
            config_hash: config.config_hash,
            context,
            switches: policies.context,
            macro_ctx: &config.macro_ctx,
            text_ctx: &config.text_ctx,
            options_ctx: &config.options_ctx,
            cross_venue_ctx: &config.cross_venue_ctx,
        }
    }

    fn create_with_driver(
        config: &'a KernelConfig,
        symbol: Symbol,
        mut driver: ScenarioDriver<'a>,
    ) -> Result<Self, KernelError> {
        driver.market_policy = config.policies.market_input;
        driver.enable_fresh_events();
        for ((owner, stf), injection) in &config.injections {
            if *owner == symbol {
                driver.set_injection(*stf, injection.clone());
            }
        }
        Ok(SymbolLane {
            symbol,
            driver,
            feed: TriggerSeries::new(config.venue, symbol)?,
            marks: BTreeMap::new(),
            closed: Vec::new(),
            tracks: BTreeMap::new(),
            recent_events: Vec::new(),
            recent_event_start: 0,
        })
    }

    pub fn symbol(&self) -> Symbol {
        self.symbol
    }

    pub fn book(&self) -> &ScenarioBook {
        self.driver.book()
    }

    pub fn map_revision(&self) -> u64 {
        self.driver.map_revision()
    }

    pub fn lanes(&self) -> Vec<LaneView<'_>> {
        self.driver.lanes()
    }

    pub fn open_card_count(&self) -> usize {
        self.driver.book().read_open_card_ids().len()
    }

    pub fn bar_book(&self) -> &crate::dump::book::BarBook {
        self.driver.bar_book()
    }

    pub fn read_seed_tail_reconstruction_ready(&self) -> bool {
        self.driver.read_seed_tail_reconstruction_ready()
    }

    pub fn costs(&self) -> crypto_scenario::book::CostInputs {
        self.driver.costs()
    }

    /// The run's context rows of this symbol (funding settlements, `super::funding`).
    pub fn context(&self) -> &'a crate::replay::context::ContextSeries {
        self.driver.context()
    }

    /// D-65 score readings: settled funding over the seed and the bounded native tail (the view
    /// the book step's cost gate reads, PIT-cut by the caller's `at`).
    pub fn read_funding_view(&self) -> crate::replay::context::live_funding::FundingView<'_> {
        self.driver.live_funding.view(self.driver.context())
    }

    /// D-65 score readings: positioning snapshots over the seed and the native tail.
    pub fn read_positioning_view(
        &self,
    ) -> crate::replay::context::live_positioning::PositioningView<'_> {
        self.driver.live_positioning.view(self.driver.context())
    }

    /// D-65 score readings: aggTrades minutes over the seed and the native tail.
    pub fn read_trade_view(&self) -> crate::replay::context::live_trades::TradeView<'_> {
        self.driver.live_trades.view(self.driver.context())
    }

    /// D-65 score readings: the native kline minutes and OI snapshots beside the seed's
    /// liquidation inputs — the map's processed interval plus the score windows (v61 review #9,
    /// `ContextPolicy::score_oi_window` · `score_minute_window`).
    pub fn read_live_liquidation(
        &self,
    ) -> &crate::replay::context::live_liquidation::LiquidationTail {
        &self.driver.live_liquidation
    }

    pub fn management_providers(
        &self,
        stf: Tf,
    ) -> Option<(Ts, &[crypto_scenario::evidence::EvidenceRecord])> {
        self.driver.management_providers(stf)
    }

    pub fn read_package_evidence(
        &self,
    ) -> Option<crypto_scenario::evidence::context::PackageEvidenceFrame> {
        self.driver
            .last_evaluated_context()
            .and_then(|v| v.data_axes.package_evidence)
    }

    /// Fixed history start of the window (trend readings of the management facts).
    pub fn history_start(&self) -> Ts {
        self.driver.history_start()
    }

    /// The mark at the instant `at`: the mark minute closing at `at` (S3 official when received,
    /// else S4 last-trade close, `record_marks`), else the latest retained mark minute closing
    /// no later than it, else the last confirmed 1m close no later than it. Sources are already
    /// admitted behind the decision barrier; `at` bounds their economic time, not receipt time.
    /// Returns `None` before any eligible close, including after older evidence was retained out.
    pub fn read_mark_close_at(&self, at: Ts) -> Option<crypto_domain::num::Px> {
        self.read_funding_mark_at(at).map(|mark| mark.px)
    }

    /// Selected quote behind the same economic close boundary as read_mark_close_at.
    /// Arrival is recorded only where the retained source actually provides it.
    pub fn read_funding_mark_at(&self, at: Ts) -> Option<crypto_domain::funding::FundingMark> {
        use crypto_domain::funding::FundingMark;
        use crypto_domain::shadow::MarkSource;
        let latest_open = at.checked_sub(crypto_domain::num::Dur::MINUTE).ok()?;
        let close_of = |minute: &MarkMinute| {
            minute
                .official
                .map(|official| {
                    (
                        official.bar,
                        MarkSource::MarkOfficial,
                        Some(official.received_at),
                    )
                })
                .or(minute.last.map(|bar| (bar, MarkSource::Last1m, None)))
                .map(|(bar, source, received)| FundingMark {
                    minute_open: minute.open_time,
                    source,
                    open: bar.open,
                    high: bar.high,
                    low: bar.low,
                    px: bar.close,
                    official_received_at: received,
                })
        };
        self.marks
            .range(..=latest_open)
            .rev()
            .find_map(|(_, minute)| close_of(minute))
            .or_else(|| {
                let bars = &self.feed.m1.bars;
                let end = bars.partition_point(|bar| bar.available_at <= at);
                end.checked_sub(1).map(|index| {
                    let bar = &bars[index].bar;
                    FundingMark {
                        minute_open: bar.open_time,
                        source: MarkSource::Last1m,
                        open: bar.open,
                        high: bar.high,
                        low: bar.low,
                        px: bar.close,
                        official_received_at: None,
                    }
                })
            })
    }

    /// Fill arms of the symbol's orders at `at`: `crypto_scenario::micro::evaluate_scout_route`
    /// (EXEC-00 3-arm; the queue arm needs BOOK and TRADE READY, so a replay without a book never
    /// admits it — `kernel::protection` module docs).
    pub fn fill_arms(
        &self,
        at: Ts,
    ) -> Result<std::collections::BTreeSet<crypto_domain::shadow::FillArm>, KernelError> {
        let (_, caps) = self.step_costs(at)?;
        // Rollup readiness cannot stand in for individual prints.
        let trade = self
            .driver
            .market
            .read(at, &self.driver.market_policy)
            .trade_state;
        Ok(crypto_scenario::micro::evaluate_scout_route(&caps, trade).fill_arms)
    }

    /// Cost inputs and capability mask at `at` (the book's, with the context's funding).
    pub fn step_costs(
        &self,
        at: Ts,
    ) -> Result<
        (
            crypto_scenario::book::CostInputs,
            crypto_scenario::tags::SymbolCapabilities,
        ),
        KernelError,
    > {
        Ok(self.driver.step_costs(at)?)
    }

    pub fn read_market(&self, at: Ts) -> crate::replay::market_input::MarketReading<'_> {
        self.driver.market.read(at, &self.driver.market_policy)
    }

    pub fn read_best_quote(&self, at: Ts) -> Option<crypto_scenario::intent::BestQuote> {
        let (bid, ask) = self.read_market(at).book?.best_quote()?;
        Some(crypto_scenario::intent::BestQuote { bid, ask })
    }

    pub(super) fn market_evidence(&self, at: Ts) -> crate::replay::market_input::MarketEvidence {
        self.driver.market.evidence(at, &self.driver.market_policy)
    }

    pub fn track_facts(&self, track: LevelTrackId) -> Option<TrackFacts> {
        self.tracks.get(&track).map(|record| record.facts)
    }

    /// LevelEvents of `track` inside the logical retention window, emission order.
    pub fn read_track_events(&self, track: LevelTrackId) -> Vec<LevelEvent> {
        self.recent_events[self.recent_event_start..]
            .iter()
            .filter(|event| event.track_id == track)
            .cloned()
            .collect()
    }

    /// The LevelEvent with `key` inside the logical retention window.
    pub fn find_event(&self, key: &crypto_domain::level::LevelEventKey) -> Option<LevelEvent> {
        self.recent_events[self.recent_event_start..]
            .iter()
            .rev()
            .find(|event| &event.idempotency_key() == key)
            .cloned()
    }

    pub fn take_btc_states(&mut self) -> Vec<BtcZoneState> {
        self.driver.take_btc_states()
    }

    /// Mark minutes of the step: R3 bodies, else S4 from the Tape's 1m bar of the minute.
    pub fn record_marks(&mut self, inputs: &StepInputs, at: Ts) {
        for fact in inputs.marks.get(&self.symbol).into_iter().flatten() {
            let mut minute = fact.to_minute();
            // A later R3 revision owns S1/S2/S3, not the already admitted native bar's S4.
            // Losing S4 here can make protection/funding fall back to an older minute.
            if minute.last.is_none() {
                minute.last = self.marks.get(&fact.open_time).and_then(|old| old.last);
            }
            self.marks.insert(fact.open_time, minute);
        }
        for (_, bar) in inputs.bars.get(&self.symbol).into_iter().flatten() {
            self.marks
                .entry(bar.open_time)
                .or_insert_with(|| MarkMinute {
                    open_time: bar.open_time,
                    ws: None,
                    sampled: None,
                    official: None,
                    last: None,
                })
                .last
                .get_or_insert(
                    MarkOhlc {
                        open: bar.open,
                        high: bar.high,
                        low: bar.low,
                        close: bar.close,
                    }
                    .to_bar(),
                );
        }
        let keep = Ts(at.0 - MARK_RETENTION_US);
        self.marks = self.marks.split_off(&keep);
    }

    /// Steps ④ and ⑤ for this symbol. Late bars (a restart's downtime, EXEC-05 "정지 중 마감 봉")
    /// whose close is a lane close before the barrier close their lanes and run their book step in
    /// minute order first (a missed close is processed, never skipped), each with the book context
    /// of its own minute: `catchup`'s campaigns, only the stage fills with `at ≤` that close, and
    /// the BTC states known by it — the kernel's prefix plus this lane's own states of the step
    /// (the BTC lane), cut at the close by the book step (`available_at ≤ at`).
    pub fn apply_bars_and_closes(
        &mut self,
        inputs: &StepInputs,
        at: Ts,
        catchup: &BookContext<'_>,
    ) -> Result<SymbolStepOut, KernelError> {
        let mut out = SymbolStepOut {
            symbol: Some(self.symbol),
            ..SymbolStepOut::default()
        };
        let mut sink = LineSink::default();
        let current_close = inputs.boundary.unwrap_or(Tf::M1.bar_open(at)?);
        let mut current_closed = Vec::new();
        let mut current_is_late = false;
        for (_, bar) in inputs.bars.get(&self.symbol).into_iter().flatten() {
            self.feed.apply_minute(bar)?;
            self.driver.feed_minute(bar, &mut sink)?;
            out.minutes.push(bar.clone());
            let close = bar.close_time()?;
            current_is_late |= close == current_close && bar.late;
            if (close < at || bar.late) && self.driver.has_close_at(close)? {
                let closed = self.driver.close_lanes(close, &mut sink)?;
                if !bar.late && close == current_close {
                    // A current confirmed bar keeps its boundary even when dequeue latency
                    // exceeds 1m. Older or restart-fenced bars keep historical late cuts.
                    current_closed = closed;
                } else {
                    self.record_map_revisions(&closed, at, &mut out)?;
                    self.step_catchup_book(close, closed, catchup, &mut sink)?;
                }
            }
        }
        self.closed = if !current_closed.is_empty() {
            current_closed
        } else if self.driver.has_close_at(current_close)? && !current_is_late {
            self.driver.close_lanes(current_close, &mut sink)?
        } else {
            Vec::new()
        };
        out.closed_boundary = (!self.closed.is_empty()).then_some(current_close);
        let closed = self.closed.clone();
        self.record_map_revisions(&closed, at, &mut out)?;
        for record in &sink.package_decisions {
            out.transitions.push(DurableTransition::build(
                DurableTransitionKind::PackageEvaluated,
                at,
                record,
            )?);
        }
        for record in &sink.package_reviews {
            out.transitions.push(DurableTransition::build(
                DurableTransitionKind::PackageEvaluated,
                at,
                record,
            )?);
        }
        for line in &sink.revisions {
            out.transitions.push(DurableTransition::build(
                kind_of_revision(line.revision_kind),
                at,
                line,
            )?);
        }
        out.revisions.extend(std::mem::take(&mut sink.revisions));
        out.scenario_evaluations
            .extend(std::mem::take(&mut sink.scenario_evaluations));
        out.funnel.extend(std::mem::take(&mut sink.funnel));
        let events = self.driver.take_fresh();
        for event in &events {
            out.transitions.push(DurableTransition::build(
                DurableTransitionKind::LevelEvent,
                at,
                &build_level_event_payload(self.symbol, event),
            )?);
        }
        self.record_track_facts(&events);
        self.recent_events.extend(events.iter().cloned());
        let from = Ts(at.0 - TriggerSeries::RETENTION.0);
        let cut = self
            .recent_events
            .partition_point(|event| event.available_at < from);
        if cut > 0 && cut * 2 >= self.recent_events.len() {
            self.recent_events.drain(..cut);
            self.recent_event_start = 0;
        } else {
            self.recent_event_start = cut;
        }
        out.events = events;
        out.errors = sink.errors;
        Ok(out)
    }

    /// One catch-up book step at `close` (see [`SymbolLane::apply_bars_and_closes`]).
    fn step_catchup_book(
        &mut self,
        close: Ts,
        closed: Vec<(usize, bool)>,
        catchup: &BookContext<'_>,
        sink: &mut LineSink,
    ) -> Result<(), KernelError> {
        let fills = select_known_fills(catchup.fills, close);
        let own = self.driver.btc_states();
        let merged: Vec<BtcZoneState>;
        let btc = if own.is_empty() {
            catchup.btc
        } else {
            let mut all = catchup.btc.to_vec();
            all.extend(own.iter().cloned());
            all.sort_by_key(|state| state.available_at);
            merged = all;
            &merged
        };
        let ctx = BookContext {
            campaigns: catchup.campaigns,
            fills: &fills,
            btc,
            packages: catchup.packages,
            late: true,
        };
        self.driver.step_book(close, closed, &ctx, sink)?;
        Ok(())
    }

    fn record_map_revisions(
        &self,
        closed: &[(usize, bool)],
        at: Ts,
        out: &mut SymbolStepOut,
    ) -> Result<(), KernelError> {
        let lanes = self.driver.lanes();
        for (index, applied) in closed {
            let lane = &lanes[*index];
            out.closed_stfs.push(lane.stf);
            if let (true, Some(views)) = (*applied, lane.views) {
                let payload = MapRevisionPayload {
                    symbol: self.symbol,
                    stf: lane.stf,
                    map_revision: self.driver.map_revision(),
                    views: views
                        .views
                        .iter()
                        .map(|entry| {
                            (
                                view_ref(entry.view.view_id),
                                entry.view.lo.0,
                                entry.view.hi.0,
                            )
                        })
                        .collect(),
                };
                out.transitions.push(DurableTransition::build(
                    DurableTransitionKind::MapRevision,
                    at,
                    &payload,
                )?);
            }
        }
        Ok(())
    }

    fn record_track_facts(&mut self, events: &[LevelEvent]) {
        let lanes = self.driver.lanes();
        for event in events {
            let phase = lanes
                .iter()
                .find(|lane| lane.stf == event.stf)
                .and_then(|lane| lane.lsm.read_track(event.view_id))
                .map(|track| track.state.phase);
            let close = event.bar_ref.close_time;
            let record = self.tracks.entry(event.track_id).or_insert(TrackRecord {
                phase: phase.unwrap_or(LsmPhase::Idle),
                facts: TrackFacts {
                    phase_since: close,
                    episode_start: event.bar_ref.open_time,
                    gapped_episode: false,
                },
                episode: event.episode_id.0,
            });
            if record.episode != event.episode_id.0 {
                record.episode = event.episode_id.0;
                record.facts.episode_start = if event.kind == LevelEventKind::Touch {
                    event.bar_ref.open_time
                } else {
                    close
                };
                record.facts.gapped_episode =
                    event.kind == LevelEventKind::CloseBreak && event.gapped;
            }
            if let Some(phase) = phase
                && phase != record.phase
            {
                record.phase = phase;
                record.facts.phase_since = close;
            }
            if event.kind == LevelEventKind::LevelExpire {
                self.tracks.remove(&event.track_id);
            }
        }
    }

    /// Step ⑦ for this symbol (runs only when a lane closed at this barrier).
    pub fn apply_management_change(
        &mut self,
        at: Ts,
        campaign: &crypto_domain::campaign::Campaign,
        request: &crypto_domain::scenario::ScenarioChangeRequest,
        events: &[LevelEvent],
        btc: &[BtcZoneState],
        packages: &dyn crypto_scenario::book::CardPackageSelector,
    ) -> Result<
        (
            crypto_scenario::book::RevisionRecord,
            crypto_domain::campaign::Campaign,
        ),
        KernelError,
    > {
        Ok(self
            .driver
            .apply_management_change(at, campaign, request, events, btc, packages)?)
    }

    /// Step ⑦ for this symbol: at a lane close, or on a minute that armed a lane (D-49).
    pub fn apply_book(
        &mut self,
        at: Ts,
        out: &mut SymbolStepOut,
        campaigns: &[CampaignView],
        fills: &[FillFact],
        btc: &[BtcZoneState],
        packages: &dyn crypto_scenario::book::CardPackageSelector,
    ) -> Result<(), KernelError> {
        // D-49: the book also steps on a minute with no close when a lane was armed (an
        // approach / touch since its last close); `step_book_at` returns `None` otherwise.
        let closed = std::mem::take(&mut self.closed);
        let arm_minutes = !out.minutes.iter().any(|bar| bar.late);
        let mut sink = LineSink::default();
        let ctx = BookContext {
            campaigns,
            fills,
            btc,
            packages,
            late: false,
        };
        let close = out.closed_boundary.unwrap_or(Tf::M1.bar_open(at)?);
        out.book = self
            .driver
            .step_book_at(close, at, closed, arm_minutes, &ctx, &mut sink)?;
        for record in &sink.package_decisions {
            out.transitions.push(DurableTransition::build(
                DurableTransitionKind::PackageEvaluated,
                record.at,
                record,
            )?);
        }
        for record in &sink.package_reviews {
            out.transitions.push(DurableTransition::build(
                DurableTransitionKind::PackageEvaluated,
                record.at,
                record,
            )?);
        }
        for line in &sink.revisions {
            out.transitions.push(DurableTransition::build(
                kind_of_revision(line.revision_kind),
                at,
                line,
            )?);
        }
        out.revisions.extend(sink.revisions);
        out.scenario_evaluations.extend(sink.scenario_evaluations);
        out.funnel.extend(sink.funnel);
        out.errors.extend(sink.errors);
        Ok(())
    }
}
