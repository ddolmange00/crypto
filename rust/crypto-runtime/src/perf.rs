//! `crypto-runtime perf step --stage map` (PLAN I25 C40-11 report; ARCHITECTURE §5-10 성능 예산:
//! release profile, bot stopped and no concurrent build, warm-up 1 + measured 5 runs, median · p95 ·
//! max). One run = the `map dump` computation of `[--from, --to)` without its file
//! ([`crate::dump::map::compute_map_closes`]: the lake read once through the holdout guard, one
//! producer replay per history start). Reported:
//! - `step_us`: wall time of the map stage of every computed close of the measured runs (replay
//!   advance through the close + card views + active levels for `--stf`; error closes excluded and
//!   counted), pooled over the runs;
//! - `load_us`: every replay load (the map dump's `replay_loads`): series validation, timeline
//!   build and the zone-book replay of the history before the group's first close, pooled;
//! - `run_ms`: the whole run, lake read and bar aggregation included;
//! - `peak`: the largest input and timeline sizes of a load and the largest book (zones, revisions,
//!   live zones) and live-member count seen by a close.
//!
//! `--stage scenario` (PLAN I27 C50-12): one run = the scenario replay of `[--from, --to)` for one
//! symbol without its file (`replay::run_window`: history book, one producer replay, the 1H + 4H
//! LSM lanes and the ScenarioBook stepped at every 1H close, trend window
//! [`SCENARIO_TREND_BARS`], no BTC context). `step_us` = wall time of one grid close: the 1m bars
//! of its interval through the outcome tracker and both LSM lanes, the lane closes (map at the
//! close, card views, LSM close rows), trend and book inputs and the book step, error closes
//! included (they are cheap); the replay load is `load_us`; `error_closes_per_run` counts error
//! lines; `peak` is not collected (zeros).
//!
//! Percentiles are nearest rank. The line records the build profile (`release` / `debug`): only a
//! release run is budget evidence (§5-10). Nothing is written except `--out` (the same line).
use std::path::PathBuf;
use std::time::Instant;

use crypto_domain::num::Px;
use crypto_domain::time::Tf;
use crypto_map::policy::{LsmPolicy, MapPolicy};
use crypto_store::holdout::HoldoutLedger;
use crypto_store::lake::venue_name;
use serde::Serialize;

use crate::dump::map::{
    MapCloseSink, compute_close_range, compute_map_closes, compute_nearest_rank,
};
use crate::dump::map_close::{GroupReport, MapLine, MapSettings, compute_warm_up_months};
use crate::dump::{DumpError, DumpSource, LakeMonths, compute_elapsed_ms};
use crate::replay::driver::ReplaySink;
use crate::replay::lines::{ErrorLine, FunnelLine, RevisionLine};
use crate::replay::manifest::{RunWindow, compute_config_hash, read_history_start};
use crate::replay::outcome::OutcomeLine;
pub mod campaign;
mod campaign_run;
pub mod replay_run;

use crate::replay::{
    ReplayError, ReplaySinkWithOutcomes, RunPlan, compute_grid_closes, run_window,
};

pub const PERF_STEP_SCHEMA: &str = "crypto.v3.perf_step.v1";

/// ARCHITECTURE §5-10 "워밍업 1 + 측정 5회".
pub const WARM_UP_RUNS: usize = 1;
pub const MEASURED_RUNS: usize = 5;

/// Kernel stage measured by `perf step` (later stages: scenario C50-12, campaign C60-10).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum PerfStage {
    Map,
    /// Map + LSM lanes + ScenarioBook per grid close (C50-12, `replay::driver`).
    Scenario,
    /// The scenario stage plus the no-fill campaign path of every open card (C60-10,
    /// [`campaign`]).
    Campaign,
}

/// Trend window of the scenario stage: the C50-14 manifest's pre-registered `trend_bars`.
pub const SCENARIO_TREND_BARS: u32 = 1500;

/// Inputs of `perf step`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PerfStepCommand {
    pub source: DumpSource,
    pub stage: PerfStage,
    /// Card sTF: H1 or H4.
    pub stf: Tf,
    /// Period-level width floor (`map dump --tick`).
    pub tick: Px,
    /// `config/v3/mmr_table.v1.toml` (campaign stage only; read from the file).
    pub mmr_table: PathBuf,
}

/// One `perf step` line: the step report of the map and scenario stages, or the campaign report.
#[derive(Debug, Clone, Serialize)]
#[serde(untagged)]
pub enum PerfReport {
    Step(Box<PerfStepReport>),
    Campaign(Box<campaign_run::CampaignPerfReport>),
}

/// Nearest-rank summary of one sample set.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct Distribution {
    pub samples: usize,
    pub p50: Option<u64>,
    pub p95: Option<u64>,
    pub p99: Option<u64>,
    pub max: Option<u64>,
}

