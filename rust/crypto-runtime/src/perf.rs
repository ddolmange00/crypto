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
//! Percentiles are nearest rank. The line records the build profile (`release` / `debug`): only a
//! release run is budget evidence (§5-10). Nothing is written except `--out` (the same line).
use std::time::Instant;

use crypto_domain::num::Px;
use crypto_domain::time::Tf;
use crypto_map::policy::MapPolicy;
use crypto_store::holdout::HoldoutLedger;
use crypto_store::lake::venue_name;
use serde::Serialize;

use crate::dump::map::{
    MapCloseSink, compute_close_range, compute_map_closes, compute_nearest_rank,
};
use crate::dump::map_close::{GroupReport, MapLine, MapSettings, compute_warm_up_months};
use crate::dump::{DumpError, DumpSource, LakeMonths, compute_elapsed_ms};

pub const PERF_STEP_SCHEMA: &str = "crypto.v3.perf_step.v1";

/// ARCHITECTURE §5-10 "워밍업 1 + 측정 5회".
pub const WARM_UP_RUNS: usize = 1;
pub const MEASURED_RUNS: usize = 5;

/// Kernel stage measured by `perf step` (later stages: scenario C50-12, campaign C60-10).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum PerfStage {
    Map,
}

/// Inputs of `perf step`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PerfStepCommand {
    pub source: DumpSource,
    pub stage: PerfStage,
    /// Card sTF: H1 or H4.
    pub stf: Tf,
    /// Period-level width floor (`map dump --tick`).
    pub tick: Px,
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
    fn compute(mut samples: Vec<u64>) -> Distribution {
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
pub fn execute_perf_step(command: &PerfStepCommand) -> Result<PerfStepReport, DumpError> {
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
        profile: if cfg!(debug_assertions) {
            "debug"
        } else {
            "release"
        },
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
