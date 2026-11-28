//! Evidence and measurement commands of the `crypto-runtime` binary: `bars dump`, `map dump`,
//! `lsm dump`, `perf step`, `replay`, `ablation check` (argument parsing and the output line only;
//! the work is in `crypto_runtime::dump`, `crypto_runtime::perf`, `crypto_runtime::replay`,
//! `crypto_runtime::config::check`).
use std::path::PathBuf;
use std::process::ExitCode;

use anyhow::Context;
use clap::{Args, Subcommand};
use crypto_data::bars::DERIVED_TFS;
use crypto_domain::num::{Dur, Px, Ts};
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind;
use crypto_runtime::config::check::{AblationCheckCommand, execute_ablation_check};
use crypto_runtime::dump::bars::{BarsDumpCommand, build_bars_dump_line, execute_bars_dump};
use crypto_runtime::dump::liqmap::{
    LiqMapDumpCommand, build_liqmap_dump_line, execute_liqmap_dump,
};
use crypto_runtime::dump::lsm::{LsmDumpCommand, build_lsm_dump_line, execute_lsm_dump};
use crypto_runtime::dump::map::{MapDumpCommand, build_map_dump_line, execute_map_dump};
use crypto_runtime::dump::{
    DumpError, DumpSource, parse_minute_instant, parse_symbol_arg, parse_tf_arg, parse_tick_arg,
    parse_venue_arg,
};
use crypto_runtime::perf::{PerfStage, PerfStepCommand, execute_perf_step};
use crypto_runtime::replay::kernel_stage::{
    KernelStageCommand, TapeChunking, build_kernel_stage_line, build_run_line,
    execute_kernel_stage_observed,
};
use crypto_runtime::replay::{ScenarioReplayCommand, build_replay_line, execute_scenario_replay};

use super::exit_code_for;

#[path = "evidence/package_trace.rs"]
mod package_trace;
use package_trace::PackageTrace;

#[derive(Debug, Args)]
pub(super) struct ReplayArgs {
    /// Stage: scenario (map + LSM + ScenarioBook), or kernel (the full kernel, one isolated
    /// $10k run per manifest symbol × window — the ladder ③ standalone account path,
    /// `crypto_runtime::replay::kernel_stage`).
    #[arg(long, value_parser = ["scenario", "kernel"])]
    stage: String,
    /// Run manifest (JSON, `crypto_runtime::replay::manifest`; its `stage` must match).
    #[arg(long)]
    run_manifest: PathBuf,
    /// JSONL output file. Kernel stage refuses to replace existing research evidence.
    #[arg(long)]
    out: PathBuf,
    #[arg(long, default_value = "data/lake")]
    lake_root: PathBuf,
    #[arg(long, default_value = "config/v3/holdout_ledger.jsonl")]
    ledger: PathBuf,
    /// Kernel stage: MMR model (`crypto_campaign::feasibility::parse_mmr_table`).
    #[arg(long, default_value = "config/v3/mmr_table.v1.toml")]
    mmr_table: PathBuf,
    /// Kernel stage: strategies root holding the recipe packages.
    #[arg(long, default_value = "strategies")]
    strategies: PathBuf,
    /// Explicit full-package registry setup, required for every kernel run.
    #[arg(long, default_value = "config/v3/strategy_registry.v1.toml")]
    registry_manifest: PathBuf,
    /// Kernel stage: Tape materialization — monthly (streamed, bounded memory; default) or whole
    /// (one Tape in memory, the one-shot path). Same output either way.
    #[arg(long, default_value = "monthly", value_parser = ["monthly", "whole"])]
    tape_chunking: String,
    /// Kernel stage: R07-a pre-registered grid row 1..=38 (`crypto_runtime::config::ablation::grid`,
    /// STRATEGY §12 PARAM-00); any other row is refused before any read (T135). Omitted = the §12
    /// baseline policies.
    #[arg(long)]
    grid: Option<u8>,
    /// Kernel stage: reuse a completed sealed output only when current run identities match.
    #[arg(long)]
    resume: bool,
    #[command(flatten)]
    data_axes: DataAxisArgs,
}

