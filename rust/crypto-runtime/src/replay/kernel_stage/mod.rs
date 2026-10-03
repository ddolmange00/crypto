//! `crypto-runtime replay --stage kernel --run-manifest <m>` (PLAN I33 C90-02 "③ 카드 단독";
//! STRATEGY §10 EVID-00 ③ standalone · 튜닝 규약 "D-1식 일 로그수익 하한"; DESIGN_V2_REBUILD §15.4
//! 측정 사다리 갱신 — the KST calendar-day account path): one isolated full-kernel run per manifest
//! `(symbol, window)` — symbols = `[symbol]`, account init = `risk.shadow_equity_init` (10,000
//! USDT), the operator `KILL_CLEAR` fixture row at the window start (`kernel_run` module docs) —
//! over the same pre-registered manifest, window rule and `config_hash` as the scenario stage
//! (`manifest::load_manifest_for_stage` with stage `kernel`: FINAL_LOCK and unopened VALIDATION
//! windows are refused by the holdout evaluation guard, windows must lie in BURNED ∪ RESEARCH).
//!
//! Output ([`lines`]): per run a header, one account line per KST midnight (15:00:00Z) in
//! `[from, to]` including no-trade days, one line per closed campaign, summary and funnel; then
//! the next run. One completion seal follows all runs. The kernel is the one `kernel_run`
//! steps (`Kernel::step` over a lake Tape); this
//! module only builds the Tape, reads the state at midnights ([`account`]) and writes lines.
//!
//! Decisions (canon silent):
//! - **Streamed Tape** ([`TapeChunking::Monthly`]): the Tape of a multi-year window is built one
//!   UTC month at a time and stepped by one continuous kernel (state never resets at a chunk
//!   boundary); the identity needs the whole `tape_hash` before the first step, so the chunks are
//!   built twice — once hashed and dropped (`kernel_run::chain_tape_hash` from the zero seed gives
//!   the one-shot hash), once stepped — trading a second lake read for bounded memory.
//!   [`TapeChunking::Whole`] builds once and keeps it (the one-shot path of `kernel_run`).
//! - **Booked fill arm** = the kernel's trade-through arm (`crypto_shadow::arms` "보수 arm"; the
//!   queue arm needs BOOK · TRADE READY and the H1 tier has neither, `kernel::protection` module
//!   docs), recorded as [`FILL_ARM_BOOKED`]. The stage adds no arm selector.
//! - **No wall time in the file** (byte-identical output for one manifest and lake); elapsed
//!   times are the stdout report's.
use std::path::PathBuf;
use std::time::Instant;

use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_store::holdout::HoldoutLedger;
use crypto_store::lake::venue_name;

use super::ReplayError;
use super::kernel_identity::build_capability_mask;
use super::kernel_run::{
    KernelRunSpec, Tape, build_kernel_config_for_tape_hash, build_lake_tape, chain_tape_hash,
    load_run_sources, open_lakes,
};
use super::manifest::{RunWindow, ValidManifest, load_manifest_for_stage};
use crate::config::ablation::grid::build_grid_config;
use crate::config::check::compute_arm_config_hash;
use crate::dump::{JsonlWriter, LakeMonths, compute_elapsed_ms, split_months};
use crate::kernel::{FaultPlan, Kernel, KernelPolicies};

pub mod account;
pub mod lines;
mod reuse;

use account::{AccountPath, US_PER_MINUTE, format_utc_minute, is_kst_midnight};
use lines::{FUNNEL_SCHEMA, FunnelLine, RUN_SCHEMA, RunLine, SUMMARY_SCHEMA, SummaryLine};

/// The manifest `stage` this command runs.
pub const STAGE: &str = "kernel";
/// The fill arm the kernel books in replay (module docs).
pub const FILL_ARM_BOOKED: &str = "TRADE_THROUGH";

/// How the Tape of a window is materialized (module docs).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TapeChunking {
    Whole,
    Monthly,
}

impl TapeChunking {
    pub const fn name(self) -> &'static str {
        match self {
            TapeChunking::Whole => "WHOLE",
            TapeChunking::Monthly => "MONTHLY",
        }
    }

    /// `whole` or `monthly` (the CLI value).
    pub fn parse(text: &str) -> Option<TapeChunking> {
        match text {
            "whole" => Some(TapeChunking::Whole),
            "monthly" => Some(TapeChunking::Monthly),
            _ => None,
        }
    }
}