impl Distribution {
    pub fn compute(mut samples: Vec<u64>) -> Distribution {
        samples.sort();
        Distribution {
            samples: samples.len(),
            p50: compute_nearest_rank(&samples, 50),
            p95: compute_nearest_rank(&samples, 95),
            p99: compute_nearest_rank(&samples, 99),
            max: samples.last().copied(),
        }
    }
}

/// Largest sizes seen in the measured runs (module docs).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
pub struct PeakCounts {
    pub bars: usize,
    pub batches: usize,
    pub bar_closes: usize,
    pub arrivals: usize,
    pub retirements: usize,
    pub unscaled: u32,
    pub zones: usize,
    pub live_zones: usize,
    pub revisions: usize,
    pub live_members: usize,
}

impl PeakCounts {
    fn update(&mut self, report: &GroupReport) {
        let (counts, book) = (report.counts, report.book);
        self.bars = self.bars.max(counts.bars);
        self.batches = self.batches.max(counts.batches);
        self.bar_closes = self.bar_closes.max(counts.bar_closes);
        self.arrivals = self.arrivals.max(counts.arrivals);
        self.retirements = self.retirements.max(counts.retirements);
        self.unscaled = self.unscaled.max(counts.unscaled);
        self.zones = self.zones.max(book.zones);
        self.live_zones = self.live_zones.max(book.live_zones);
        self.revisions = self.revisions.max(book.revisions);
        self.live_members = self.live_members.max(report.peak_live_members);
    }
}

/// The `perf step` line.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct PerfStepReport {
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
    /// Closes of one run, and those of them that are error lines.
    pub closes_per_run: u64,
    pub error_closes_per_run: u64,
    pub loads_per_run: u64,
    pub step_us: Distribution,
    pub load_us: Distribution,
    pub run_ms: Distribution,
    pub peak: PeakCounts,
}

/// Samples of the runs so far.
#[derive(Default)]
struct PerfSink {
    closes: u64,
    errors: u64,
    loads: u64,
    step_us: Vec<u64>,
    load_us: Vec<u64>,
    peak: PeakCounts,
}

impl MapCloseSink for PerfSink {
    fn record_close(&mut self, line: &MapLine, stage_us: u64) -> Result<(), DumpError> {
        self.closes += 1;
        match line.error {
            Some(_) => self.errors += 1,
            None => self.step_us.push(stage_us),
        }
        Ok(())
    }

    fn record_group(
        &mut self,
        report: &GroupReport,
        load_us: Option<u64>,
    ) -> Result<(), DumpError> {
        if report.loaded {
            self.loads += 1;
        }
        self.load_us.extend(load_us);
        self.peak.update(report);
        Ok(())
    }
}

/// Runs the warm-up and measured runs of `command` (module docs).
pub fn execute_perf_step(command: &PerfStepCommand) -> Result<PerfReport, ReplayError> {
    match command.stage {
        PerfStage::Map => Ok(PerfReport::Step(Box::new(execute_perf_map(command)?))),
        PerfStage::Scenario => Ok(PerfReport::Step(Box::new(execute_perf_scenario(command)?))),
        PerfStage::Campaign => Ok(PerfReport::Campaign(Box::new(
            campaign_run::execute_perf_campaign(command)?,
        ))),
    }
}

pub fn read_profile() -> &'static str {
    if cfg!(debug_assertions) {
        "debug"
    } else {
        "release"
    }
}

/// Step timings of the scenario stage.
#[derive(Default)]
struct ScenarioPerfSink {
    steps: u64,
    errors: u64,
    step_us: Vec<u64>,
    load_us: Vec<u64>,
}

/// The plan and window of the scenario and campaign stages (module docs) and the ledger they
/// read through.
fn plan_scenario(
    command: &PerfStepCommand,
) -> Result<(RunPlan, RunWindow, HoldoutLedger), ReplayError> {
    let source = &command.source;
    let stfs = match command.stf {
        Tf::H1 => vec![Tf::H1, Tf::H4],
        _ => vec![Tf::H4],
    };
    let plan = RunPlan {
        venue: source.venue,
        stfs,
        tick: command.tick,
        trend_bars: SCENARIO_TREND_BARS,
        config_hash: compute_config_hash(command.tick, SCENARIO_TREND_BARS)?,
    };
    let grid = plan.stfs.first().copied().unwrap_or(Tf::H1);
    let (first, _) = compute_grid_closes(grid, source.from_us, source.to_us)?;
    let ledger = HoldoutLedger::load(&source.ledger)?;
    let history_start = read_history_start(&source.ledger, source.symbol, first)?;
    ledger.validate_read(source.symbol, history_start.0, source.to_us)?;
    let window = RunWindow {
        symbol: source.symbol,
        from_us: source.from_us,
        to_us: source.to_us,
        history_start,
    };
    Ok((plan, window, ledger))
}

