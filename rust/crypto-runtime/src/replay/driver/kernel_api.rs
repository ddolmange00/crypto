//! The driver's per-stage API for `crate::kernel` (ARCHITECTURE §5-5 steps ④ ⑤ ⑦): the kernel
//! feeds one 1m bar at a time, closes the lanes of a boundary, then runs the book with the
//! previous step's campaigns, the step's stage fills, the BTC context and the recipe catalog. The
//! scenario replay (`run`) uses the same private functions, so both paths share one
//! implementation (its bytes are unchanged: C50-11 replay lines).
use crypto_domain::bar::Bar;
use crypto_domain::level::LevelEvent;
use crypto_domain::num::Ts;
use crypto_domain::time::Tf;
use crypto_map::alignment::BtcZoneState;
use crypto_map::lsm::LsmBook;
use crypto_map::views::ViewSet;
use crypto_scenario::book::{CostInputs, ScenarioBook, StepOutput};

use super::super::inputs::build_costs;
use super::{BookContext, ReplaySink, ScenarioDriver, is_close_of};
use crate::dump::DumpError;
use crate::dump::book::BarBook;
use crypto_scenario::tags::SymbolCapabilities;

/// One lane of the driver as the kernel reads it.
pub struct LaneView<'l> {
    pub trend: Option<crypto_scenario::bundle::facts::TrendObservation>,
    pub stf: Tf,
    pub lsm: &'l LsmBook,
    pub views: Option<&'l ViewSet>,
}

impl<'a> ScenarioDriver<'a> {
    /// Last successful native apply+write; read-only projection never re-evaluates a producer.
    pub fn last_evaluated_context(&self) -> Option<&super::evaluated_context::EvaluatedContext> {
        self.evaluated_context.as_ref()
    }

    pub fn evaluated_text_envelope(
        &self,
    ) -> Option<&crypto_domain::semantic::ClassificationEnvelopeV1> {
        let selected = self.evaluated_context.as_ref()?.text.as_ref()?;
        let envelope = self
            .settings
            .text_ctx
            .selected_envelope(selected.row_index)?;
        (envelope.input_hash == selected.input_hash
            && envelope.available_at == selected.available_at
            && envelope.expires_at == selected.expires_at)
            .then_some(envelope)
    }