/// I47 record-only replay inputs. These flags never enable gates, sizing or exits.
#[derive(Debug, Default, Args)]
pub(super) struct DataAxisArgs {
    /// Kernel replay: daily contrarian Fear & Greed evidence (I47 A8).
    #[arg(long)]
    sentiment_context: bool,
    /// Kernel replay: 30-day stablecoin supply change evidence (I47 A5).
    #[arg(long)]
    liquidity_context: bool,
    /// Kernel replay: CFTC BTC/ETH positioning evidence (I47 A7).
    #[arg(long)]
    cot_context: bool,
    /// Kernel replay: OI-weighted settled funding evidence (I47 B1/B2, RF4 family).
    #[arg(long)]
    oi_aggregate_context: bool,
}
impl DataAxisArgs {
    fn switches(&self) -> crypto_runtime::replay::context::data_axes::DataAxisSwitches {
        crypto_runtime::replay::context::data_axes::DataAxisSwitches {
            sentiment: self.sentiment_context,
            liquidity: self.liquidity_context,
            cot: self.cot_context,
            oi_aggregate: self.oi_aggregate_context,
        }
    }
}

#[derive(Debug, Subcommand)]
pub(super) enum LsmCommand {
    /// LevelEvent lines, one close line per sTF close in [--from, --to) and a summary (JSONL).
    Dump(LsmDumpArgs),
}

#[derive(Debug, Args)]
pub(super) struct LsmDumpArgs {
    #[command(flatten)]
    source: DumpSourceArgs,
    /// Card sTF: M15, H1 or H4.
    #[arg(long)]
    stf: String,
    /// Instrument tick (as `map dump --tick`).
    #[arg(long)]
    tick: Option<String>,
    /// Fixed history start of the one producer replay (default: the MO1 open 36 months before the
    /// month of the first close).
    #[arg(long)]
    history_from: Option<String>,
}

#[derive(Debug, Subcommand)]
pub(super) enum AblationCommand {
    /// Baseline + every arm file over the pre-registered window: one JSON line per run, summary
    /// last (`crypto_runtime::config::check`). Exit 1 when an arm FAILs.
    Check(AblationCheckArgs),
}

#[derive(Debug, Args)]
pub(super) struct AblationCheckArgs {
    /// Pre-registered window set: C70_10 = `registry::C70_10_WINDOW` for every arm and
    /// `registry::C70_10_RANGE_WINDOW` for the RANGE-axis arms (`crypto_runtime::config::check`).
    #[arg(long, value_parser = ["C70_10"])]
    window: String,
    #[arg(long, default_value = "config/v3/ablation")]
    arms_dir: PathBuf,
    #[arg(long, default_value = "data/lake")]
    lake_root: PathBuf,
    #[arg(long, default_value = "config/v3/holdout_ledger.jsonl")]
    ledger: PathBuf,
    #[arg(long, default_value = "config/v3/mmr_table.v1.toml")]
    mmr_table: PathBuf,
    /// Also write the lines to this file.
    #[arg(long)]
    out: Option<PathBuf>,
}

#[derive(Debug, Subcommand)]
pub(super) enum PerfCommand {
    /// Warm-up 1 + measured 5 runs of one stage over [--from, --to): one JSON line.
    Step(PerfStepArgs),
    /// Warm-up 1 + measured 5 kernel replays of one window (`--single`: one run, its outcome).
    Replay(PerfReplayArgs),
}

#[derive(Debug, Args)]
pub(super) struct PerfReplayArgs {
    #[arg(long)]
    venue: String,
    /// Comma-separated symbols (BTC,ETH,…), stepped in symbol rank.
    #[arg(long)]
    symbols: String,
    #[arg(long)]
    from: String,
    #[arg(long)]
    to: String,
    #[arg(long, default_value = "data/lake")]
    lake_root: PathBuf,
    #[arg(long, default_value = "config/v3/holdout_ledger.jsonl")]
    ledger: PathBuf,
    #[arg(long, default_value = "config/v3/mmr_table.v1.toml")]
    mmr_table: PathBuf,
    #[arg(long, default_value = "strategies")]
    strategies: PathBuf,
    /// Explicit full-package registry setup, required for every kernel run.
    #[arg(long, default_value = "config/v3/strategy_registry.v1.toml")]
    registry_manifest: PathBuf,
    /// Do not record the operator KILL_CLEAR fixture row at --from (genesis KILL_ENTRIES stays).
    #[arg(long)]
    no_clear: bool,
    /// One run: selected package contexts, identity, economics and bounded native order observations.
    #[arg(long)]
    single: bool,
    #[arg(long)]
    out: Option<PathBuf>,
}

