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
//! lines, 2 = manifest or ledger refusal, e.g. a FINAL_LOCK window). `replay --stage kernel`
//! (`crypto_runtime::replay::kernel_stage`, the ladder ③ standalone account path) writes no
//! error lines: exit 0, or 2 = refused (manifest, ledger, lake) or a kernel error (the file then
//! ends before that run's summary line). `lsm dump` follows the same contract (`crypto_runtime::dump::lsm`; exit 1 =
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
use crypto_runtime::archive::{
    SealCommand, build_seal_line, build_verify_line, execute_archive_seal, validate_archive_job,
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
use crypto_runtime::recipe_cli::{
    PackageOutcome, PackageStatus, execute_recipe_compile, execute_recipe_verify,
};
use crypto_store::lake::LakeError;
use crypto_store::retention::{RetentionError, SystemFreeSpaceProbe};

// The binary is a crate root in `src/bin/`, whose sibling `.rs` files are binaries of their own.
#[path = "crypto-runtime/evidence.rs"]
mod evidence;
#[path = "crypto-runtime/holdout_cli.rs"]
mod holdout_cli;
#[path = "crypto-runtime/bundle_cli.rs"]
mod bundle_cli;
#[cfg(feature = "live")]
#[path = "crypto-runtime/checkpoint_pack_cli.rs"]
mod checkpoint_pack_cli;
#[cfg(feature = "live")]
#[path = "crypto-runtime/cold_verify_cli.rs"]
mod cold_verify_cli;
#[cfg(feature = "live")]
#[path = "crypto-runtime/cold_source_pins.rs"]
mod cold_source_pins;

use evidence::{
    AblationCommand, BarsCommand, LiqMapCommand, LsmCommand, MapCommand, PerfCommand, ReplayArgs,
    execute_ablation_check_args, execute_bars_dump_args, execute_liqmap_dump_args,
    execute_lsm_dump_args, execute_map_dump_args, execute_perf_replay_args, execute_perf_step_args,
    execute_replay_args,
};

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
    /// Own liquidation map (map producer 7) per instant over the lake (PLAN I38-b C90-17).
    #[command(subcommand)]
    Liqmap(LiqMapCommand),
    /// Level state machine events per sTF close over the lake (PLAN I24 C40-10 evidence).
    #[command(subcommand)]
    Lsm(LsmCommand),
    /// Kernel stage timing over the lake (ARCHITECTURE.md §5-10, C40-11).
    #[command(subcommand)]
    Perf(PerfCommand),
    /// Recipe packages (ARCHITECTURE.md §9 `strategies/packages`, PLAN I27 C50-08).
    #[command(subcommand)]
    Recipe(RecipeCommand),
    /// Full strategy bundles: compile/verify complete IR without activation.
    #[command(subcommand)]
    Bundle(bundle_cli::BundleCommand),
    /// Kernel replay over the lake from a pre-registered run manifest (PLAN I26 C50-14).
    Replay(ReplayArgs),
    /// Ablation arms over a pre-registered real window (PLAN I30 C70-10).
    #[command(subcommand)]
    Ablation(AblationCommand),
    /// Holdout ledger: verify, declare RESEARCH/VALIDATION rows (ARCHITECTURE.md §3-2 row d).
    #[command(subcommand)]
    Holdout(holdout_cli::HoldoutCommand),
    /// Capture-only public market-data recorder (feature `live`, ARCHITECTURE.md §3-3, PLAN I34-a
    /// C80-11). `--dry-run` prints the plan and opens no connection; `--run` starts the recorder
    /// (public GET/WS only), which needs 대표님 approval (OWN-L).
    #[cfg(feature = "live")]
    Record(RecordArgs),
    /// Resident paper-shadow decisions through the shared Kernel and public-data recorder.
    #[cfg(feature = "live")]
    Resident(ResidentArgs),
    /// Verify caller-pinned native COLD owners read-only; never starts a resident or writer.
    #[cfg(feature = "live")]
    ColdVerify(cold_verify_cli::ColdVerifyArgs),
    /// Read a closed native Tape's original prefix under its existing writer leases.
    #[cfg(feature = "live")]
    ColdSourcePins(cold_source_pins::ColdSourcePinsArgs),
}

#[cfg(feature = "live")]
#[derive(Debug,Args)]
#[command(group(clap::ArgGroup::new("resident_mode").required(true).args(["dry_run","run"])))]
struct ResidentArgs {
    #[arg(long)]
    dry_run:bool,
    /// Starts public market-data IO and internal shadow only; lifecycle ingress is ./ctl.
    #[arg(long,requires_all=["run_for","report"])]
    run:bool,
    #[arg(long,default_value="config/v3/resident.toml")]
    config:PathBuf,
    #[arg(long,default_value=".")]
    root:PathBuf,
    #[arg(long="for",conflicts_with="dry_run",value_parser=parse_run_duration)]
    run_for:Option<crypto_domain::num::Dur>,
    #[arg(long,conflicts_with="dry_run")]
    report:Option<PathBuf>,
}

