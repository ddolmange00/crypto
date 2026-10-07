//! Management proposals reuse the driver's actual closed map, costs and event inputs.
use crypto_domain::campaign::Campaign;
use crypto_domain::ids::Revision;
use crypto_domain::level::LevelEvent;
use crypto_domain::num::Ts;
use crypto_domain::scenario::ScenarioChangeRequest;
use crypto_map::alignment::BtcZoneState;
use crypto_scenario::book::{CardPackageSelector, RevisionRecord, StepInput, StfStep, SymbolStep};

use super::ScenarioDriver;
use crate::dump::DumpError;

impl ScenarioDriver<'_> {
    pub fn apply_management_change(
        &mut self,
        at: Ts,
        campaign: &Campaign,
        request: &ScenarioChangeRequest,
        events: &[LevelEvent],
        btc: &[BtcZoneState],
        packages: &dyn CardPackageSelector,
    ) -> Result<(RevisionRecord, Campaign), DumpError> {
        let error = |detail: String| DumpError::Context {
            symbol: self.settings.symbol,
            at_us: at.0,
            detail,
        };
        let card = self
            .scenario
            .read_card(request.entry_card_pin.card_id)
            .map_err(|e| error(e.to_string()))?
            .ok_or_else(|| error("management card is unavailable".into()))?;
        let lane = self
            .lanes
            .iter()
            .find(|l| l.stf == card.card.scenario_tf)
            .ok_or_else(|| error("management lane is unavailable".into()))?;
        let views = lane
            .lane
            .views
            .as_ref()
            .ok_or_else(|| error("management map is unavailable".into()))?;
        let mut states: Vec<_> = lane
            .lane
            .lsm
            .tracks
            .iter()
            .map(|t| t.state.clone())
            .collect();
        states.extend(lane.dropped.values().cloned());
        let events: Vec<_> = events
            .iter()
            .filter(|e| e.stf == lane.stf)
            .copied()
            .collect();
        let trend_request = crate::dump::lsm::TrendRequest {
            book: self.history.book(),
            history_start: self.settings.history_start,
            map: self.settings.map,
            trend: self.settings.trend,
            stf: lane.stf,
            close: at,
            trend_bars: Some(self.settings.trend_bars),
        };
        let report = crate::dump::lsm::compute_trend(
            &trend_request,
            Some((
                views,
                self.last_px
                    .ok_or_else(|| error("management mark is unavailable".into()))?,
            )),
            &lane.lane.lsm,
        )
        .map_err(|e| error(e.to_string()))?;
        let stfs = [StfStep {
            views,
            trend: lane.trend.and_then(|t| t.value),
            lsm_states: &states,
            events: &events,
            last_px: self
                .last_px
                .ok_or_else(|| error("management mark is unavailable".into()))?,
            origins: &[],
            leg: super::super::inputs::build_leg(&report.card),
            sweeps: &[],
            gapped: !lane
                .trend
                .is_some_and(|t| t.available_at == at && t.value.is_some()),
            late: false,
        }];
        let (costs, capabilities) = self.step_costs(at)?;
        let symbols = [SymbolStep {
            symbol: self.settings.symbol,
            tick: self.settings.tick,
            capabilities,
            costs,
            stfs: &stfs,
            trends: &[],
        }];
        let input = StepInput {
            decision_at: at,
            map_revision: Revision(self.map_revision),
            config_hash: self.settings.config_hash,
            symbols: &symbols,
            campaigns: &[],
            fills: &[],
            btc,
            macro_windows: &[],
            packages,
        };
        let mut next = self.scenario.clone();
        let record = next
            .apply_change_request(
                &input,
                campaign,
                request,
                self.settings.scenario,
                self.settings.lsm,
            )
            .map_err(|e| error(e.to_string()))?;
        let answer = crypto_campaign::promotion::apply_scenario_revision(
            campaign,
            request,
            &record.revision,
            at,
        )
        .map_err(|e| error(e.to_string()))?;
        self.scenario = next;
        Ok((record, answer))
    }
}