#[derive(Debug, Args)]
pub(super) struct PerfStepArgs {
    /// Stage: map, scenario or campaign.
    #[arg(long, value_parser = ["map", "scenario", "campaign"])]
    stage: String,
    #[arg(long)]
    venue: String,
    #[arg(long)]
    symbol: String,
    /// Card sTF: H1 or H4.
    #[arg(long)]
    stf: String,
    #[arg(long)]
    from: String,
    #[arg(long)]
    to: String,
    #[arg(long, default_value = "data/lake")]
    lake_root: PathBuf,
    #[arg(long, default_value = "config/v3/holdout_ledger.jsonl")]
    ledger: PathBuf,
    /// MMR model (campaign stage; `crypto_campaign::feasibility::parse_mmr_table`).
    #[arg(long, default_value = "config/v3/mmr_table.v1.toml")]
    mmr_table: PathBuf,
    /// Period-level width floor (as `map dump --tick`).
    #[arg(long)]
    tick: Option<String>,
    /// Also write the line to this file.
    #[arg(long)]
    out: Option<PathBuf>,
}

#[derive(Debug, Subcommand)]
pub(super) enum BarsCommand {
    /// Every derived `--tf` interval closing in [--from, --to) as JSONL (summary line last).
    Dump(BarsDumpArgs),
}

#[derive(Debug, Subcommand)]
pub(super) enum MapCommand {
    /// One JSONL line per sTF bar close in [--from, --to): views, active levels, optional members.
    Dump(MapDumpArgs),
}

/// Lake series, range and output of a dump.
#[derive(Debug, Args)]
pub(super) struct DumpSourceArgs {
    /// binance_um or kraken.
    #[arg(long)]
    venue: String,
    /// BTC, ETH, SOL, XRP or BNB.
    #[arg(long)]
    symbol: String,
    /// Range start, RFC 3339 UTC on the 1-minute grid (`2024-01-01T00:00:00Z`).
    #[arg(long)]
    from: String,
    /// Range end (exclusive), same form.
    #[arg(long)]
    to: String,
    /// JSONL output file (created or truncated).
    #[arg(long)]
    out: PathBuf,
    #[arg(long, default_value = "data/lake")]
    lake_root: PathBuf,
    /// Holdout ledger: the read guard (FINAL_LOCK windows are refused).
    #[arg(long, default_value = "config/v3/holdout_ledger.jsonl")]
    ledger: PathBuf,
}

#[derive(Debug, Args)]
pub(super) struct BarsDumpArgs {
    #[command(flatten)]
    source: DumpSourceArgs,
    /// M5, M15, H1, H4, D1, W1 or MO1.
    #[arg(long)]
    tf: String,
}

#[derive(Debug, Args)]
pub(super) struct MapDumpArgs {
    #[command(flatten)]
    source: DumpSourceArgs,
    /// Card sTF: M15, H1 or H4.
    #[arg(long)]
    stf: String,
    /// Also write the card members of every close.
    #[arg(long)]
    members: bool,
    /// Period-level width floor as a decimal price (default: the e8 grid unit 0.00000001; no v3
    /// instrument history exists yet).
    #[arg(long)]
    tick: Option<String>,
}

#[derive(Debug, Subcommand)]
pub(super) enum LiqMapCommand {
    /// One JSONL line per `--every` instant in [--from, --to): the liquidation map a decision
    /// reads (map producer 7, PLAN I38-b), display bins and the strongest bins per side.
    Dump(LiqMapDumpArgs),
}

