//! `crypto-runtime` command line. Argument parsing and output only; the work is in the library
//! (`crypto_runtime::maintain`, `crypto_runtime::archive`).
//!
//! Exit codes (every subcommand):
//! - 0 = clean plan / sealed and verified job / verified copy;
//! - 1 = the check ran and found a difference: plan defects or ARCH mismatch (`maintain --plan`),
//!   archive copy different from its record (`archive verify`, and `archive seal` whose copy
//!   failed verification: originals kept, job recorded `failed`, the next seal retries);
//! - 2 = refused or failed before a result: unreadable input, policy with defects, unknown store,
//!   store row that disagrees with ARCHITECTURE.md §3-2 (`archive seal`), non-archivable class,
//!   duplicate source, source outside the store row's locations, invalid request, StorageBudget
//!   shortfall, I/O error, clap usage error.
#![forbid(unsafe_code)]

use std::path::PathBuf;
use std::process::ExitCode;
use std::time::{SystemTime, UNIX_EPOCH};

use anyhow::Context;
use clap::{Args, Parser, Subcommand};
use crypto_runtime::archive::{
    SealCommand, build_seal_line, build_verify_line, execute_archive_seal, validate_archive_job,
};
use crypto_runtime::error::StorageCommandError;
use crypto_runtime::maintain::{build_plan, build_plan_report};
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
}

#[derive(Debug, Args)]
struct MaintainArgs {
    /// Print the read-only storage plan; exit 1 on any contract defect or ARCH mismatch.
    #[arg(long, required = true)]
    plan: bool,
    #[arg(long, default_value = "config/v3/storage_policy.toml")]
    policy: PathBuf,
    #[arg(long, default_value = "ARCHITECTURE.md")]
    arch: PathBuf,
    /// Repository root the policy locations are relative to.
    #[arg(long, default_value = ".")]
    root: PathBuf,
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
    /// Storage policy row id (ARCHITECTURE.md §3-2 `#`); decides class and policy_id.
    #[arg(long)]
    store: String,
    /// Partition, `/`-separated segments of [A-Za-z0-9_=.-] (`date=2026-09-24`).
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
        Command::Maintain(args) => {
            let plan = build_plan(&args.policy, &args.arch, &args.root)?;
            print!("{}", build_plan_report(&plan));
            Ok(exit_code_for(plan.is_clean()))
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
    }
}

fn exit_code_for(ok: bool) -> ExitCode {
    if ok {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}

/// Wall clock for the archive job (runtime side, never the kernel).
fn read_clock_ms() -> anyhow::Result<i64> {
    let elapsed = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .context("system clock is before 1970")?;
    i64::try_from(elapsed.as_millis()).context("clock milliseconds exceed i64")
}
