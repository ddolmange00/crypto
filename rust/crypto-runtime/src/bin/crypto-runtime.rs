//! `crypto-runtime` command line. Argument parsing and output only; the work is in the library
//! (`crypto_runtime::maintain`, `crypto_runtime::archive`, `crypto_runtime::lake`,
//! `crypto_runtime::dump`).
//!
//! `bars dump` / `map dump` write JSONL to `--out` (contract: `crypto_runtime::dump` module docs;
//! line schemas `crypto.v3.bars_dump.v1` · `.error.v1` · `.summary.v1` and
//! `crypto.v3.map_dump.v1` · `.summary.v1`) and print one text line; exit 0 = every line computed,
//! 1 = finished with error lines (`bars dump`: an unread span — outside the lake coverage or a
//! FINAL_LOCK window refused by the holdout guard; `map dump`: a close without a map — history
//! meeting such a span, GAPPED or missing sTF bar, NOT_READY, no `A_s`, a kernel refusal), 2 =
//! refused or failed (arguments, holdout ledger, lake manifest or files, I/O; the file then has
//! no summary line). `replay --stage scenario` too (`crypto_runtime::replay`; exit 1 = error
//! lines, 2 = manifest or ledger refusal, e.g. a FINAL_LOCK window). `lsm dump` follows the same contract (`crypto_runtime::dump::lsm`; exit 1 =
//! a close line with an error). `perf step` prints one JSON line (`crypto_runtime::perf`); exit 0, or 2.
//! `recipe compile|verify` print one line per package and a summary (`crypto_runtime::recipe_cli`);
//! exit 0 = every package written/unchanged (compile) or matching (verify), 1 = `verify` found a
//! file that differs from the recompiled bytes, 2 = a package was refused (does not compile, or its
//! directory is not `<id>/<version>`) or I/O failed.
//!
//! Exit codes (every other subcommand):
//! - 0 = clean plan / maintenance run without a refused or stalled job / sealed and verified job /
//!   verified copy / ingested (or already applied) staging job / lake `integrity=PASS`;
//! - 1 = the check ran and found a difference: plan defects or ARCH mismatch (`maintain --plan`,
//!   and `maintain --once`, which then runs the census only), a job left with its sources
//!   (`maintain --once`: refused by the policy check, copy no longer verifying, changed source),
//!   a stalled job (`maintain --once`: recorded `failed`, or `staged` past the orphan-staging TTL),
//!   archive copy different from its record (`archive verify`, and `archive seal` whose copy
//!   failed verification: originals kept, job recorded `failed`, a new seal of the same sources
//!   retries), lake files different from their manifest record (`lake verify` `integrity=FAIL`,
//!   and `lake ingest` whose new or applied files failed re-verification or whose listed files no
//!   longer match their record: manifest not swapped, staging job kept), a lake staging entry the
//!   cleanup could not remove (`maintain --once` with `lake_staging=failed`);
//! - 2 = refused or failed before a result: unreadable input, policy with defects, unknown store,
//!   store row that disagrees with ARCHITECTURE.md §3-2 (`archive seal`), non-archivable class,
//!   duplicate source, source outside the store row's locations, invalid request, StorageBudget
//!   shortfall, writer lock held, broken retention log or manifest, I/O error, clap usage error;
//!   for `lake ingest` also a refused staging job (job.json field, file sha256/bytes/rows/range,
//!   Arrow schema, row rule, same key with other values, a revision not available after the one
//!   before it, series publish lag), an applied job_id whose staged files differ (staged_digest),
//!   the lake zone cap of row f (Z1) exceeded, an unlisted part file in the way, a lake schema that
//!   disagrees with the registry; for `lake verify` an invalid manifest (shape, path,
//!   non-canonical bytes) or a series written with another lake schema.
#![forbid(unsafe_code)]