#[derive(Debug, Args)]
pub(super) struct LiqMapDumpArgs {
    #[command(flatten)]
    source: DumpSourceArgs,
    /// Snapshot grid in minutes (60 = the 1H book step).
    #[arg(long, default_value_t = 60)]
    every_minutes: i64,
    /// Map buckets merged into one display bin.
    #[arg(long, default_value_t = 5)]
    bin_buckets: i64,
    /// Strongest bins listed per side.
    #[arg(long, default_value_t = 8)]
    top: usize,
    /// Half-width of the listed range around the reference price, percent.
    #[arg(long, default_value_t = 15)]
    span_pct: i64,
}

pub(super) fn execute_liqmap_dump_args(args: LiqMapDumpArgs) -> anyhow::Result<ExitCode> {
    let source = parse_dump_source(&args.source)?;
    let history_start = crypto_runtime::replay::manifest::read_history_start(
        &source.ledger,
        source.symbol,
        Ts(source.from_us),
    )?;
    let command = LiqMapDumpCommand {
        source,
        out: args.source.out,
        every: Dur(args.every_minutes.max(1) * Dur::MINUTE.0),
        bin_buckets: args.bin_buckets.max(1),
        top: args.top,
        span_pct: args.span_pct.max(1),
        history_start,
    };
    let summary = execute_liqmap_dump(&command)?;
    println!("{}", build_liqmap_dump_line(&summary, &command.out));
    Ok(exit_code_for(true))
}

pub(super) fn execute_replay_args(args: ReplayArgs) -> anyhow::Result<ExitCode> {
    if args.stage == "kernel" {
        return execute_kernel_stage_args(args);
    }
    anyhow::ensure!(!args.resume, "--resume is supported only by --stage kernel");
    anyhow::ensure!(
        !args.data_axes.switches().is_any_on(),
        "I47 context flags are supported only by --stage kernel"
    );
    let command = ScenarioReplayCommand {
        manifest: args.run_manifest,
        out: args.out,
        lake_root: args.lake_root,
        ledger: args.ledger,
    };
    let report = execute_scenario_replay(&command)?;
    println!("{}", build_replay_line(&report));
    Ok(exit_code_for(report.error_lines == 0))
}

/// `replay --stage kernel`: one progress line per finished run (stderr), the report line last
/// (stdout); exit 0, or 2 = refused (manifest, ledger, lake) or a kernel error.
fn execute_kernel_stage_args(args: ReplayArgs) -> anyhow::Result<ExitCode> {
    let chunking = TapeChunking::parse(&args.tape_chunking)
        .with_context(|| format!("--tape-chunking {}", args.tape_chunking))?;
    let command = KernelStageCommand {
        data_axes: args.data_axes.switches(),
        manifest: args.run_manifest,
        out: args.out,
        lake_root: args.lake_root,
        ledger: args.ledger,
        mmr_table: args.mmr_table,
        strategies_root: args.strategies,
        registry_manifest: args.registry_manifest,
        chunking,
        grid: args.grid,
        resume: args.resume,
    };
    let report = execute_kernel_stage_observed(&command, &mut |run| {
        eprintln!("{}", build_run_line(run));
    })?;
    println!("{}", build_kernel_stage_line(&report));
    println!("replay reused={}", report.reused);
    Ok(ExitCode::SUCCESS)
}

pub(super) fn execute_lsm_dump_args(args: LsmDumpArgs) -> anyhow::Result<ExitCode> {
    let history_from = args.history_from.as_deref();
    let command = LsmDumpCommand {
        source: parse_dump_source(&args.source)?,
        stf: parse_tf_arg("stf", &args.stf, &[Tf::M15, Tf::H1, Tf::H4])?,
        out: args.source.out,
        tick: parse_tick_or_grid(args.tick.as_deref())?,
        history_from_us: history_from
            .map(|text| parse_minute_instant("history-from", text))
            .transpose()?,
    };
    let summary = execute_lsm_dump(&command)?;
    println!("{}", build_lsm_dump_line(&summary, &command.out));
    Ok(exit_code_for(summary.counts.errors == 0))
}