/// Inputs of `replay --stage kernel`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct KernelStageCommand {
    /// I47 optional record-only axes (default OFF).
    pub data_axes: super::context::data_axes::DataAxisSwitches,
    pub manifest: PathBuf,
    pub out: PathBuf,
    pub lake_root: PathBuf,
    pub ledger: PathBuf,
    pub mmr_table: PathBuf,
    pub strategies_root: PathBuf,
    pub registry_manifest: PathBuf,
    pub chunking: TapeChunking,
    /// R07-a grid row 1..=38 (`crate::config::ablation::grid`; PLAN C90-03 · T135): every run
    /// uses the row's policies and the header records the row and its config hash. `None` = the
    /// §12 baseline. A row outside the registry is refused before any read.
    pub grid: Option<u8>,
    /// Reuse an existing sealed artifact only after recomputing its complete run identities.
    pub resume: bool,
}

/// A resolved grid selection (module docs).
struct GridRun {
    row: u8,
    config_hash: Digest32,
    policies: KernelPolicies,
}

/// The registered row `grid`, or the T135 refusal; `None` = no grid selection.
fn resolve_grid(grid: Option<u8>) -> Result<Option<GridRun>, ReplayError> {
    let Some(row) = grid else {
        return Ok(None);
    };
    let config = build_grid_config(row).map_err(|error| ReplayError::Manifest {
        rule: "grid",
        detail: error.to_string(),
    })?;
    Ok(Some(GridRun {
        row,
        config_hash: compute_arm_config_hash(&config)?,
        policies: config.policies.into_kernel_policies(),
    }))
}

/// What one run did (its summary line and its wall time).
#[derive(Debug, Clone)]
pub struct RunReport {
    pub summary: SummaryLine,
    pub load_ms: u64,
    pub elapsed_ms: u64,
}

/// What the command did (the stdout lines).
#[derive(Debug, Clone)]
pub struct KernelStageReport {
    pub run_id: String,
    pub manifest_hash: String,
    pub config_hash: String,
    /// The grid row every run used (`KernelStageCommand::grid`).
    pub grid_row: Option<u8>,
    pub runs: Vec<RunReport>,
    pub elapsed_ms: u64,
    pub reused: bool,
}

fn refuse(detail: impl ToString) -> ReplayError {
    ReplayError::Campaign(detail.to_string())
}

/// Runs the manifest (module docs) and writes `command.out`.
pub fn execute_kernel_stage(
    command: &KernelStageCommand,
) -> Result<KernelStageReport, ReplayError> {
    execute_kernel_stage_observed(command, &mut |_| {})
}

/// [`execute_kernel_stage`] reporting every finished run to `observer` (progress lines).
pub fn execute_kernel_stage_observed(
    command: &KernelStageCommand,
    observer: &mut dyn FnMut(&RunReport),
) -> Result<KernelStageReport, ReplayError> {
    let started = Instant::now();
    let grid_row = resolve_grid(command.grid)?.map(|grid| grid.row);
    let ledger = HoldoutLedger::load(&command.ledger)?;
    let valid = load_manifest_for_stage(&command.manifest, &command.ledger, &ledger, STAGE)?;
    if command.out.try_exists().map_err(|source| ReplayError::Io {
        path: command.out.clone(),
        source,
    })? {
        if !command.resume {
            return Err(refuse(
                "output already exists; --resume verifies sealed identities, or use a new path",
            ));
        }
        return reuse::reuse_kernel_stage(command, &ledger, &valid, observer, started);
    }
    let mut writer = JsonlWriter::create_new(&command.out)?;
    let mut runs = Vec::new();
    for window in &valid.windows {
        let spec = build_run_spec(&valid, window, command)?;
        let report = execute_standalone_run(&spec, &ledger, &valid, window, command, &mut writer)?;
        observer(&report);
        runs.push(report);
    }
    writer.finish()?;
    reuse::seal_completed_output(&command.out, &valid.manifest_hash.to_hex())?;
    Ok(KernelStageReport {
        run_id: valid.manifest.run_id.clone(),
        manifest_hash: valid.manifest_hash.to_hex(),
        config_hash: valid.config_hash.to_hex(),
        grid_row,
        runs,
        elapsed_ms: compute_elapsed_ms(started),
        reused: false,
    })
}