use std::path::PathBuf;
use std::process::ExitCode;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use anyhow::Context;
use clap::{Args, Parser, Subcommand};
use crypto_data::bars::DERIVED_TFS;
use crypto_domain::num::Px;
use crypto_domain::time::Tf;
use crypto_runtime::archive::{
    SealCommand, build_seal_line, build_verify_line, execute_archive_seal, validate_archive_job,
};
use crypto_runtime::dump::bars::{BarsDumpCommand, build_bars_dump_line, execute_bars_dump};
use crypto_runtime::dump::lsm::{LsmDumpCommand, build_lsm_dump_line, execute_lsm_dump};
use crypto_runtime::dump::map::{MapDumpCommand, build_map_dump_line, execute_map_dump};
use crypto_runtime::dump::{
    DumpError, DumpSource, parse_minute_instant, parse_symbol_arg, parse_tf_arg, parse_tick_arg,
    parse_venue_arg,
};
use crypto_runtime::error::StorageCommandError;
use crypto_runtime::lake::{
    LakeIngestCommand, build_ingest_line, build_lake_verify_json, build_lake_verify_line,
    execute_lake_ingest_command, execute_lake_verify_command,
};
use crypto_runtime::maintain::once::{
    OnceCommand, build_once_json, build_once_report, execute_maintenance_once,
};
use crypto_runtime::maintain::plan_json::build_plan_json;
use crypto_runtime::maintain::{build_plan, build_plan_report};
use crypto_runtime::perf::{PerfStage, PerfStepCommand, execute_perf_step};
use crypto_runtime::recipe_cli::{
    PackageOutcome, PackageStatus, execute_recipe_compile, execute_recipe_verify,
};
use crypto_runtime::replay::{ScenarioReplayCommand, build_replay_line, execute_scenario_replay};
use crypto_store::lake::LakeError;
use crypto_store::retention::{RetentionError, SystemFreeSpaceProbe};

#[derive(Debug, Parser)]
#[command(
    name = "crypto-runtime",
    about = "v3 runtime commands (ARCHITECTURE.md §4-1)"
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Debug, Subcommand)]
enum Command {
    /// Storage maintenance (ARCHITECTURE.md §3-2 · §3-7).
    Maintain(MaintainArgs),
    /// Archive tier (ARCHITECTURE.md §3-2 row s · §3-6).
    #[command(subcommand)]
    Archive(ArchiveCommand),
    /// H1 lake (ARCHITECTURE.md §3-2 rows f·g).
    #[command(subcommand)]
    Lake(LakeCommand),
    /// Derived bars of the bar SSOT over the lake (PLAN I23 C30-04 oracle input).
    #[command(subcommand)]
    Bars(BarsCommand),
    /// Card views per sTF close over the lake (PLAN I23 C30-05~09 evidence).
    #[command(subcommand)]
    Map(MapCommand),
    /// Level state machine events per sTF close over the lake (PLAN I24 C40-10 evidence).
    #[command(subcommand)]
    Lsm(LsmCommand),
    /// Kernel stage timing over the lake (ARCHITECTURE.md §5-10, C40-11).
    #[command(subcommand)]
    Perf(PerfCommand),
    /// Recipe packages (ARCHITECTURE.md §9 `strategies/packages`, PLAN I27 C50-08).
    #[command(subcommand)]
    Recipe(RecipeCommand),
    /// Kernel replay over the lake from a pre-registered run manifest (PLAN I26 C50-14).
    Replay(ReplayArgs),
}

#[derive(Debug, Args)]
struct ReplayArgs {
    /// Stage: scenario (map + LSM + ScenarioBook).
    #[arg(long, value_parser = ["scenario"])]
    stage: String,
    /// Run manifest (JSON, `crypto_runtime::replay::manifest`).
    #[arg(long)]
    run_manifest: PathBuf,
    /// JSONL output file (created or truncated).
    #[arg(long)]
    out: PathBuf,
    #[arg(long, default_value = "data/lake")]
    lake_root: PathBuf,
    #[arg(long, default_value = "config/v3/holdout_ledger.jsonl")]
    ledger: PathBuf,
}