pub(super) fn execute_perf_replay_args(args: PerfReplayArgs) -> anyhow::Result<ExitCode> {
    if let Some(out) = &args.out {
        anyhow::ensure!(
            !out.try_exists()?,
            "replay evidence already exists; use a new output path"
        );
    }
    let from_us = parse_minute_instant("from", &args.from)?;
    let symbols = args
        .symbols
        .split(',')
        .map(parse_symbol_arg)
        .collect::<Result<Vec<_>, _>>()?;
    let mut spec = crypto_runtime::replay::kernel_run::KernelRunSpec {
        name: format!("perf_replay_{}", args.symbols.replace(',', "_")),
        venue: parse_venue_arg(&args.venue)?,
        symbols,
        from_us,
        to_us: parse_minute_instant("to", &args.to)?,
        stfs: vec![Tf::H1, Tf::H4],
        trend_bars: crypto_runtime::perf::SCENARIO_TREND_BARS,
        tick: Px(1),
        lake_root: args.lake_root,
        ledger: args.ledger,
        mmr_table: args.mmr_table,
        strategies_root: args.strategies,
        registry_manifest: args.registry_manifest,
        clear_at: (!args.no_clear).then_some(crypto_domain::num::Ts(from_us)),
        policies: crypto_runtime::kernel::KernelPolicies::v3_initial(),
        faults: crypto_runtime::kernel::FaultPlan::default(),
        injection: None,
    };
    // Lanes = 1H · 4H plus every scenario TF an active binding declares (D-50: a binding with
    // `scenario_tfs = ["M15"]` adds the 15m lane; a 1H · 4H registry leaves the run unchanged).
    let registry = crypto_runtime::strategy_registry::bootstrap::RegistrySetup::load(
        &spec.registry_manifest,
        &spec.strategies_root,
    )?;
    spec.stfs = registry.compute_run_stfs(&spec.stfs);
    let line = if args.single {
        crypto_runtime::replay::context::data_axes::DataAxisSwitches::from_providers(
            registry.read_selected_context_providers()?,
        )
        .apply(&mut spec.policies.context);
        let mut order_trace = OrderTrace::new();
        let mut package_trace = PackageTrace::new();
        let mut campaign_trace = CampaignTrace::new();
        let mut breakout_trace = BreakoutTrace::new();
        let outcome =
            crypto_runtime::replay::kernel_run::execute_kernel_run_observed_with_registry(
                &spec,
                registry,
                None,
                None,
                &mut |at, rows| {
                    order_trace.record(at, rows);
                    package_trace.record(at, rows);
                    campaign_trace.record(at, rows);
                    breakout_trace.record(rows);
                },
            )?;
        #[derive(serde::Serialize)]
        struct ObservedRun<'a> {
            #[serde(flatten)]
            outcome: &'a crypto_runtime::replay::kernel_run::KernelRunOutcome,
            order_trace: &'a OrderTrace,
            package_trace: &'a PackageTrace,
            campaign_trace: &'a CampaignTrace,
            breakout_trace: &'a BreakoutTrace,
        }
        serde_json::to_string(&ObservedRun {
            outcome: &outcome,
            order_trace: &order_trace,
            package_trace: &package_trace,
            campaign_trace: &campaign_trace,
            breakout_trace: &breakout_trace,
        })?
    } else {
        serde_json::to_string(&crypto_runtime::perf::replay_run::execute_perf_replay(
            &spec,
        )?)?
    };
    if let Some(out) = &args.out {
        use std::io::Write;
        let mut file = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(out)
            .with_context(|| out.display().to_string())?;
        writeln!(file, "{line}").with_context(|| out.display().to_string())?;
        file.sync_all().with_context(|| out.display().to_string())?;
    }
    println!("{line}");
    Ok(ExitCode::SUCCESS)
}

// Unverified initial resource policy: selected trace rows only, independent of trading policy.
const MAX_ORDER_TRACE_ROWS: usize = 4096;
const MAX_ORDER_TRACE_ROW_BYTES: usize = 8 << 10;
const MAX_ORDER_TRACE_BYTES: usize = 2 << 20;

#[derive(serde::Serialize)]
struct OrderTrace {
    schema: &'static str,
    scope: &'static str,
    max_rows: usize,
    max_row_bytes: usize,
    max_rows_bytes: usize,
    rows_seen: usize,
    truncated_rows: usize,
    oversized_rows: usize,
    serialization_failed_rows: usize,
    counter_overflowed: bool,
    rows_bytes: usize,
    rows: Vec<serde_json::Value>,
}