    pub fn macro_context(&self) -> &'a super::super::context::MacroContext {
        self.settings.macro_ctx
    }
    pub fn text_context(&self) -> &'a super::super::context::TextContext {
        self.settings.text_ctx
    }
    pub fn options_context(&self) -> &'a super::super::context::OptionsContext {
        self.settings.options_ctx
    }
    pub fn cross_venue_context(&self) -> &'a super::super::context::CrossVenueContext {
        self.settings.cross_venue_ctx
    }

    /// The same PIT context reader used by the book, without advancing any map owner.
    pub fn read_context_at(
        &self,
        at: Ts,
    ) -> Result<super::super::context::ContextReading, DumpError> {
        self.read_step_context(at)
    }

    pub fn live_funding_sources(
        &self,
    ) -> impl Iterator<Item = &super::super::context::live_funding::FundingEntry> {
        self.live_funding.entries()
    }

    pub fn live_positioning_sources(
        &self,
    ) -> impl Iterator<Item = &super::super::context::live_positioning::PositioningEntry> {
        self.live_positioning.entries()
    }

    pub fn live_liquidation_sources(
        &self,
    ) -> impl Iterator<Item = &super::super::context::live_liquidation::LiquidationEntry> {
        self.live_liquidation.entries()
    }

    pub fn live_trade_sources(
        &self,
    ) -> impl Iterator<Item = &super::super::context::live_trades::TradeEntry> {
        self.live_trades.entries()
    }

    pub(crate) fn liquidation_cursor(&self) -> Option<Ts> {
        self.liq.as_ref().map(|runner| runner.next_interval_start())
    }

    pub(crate) fn validate_liquidation_inputs(
        &self,
        native: &crypto_map::liquidation::LiqInputs,
    ) -> Result<(), DumpError> {
        if let Some(runner) = &self.liq {
            runner
                .validate_native_inputs(native)
                .map_err(|e| DumpError::History(e.to_string()))?;
        }
        Ok(())
    }
    pub fn management_providers(
        &self,
        stf: Tf,
    ) -> Option<(Ts, &[crypto_scenario::evidence::EvidenceRecord])> {
        self.management_providers
            .get(&stf)
            .map(|(at, records)| (*at, records.as_slice()))
    }

    /// Contract-vector map injection on the lane of `stf` (T101; `LsmLane::injection`).
    pub fn set_injection(&mut self, stf: Tf, injection: crate::dump::lsm::MapInjection) {
        for lane in &mut self.lanes {
            if lane.stf == stf {
                lane.lane.injection = Some(injection.clone());
            }
        }
    }

    /// Kernel mode: keep every LevelEvent produced until [`ScenarioDriver::take_fresh`].
    pub fn enable_fresh_events(&mut self) {
        self.record_fresh = true;
    }

    /// Step ④ for this symbol: one confirmed 1m bar into the outcome tracker, sweeps and lanes.
    pub fn feed_minute(&mut self, bar: &Bar, sink: &mut dyn ReplaySink) -> Result<(), DumpError> {
        self.apply_minute(bar, sink)
    }

    /// Step ⑤ for this symbol: every lane closing at `at` (map + LSM close rows).
    pub fn close_lanes(
        &mut self,
        at: Ts,
        sink: &mut dyn ReplaySink,
    ) -> Result<Vec<(usize, bool)>, DumpError> {
        self.apply_lane_closes(at, sink)
    }

    /// Step ⑦ for this symbol: trend and book input of `closed`, then one book step.
    pub fn step_book(
        &mut self,
        at: Ts,
        closed: Vec<(usize, bool)>,
        ctx: &BookContext<'_>,
        sink: &mut dyn ReplaySink,
    ) -> Result<Option<StepOutput>, DumpError> {
        self.apply_closed_lanes(at, closed, ctx, sink)
    }

    /// Native current close: bar/map/trend geometry uses `close`, while every live reading and
    /// resulting decision uses the original actual cut. Archive/backfill callers keep step_book.
    ///
    /// D-49 (engine v60): one book step per barrier also carries the lanes that did not close
    /// but were armed this minute (`build_minute_parts`), so a minute never steps the book twice
    /// and a :00 close never drops a minute's events. `arm_minutes` is false on a barrier with
    /// late bars (no retroactive creation, T93).
    pub fn step_book_at(
        &mut self,
        close: Ts,
        decision_at: Ts,
        closed: Vec<(usize, bool)>,
        arm_minutes: bool,
        ctx: &BookContext<'_>,
        sink: &mut dyn ReplaySink,
    ) -> Result<Option<StepOutput>, DumpError> {
        if decision_at < close {
            return Err(DumpError::History(
                "native book cut precedes its economic close".into(),
            ));
        }
        let mut parts = Vec::new();
        let closed_lanes: Vec<usize> = closed.iter().map(|(index, _)| *index).collect();
        for (index, applied) in closed {
            parts.push(self.build_parts(index, close, !applied, sink)?);
            if let Some(trend) = &mut self.lanes[index].trend {
                trend.available_at = decision_at;
            }
        }
        if arm_minutes {
            for index in 0..self.lanes.len() {
                if closed_lanes.contains(&index) {
                    continue;
                }
                if let Some(part) = self.build_minute_parts(index, sink)? {
                    parts.push(part);
                }
            }
        }
        if parts.is_empty() {
            return Ok(None);
        }
        self.apply_book_step(decision_at, parts, ctx, sink)
    }

    /// LevelEvents produced since the last call (kernel mode).
    pub fn take_fresh(&mut self) -> Vec<LevelEvent> {
        std::mem::take(&mut self.fresh)
    }

    /// BTC zone states recorded since the last call (BTC only, ⑥).
    pub fn take_btc_states(&mut self) -> Vec<BtcZoneState> {
        std::mem::take(&mut self.btc_out)
    }

    /// BTC zone states recorded since the last take, without taking them (a catch-up book step
    /// of the same step reads them).
    pub fn btc_states(&self) -> &[BtcZoneState] {
        &self.btc_out
    }

    pub fn book(&self) -> &ScenarioBook {
        &self.scenario
    }

    pub fn bar_book(&self) -> &BarBook {
        self.history.book()
    }

    pub fn lanes(&self) -> Vec<LaneView<'_>> {
        self.lanes
            .iter()
            .map(|lane| LaneView {
                trend: lane.trend,
                stf: lane.stf,
                lsm: &lane.lane.lsm,
                views: lane.lane.views.as_ref(),
            })
            .collect()
    }

    /// The last confirmed 1m bars (cost inputs, trigger feed tail).
    pub fn recent_minutes(&self) -> &[Bar] {
        &self.recent
    }

    /// Slip inputs of the last confirmed bars (no funding: protection and exits read slip only).
    pub fn costs(&self) -> CostInputs {
        build_costs(
            &self.recent,
            self.five.read(),
            self.settings.map.atr_period,
            None,
        )
    }

    /// TRADE capability at `at` (`super::super::context::read_trade_state`).
    pub fn step_trade_state(&self, at: Ts) -> crypto_domain::capability::CapabilityState {
        self.live_trades.view(self.settings.context).state(at)
    }

    /// Cost inputs and capability mask of a step at `at` (the book's, with the context's funding).
    pub fn step_costs(&self, at: Ts) -> Result<(CostInputs, SymbolCapabilities), DumpError> {
        self.read_step_costs(at)
    }

    pub fn map_revision(&self) -> u64 {
        self.map_revision
    }

    /// `true` when some lane of the driver closes at `at`.
    pub fn has_close_at(&self, at: Ts) -> Result<bool, DumpError> {
        for lane in &self.lanes {
            if is_close_of(lane.stf, at)? {
                return Ok(true);
            }
        }
        Ok(false)
    }
}