#[derive(Debug, Subcommand)]
enum RecipeCommand {
    /// Compile every `packages/<id>/<version>/strategy.toml` into `strategy.spkg.json` and
    /// `manifest.json` next to it.
    Compile(RecipeArgs),
    /// Recompile every package and compare both files byte for byte (nothing is written).
    Verify(RecipeArgs),
}

#[derive(Debug, Args)]
struct RecipeArgs {
    /// Strategies root holding `packages/` (and `schema/`).
    #[arg(long, default_value = "strategies")]
    root: PathBuf,
}

#[derive(Debug, Subcommand)]
enum LsmCommand {
    /// LevelEvent lines, one close line per sTF close in [--from, --to) and a summary (JSONL).
    Dump(LsmDumpArgs),
}

#[derive(Debug, Args)]
struct LsmDumpArgs {
    #[command(flatten)]
    source: DumpSourceArgs,
    /// Card sTF: H1 or H4.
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
enum PerfCommand {
    /// Warm-up 1 + measured 5 runs of one stage over [--from, --to): one JSON line.
    Step(PerfStepArgs),
}

#[derive(Debug, Args)]
struct PerfStepArgs {
    /// Stage: map.
    #[arg(long, value_parser = ["map", "scenario"])]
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
    /// Period-level width floor (as `map dump --tick`).
    #[arg(long)]
    tick: Option<String>,
    /// Also write the line to this file.
    #[arg(long)]
    out: Option<PathBuf>,
}

#[derive(Debug, Subcommand)]
enum BarsCommand {
    /// Every derived `--tf` interval closing in [--from, --to) as JSONL (summary line last).
    Dump(BarsDumpArgs),
}

#[derive(Debug, Subcommand)]
enum MapCommand {
    /// One JSONL line per sTF bar close in [--from, --to): views, active levels, optional members.
    Dump(MapDumpArgs),
}

/// Lake series, range and output of a dump.
#[derive(Debug, Args)]
struct DumpSourceArgs {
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
struct BarsDumpArgs {
    #[command(flatten)]
    source: DumpSourceArgs,
    /// M5, M15, H1, H4, D1, W1 or MO1.
    #[arg(long)]
    tf: String,
}

#[derive(Debug, Args)]
struct MapDumpArgs {
    #[command(flatten)]
    source: DumpSourceArgs,
    /// Card sTF: H1 or H4.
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
enum LakeCommand {
    /// Ingest one staging job (`<lake root>/_staging/<job_id>/`) into Parquet parts and a new
    /// manifest generation; the job directory is removed on completion.
    Ingest(LakeIngestArgs),
    /// Re-read every file a venue manifest lists and compare bytes, sha256, rows, content hashes,
    /// day leaves, series roots and the seal (integrity only; orphan files are reported).
    Verify(LakeVerifyArgs),
}

#[derive(Debug, Args)]
struct LakeIngestArgs {
    /// Staging job directory `<lake root>/_staging/<job_id>`.
    #[arg(long = "job")]
    job: PathBuf,
    #[arg(long, default_value = "data/lake")]
    lake_root: PathBuf,
    /// Storage policy: `[preflight]`, rows f (lake) and g (staging).
    #[arg(long, default_value = "config/v3/storage_policy.toml")]
    policy: PathBuf,
    /// Repository root the policy locations are relative to.
    #[arg(long, default_value = ".")]
    root: PathBuf,
}

#[derive(Debug, Args)]
struct LakeVerifyArgs {
    /// Venue manifest `<lake root>/_manifests/<venue>.json`.
    #[arg(long)]
    manifest: PathBuf,
    /// Print one JSON document instead of the line (same exit code).
    #[arg(long)]
    json: bool,
}

#[derive(Debug, Args)]
struct MaintainArgs {
    #[command(flatten)]
    mode: MaintainMode,
    /// With --once: census, pending work and stalled jobs only; no lock taken, nothing written.
    #[arg(long, conflicts_with = "plan")]
    dry_run: bool,
    /// Print one JSON document instead of the text report (same exit code).
    #[arg(long)]
    json: bool,
    #[arg(long, default_value = "config/v3/storage_policy.toml")]
    policy: PathBuf,
    #[arg(long, default_value = "ARCHITECTURE.md")]
    arch: PathBuf,
    /// Repository root the policy locations (and the archive root of --once) are relative to.
    #[arg(long, default_value = ".")]
    root: PathBuf,
}

#[derive(Debug, Args)]
#[group(required = true, multiple = false)]
struct MaintainMode {
    /// Print the read-only storage plan; exit 1 on any contract defect or ARCH mismatch.
    #[arg(long)]
    plan: bool,
    /// One maintenance run (daily scheduled task): census and watermark, due source removal,
    /// abandoned staging cleanup; exit 1 when a job was refused or is stalled, or the plan is not
    /// clean.
    #[arg(long)]
    once: bool,
}

#[derive(Debug, Subcommand)]
enum ArchiveCommand {
    /// Seal Arrow IPC stream files into one verified Parquet+ZSTD archive copy.
    Seal(SealArgs),
    /// Re-verify a published archive copy: rows, logical hash, file sha256.
    Verify(VerifyArgs),
}

#[derive(Debug, Args)]
struct SealArgs {
    /// Storage policy row id (ARCHITECTURE.md §3-2 `#`); decides class, source role and
    /// policy_id (rows x·y = legacy staging exports, removed after verification and the grace).
    #[arg(long)]
    store: String,
    /// Partition, `/`-separated segments of [A-Za-z0-9_=.-] not ending in `.`
    /// (`date=2026-09-24`); compared case-insensitively.
    #[arg(long)]
    partition: String,
    /// Source Arrow IPC stream files in sort-key order (kept as given; their concatenation is the
    /// partition). Each must lie under a location of the --store row; a repeated path is refused.
    #[arg(long = "src", required = true, num_args = 1..)]
    sources: Vec<PathBuf>,
    /// Data schema version recorded in the manifest and the Parquet metadata.
    #[arg(long)]
    schema_version: String,
    #[arg(long, default_value = "data/archive")]
    archive_root: PathBuf,
    #[arg(long, default_value = "config/v3/storage_policy.toml")]
    policy: PathBuf,
    /// ARCHITECTURE.md: the --store row must agree with its §3-2 row (the `maintain --plan`
    /// comparison) or the seal is refused.
    #[arg(long, default_value = "ARCHITECTURE.md")]
    arch: PathBuf,
    /// Repository root the policy locations are relative to.
    #[arg(long, default_value = ".")]
    root: PathBuf,
}

#[derive(Debug, Args)]
struct VerifyArgs {
    #[arg(long)]
    store: String,
    #[arg(long = "job")]
    job_id: String,
    #[arg(long, default_value = "data/archive")]
    archive_root: PathBuf,
}

fn main() -> ExitCode {
    let cli = Cli::parse();
    match execute_command(cli.command) {
        Ok(code) => code,
        Err(error) => {
            eprintln!("error: {error:#}");
            ExitCode::from(2)
        }
    }
}

fn execute_command(command: Command) -> anyhow::Result<ExitCode> {
    match command {
        Command::Maintain(args) if args.mode.plan => {
            let plan = build_plan(&args.policy, &args.arch, &args.root)?;
            if args.json {
                println!("{}", serde_json::to_string_pretty(&build_plan_json(&plan))?);
            } else {
                print!("{}", build_plan_report(&plan));
            }
            Ok(exit_code_for(plan.is_clean()))
        }
        Command::Maintain(args) => {
            let command = OnceCommand {
                policy_path: args.policy,
                arch_path: args.arch,
                repo_root: args.root,
                dry_run: args.dry_run,
            };
            let report =
                execute_maintenance_once(&command, &SystemFreeSpaceProbe, read_clock_ms()?)?;
            if args.json {
                println!(
                    "{}",
                    serde_json::to_string_pretty(&build_once_json(&report))?
                );
            } else {
                print!("{}", build_once_report(&report));
            }
            Ok(exit_code_for(report.is_clean()))
        }
        Command::Archive(ArchiveCommand::Seal(args)) => {
            let command = SealCommand {
                policy_path: args.policy,
                arch_path: args.arch,
                archive_root: args.archive_root,
                repo_root: args.root,
                store_id: args.store,
                partition: args.partition,
                schema_version: args.schema_version,
                sources: args.sources,
            };
            match execute_archive_seal(&command, &SystemFreeSpaceProbe, read_clock_ms()?) {
                Ok(result) => {
                    println!("{}", build_seal_line(&result));
                    Ok(ExitCode::SUCCESS)
                }
                Err(StorageCommandError::Retention(RetentionError::VerifyMismatch {
                    job_id,
                    report,
                })) => {
                    println!("job_id={job_id} {}", build_verify_line(&report));
                    eprintln!(
                        "error: archive copy of job {job_id} failed verification; originals kept, job recorded failed"
                    );
                    Ok(exit_code_for(false))
                }
                Err(error) => Err(error.into()),
            }
        }
        Command::Archive(ArchiveCommand::Verify(args)) => {
            let report = validate_archive_job(&args.archive_root, &args.store, &args.job_id)?;
            println!("{}", build_verify_line(&report));
            if let Some(read_error) = &report.read_error {
                eprintln!("read_error: {read_error}");
            }
            Ok(exit_code_for(report.is_match()))
        }
        Command::Lake(command) => execute_lake(command),
        Command::Bars(BarsCommand::Dump(args)) => execute_bars_dump_args(args),
        Command::Map(MapCommand::Dump(args)) => execute_map_dump_args(args),
        Command::Lsm(LsmCommand::Dump(args)) => execute_lsm_dump_args(args),
        Command::Perf(PerfCommand::Step(args)) => execute_perf_step_args(args),
        Command::Recipe(command) => execute_recipe(command),
        Command::Replay(args) => execute_replay_args(args),
    }
}

fn execute_replay_args(args: ReplayArgs) -> anyhow::Result<ExitCode> {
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

fn execute_recipe(command: RecipeCommand) -> anyhow::Result<ExitCode> {
    let (name, outcomes) = match command {
        RecipeCommand::Compile(args) => ("compile", execute_recipe_compile(&args.root)?),
        RecipeCommand::Verify(args) => ("verify", execute_recipe_verify(&args.root)?),
    };
    for outcome in &outcomes {
        println!("{}", outcome.build_line());
    }
    let count = |test: fn(&PackageOutcome) -> bool| outcomes.iter().filter(|o| test(o)).count();
    let refused = count(|o| matches!(o.status, PackageStatus::Refused { .. }));
    let mismatched = count(|o| matches!(o.status, PackageStatus::Mismatch { .. }));
    println!(
        "recipe {name} packages={} refused={refused} mismatched={mismatched}",
        outcomes.len()
    );
    Ok(if refused > 0 {
        ExitCode::from(2)
    } else {
        exit_code_for(mismatched == 0)
    })
}

fn execute_lsm_dump_args(args: LsmDumpArgs) -> anyhow::Result<ExitCode> {
    let history_from = args.history_from.as_deref();
    let command = LsmDumpCommand {
        source: parse_dump_source(&args.source)?,
        stf: parse_tf_arg("stf", &args.stf, &[Tf::H1, Tf::H4])?,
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

fn execute_perf_step_args(args: PerfStepArgs) -> anyhow::Result<ExitCode> {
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
            _ => PerfStage::Map,
        },
        stf: parse_tf_arg("stf", &args.stf, &[Tf::H1, Tf::H4])?,
        tick: parse_tick_or_grid(args.tick.as_deref())?,
    };
    let line = serde_json::to_string(&execute_perf_step(&command)?)?;
    if let Some(out) = &args.out {
        std::fs::write(
            out,
            format!(
                "{line}
"
            ),
        )
        .with_context(|| out.display().to_string())?;
    }
    println!("{line}");
    Ok(ExitCode::SUCCESS)
}

/// `--tick`, or the e8 grid unit (`MapDumpArgs::tick`).
fn parse_tick_or_grid(text: Option<&str>) -> Result<Px, DumpError> {
    text.map_or(Ok(Px(1)), parse_tick_arg)
}

fn execute_bars_dump_args(args: BarsDumpArgs) -> anyhow::Result<ExitCode> {
    let command = BarsDumpCommand {
        source: parse_dump_source(&args.source)?,
        tf: parse_tf_arg("tf", &args.tf, &DERIVED_TFS)?,
        out: args.source.out,
    };
    let summary = execute_bars_dump(&command)?;
    println!("{}", build_bars_dump_line(&summary, &command.out));
    Ok(exit_code_for(summary.errors == 0))
}

fn execute_map_dump_args(args: MapDumpArgs) -> anyhow::Result<ExitCode> {
    let tick = parse_tick_or_grid(args.tick.as_deref())?;
    let command = MapDumpCommand {
        source: parse_dump_source(&args.source)?,
        stf: parse_tf_arg("stf", &args.stf, &[Tf::H1, Tf::H4])?,
        out: args.source.out,
        with_members: args.members,
        tick,
    };
    let summary = execute_map_dump(&command)?;
    println!("{}", build_map_dump_line(&summary, &command.out));
    Ok(exit_code_for(summary.errors == 0))
}

fn parse_dump_source(args: &DumpSourceArgs) -> Result<DumpSource, DumpError> {
    Ok(DumpSource {
        venue: parse_venue_arg(&args.venue)?,
        symbol: parse_symbol_arg(&args.symbol)?,
        lake_root: args.lake_root.clone(),
        ledger: args.ledger.clone(),
        from_us: parse_minute_instant("from", &args.from)?,
        to_us: parse_minute_instant("to", &args.to)?,
    })
}

fn execute_lake(command: LakeCommand) -> anyhow::Result<ExitCode> {
    match command {
        LakeCommand::Ingest(args) => {
            let command = LakeIngestCommand {
                job_dir: args.job,
                lake_root: args.lake_root,
                policy_path: args.policy,
                repo_root: args.root,
            };
            match execute_lake_ingest_command(&command, &SystemFreeSpaceProbe, read_clock_us()?) {
                Ok(outcome) => {
                    println!("{}", build_ingest_line(&outcome));
                    Ok(ExitCode::SUCCESS)
                }
                Err(StorageCommandError::Lake(
                    error @ (LakeError::IngestVerifyFailed { .. }
                    | LakeError::IntegrityMismatch { .. }),
                )) => {
                    eprintln!("error: {error}");
                    Ok(exit_code_for(false))
                }
                Err(error) => Err(error.into()),
            }
        }
        LakeCommand::Verify(args) => {
            let report = execute_lake_verify_command(&args.manifest)?;
            if args.json {
                println!(
                    "{}",
                    serde_json::to_string_pretty(&build_lake_verify_json(&report))?
                );
            } else {
                println!("{}", build_lake_verify_line(&report));
                for failure in &report.failures {
                    eprintln!("failure: {failure}");
                }
            }
            Ok(exit_code_for(report.is_pass()))
        }
    }
}

fn exit_code_for(ok: bool) -> ExitCode {
    if ok {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}

/// Wall clock since the Unix epoch (runtime side, never the kernel).
fn read_clock() -> anyhow::Result<Duration> {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .context("system clock is before 1970")
}

/// Wall clock in ms for the archive job.
fn read_clock_ms() -> anyhow::Result<i64> {
    i64::try_from(read_clock()?.as_millis()).context("clock milliseconds exceed i64")
}

/// Wall clock in µs for the lake manifest `written_at_us`.
fn read_clock_us() -> anyhow::Result<i64> {
    i64::try_from(read_clock()?.as_micros()).context("clock microseconds exceed i64")
}
