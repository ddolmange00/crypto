//! Book step of the driver (`super` module docs): the book input parts of each closed lane (trend
//! context, LSM states with the tracks dropped at the close, approach origins, leg, sweeps), the
//! `StepInput` of the grid close with the context layer's capabilities, costs and per-symbol
//! evidence feed (`super::super::context`, PLAN I38-a), the D-30 macro windows and the macro regime
//! (`super::super::context::macro_ctx`, PLAN I38-c) and the step's output lines.

use crypto_domain::campaign::CampaignView;
use crypto_domain::capability::CapabilityState;
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::{LevelTrackId, Revision};
use crypto_domain::level::{LevelEvent, LevelEventKind, LsmState};
use crypto_domain::num::{Px, Ts};
use crypto_map::alignment::BtcZoneState;
use crypto_map::liquidation::{LiqMapPolicy, LiqMapSnapshot};
use crypto_map::lsm::geometry::evaluate_price_side;
use crypto_map::views::ViewSet;
use crypto_scenario::book::{
    CostInputs, FillFact, LiqFeed, MicroFeed, StepInput, StepOutput, StfStep, SymbolEvidence,
    SymbolStep, TextFeed,
};
use crypto_scenario::cross_venue_ctx::CrossVenueReading;
use crypto_scenario::macro_ctx::{MacroRegime, MacroSurprise};
use crypto_scenario::options_ctx::{DvolRegime, GammaSnapshot};
use crypto_scenario::tags::SymbolCapabilities;

use super::super::context::ContextReading;
use super::super::context::step::{read_context_views, read_funding_cost_view};
use super::super::inputs::{build_capabilities, build_costs, build_leg, build_origins};
use super::super::lines::{build_funnel_line, build_revision_line};
use super::{ReplaySink, ScenarioDriver};
use crate::dump::DumpError;
use crate::dump::lsm::{TrendRequest, compute_trend, read_trend_bars};

/// What a book step reads beside the lanes: previous-step campaigns and stage fills (empty in the
/// scenario replay), the BTC context prefix source and the recipe catalog per card kind.
#[derive(Debug, Clone, Copy)]
pub struct BookContext<'c> {
    pub campaigns: &'c [CampaignView],
    pub fills: &'c [FillFact],
    pub btc: &'c [BtcZoneState],
    pub packages: &'c dyn crypto_scenario::book::CardPackageSelector,
    /// The book step runs for a close that passed before the kernel barrier (a restart's catch-up
    /// minutes, EXEC-05): its sTF steps are tagged LATE.
    pub late: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub enum ScenarioInputIssue {
    MissingViews,
    MissingPrice,
    MissingViewsAndPrice,
}

#[derive(Debug, Clone, Copy)]
pub struct UnavailableScenarioInput {
    pub stf: crypto_domain::time::Tf,
    pub view_at: Option<Ts>,
    pub gapped: bool,
    pub issue: ScenarioInputIssue,
}

pub(super) enum LaneInput {
    Ready(StepParts),
    Unavailable(UnavailableScenarioInput),
}

/// One closed lane's book input parts.
pub(super) struct StepParts {
    index: usize,
    trend: Option<crypto_domain::trend::TrendContext>,
    states: Vec<LsmState>,
    events: Vec<LevelEvent>,
    origins: Vec<crypto_scenario::book::ProvisionalOrigin>,
    leg: Option<crypto_map::targets::ConfirmedLeg>,
    sweeps: Vec<crypto_scenario::book::TrackSweep>,
    gapped: bool,
}