impl OrderTrace {
    fn new() -> Self {
        Self {
            schema: "crypto.v3.native_order_trace.v1",
            scope: "SELECTED_CHAINED_ORDER_AND_FILL_FIELDS; NO_INFERRED_TICK_ACTION",
            max_rows: MAX_ORDER_TRACE_ROWS,
            max_row_bytes: MAX_ORDER_TRACE_ROW_BYTES,
            max_rows_bytes: MAX_ORDER_TRACE_BYTES,
            rows_seen: 0,
            truncated_rows: 0,
            oversized_rows: 0,
            serialization_failed_rows: 0,
            counter_overflowed: false,
            rows_bytes: 0,
            rows: Vec::new(),
        }
    }

    fn record(&mut self, at: Ts, rows: &[crypto_runtime::chain::DurableTransition]) {
        for row in rows.iter().filter(|row| {
            matches!(
                row.kind,
                DurableTransitionKind::OrderIntent
                    | DurableTransitionKind::ShadowOrderCreated
                    | DurableTransitionKind::ShadowOrderAmended
                    | DurableTransitionKind::ShadowOrderCanceled
                    | DurableTransitionKind::FillObserved
            )
        }) {
            self.counter_overflowed |= self.rows_seen == usize::MAX;
            self.rows_seen = self.rows_seen.saturating_add(1);
            if self.rows.len() >= MAX_ORDER_TRACE_ROWS || self.rows_bytes >= MAX_ORDER_TRACE_BYTES {
                self.truncated_rows = self.truncated_rows.saturating_add(1);
                continue;
            }
            let Some(fields) = read_order_trace_fields(&row.payload) else {
                self.oversized_rows = self.oversized_rows.saturating_add(1);
                self.truncated_rows = self.truncated_rows.saturating_add(1);
                continue;
            };
            let selected = serde_json::json!({
                "kind": format!("{:?}", row.kind),
                "decision_at_us": at.0,
                "available_at_us": row.available_at.0,
                "fields": fields,
            });
            let Ok(bytes) = serde_json::to_vec(&selected) else {
                self.serialization_failed_rows = self.serialization_failed_rows.saturating_add(1);
                self.truncated_rows = self.truncated_rows.saturating_add(1);
                continue;
            };
            if bytes.len() > MAX_ORDER_TRACE_ROW_BYTES {
                self.oversized_rows = self.oversized_rows.saturating_add(1);
                self.truncated_rows = self.truncated_rows.saturating_add(1);
            } else if bytes.len() > MAX_ORDER_TRACE_BYTES - self.rows_bytes {
                self.truncated_rows = self.truncated_rows.saturating_add(1);
            } else {
                self.rows_bytes += bytes.len();
                self.rows.push(selected);
            }
        }
    }
}

// Unverified initial resource policy: every breakout lane row of a run (≈ 10 rows per trade).
const MAX_BREAKOUT_TRACE_ROWS: usize = 50_000;

/// Every `BreakoutLane` payload of the run, whole (session 20261026 §40 kernel parity, desk).
#[derive(serde::Serialize)]
struct BreakoutTrace {
    schema: &'static str,
    max_rows: usize,
    rows_seen: usize,
    truncated_rows: usize,
    rows: Vec<serde_json::Value>,
}

impl BreakoutTrace {
    fn new() -> Self {
        Self {
            schema: "crypto.v3.breakout_trace.v1",
            max_rows: MAX_BREAKOUT_TRACE_ROWS,
            rows_seen: 0,
            truncated_rows: 0,
            rows: Vec::new(),
        }
    }

    fn record(&mut self, rows: &[crypto_runtime::chain::DurableTransition]) {
        for row in rows.iter().filter(|row| row.kind == DurableTransitionKind::BreakoutLane) {
            self.rows_seen = self.rows_seen.saturating_add(1);
            if self.rows.len() >= MAX_BREAKOUT_TRACE_ROWS {
                self.truncated_rows = self.truncated_rows.saturating_add(1);
                continue;
            }
            self.rows.push(row.payload.clone());
        }
    }
}