#[cfg(feature = "live")]
#[derive(Debug, Args)]
#[command(group(clap::ArgGroup::new("record_mode").required(true).args(["dry_run", "run"])))]
struct RecordArgs {
    /// Print endpoints, streams, request weight, rollups, storage budget and retention; connect
    /// to nothing, write nothing.
    #[arg(long)]
    dry_run: bool,
    /// Start the recorder (OWN-L approval): Tape (row h) and rollup staging (row g) under the
    /// storage policy's zone caps and watermark guard, until --for elapses, `<report>.stop`
    /// appears, Ctrl-C, or the census reaches W4; then the JSON report is written.
    #[arg(long, requires_all = ["run_for", "report"])]
    run: bool,
    /// Run length, `<positive integer><s|m|h|d>` (e.g. 10m, 24h).
    #[arg(long = "for", conflicts_with = "dry_run", value_parser = parse_run_duration)]
    run_for: Option<crypto_domain::num::Dur>,
    /// Report JSON path; the stop file is this path + `.stop`.
    #[arg(long, conflicts_with = "dry_run")]
    report: Option<PathBuf>,
    /// Storage policy (rows f · g · h, zones, `[preflight]`, `[census]`, `[[watermark]]`).
    #[arg(long, default_value = "config/v3/storage_policy.toml")]
    policy: PathBuf,
    /// ARCHITECTURE.md (the watermark census is the `maintain --once` census).
    #[arg(long, default_value = "ARCHITECTURE.md")]
    arch: PathBuf,
    /// Repository root the policy locations are relative to.
    #[arg(long, default_value = ".")]
    root: PathBuf,
}

/// `--for` value: the storage policy duration grammar (`crypto_store::retention::DurationMs`).
#[cfg(feature = "live")]
fn parse_run_duration(text: &str) -> Result<crypto_domain::num::Dur, String> {
    let ms = crypto_store::retention::DurationMs::parse(text)?;
    crypto_domain::num::Dur(ms.0)
        .checked_mul(crypto_domain::num::Dur::MILLISECOND.0)
        .map_err(|error| error.to_string())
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
    /// Create a verified, byte-preserving checkpoint copy; stopped writer required; no removal.
    #[cfg(feature = "live")]
    PackCheckpoint(checkpoint_pack_cli::CheckpointPackArgs),
    /// Authenticate original/copy dependencies and print a retention plan. No file removal.
    #[cfg(feature = "live")]
    PlanCheckpoints(checkpoint_pack_cli::CheckpointPlanArgs),
    /// Apply an explicitly approved checkpoint replacement plan; preserves logical identities.
    #[cfg(feature = "live")]
    RetireCheckpoints(checkpoint_pack_cli::CheckpointRetireArgs),
    /// Durably cancel one prepared checkpoint retirement; never removes a new original.
    #[cfg(feature = "live")]
    CancelCheckpointRetirement(checkpoint_pack_cli::CheckpointCancelArgs),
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
        #[cfg(feature = "live")]
        Command::Archive(ArchiveCommand::PackCheckpoint(args)) => checkpoint_pack_cli::execute(args),
        #[cfg(feature = "live")]
        Command::Archive(ArchiveCommand::PlanCheckpoints(args)) => checkpoint_pack_cli::execute_plan(args),
        #[cfg(feature = "live")]
        Command::Archive(ArchiveCommand::RetireCheckpoints(args)) => checkpoint_pack_cli::execute_retire(args),
        #[cfg(feature = "live")]
        Command::Archive(ArchiveCommand::CancelCheckpointRetirement(args)) => checkpoint_pack_cli::execute_cancel(args),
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
        Command::Liqmap(LiqMapCommand::Dump(args)) => execute_liqmap_dump_args(args),
        Command::Lsm(LsmCommand::Dump(args)) => execute_lsm_dump_args(args),
        Command::Perf(PerfCommand::Step(args)) => execute_perf_step_args(args),
        Command::Perf(PerfCommand::Replay(args)) => execute_perf_replay_args(args),
        Command::Recipe(command) => execute_recipe(command),
        Command::Bundle(command) => bundle_cli::execute_bundle(command),
        Command::Replay(args) => execute_replay_args(args),
        Command::Ablation(AblationCommand::Check(args)) => execute_ablation_check_args(args),
        Command::Holdout(command) => holdout_cli::execute_holdout(command),
        #[cfg(feature = "live")]
        Command::Record(args) if args.run => execute_record_run_args(&args),
        #[cfg(feature = "live")]
        Command::Record(args) => execute_record_dry_run(&args),
        #[cfg(feature = "live")]
        Command::Resident(args) => execute_resident_args(&args),
        #[cfg(feature = "live")]
        Command::ColdVerify(args) => cold_verify_cli::execute_cold_verify(&args),
        #[cfg(feature = "live")]
        Command::ColdSourcePins(args) => cold_source_pins::read_closed_native_tape_pins(&args),
    }
}

