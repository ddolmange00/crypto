//! Runner of `perf step --stage campaign` (module docs of [`super::campaign`]): warm-up 1 +
//! measured 5 runs of the scenario stage with the campaign probe at every close, and the report
//! (scenario stage alone, campaign path alone, their sum per close, counts of one run).
use std::time::Instant;

use crypto_domain::time::Tf;
use crypto_store::lake::venue_name;
use serde::Serialize;

use super::campaign::{CampaignCounts, CampaignProbe, refuse};
use super::{
    Distribution, MEASURED_RUNS, PERF_STEP_SCHEMA, PerfStage, PerfStepCommand, ScenarioPerfSink,
    WARM_UP_RUNS, plan_scenario, read_profile,
};
use crate::dump::{DumpError, LakeMonths, compute_elapsed_ms};
use crate::replay::driver::{ReplaySink, StepView};
use crate::replay::lines::{ErrorLine, FunnelLine, RevisionLine};
use crate::replay::outcome::OutcomeLine;
use crate::replay::{ReplayError, ReplaySinkWithOutcomes, run_window};

/// The `perf step --stage campaign` line.
#[derive(Debug, Clone, Serialize)]
pub struct CampaignPerfReport {
    pub schema: &'static str,
    pub stage: PerfStage,
    pub profile: &'static str,
    pub venue: &'static str,
    pub symbol: &'static str,
    pub stf: Tf,
    pub from_us: i64,
    pub to_us: i64,
    pub warm_up_runs: usize,
    pub measured_runs: usize,
    pub closes_per_run: u64,
    pub error_closes_per_run: u64,
    pub loads_per_run: u64,
    /// The scenario stage alone per grid close (as `--stage scenario`).
    pub scenario_step_us: Distribution,
    /// The campaign path alone per grid close.
    pub campaign_us: Distribution,
    /// Scenario stage + campaign path of the same close.
    pub total_step_us: Distribution,
    pub load_us: Distribution,
    pub run_ms: Distribution,
    /// Measurement-only authority (module docs).
    pub authority: &'static str,
    /// Counts of one measured run.
    pub counts: CampaignCounts,
}

/// The scenario sink with the campaign probe at every close.
struct CampaignPerfSink {
    scenario: ScenarioPerfSink,
    probe: CampaignProbe,
    failure: Option<String>,
}

impl ReplaySink for CampaignPerfSink {
    fn write_package_decision(
        &mut self,
        line: &crypto_scenario::book::PackageDecisionRecord,
    ) -> Result<(), DumpError> {
        self.scenario.write_package_decision(line)
    }
    fn write_package_review(
        &mut self,
        line: &crypto_scenario::book::PackageReviewRecord,
    ) -> Result<(), DumpError> {
        self.scenario.write_package_review(line)
    }
    fn write_revision(&mut self, line: &RevisionLine) -> Result<(), DumpError> {
        self.scenario.write_revision(line)
    }

    fn write_funnel(&mut self, line: &FunnelLine) -> Result<(), DumpError> {
        self.scenario.write_funnel(line)
    }

    fn write_error(&mut self, line: &ErrorLine) -> Result<(), DumpError> {
        self.scenario.write_error(line)
    }

    fn record_step(&mut self, step_us: u64, load_us: Option<u64>) {
        self.scenario.record_step(step_us, load_us);
    }

    fn inspect_step(&mut self, step: &StepView<'_>) -> Result<(), DumpError> {
        if self.failure.is_none()
            && let Err(error) = self.probe.apply_step(step)
        {
            self.failure = Some(error.to_string());
        }
        Ok(())
    }
}

impl ReplaySinkWithOutcomes for CampaignPerfSink {
    fn as_replay_sink(&mut self) -> &mut dyn ReplaySink {
        self
    }

    fn write_outcome(&mut self, _line: &OutcomeLine) -> Result<(), DumpError> {
        Ok(())
    }
}

/// Warm-up 1 + measured 5 runs of the campaign stage (module docs).
pub fn execute_perf_campaign(command: &PerfStepCommand) -> Result<CampaignPerfReport, ReplayError> {
    let source = &command.source;
    let (plan, window, ledger) = plan_scenario(command)?;
    let lake = LakeMonths::open(source, &ledger)?;
    let (mut scenario_us, mut campaign_us, mut total_us) = (Vec::new(), Vec::new(), Vec::new());
    let (mut load_us, mut run_ms) = (Vec::new(), Vec::with_capacity(MEASURED_RUNS));
    let mut last: Option<CampaignPerfSink> = None;
    for run in 0..WARM_UP_RUNS + MEASURED_RUNS {
        let started = Instant::now();
        let mut sink = CampaignPerfSink {
            scenario: ScenarioPerfSink::default(),
            probe: CampaignProbe::load(&command.mmr_table, source.venue, source.symbol)?,
            failure: None,
        };
        run_window(&plan, &window, &lake, &[], &mut sink)?;
        if let Some(failure) = sink.failure.take() {
            return Err(refuse(failure));
        }
        if run < WARM_UP_RUNS {
            continue;
        }
        run_ms.push(compute_elapsed_ms(started));
        for (step, campaign) in sink.scenario.step_us.iter().zip(&sink.probe.campaign_us) {
            total_us.push(step + campaign);
        }
        scenario_us.extend(sink.scenario.step_us.iter().copied());
        campaign_us.extend(sink.probe.campaign_us.iter().copied());
        load_us.extend(sink.scenario.load_us.iter().copied());
        last = Some(sink);
    }
    let last = last.ok_or_else(|| refuse("no measured run".to_string()))?;
    Ok(CampaignPerfReport {
        schema: PERF_STEP_SCHEMA,
        stage: command.stage,
        profile: read_profile(),
        venue: venue_name(source.venue),
        symbol: source.symbol.code(),
        stf: command.stf,
        from_us: source.from_us,
        to_us: source.to_us,
        warm_up_runs: WARM_UP_RUNS,
        measured_runs: MEASURED_RUNS,
        closes_per_run: last.scenario.steps,
        error_closes_per_run: last.scenario.errors,
        loads_per_run: u64::try_from(load_us.len() / MEASURED_RUNS).unwrap_or(0),
        scenario_step_us: Distribution::compute(scenario_us),
        campaign_us: Distribution::compute(campaign_us),
        total_step_us: Distribution::compute(total_us),
        load_us: Distribution::compute(load_us),
        run_ms: Distribution::compute(run_ms),
        authority: "CLEAR (measurement only; genesis is KILL_ENTRIES)",
        counts: last.probe.counts,
    })
}