impl ScenarioDriver<'_> {
    /// The book input parts of a closed lane with a view set in force.
    pub(super) fn build_parts(
        &mut self,
        index: usize,
        at: Ts,
        gapped: bool,
        sink: &mut dyn ReplaySink,
    ) -> Result<LaneInput, DumpError> {
        let settings = self.settings;
        let lane = &mut self.lanes[index];
        let valid_until = lane.stf.bar_close(at)?;
        lane.trend = Some(crypto_scenario::bundle::facts::TrendObservation {
            tf: lane.stf,
            value: None,
            available_at: at,
            valid_until,
        });
        let events = std::mem::take(&mut lane.pending);
        let (Some(views), Some(price)) = (lane.lane.views.as_ref(), self.last_px) else {
            return Ok(LaneInput::Unavailable(UnavailableScenarioInput {
                stf: lane.stf,
                view_at: lane.lane.views.as_ref().map(|views| views.decision_at),
                gapped,
                issue: match (lane.lane.views.is_some(), self.last_px.is_some()) {
                    (false, true) => ScenarioInputIssue::MissingViews,
                    (true, false) => ScenarioInputIssue::MissingPrice,
                    _ => ScenarioInputIssue::MissingViewsAndPrice,
                },
            }));
        };
        let request = TrendRequest {
            book: self.history.book(),
            history_start: settings.history_start,
            map: settings.map,
            trend: settings.trend,
            stf: lane.stf,
            close: at,
            trend_bars: Some(settings.trend_bars),
        };
        let injected_trend = lane.lane.injection.as_ref().and_then(|i| i.trend);
        let (trend, origins, leg) =
            match compute_trend(&request, Some((views, price)), &lane.lane.lsm) {
                Ok(report) => {
                    let bars = read_trend_bars(&request, lane.stf);
                    let origins = build_origins(views, &events, &report.card, bars);
                    let context = match (injected_trend, report.context) {
                        (Some(trend), computed) => Some(crypto_domain::trend::TrendContext {
                            tf: lane.stf,
                            location: computed.map_or(trend.location, |c| c.location),
                            ..trend
                        }),
                        (None, computed) => computed,
                    };
                    (context, origins, build_leg(&report.card))
                }
                Err(error) => {
                    let stf = lane.stf;
                    self.counts.trend_errors += 1;
                    self.write_error(sink, (Some(stf), at, "TREND"), error.to_string())?;
                    (None, Vec::new(), None)
                }
            };
        let lane = &mut self.lanes[index];
        // A closed but gapped/refused lane cannot lend yesterday's healthy observation.
        lane.trend = Some(crypto_scenario::bundle::facts::TrendObservation {
            tf: lane.stf,
            value: if gapped { None } else { trend },
            available_at: at,
            valid_until,
        });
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
        Ok(LaneInput::Ready(StepParts {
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

    /// D-49 (engine v60) minute arming: the book input of a lane that did NOT close at this
    /// barrier but received a LevelApproach / Touch since its last close. The card is created in
    /// the minute the price reaches the zone instead of waiting up to one sTF bar (1H · 4H) for
    /// the close, so the 1m/5m reaction trigger of that same minute qualifies (`bundle/entry.rs`
    /// `available_at >= created_at`). Point in time: the view set, trend observation, approach
    /// origins and leg are the last close's (`views.decision_at`); only the LSM states, events
    /// and sweeps are this minute's, all available at it. `None` when the lane has no such event
    /// or no view set yet; the pending events then wait for the close as before.
    pub(super) fn build_minute_parts(
        &mut self,
        index: usize,
        sink: &mut dyn ReplaySink,
    ) -> Result<Option<LaneInput>, DumpError> {
        let settings = self.settings;
        let lane = &self.lanes[index];
        let arming = lane.pending.iter().any(|event| {
            matches!(
                event.kind,
                LevelEventKind::LevelApproach | LevelEventKind::Touch
            )
        });
        let (Some(views), true) = (lane.lane.views.as_ref(), arming) else {
            return Ok(None);
        };
        // The track's approach side `a` was decided at the close; an intrabar touch reports no
        // side. If the price has crossed to the far side of an arming event's zone since, the
        // card kinds of that side would be wrong (a support bounce armed under the support), so
        // the lane waits for its close, which re-decides the side (L03 · L21).
        let Some(price) = self.recent.last().map(|bar| bar.close) else {
            return Ok(None);
        };
        let crossed = lane.pending.iter().any(|event| {
            let arming_event = matches!(
                event.kind,
                LevelEventKind::LevelApproach | LevelEventKind::Touch
            );
            let (Some(view), Some(track)) = (
                views.read_view(event.view_id),
                lane.lane.lsm.read_track(event.view_id),
            ) else {
                return arming_event;
            };
            arming_event
                && evaluate_price_side(price, view.view.lo, view.view.hi)
                    .is_some_and(|side| side != track.state.a)
        });
        if crossed {
            return Ok(None);
        }
        let close = views.decision_at;
        let stf = lane.stf;
        let request = TrendRequest {
            book: self.history.book(),
            history_start: settings.history_start,
            map: settings.map,
            trend: settings.trend,
            stf,
            close,
            trend_bars: Some(settings.trend_bars),
        };
        // The price the close itself measured location against (`apply_lane_close` sets
        // `last_px` from the finest sTF bar, which closes with every coarser sTF bar).
        let Some(close_px) = read_trend_bars(&request, stf).last().map(|bar| bar.close) else {
            return Ok(None);
        };
        let trend = lane.trend.as_ref().and_then(|observation| observation.value);
        let events = self.lanes[index].pending.clone();
        let lane = &self.lanes[index];
        let views = lane.lane.views.as_ref().ok_or_else(|| {
            DumpError::History("minute arming lost its view set".into())
        })?;
        let (origins, leg) = match compute_trend(&request, Some((views, close_px)), &lane.lane.lsm) {
            Ok(report) => {
                let bars = read_trend_bars(&request, stf);
                (
                    build_origins(views, &events, &report.card, bars),
                    build_leg(&report.card),
                )
            }
            Err(error) => {
                self.counts.trend_errors += 1;
                self.write_error(sink, (Some(stf), close, "TREND"), error.to_string())?;
                return Ok(None);
            }
        };
        let lane = &mut self.lanes[index];
        lane.pending.clear();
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
        Ok(Some(LaneInput::Ready(StepParts {
            index,
            trend,
            states,
            events,
            origins,
            leg,
            sweeps: self.sweeps.read(stf),
            gapped: false,
        })))
    }

    /// The context of a step at `at` (`super::super::context`).
    pub(super) fn read_step_context(&self, at: Ts) -> Result<ContextReading, DumpError> {
        let settings = self.settings;
        let interval = settings.scenario.funding_interval;
        read_context_views(
            settings.context,
            self.live_funding.view(settings.context),
            self.live_positioning.view(settings.context),
            self.live_trades.view(settings.context),
            settings.switches,
            at,
            interval,
        )
        .map_err(|detail| DumpError::Context {
            symbol: settings.symbol,
            at_us: at.0,
            detail,
        })
    }

    /// The liquidation map snapshot a step at `at` reads (`super::super::context::liquidation`);
    /// `None` with the switch off or before an epoch is covered.
    fn read_step_liquidation(&mut self, at: Ts) -> Result<Option<LiqMapSnapshot>, DumpError> {
        let symbol = self.settings.symbol;
        let native = self.live_liquidation.inputs();
        match self.liq.as_mut() {
            Some(runner) => runner
                .read_snapshot_with_inputs(at, &native)
                .map_err(|error| DumpError::Context {
                    symbol,
                    at_us: at.0,
                    detail: error.to_string(),
                }),
            None => Ok(None),
        }
    }

    /// Cost inputs and capability mask of a step at `at` (module docs).
    pub(super) fn read_step_costs(
        &self,
        at: Ts,
    ) -> Result<(CostInputs, SymbolCapabilities), DumpError> {
        let settings = self.settings;
        let interval = settings.scenario.funding_interval;
        let funding = read_funding_cost_view(
            self.live_funding.view(settings.context),
            settings.switches,
            at,
            interval,
        );
        Ok(self.build_step_costs(funding, at))
    }

    fn build_step_costs(
        &self,
        (funding, rate): (CapabilityState, Option<crypto_domain::num::Rate>),
        at: Ts,
    ) -> (CostInputs, SymbolCapabilities) {
        let mut costs = build_costs(
            &self.recent,
            self.five.read(),
            self.settings.map.atr_period,
            rate,
        );
        let reading = self.market.read(at, &self.market_policy);
        costs.spread_p95 = reading.spread_p95;
        let mut caps = build_capabilities(funding);
        caps.book = reading.book_state;
        (costs, caps)
    }

    pub(super) fn apply_book_step(
        &mut self,
        at: Ts,
        parts: Vec<LaneInput>,
        ctx: &BookContext<'_>,
        sink: &mut dyn ReplaySink,
    ) -> Result<Option<StepOutput>, DumpError> {
        let settings = self.settings;
        let liquidation = self.read_step_liquidation(at)?;
        let mut stfs = Vec::new();
        for part in &parts {
            let LaneInput::Ready(part) = part else {
                continue;
            };
            let Some(views) = self.lanes[part.index].lane.views.as_ref() else {
                continue;
            };
            stfs.push(build_stf_step(views, part, self.last_px, ctx.late));
        }
        let reading = self.read_step_context(at)?;
        for lane in &self.lanes {
            if lane.trend.is_some_and(|trend| trend.available_at == at) {
                self.management_providers
                    .insert(lane.stf, (at, reading.providers.clone()));
            }
        }
        let funding = reading.funding.unwrap_or(CapabilityState::Missing);
        let (costs, capabilities) =
            self.build_step_costs((funding, reading.funding_per_interval), at);
        let trends: Vec<_> = self.lanes.iter().filter_map(|lane| lane.trend).collect();
        let symbol_step = SymbolStep {
            symbol: settings.symbol,
            tick: settings.tick,
            capabilities,
            costs,
            stfs: &stfs,
            trends: &trends,
        };
        let symbols = [symbol_step];
        let btc_end = ctx.btc.partition_point(|state| state.available_at <= at);
        let windows = settings.macro_ctx.read_windows(at);
        let input = StepInput {
            decision_at: at,
            map_revision: Revision(self.map_revision),
            config_hash: settings.config_hash,
            symbols: &symbols,
            campaigns: ctx.campaigns,
            fills: ctx.fills,
            btc: &ctx.btc[..btc_end],
            macro_windows: &windows,
            packages: ctx.packages,
        };
        self.counts.steps += 1;
        let regime = settings.macro_ctx.read_regime(at);
        let surprise = settings.macro_ctx.read_surprise(at);
        let text_selection = settings.text_ctx.read_active_selection(settings.symbol, at);
        let text_event = text_selection
            .as_ref()
            .and_then(|selection| selection.feed());
        let vol_regime = settings.options_ctx.read_vol_regime(settings.symbol, at);
        let gamma = settings.options_ctx.read_gamma(settings.symbol, at);
        let cross_venue = settings.cross_venue_ctx.read(settings.symbol, at);
        let mut feeds = build_evidence_feed(
            settings.symbol,
            &reading,
            liquidation.as_ref(),
            regime,
            surprise,
            text_event,
            vol_regime,
            gamma,
            cross_venue,
        );
        let data_axes = super::super::context::data_axes::read_data_axes(
            &settings.macro_ctx.data_axes,
            settings.cross_venue_ctx.oi_aggregate.as_ref(),
            settings.switches,
            settings.symbol,
            at,
        );
        feeds[0].data_axes = data_axes;
        let fed = settings.switches.is_feed_on();
        let evidence: &[SymbolEvidence<'_>] = if fed { &feeds } else { &[] };
        match self.scenario.apply_step_with_evidence(
            &input,
            evidence,
            settings.scenario,
            settings.lsm,
        ) {
            Ok(output) => {
                sink.observe_scenario_creation(at, settings.symbol, &stfs, &output);
                for part in &parts {
                    if let LaneInput::Unavailable(input) = part {
                        sink.observe_scenario_unavailable(at, settings.symbol, ctx.late, input);
                    }
                }
                self.write_output(&output, sink)?;
                self.evaluated_context = Some(super::evaluated_context::EvaluatedContext {
                    assessed_at: at,
                    evidence_fed: fed,
                    liquidation,
                    macro_regime: regime,
                    macro_surprise: surprise,
                    vol_regime,
                    gamma,
                    cross_venue,
                    data_axes,
                    text: text_selection.map(super::evaluated_context::EvaluatedText::capture),
                });
                Ok(Some(output))
            }
            Err(error) => {
                self.counts.book_errors += 1;
                self.write_error(sink, (None, at, "BOOK"), error.to_string())?;
                Ok(None)
            }
        }
    }

    fn write_output(
        &mut self,
        output: &StepOutput,
        sink: &mut dyn ReplaySink,
    ) -> Result<(), DumpError> {
        for record in &output.package_decisions {
            sink.write_package_decision(record)?;
        }
        for record in &output.package_reviews {
            sink.write_package_review(record)?;
        }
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
}

/// The per-symbol evidence feed of a step (`book::SymbolEvidence`): the context's micro lists and
/// provider records (`super::super::context`), the liquidation map snapshot (PLAN I38-b), the
/// macro regime and surprise (PLAN I38-c · I38-f), the active TEXT classification (PLAN I38-d) and
/// the Deribit vol regime, GEX snapshot and cross-venue premium reading (PLAN I38-e).
#[allow(clippy::too_many_arguments)]
fn build_evidence_feed<'r>(
    symbol: crypto_domain::symbol::Symbol,
    reading: &'r ContextReading,
    liquidation: Option<&'r LiqMapSnapshot>,
    macro_regime: Option<MacroRegime>,
    macro_surprise: Option<MacroSurprise>,
    text_event: Option<TextFeed<'r>>,
    vol_regime: Option<DvolRegime>,
    gamma: Option<GammaSnapshot>,
    cross_venue: Option<CrossVenueReading>,
) -> [SymbolEvidence<'r>; 1] {
    let micro = reading.micro.as_ref().map(|(lists, fed_at)| MicroFeed {
        lists,
        available_at: *fed_at,
        provenance: Provenance::ADirect,
    });
    [SymbolEvidence {
        symbol,
        micro,
        providers: &reading.providers,
        liquidation: liquidation.map(|snapshot| LiqFeed {
            snapshot,
            policy: &LiqMapPolicy::INITIAL,
        }),
        macro_regime,
        macro_surprise,
        text_event,
        vol_regime,
        gamma,
        cross_venue,
        data_axes: Default::default(),
    }]
}

fn build_stf_step<'s>(
    views: &'s ViewSet,
    part: &'s StepParts,
    price: Option<Px>,
    late: bool,
) -> StfStep<'s> {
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
        late,
    }
}
