//! `crypto-runtime replay --stage scenario --run-manifest <m>` (PLAN I26 C50-14 조기 경제성, C50-11
//! FX-0918-A card table; STRATEGY §5 SC-CORE): map replay + the level state machine (as `lsm dump`)
//! and the ScenarioBook per sTF close, for each manifest symbol × window × {1H, 4H}, over the lake,
//! with the campaign layer empty (no `CampaignView`, no fills, no recipes); the macro calendar and
//! regime of the lake's `macro/` artifacts are read as the kernel reads them (PLAN I38-c).
//!
//! The manifest ([`manifest`]) is registered before the run and checked by it: windows inside
//! BURNED only, a FINAL_LOCK window refused by the holdout read guard (T27′ · T134), `config_hash`
//! equal to the policy set's. Symbols run in rank order (BTC first) so the alts' BTC context
//! (STATE-04) reads BTC's LSM states PIT ([`driver`] module docs). Each window has one fixed
//! history start and one producer replay (the LSM keys, `dump::lsm` module docs).
//!
//! Output ([`lines`]): every revision, every funnel why-not record, every close or step that could
//! not run (error lines, never a silent skip), one outcome per card ([`outcome`]: T1_near vs E vs
//! TIMEOUT on confirmed 1m bars after TRIGGERED), the summary last. No wall time in the file: the
//! same manifest over the same lake gives identical bytes. Exit 0 = no error line, 1 = error lines
//! (e.g. NOT_READY closes of the warm-up), 2 = refused (manifest, ledger, lake).
use std::path::PathBuf;
use std::time::Instant;

use crypto_domain::ids::Digest32;
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::alignment::BtcZoneState;
use crypto_map::policy::{LsmPolicy, MapPolicy, TrendPolicy};
use crypto_scenario::cards::policy::ScenarioPolicy;
use crypto_store::holdout::{HoldoutError, HoldoutLedger};
use crypto_store::lake::venue_name;

use crate::dump::lsm::{LakeMinutes, load_history_book};
use crate::dump::map_close::compute_m15_history_start;
use crate::dump::{DumpError, DumpSource, JsonlWriter, LakeMonths, compute_elapsed_ms};

pub mod context;
pub mod driver;
pub mod inputs;
pub mod kernel_identity;
pub mod kernel_input_identity;
pub mod kernel_run;
pub mod kernel_stage;
pub mod lines;
pub mod manifest;
pub mod market_input;
pub mod outcome;

use context::{ContextSeries, ContextSwitches};
use driver::{ReplaySettings, ReplaySink, ScenarioDriver};
use lines::{ErrorLine, FunnelLine, RevisionLine, SUMMARY_SCHEMA, SummaryLine, WindowCounts};
use manifest::{RunWindow, ValidManifest, load_manifest};