// Unverified initial resource policy: campaign lifecycle and protection rows for the desk chart.
const MAX_CAMPAIGN_TRACE_ROWS: usize = 4096;

/// Campaign open/close and protection (stop) rows with their scalar fields, so a backtest can be
/// drawn on the chart (entry/exit/stop per campaign). Selected fields only; bounded.
#[derive(serde::Serialize)]
struct CampaignTrace {
    schema: &'static str,
    max_rows: usize,
    rows_seen: usize,
    truncated_rows: usize,
    rows: Vec<serde_json::Value>,
}

impl CampaignTrace {
    fn new() -> Self {
        Self {
            schema: "crypto.v3.native_campaign_trace.v1",
            max_rows: MAX_CAMPAIGN_TRACE_ROWS,
            rows_seen: 0,
            truncated_rows: 0,
            rows: Vec::new(),
        }
    }

    fn record(&mut self, at: Ts, rows: &[crypto_runtime::chain::DurableTransition]) {
        const FIELDS: &[&str] = &[
            "symbol",
            "campaign_id",
            "card_id",
            "side",
            "stf",
            "alignment",
            "rank",
            "r0_plan_e16",
            "realized_e16",
            "fees_e16",
            "funding_e16",
            "exit",
            "realtime_stop_e8",
            "close_stop_e8",
            "status",
        ];
        for row in rows.iter().filter(|row| {
            matches!(
                row.kind,
                DurableTransitionKind::CampaignOpened
                    | DurableTransitionKind::CampaignClosed
                    | DurableTransitionKind::ProtectionArmed
                    | DurableTransitionKind::ProtectionMoved
                    | DurableTransitionKind::ProtectionTriggered
            )
        }) {
            self.rows_seen = self.rows_seen.saturating_add(1);
            if self.rows.len() >= MAX_CAMPAIGN_TRACE_ROWS {
                self.truncated_rows = self.truncated_rows.saturating_add(1);
                continue;
            }
            let fields: serde_json::Map<String, serde_json::Value> = FIELDS
                .iter()
                .filter_map(|&name| {
                    let value = row.payload.get(name)?;
                    // a tagged exit such as `{"THESIS": ...}` stays readable as its compact text
                    let value = if value.is_array() || value.is_object() {
                        (name == "exit").then(|| serde_json::Value::String(value.to_string()))?
                    } else {
                        value.clone()
                    };
                    Some((name.to_string(), value))
                })
                .collect();
            self.rows.push(serde_json::json!({
                "kind": format!("{:?}", row.kind),
                "decision_at_us": at.0,
                "available_at_us": row.available_at.0,
                "fields": fields,
            }));
        }
    }
}

fn read_order_trace_fields(
    payload: &serde_json::Value,
) -> Option<serde_json::Map<String, serde_json::Value>> {
    const FIELDS: &[&str] = &[
        "schema",
        "intent_hash",
        "source_id",
        "symbol",
        "campaign_id",
        "card_id",
        "side",
        "stage",
        "reduce_only",
        "reduce",
        "qty_e8",
        "limit_e8",
        "emergency_e8",
        "time_box_end_us",
        "kill_epoch",
        "cause",
        "booked_e8",
        "px_e8",
        "arm",
        "fee_e16",
        "filled_at_us",
        "inventory_after_e8",
        "purpose",
        "input_digest",
    ];
    let mut fields = serde_json::Map::new();
    let mut text_bytes = 0usize;
    for &name in FIELDS {
        let Some(value) = payload.get(name) else {
            continue;
        };
        if value.is_array() || value.is_object() {
            continue;
        }
        text_bytes = text_bytes.checked_add(value.as_str().map_or(0, str::len))?;
        if text_bytes > MAX_ORDER_TRACE_ROW_BYTES {
            return None;
        }
        let value = if name.ends_with("_e8") {
            value
                .as_i64()
                .map(|value| serde_json::Value::String(value.to_string()))
                .unwrap_or_else(|| value.clone())
        } else {
            value.clone()
        };
        fields.insert(name.to_string(), value);
    }
    if let Some(inputs) = payload.get("inputs") {
        fields.insert(
            "book_present".into(),
            serde_json::json!(!inputs["book"].is_null()),
        );
        fields.insert(
            "trade_events_count".into(),
            serde_json::json!(inputs["trades"].as_array().map_or(0, Vec::len)),
        );
        fields.insert(
            "market_states_count".into(),
            serde_json::json!(inputs["states"].as_array().map_or(0, Vec::len)),
        );
    }
    Some(fields)
}