impl ReplaySink for ScenarioPerfSink {
    fn write_package_decision(
        &mut self,
        _line: &crypto_scenario::book::PackageDecisionRecord,
    ) -> Result<(), DumpError> {
        // Explicitly discarded only by this performance sink, never the kernel evidence writer.
        Ok(())
    }
    fn write_package_review(
        &mut self,
        _line: &crypto_scenario::book::PackageReviewRecord,
    ) -> Result<(), DumpError> {
        // Explicitly discarded only by this performance sink, never the kernel evidence writer.
        Ok(())
    }
    fn write_revision(&mut self, _line: &RevisionLine) -> Result<(), DumpError> {
        Ok(())
    }

    fn write_funnel(&mut self, _line: &FunnelLine) -> Result<(), DumpError> {
        Ok(())
    }

    fn write_error(&mut self, _line: &ErrorLine) -> Result<(), DumpError> {
        self.errors += 1;
        Ok(())
    }

    fn record_step(&mut self, step_us: u64, load_us: Option<u64>) {
        self.steps += 1;
        self.step_us.push(step_us);
        self.load_us.extend(load_us);
    }
}

impl ReplaySinkWithOutcomes for ScenarioPerfSink {
    fn as_replay_sink(&mut self) -> &mut dyn ReplaySink {
        self
    }

    fn write_outcome(&mut self, _line: &OutcomeLine) -> Result<(), DumpError> {
        Ok(())
    }
}

/// The scenario stage (module docs): lanes 1H + 4H on the 1H grid for `--stf H1`, the 4H lane
/// alone for `--stf H4`; the history start of `replay` (`WARMUP_AFTER_LOCK`, then the read guard
/// over `[history start, --to)`); no BTC context (one symbol).
fn execute_perf_scenario(command: &PerfStepCommand) -> Result<PerfStepReport, ReplayError> {
    let source = &command.source;
    let (plan, window, ledger) = plan_scenario(command)?;
    let lake = LakeMonths::open(source, &ledger)?;
    let mut measured = ScenarioPerfSink::default();
    let mut run_ms = Vec::with_capacity(MEASURED_RUNS);
    for run in 0..WARM_UP_RUNS + MEASURED_RUNS {
        let started = Instant::now();
        let mut sink = ScenarioPerfSink::default();
        run_window(&plan, &window, &lake, &[], &mut sink)?;
        if run < WARM_UP_RUNS {
            continue;
        }
        run_ms.push(compute_elapsed_ms(started));
        measured.step_us.append(&mut sink.step_us);
        measured.load_us.append(&mut sink.load_us);
        (measured.steps, measured.errors) = (sink.steps, sink.errors);
    }
    Ok(PerfStepReport {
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
        closes_per_run: measured.steps,
        error_closes_per_run: measured.errors,
        loads_per_run: u64::try_from(measured.load_us.len() / MEASURED_RUNS).unwrap_or(0),
        step_us: Distribution::compute(measured.step_us),
        load_us: Distribution::compute(measured.load_us),
        run_ms: Distribution::compute(run_ms),
        peak: PeakCounts::default(),
    })
}

fn execute_perf_map(command: &PerfStepCommand) -> Result<PerfStepReport, DumpError> {
    let source = &command.source;
    let closes = compute_close_range(source, command.stf)?;
    let policy = MapPolicy::v3_initial();
    let settings = MapSettings {
        venue: source.venue,
        symbol: source.symbol,
        stf: command.stf,
        tick: command.tick,
        warm_up_months: compute_warm_up_months(&policy),
        policy: &policy,
        with_members: false,
        lsm_eps_k: LsmPolicy::v3_initial().eps_k,
    };
    let ledger = HoldoutLedger::load(&source.ledger)?;
    let lake = LakeMonths::open(source, &ledger)?;
    let mut measured = PerfSink::default();
    let mut run_ms = Vec::with_capacity(MEASURED_RUNS);
    for run in 0..WARM_UP_RUNS + MEASURED_RUNS {
        let started = Instant::now();
        let mut sink = PerfSink::default();
        compute_map_closes(&lake, &settings, closes, &mut sink)?;
        if run < WARM_UP_RUNS {
            continue;
        }
        run_ms.push(compute_elapsed_ms(started));
        measured.step_us.append(&mut sink.step_us);
        measured.load_us.append(&mut sink.load_us);
        measured.peak = sink.peak;
        (measured.closes, measured.errors, measured.loads) = (sink.closes, sink.errors, sink.loads);
    }
    Ok(PerfStepReport {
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
        closes_per_run: measured.closes,
        error_closes_per_run: measured.errors,
        loads_per_run: measured.loads,
        step_us: Distribution::compute(measured.step_us),
        load_us: Distribution::compute(measured.load_us),
        run_ms: Distribution::compute(run_ms),
        peak: measured.peak,
    })
}
