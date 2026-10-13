//! `crypto-runtime perf replay` (PLAN I32 C80-12; ARCHITECTURE §5-10 성능 예산 "재생 steps/s ·
//! RSS · write 바이트 · run 원장 commit p99"): warm-up 1 + measured 5 kernel replays of one window
//! (`replay::kernel_run::execute_kernel_run`), release profile only for the record. Per run: the
//! load time (lake read + history book + Tape), the kernel step latency per 1m barrier, the run
//! time and steps/s; the DecisionHash of every run is compared (a difference fails the report:
//! the replay is deterministic, T38).
//!
//! Measurement-only input: the run's Tape records the operator `KILL_CLEAR` fixture row at the
//! window start (`kernel_run` module docs) so the entry path is exercised; no real run does this
//! without the operator.
//!
//! Not measured here (reported as absent, not estimated): RSS (no process-memory reader without
//! a new dependency), ledger bytes and commit p99 (the replay keeps the chain in memory; the
//! ledger writer's own commit bound is C80-05's).
use std::time::Instant;

use serde::Serialize;

use super::{Distribution, MEASURED_RUNS, WARM_UP_RUNS, read_profile};
use crate::replay::ReplayError;
use crate::replay::kernel_run::{KernelRunSpec, execute_kernel_run};

pub const PERF_REPLAY_SCHEMA: &str = "crypto.v3.perf_replay.v1";

/// The `perf replay` line.
#[derive(Debug, Clone, Serialize)]
pub struct PerfReplayReport {
    pub schema: &'static str,
    pub profile: &'static str,
    pub name: String,
    pub from_us: i64,
    pub to_us: i64,
    pub warm_up_runs: usize,
    pub measured_runs: usize,
    pub steps_per_run: u64,
    pub transitions_per_run: u64,
    pub decision_hash: String,
    pub deterministic: bool,
    pub step_us: Distribution,
    pub load_ms: Distribution,
    pub run_ms: Distribution,
    /// `steps × 1000 / run_ms` of each measured run (integer steps per second).
    pub steps_per_s: Distribution,
    /// Stage split of the last measured run (`kernel::step_profile`).
    pub timing: Option<crate::replay::kernel_run::RunTiming>,
    pub rss: &'static str,
    pub ledger_commit: &'static str,
}

/// Warm-up 1 + measured 5 (module docs).
pub fn execute_perf_replay(spec: &KernelRunSpec) -> Result<PerfReplayReport, ReplayError> {
    let mut step_us = Vec::new();
    let (mut load_ms, mut run_ms, mut rate) = (Vec::new(), Vec::new(), Vec::new());
    let mut hashes = Vec::new();
    let mut shape = (0, 0);
    let mut timing = None;
    for run in 0..WARM_UP_RUNS + MEASURED_RUNS {
        let started = Instant::now();
        let outcome = execute_kernel_run(spec, None)?;
        let elapsed = u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX);
        hashes.push(outcome.decision_hash.clone());
        shape = (outcome.steps, outcome.transitions);
        if run < WARM_UP_RUNS {
            continue;
        }
        let stepping = elapsed.saturating_sub(outcome.load_ms).max(1);
        rate.push(outcome.steps * 1000 / stepping);
        load_ms.push(outcome.load_ms);
        run_ms.push(elapsed);
        step_us.extend(outcome.step_us);
        timing = Some(outcome.timing);
    }
    let deterministic = hashes.windows(2).all(|pair| pair[0] == pair[1]);
    Ok(PerfReplayReport {
        schema: PERF_REPLAY_SCHEMA,
        profile: read_profile(),
        name: spec.name.clone(),
        from_us: spec.from_us,
        to_us: spec.to_us,
        warm_up_runs: WARM_UP_RUNS,
        measured_runs: MEASURED_RUNS,
        steps_per_run: shape.0,
        transitions_per_run: shape.1,
        decision_hash: hashes.last().cloned().unwrap_or_default(),
        deterministic,
        step_us: Distribution::compute(step_us),
        load_ms: Distribution::compute(load_ms),
        run_ms: Distribution::compute(run_ms),
        steps_per_s: Distribution::compute(rate),
        timing,
        rss: "not measured (no process-memory reader without a new dependency)",
        ledger_commit: "not measured (replay chain in memory; ledger commit bound = C80-05)",
    })
}
