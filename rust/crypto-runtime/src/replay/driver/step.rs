//! Book step of the driver (`super` module docs): the book input parts of each closed lane (trend
//! context, LSM states with the tracks dropped at the close, approach origins, leg, sweeps), the
//! `StepInput` of the grid close and the step's output lines.
use std::collections::BTreeMap;

use crypto_domain::ids::{LevelTrackId, Revision};
use crypto_domain::level::{LevelEvent, LsmState};
use crypto_domain::num::{Px, Ts};
use crypto_domain::scenario::CardKind;
use crypto_map::views::ViewSet;
use crypto_scenario::book::{StepInput, StepOutput, StfStep, SymbolStep};

use super::super::inputs::{build_capabilities, build_costs, build_leg, build_origins};
use super::super::lines::{build_funnel_line, build_revision_line};
use super::{ReplaySink, ScenarioDriver};
use crate::dump::DumpError;
use crate::dump::lsm::{TrendRequest, compute_trend, read_trend_bars};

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

    pub(super) fn apply_book_step(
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