pub(super) fn execute_perf_step_args(args: PerfStepArgs) -> anyhow::Result<ExitCode> {
    let source = DumpSource {
        venue: parse_venue_arg(&args.venue)?,
        symbol: parse_symbol_arg(&args.symbol)?,
        lake_root: args.lake_root,
        ledger: args.ledger,
        from_us: parse_minute_instant("from", &args.from)?,
        to_us: parse_minute_instant("to", &args.to)?,
    };
    let command = PerfStepCommand {
        source,
        stage: match args.stage.as_str() {
            "scenario" => PerfStage::Scenario,
            "campaign" => PerfStage::Campaign,
            _ => PerfStage::Map,
        },
        stf: parse_tf_arg("stf", &args.stf, &[Tf::H1, Tf::H4])?,
        tick: parse_tick_or_grid(args.tick.as_deref())?,
        mmr_table: args.mmr_table,
    };
    let line = serde_json::to_string(&execute_perf_step(&command)?)?;
    if let Some(out) = &args.out {
        std::fs::write(out, format!("{line}\n")).with_context(|| out.display().to_string())?;
    }
    println!("{line}");
    Ok(ExitCode::SUCCESS)
}

/// `--tick`, or the e8 grid unit (`MapDumpArgs::tick`).
pub(super) fn parse_tick_or_grid(text: Option<&str>) -> Result<Px, DumpError> {
    text.map_or(Ok(Px(1)), parse_tick_arg)
}

pub(super) fn execute_bars_dump_args(args: BarsDumpArgs) -> anyhow::Result<ExitCode> {
    let command = BarsDumpCommand {
        source: parse_dump_source(&args.source)?,
        tf: parse_tf_arg("tf", &args.tf, &DERIVED_TFS)?,
        out: args.source.out,
    };
    let summary = execute_bars_dump(&command)?;
    println!("{}", build_bars_dump_line(&summary, &command.out));
    Ok(exit_code_for(summary.errors == 0))
}

pub(super) fn execute_map_dump_args(args: MapDumpArgs) -> anyhow::Result<ExitCode> {
    let tick = parse_tick_or_grid(args.tick.as_deref())?;
    let command = MapDumpCommand {
        source: parse_dump_source(&args.source)?,
        stf: parse_tf_arg("stf", &args.stf, &[Tf::M15, Tf::H1, Tf::H4])?,
        out: args.source.out,
        with_members: args.members,
        tick,
    };
    let summary = execute_map_dump(&command)?;
    println!("{}", build_map_dump_line(&summary, &command.out));
    Ok(exit_code_for(summary.errors == 0))
}

pub(super) fn parse_dump_source(args: &DumpSourceArgs) -> Result<DumpSource, DumpError> {
    Ok(DumpSource {
        venue: parse_venue_arg(&args.venue)?,
        symbol: parse_symbol_arg(&args.symbol)?,
        lake_root: args.lake_root.clone(),
        ledger: args.ledger.clone(),
        from_us: parse_minute_instant("from", &args.from)?,
        to_us: parse_minute_instant("to", &args.to)?,
    })
}

pub(super) fn execute_ablation_check_args(args: AblationCheckArgs) -> anyhow::Result<ExitCode> {
    let command = AblationCheckCommand {
        arms_dir: args.arms_dir,
        lake_root: args.lake_root,
        ledger: args.ledger,
        mmr_table: args.mmr_table,
    };
    let report = execute_ablation_check(&command)?;
    let mut text = String::new();
    for line in &report.lines {
        text += &serde_json::to_string(line)?;
        text.push('\n');
    }
    text += &serde_json::to_string(&report.summary)?;
    text.push('\n');
    if let Some(out) = &args.out {
        std::fs::write(out, &text).with_context(|| out.display().to_string())?;
    }
    print!("{text}");
    Ok(exit_code_for(report.summary.fail == 0))
}