/// The standalone kernel spec of one manifest window (module docs).
pub fn build_run_spec(
    valid: &ValidManifest,
    window: &RunWindow,
    command: &KernelStageCommand,
) -> Result<KernelRunSpec, ReplayError> {
    let mut policies =
        resolve_grid(command.grid)?.map_or_else(KernelPolicies::v3_initial, |grid| grid.policies);
    command.data_axes.apply(&mut policies.context);
    Ok(KernelRunSpec {
        name: build_run_name(&valid.manifest.run_id, window)?,
        venue: valid.venue,
        symbols: vec![window.symbol],
        from_us: window.from_us,
        to_us: window.to_us,
        stfs: valid.stfs.clone(),
        trend_bars: valid.manifest.trend_bars,
        tick: valid.tick,
        lake_root: command.lake_root.clone(),
        ledger: command.ledger.clone(),
        mmr_table: command.mmr_table.clone(),
        strategies_root: command.strategies_root.clone(),
        registry_manifest: command.registry_manifest.clone(),
        clear_at: Some(Ts(window.from_us)),
        policies,
        faults: FaultPlan::default(),
        injection: None,
    })
}

/// `<run_id>/<symbol>/<from>`.
pub fn build_run_name(run_id: &str, window: &RunWindow) -> Result<String, ReplayError> {
    Ok(format!(
        "{run_id}/{}/{}",
        window.symbol.code(),
        format_utc_minute(Ts(window.from_us))?
    ))
}

/// The Tape chunks `[t0, t1)` of `spec` under `chunking`.
pub fn build_chunks(
    spec: &KernelRunSpec,
    chunking: TapeChunking,
) -> Result<Vec<(i64, i64)>, ReplayError> {
    Ok(match chunking {
        TapeChunking::Whole => vec![(spec.from_us, spec.to_us)],
        TapeChunking::Monthly => split_months(spec.from_us, spec.to_us)?,
    })
}

/// The spec of one chunk: the window cut to `[t0, t1)`, the `KILL_CLEAR` row kept only in the
/// chunk holding the boundary that records it in the whole-window Tape (`build_lake_tape`: the
/// first boundary at or after `clear_at`, never before the first boundary).
fn build_chunk_spec(spec: &KernelRunSpec, (t0, t1): (i64, i64)) -> KernelRunSpec {
    let clear_at = spec.clear_at.filter(|clear| {
        let delta = (clear.0 - spec.from_us).max(0);
        let offset = ((delta + US_PER_MINUTE - 1) / US_PER_MINUTE).max(1);
        let boundary = spec.from_us + offset * US_PER_MINUTE;
        t0 < boundary && boundary <= t1
    });
    KernelRunSpec {
        from_us: t0,
        to_us: t1,
        clear_at,
        ..spec.clone()
    }
}

fn build_chunk_tape(
    spec: &KernelRunSpec,
    lakes: &std::collections::BTreeMap<Symbol, LakeMonths<'_>>,
    chunk: (i64, i64),
) -> Result<Tape, ReplayError> {
    build_lake_tape(&build_chunk_spec(spec, chunk), lakes)
}

/// The whole window's `tape_hash` and step count, chunk by chunk (module docs); `cached` holds
/// the Tape when there is one chunk (nothing to rebuild).
struct RunIdentity {
    tape_hash: Digest32,
    steps: u64,
    cached: Option<Tape>,
}

fn derive_identity(
    spec: &KernelRunSpec,
    lakes: &std::collections::BTreeMap<Symbol, LakeMonths<'_>>,
    chunks: &[(i64, i64)],
) -> Result<RunIdentity, ReplayError> {
    let mut tape_hash = Digest32([0u8; 32]);
    let mut steps = 0u64;
    let mut cached = None;
    for chunk in chunks {
        let tape = build_chunk_tape(spec, lakes, *chunk)?;
        tape_hash = chain_tape_hash(tape_hash, &tape.steps)?;
        steps += tape.steps.len() as u64;
        cached = (chunks.len() == 1).then_some(tape);
    }
    Ok(RunIdentity {
        tape_hash,
        steps,
        cached,
    })
}