/// Why the replay was refused or failed (exit 2).
#[derive(Debug, thiserror::Error)]
pub enum ReplayError {
    #[error("run manifest {rule}: {detail}")]
    Manifest { rule: &'static str, detail: String },
    /// `perf step --stage campaign`: the campaign path of a close failed (a kernel error).
    #[error("campaign stage: {0}")]
    Campaign(String),
    #[error(transparent)]
    Holdout(#[from] HoldoutError),
    #[error(transparent)]
    Dump(#[from] DumpError),
    #[error(transparent)]
    Contract(#[from] crypto_domain::error::ContractError),
    #[error(transparent)]
    Time(#[from] crypto_domain::time::TimeError),
    #[error(transparent)]
    Member(#[from] crypto_map::members::MemberError),
    #[error("io at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: std::io::Error,
    },
    #[error("json: {0}")]
    Json(#[from] serde_json::Error),
}

/// Inputs of `replay --stage scenario`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ScenarioReplayCommand {
    pub manifest: PathBuf,
    pub out: PathBuf,
    pub lake_root: PathBuf,
    pub ledger: PathBuf,
}

/// What the run did (the stdout line).
#[derive(Debug, Clone)]
pub struct ReplayReport {
    pub summary: SummaryLine,
    pub error_lines: u64,
    pub elapsed_ms: u64,
}

/// The JSONL file as the sink.
struct FileSink {
    writer: JsonlWriter,
    errors: u64,
}

impl ReplaySink for FileSink {
    fn write_package_decision(
        &mut self,
        line: &crypto_scenario::book::PackageDecisionRecord,
    ) -> Result<(), DumpError> {
        self.writer.write_line(line)
    }
    fn write_package_review(
        &mut self,
        line: &crypto_scenario::book::PackageReviewRecord,
    ) -> Result<(), DumpError> {
        self.writer.write_line(line)
    }
    fn write_revision(&mut self, line: &RevisionLine) -> Result<(), DumpError> {
        self.writer.write_line(line)
    }

    fn write_funnel(&mut self, line: &FunnelLine) -> Result<(), DumpError> {
        self.writer.write_line(line)
    }

    fn write_error(&mut self, line: &ErrorLine) -> Result<(), DumpError> {
        self.errors += 1;
        self.writer.write_line(line)
    }

    fn record_step(&mut self, _step_us: u64, _load_us: Option<u64>) {}
}

/// Runs the manifest (module docs) and writes `command.out` (summary last).
pub fn execute_scenario_replay(
    command: &ScenarioReplayCommand,
) -> Result<ReplayReport, ReplayError> {
    let started = Instant::now();
    let ledger = HoldoutLedger::load(&command.ledger)?;
    let valid = load_manifest(&command.manifest, &command.ledger, &ledger)?;
    let mut sink = FileSink {
        writer: JsonlWriter::create(&command.out)?,
        errors: 0,
    };
    let plan = valid.plan();
    let mut btc_states: Vec<BtcZoneState> = Vec::new();
    let mut windows = Vec::new();
    for window in &valid.windows {
        let source = build_source(&valid, window, command);
        let lake = LakeMonths::open(&source, &ledger)?;
        let (counts, states) = run_window(&plan, window, &lake, &btc_states, &mut sink)?;
        if window.symbol == Symbol::BTC {
            btc_states.extend(states);
            btc_states.sort_by_key(|state| state.available_at);
        }
        windows.push(counts);
    }
    let summary = SummaryLine {
        schema: SUMMARY_SCHEMA,
        run_id: valid.manifest.run_id.clone(),
        manifest_hash: valid.manifest_hash.to_hex(),
        config_hash: valid.config_hash.to_hex(),
        venue: venue_name(valid.venue),
        stfs: valid.stfs.clone(),
        trend_bars: valid.manifest.trend_bars,
        windows,
    };
    sink.writer.write_line(&summary)?;
    sink.writer.finish()?;
    Ok(ReplayReport {
        summary,
        error_lines: sink.errors,
        elapsed_ms: compute_elapsed_ms(started),
    })
}

fn build_source(
    valid: &ValidManifest,
    window: &RunWindow,
    command: &ScenarioReplayCommand,
) -> DumpSource {
    DumpSource {
        venue: valid.venue,
        symbol: window.symbol,
        lake_root: command.lake_root.clone(),
        ledger: command.ledger.clone(),
        from_us: window.from_us,
        to_us: window.to_us,
    }
}

/// The grid closes of `[from, to)`: `(first, last)`.
pub fn compute_grid_closes(grid: Tf, from_us: i64, to_us: i64) -> Result<(Ts, Ts), DumpError> {
    let first = grid.bar_close(grid.bar_open(Ts(from_us - 1))?)?;
    let last = grid.bar_open(Ts(to_us - 1))?;
    Ok((first, last))
}

/// What every window of a run shares.
#[derive(Debug, Clone)]
pub struct RunPlan {
    pub venue: Venue,
    /// Ascending; the first is the step grid.
    pub stfs: Vec<Tf>,
    pub tick: Px,
    pub trend_bars: u32,
    pub config_hash: Digest32,
}

impl ValidManifest {
    pub fn plan(&self) -> RunPlan {
        RunPlan {
            venue: self.venue,
            stfs: self.stfs.clone(),
            tick: self.tick,
            trend_bars: self.manifest.trend_bars,
            config_hash: self.config_hash,
        }
    }
}

/// The kernel policies a replay reads (the §12 initial values, or an ablation arm's).
#[derive(Debug, Clone, Copy)]
pub struct ReplayPolicies {
    pub map: MapPolicy,
    pub lsm: LsmPolicy,
    pub trend: TrendPolicy,
    pub scenario: ScenarioPolicy,
    /// Context layer switches (`context`, PLAN I38-a).
    pub context: ContextSwitches,
}

impl ReplayPolicies {
    pub const fn v3_initial() -> Self {
        Self {
            map: MapPolicy::v3_initial(),
            lsm: LsmPolicy::v3_initial(),
            trend: TrendPolicy::v3_initial(),
            scenario: ScenarioPolicy::v3_initial(),
            context: ContextSwitches::V3_INITIAL,
        }
    }
}

/// One symbol window: history book, driver over the grid closes, outcome lines.
pub fn run_window(
    plan: &RunPlan,
    window: &RunWindow,
    lake: &LakeMonths<'_>,
    btc_states: &[BtcZoneState],
    sink: &mut dyn ReplaySinkWithOutcomes,
) -> Result<(WindowCounts, Vec<BtcZoneState>), ReplayError> {
    let policies = ReplayPolicies::v3_initial();
    run_window_with(plan, window, lake, btc_states, sink, &policies)
}

/// [`run_window`] with the kernel policies of `policies`.
pub fn run_window_with(
    plan: &RunPlan,
    window: &RunWindow,
    lake: &LakeMonths<'_>,
    btc_states: &[BtcZoneState],
    sink: &mut dyn ReplaySinkWithOutcomes,
    policies: &ReplayPolicies,
) -> Result<(WindowCounts, Vec<BtcZoneState>), ReplayError> {
    let ReplayPolicies {
        map,
        lsm,
        trend,
        scenario,
        context: switches,
    } = *policies;
    let grid = plan.stfs.first().copied().unwrap_or(Tf::H1);
    let closes = compute_grid_closes(grid, window.from_us, window.to_us)?;
    let source = DumpSource {
        venue: plan.venue,
        symbol: window.symbol,
        lake_root: PathBuf::new(),
        ledger: PathBuf::new(),
        from_us: window.from_us,
        to_us: window.to_us,
    };
    let m15_from = compute_m15_history_start(
        &plan.stfs,
        &map,
        closes.0,
        usize::try_from(plan.trend_bars).unwrap_or(usize::MAX),
    )?;
    let book = load_history_book(lake, &source, (window.history_start, closes.1), m15_from)?;
    let context = load_window_context(lake, window, switches)?;
    let macro_ctx =
        context::MacroContext::load(lake.lake_root(), switches, (window.from_us, window.to_us))?;
    let text_ctx = context::TextContext::load(
        &context::text_ctx::outbox_dir(lake.lake_root()),
        switches,
        window.to_us,
    )?;
    let options_ctx = context::OptionsContext::load(lake.lake_root(), switches, window.to_us)?;
    let cross_venue_ctx =
        context::CrossVenueContext::load(lake.lake_root(), switches, window.to_us)?;
    let settings = ReplaySettings {
        venue: plan.venue,
        symbol: window.symbol,
        tick: plan.tick,
        map: &map,
        lsm: &lsm,
        trend: &trend,
        scenario: &scenario,
        stfs: &plan.stfs,
        history_start: window.history_start,
        trend_bars: usize::try_from(plan.trend_bars).unwrap_or(usize::MAX),
        config_hash: plan.config_hash,
        context: &context,
        switches,
        macro_ctx: &macro_ctx,
        text_ctx: &text_ctx,
        options_ctx: &options_ctx,
        cross_venue_ctx: &cross_venue_ctx,
    };
    let mut driver = ScenarioDriver::create(&book, settings, closes.1, btc_states)?;
    let mut minutes = LakeMinutes::new(lake, &source);
    driver.run(closes, &mut minutes, sink.as_replay_sink())?;
    let (outcomes, mut counts, states) = driver.finish();
    for line in &outcomes {
        sink.write_outcome(line)?;
    }
    counts.symbol = window.symbol.code().to_string();
    counts.from_us = window.from_us;
    counts.to_us = window.to_us;
    counts.history_start_us = window.history_start.0;
    Ok((counts, states))
}

/// The context rows of a window (warm-up included, never before the history start); none when
/// every switch is off.
pub fn load_window_context(
    lake: &LakeMonths<'_>,
    window: &RunWindow,
    switches: ContextSwitches,
) -> Result<ContextSeries, ReplayError> {
    if !switches.is_any_on() {
        return Ok(ContextSeries::empty());
    }
    let warmup = context::ContextPolicy::INITIAL.warmup;
    let t0 = (window.from_us - warmup.0).max(window.history_start.0);
    let mut series = ContextSeries::load(lake, t0, window.to_us)?;
    if switches.liquidation {
        series.liquidation = Some(context::load_liq_series(
            lake,
            window.from_us,
            window.to_us,
            window.history_start.0,
        )?);
    }
    Ok(series)
}

/// A replay sink that also receives the outcome lines.
pub trait ReplaySinkWithOutcomes {
    fn as_replay_sink(&mut self) -> &mut dyn ReplaySink;
    fn write_outcome(&mut self, line: &outcome::OutcomeLine) -> Result<(), DumpError>;
}

impl ReplaySinkWithOutcomes for FileSink {
    fn as_replay_sink(&mut self) -> &mut dyn ReplaySink {
        self
    }

    fn write_outcome(&mut self, line: &outcome::OutcomeLine) -> Result<(), DumpError> {
        self.writer.write_line(line)
    }
}

/// `replay stage=scenario run_id=<id> windows=<n> cards=<n> triggered=<n> t1=<n> e=<n>
/// timeout=<n> open=<n> error_lines=<n> elapsed_ms=<n> manifest_hash=<h> config_hash=<h>`.
pub fn build_replay_line(report: &ReplayReport) -> String {
    let windows = &report.summary.windows;
    let sum = |field: fn(&WindowCounts) -> u64| windows.iter().map(field).sum::<u64>();
    format!(
        "replay stage=scenario run_id={} windows={} cards={} triggered={} t1={} e={} timeout={} open={} error_lines={} elapsed_ms={} manifest_hash={} config_hash={}",
        report.summary.run_id,
        windows.len(),
        sum(|c| c.cards),
        sum(|c| c.triggered),
        sum(|c| c.t1),
        sum(|c| c.e),
        sum(|c| c.timeout),
        sum(|c| c.open),
        report.error_lines,
        report.elapsed_ms,
        report.summary.manifest_hash,
        report.summary.config_hash,
    )
}