#[cfg(feature = "live")]
fn execute_resident_args(args:&ResidentArgs)->anyhow::Result<ExitCode> {
    use crypto_runtime::live::recorder::resident::command::{
        ResidentRunCommand,build_resident_plan,execute_resident_command,
    };
    if args.dry_run {
        println!("{}",serde_json::to_string_pretty(&build_resident_plan(&args.config,&args.root)?)?);
        return Ok(ExitCode::SUCCESS);
    }
    let (Some(duration),Some(path))=(args.run_for,args.report.as_ref()) else {
        anyhow::bail!("resident --run needs --for and --report");
    };
    anyhow::ensure!(!path.try_exists()?,"resident report already exists; use a new lifecycle report");
    let root=args.root.canonicalize()?;
    let report_path=crypto_runtime::live::recorder::resident::config::ResidentConfig::validate_report_path(&root,path)?;
    let parent=report_path.parent().context("resident report directory missing")?;
    std::fs::create_dir_all(parent)?;
    anyhow::ensure!(parent.canonicalize()?.starts_with(&root),"resident report link escapes repository");
    let mut stop_file=report_path.clone().into_os_string();stop_file.push(".stop");
    let report=execute_resident_command(&ResidentRunCommand {config_path:args.config.clone(),repo_root:root,
        duration,stop_file:PathBuf::from(stop_file)})?;
    use std::io::Write;
    let mut file=std::fs::OpenOptions::new().write(true).create_new(true).open(&report_path)?;
    file.write_all((serde_json::to_string_pretty(&report)?+"\n").as_bytes())?;file.sync_all()?;
    println!("resident run={} phase={} cuts={} report={}",report.run_key,report.phase,report.committed_cuts,report_path.display());
    Ok(exit_code_for(report.runtime_error.is_none() && matches!(report.stop_reason.as_str(),"DurationElapsed"|"StopFile"|"Interrupted")))
}

/// `record --dry-run`: the recorder plan text (`crypto_runtime::live::recorder`); exit 0, or 2 when
/// the storage policy cannot be read. Opens no connection.
#[cfg(feature = "live")]
fn execute_record_dry_run(args: &RecordArgs) -> anyhow::Result<ExitCode> {
    use crypto_runtime::live::policy::LivePolicy;
    use crypto_runtime::live::recorder::{RecorderPolicy, build_recorder_plan_report};
    anyhow::ensure!(args.dry_run, "record needs --dry-run or --run");
    let storage = crypto_store::retention::load_storage_policy(&args.policy)?;
    let report =
        build_recorder_plan_report(&LivePolicy::initial(), &RecorderPolicy::initial(), &storage)?;
    print!("{report}");
    Ok(ExitCode::SUCCESS)
}

/// `record --run`: runs the recorder (`crypto_runtime::live::recorder::start`), writes the report
/// JSON and prints its summary. Exit 0 = stopped by --for, the stop file or Ctrl-C with no
/// recorder or close error; 1 = report written but the run stopped on a watermark, ended on its
/// own or failed; 2 = refused before start (policy, stop file present, W4 at start, Tape writer
/// lock held).
#[cfg(feature = "live")]
fn execute_record_run_args(args: &RecordArgs) -> anyhow::Result<ExitCode> {
    use crypto_runtime::live::recorder::report::{
        build_record_report_json, build_record_summary_text,
    };
    use crypto_runtime::live::recorder::start::{
        RecordRunCommand, StopReason, execute_record_command,
    };
    let (Some(duration), Some(report_path)) = (args.run_for, args.report.clone()) else {
        anyhow::bail!("record --run needs --for and --report");
    };
    let mut stop_file = report_path.clone().into_os_string();
    stop_file.push(".stop");
    let command = RecordRunCommand {
        policy_path: args.policy.clone(),
        arch_path: args.arch.clone(),
        repo_root: args.root.clone(),
        duration,
        stop_file: PathBuf::from(stop_file),
    };
    let report = execute_record_command(&command)?;
    let document = serde_json::to_string_pretty(&build_record_report_json(&report))?;
    std::fs::write(&report_path, document + "\n")
        .with_context(|| format!("writing {}", report_path.display()))?;
    print!("{}", build_record_summary_text(&report));
    println!("report: {}", report_path.display());
    let clean = report.recorder_error.is_none()
        && report.close_error.is_none()
        && matches!(
            report.stop_reason,
            StopReason::DurationElapsed | StopReason::StopFile | StopReason::Interrupted
        );
    Ok(exit_code_for(clean))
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