/// One isolated run of `spec` (module docs): header, day and campaign lines, summary.
pub fn execute_standalone_run(
    spec: &KernelRunSpec,
    ledger: &HoldoutLedger,
    valid: &ValidManifest,
    window: &RunWindow,
    command: &KernelStageCommand,
    writer: &mut JsonlWriter,
) -> Result<RunReport, ReplayError> {
    let started = Instant::now();
    let captured = super::kernel_input_identity::build_source_hashes(spec)?;
    let lakes = open_lakes(spec, ledger)?;
    let sources = load_run_sources(spec, ledger, &lakes)?;
    let chunks = build_chunks(spec, command.chunking)?;
    let identity = derive_identity(spec, &lakes, &chunks)?;
    let (config, fingerprint) = build_kernel_config_for_tape_hash(spec, identity.tape_hash)?;
    super::kernel_input_identity::validate_source_hashes(&fingerprint, &captured)?;
    let load_ms = compute_elapsed_ms(started);
    let mut kernel = Kernel::create(&config, sources.build_sources()?, None).map_err(refuse)?;
    let symbol = window.symbol;
    let mut account = AccountPath::new(
        symbol,
        spec.name.clone(),
        spec.policies.risk.shadow_equity_init,
    );
    let header = RunHeaderFacts {
        valid,
        window,
        command,
        config: &config,
        fingerprint: &fingerprint,
        identity: &identity,
        chunks: chunks.len() as u64,
    };
    writer.write_line(&build_run_header(spec, &header)?)?;
    let steps = step_chunks(
        &mut kernel,
        spec,
        &lakes,
        &chunks,
        identity.cached,
        &mut account,
        writer,
    )?;
    let (_, current) = build_kernel_config_for_tape_hash(spec, identity.tape_hash)?;
    if current != fingerprint {
        return Err(refuse(
            "replay inputs changed during the run; output remains incomplete",
        ));
    }
    let summary = build_summary(&kernel, spec, &account, config.run_key.0.to_hex(), steps)?;
    writer.write_line(&summary)?;
    writer.write_line(&FunnelLine {
        schema: FUNNEL_SCHEMA,
        run_name: spec.name.clone(),
        symbol: summary.symbol.clone(),
        funnel: kernel.funnel().build_report(None),
    })?;
    Ok(RunReport {
        summary,
        load_ms,
        elapsed_ms: compute_elapsed_ms(started),
    })
}

/// What the run header reads beside the spec.
struct RunHeaderFacts<'f> {
    valid: &'f ValidManifest,
    window: &'f RunWindow,
    command: &'f KernelStageCommand,
    config: &'f crate::kernel::KernelConfig,
    fingerprint: &'f crypto_domain::fingerprint::SemanticFingerprint,
    identity: &'f RunIdentity,
    chunks: u64,
}

fn build_run_header(
    spec: &KernelRunSpec,
    facts: &RunHeaderFacts<'_>,
) -> Result<RunLine, ReplayError> {
    let grid = resolve_grid(facts.command.grid)?;
    Ok(RunLine {
        schema: RUN_SCHEMA,
        run_id: facts.valid.manifest.run_id.clone(),
        run_name: spec.name.clone(),
        venue: venue_name(spec.venue),
        symbol: facts.window.symbol.code().to_string(),
        from_us: spec.from_us,
        to_us: spec.to_us,
        history_start_us: facts.window.history_start.0,
        stfs: spec.stfs.iter().map(|tf| format!("{tf:?}")).collect(),
        trend_bars: spec.trend_bars,
        arm: FILL_ARM_BOOKED,
        equity_init_e16: spec.policies.risk.shadow_equity_init.0.to_string(),
        run_key: facts.config.run_key.0.to_hex(),
        fingerprint_digest: facts.fingerprint.digest()?.to_hex(),
        tape_hash: facts.identity.tape_hash.to_hex(),
        package_set_hash: facts.fingerprint.recipe_set_hash.to_hex(),
        config_hash: facts.config.config_hash.to_hex(),
        grid_row: grid.as_ref().map(|grid| grid.row),
        grid_config_hash: grid.as_ref().map(|grid| grid.config_hash.to_hex()),
        engine_version: facts.fingerprint.engine_version.clone(),
        capability_mask_hash: facts.fingerprint.capability_mask_hash.to_hex(),
        capability_mask: build_capability_mask(spec),
        tape_chunking: facts.command.chunking.name(),
        chunks: facts.chunks,
        steps: facts.identity.steps,
    })
}

/// Steps every chunk through `kernel` in order (one continuous state), writing the campaign lines
/// as they close and the account at every KST midnight; returns the steps applied.
fn step_chunks(
    kernel: &mut Kernel<'_>,
    spec: &KernelRunSpec,
    lakes: &std::collections::BTreeMap<Symbol, LakeMonths<'_>>,
    chunks: &[(i64, i64)],
    cached: Option<Tape>,
    account: &mut AccountPath,
    writer: &mut JsonlWriter,
) -> Result<u64, ReplayError> {
    let mut cached = cached;
    let mut steps_done = 0u64;
    let start = Ts(spec.from_us);
    if is_kst_midnight(start) {
        writer.write_line(&account.build_day_line(kernel.state(), start, 0)?)?;
    }
    for chunk in chunks {
        let tape = match cached.take() {
            Some(tape) => tape,
            None => build_chunk_tape(spec, lakes, *chunk)?,
        };
        for step in &tape.steps {
            let chained = kernel.step(&step.batch, &step.payloads).map_err(refuse)?;
            steps_done += 1;
            for line in account.record_step(step, &chained, kernel.state())? {
                writer.write_line(&line)?;
            }
            let at = step.batch.decision_at;
            if is_kst_midnight(at) {
                writer.write_line(&account.build_day_line(kernel.state(), at, steps_done)?)?;
            }
        }
    }
    Ok(steps_done)
}

fn build_summary(
    kernel: &Kernel<'_>,
    spec: &KernelRunSpec,
    account: &AccountPath,
    run_key: String,
    steps: u64,
) -> Result<SummaryLine, ReplayError> {
    let symbol = spec.symbols.first().copied().unwrap_or(Symbol::BTC);
    let end = account.read_final(kernel.state())?;
    Ok(SummaryLine {
        schema: SUMMARY_SCHEMA,
        run_name: spec.name.clone(),
        symbol: symbol.code().to_string(),
        run_key,
        decision_hash: kernel.chain().head().to_hex(),
        transitions: kernel.chain().count(),
        steps,
        days: account.days,
        campaigns_closed: account.campaigns_closed,
        campaigns_filled: account.campaigns_filled,
        fills: account.fills,
        pyramids_posted: account.pyramids_posted,
        pyramids_filled: account.pyramids_filled,
        fees_e16: end.fees.0.to_string(),
        funding_e16: end.funding.0.to_string(),
        funding_settlements: end.funding_settlements,
        funding_fallback_settlements: end.funding_fallback_settlements,
        turnover_notional_e16: account.turnover.0.to_string(),
        final_equity_e16: end.equity.map(|m| m.0.to_string()),
        bankrupt: account.bankrupt || end.equity.is_some_and(|m| m.0 <= 0),
        quarantined: kernel
            .quarantined()
            .into_iter()
            .map(|s| s.code().to_string())
            .collect(),
    })
}

/// `replay stage=kernel run_id=<id> grid=<row|NONE> runs=<n> days=<n> campaigns=<n> fills=<n>
/// bankrupt=<n> elapsed_ms=<n> manifest_hash=<h> config_hash=<h>`.
pub fn build_kernel_stage_line(report: &KernelStageReport) -> String {
    let sum =
        |field: fn(&SummaryLine) -> u64| report.runs.iter().map(|r| field(&r.summary)).sum::<u64>();
    format!(
        "replay stage=kernel run_id={} grid={} runs={} days={} campaigns={} fills={} bankrupt={} elapsed_ms={} manifest_hash={} config_hash={}",
        report.run_id,
        report
            .grid_row
            .map_or_else(|| "NONE".to_string(), |row| row.to_string()),
        report.runs.len(),
        sum(|s| s.days),
        sum(|s| s.campaigns_filled),
        sum(|s| s.fills),
        report.runs.iter().filter(|r| r.summary.bankrupt).count(),
        report.elapsed_ms,
        report.manifest_hash,
        report.config_hash,
    )
}

/// `replay stage=kernel run=<name> steps=<n> transitions=<n> days=<n> campaigns=<n> fills=<n>
/// pyramids=<posted>/<filled> final_equity_e16=<v> funding_e16=<v> funding_fallback=<n>
/// decision_hash=<h> load_ms=<n> elapsed_ms=<n>` (one per finished run).
pub fn build_run_line(report: &RunReport) -> String {
    let s = &report.summary;
    format!(
        "replay stage=kernel run={} steps={} transitions={} days={} campaigns={} fills={} pyramids={}/{} final_equity_e16={} funding_e16={} funding_fallback={} decision_hash={} load_ms={} elapsed_ms={}",
        s.run_name,
        s.steps,
        s.transitions,
        s.days,
        s.campaigns_filled,
        s.fills,
        s.pyramids_posted,
        s.pyramids_filled,
        s.final_equity_e16.as_deref().unwrap_or("null"),
        s.funding_e16,
        s.funding_fallback_settlements,
        s.decision_hash,
        report.load_ms,
        report.elapsed_ms,
    )
}
