use clap::Args;
use crypto_runtime::live::recorder::resident::command::{
    CheckpointPackCommand, publish_checkpoint_packed_copy,
};
use crypto_store::retention::SystemFreeSpaceProbe;
use std::path::PathBuf;
use std::process::ExitCode;

#[derive(Debug, Args)]
pub struct CheckpointPackArgs {
    #[arg(long, default_value = "config/v3/resident.toml")]
    config: PathBuf,
    #[arg(long, default_value = ".")]
    root: PathBuf,
    /// Exact existing Checkpoint row of the source. Original bytes are retained.
    #[arg(long)]
    source_seq: u64,
    /// Exact existing Checkpoint row of a direct, standalone basis. No chains.
    #[arg(long)]
    basis_seq: u64,
    /// Physical copy ceiling; staging and publication must fit the current zone budget.
    #[arg(long)]
    max_packed_bytes: u64,
    /// Combined allocated byte ceiling for the fixed-width basis index.
    #[arg(long)]
    max_index_bytes: usize,
}

pub fn execute(args: CheckpointPackArgs) -> anyhow::Result<ExitCode> {
    let result = publish_checkpoint_packed_copy(
        &CheckpointPackCommand {
            config_path: args.config,
            repo_root: args.root,
            source_seq: args.source_seq,
            basis_seq: args.basis_seq,
            max_packed_bytes: args.max_packed_bytes,
            max_index_bytes: args.max_index_bytes,
        },
        &SystemFreeSpaceProbe,
    )?;
    println!("{}", serde_json::to_string(&result)?);
    Ok(ExitCode::SUCCESS)
}

#[derive(Debug, Args)]
pub struct CheckpointPlanArgs {
    #[arg(long, default_value = "config/v3/resident.toml")]
    config: PathBuf,
    #[arg(long, default_value = ".")]
    root: PathBuf,
}

pub fn execute_plan(args: CheckpointPlanArgs) -> anyhow::Result<ExitCode> {
    let now_ms = i64::try_from(
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_millis(),
    )?;
    let result =
        crypto_runtime::live::recorder::resident::command::build_checkpoint_maintenance_plan(
            &args.config,
            &args.root,
            now_ms,
        )?;
    println!("{}", serde_json::to_string(&result)?);
    Ok(ExitCode::SUCCESS)
}

#[derive(Debug, Args)]
pub struct CheckpointRetireArgs {
    #[arg(long, default_value = "config/v3/resident.toml")]
    config: PathBuf,
    #[arg(long, default_value = ".")]
    root: PathBuf,
    /// Exact plan digest explicitly authorized for source removal. A copy receipt is not approval.
    #[arg(long)]
    approved_plan: String,
}

pub fn execute_retire(args: CheckpointRetireArgs) -> anyhow::Result<ExitCode> {
    use crypto_runtime::live::recorder::resident::command::{
        CheckpointRetireCommand, execute_approved_checkpoint_retirement,
    };
    let command = CheckpointRetireCommand {
        config_path: args.config,
        repo_root: args.root,
        approved_plan: crypto_domain::ids::Digest32::from_hex(&args.approved_plan)?,
    };
    let now_ms = i64::try_from(
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_millis(),
    )?;
    let outcome = execute_approved_checkpoint_retirement(&command, now_ms, &SystemFreeSpaceProbe)?;
    println!("{}", serde_json::to_string(&outcome)?);
    Ok(ExitCode::SUCCESS)
}

#[derive(Debug, Args)]
pub struct CheckpointCancelArgs {
    #[command(flatten)]
    location: CheckpointPlanArgs,
    /// Exact prepared plan to revoke. This grants no source-removal permission.
    #[arg(long)]
    approved_plan: String,
    /// Revokes the unfinished whole batch; no new original is removed.
    #[arg(long)]
    reason: String,
}

pub fn execute_cancel(args: CheckpointCancelArgs) -> anyhow::Result<ExitCode> {
    use crypto_runtime::live::recorder::resident::command::{
        CheckpointCancelCommand, execute_checkpoint_retirement_cancellation,
    };
    let command = CheckpointCancelCommand {
        config_path: args.location.config,
        repo_root: args.location.root,
        approved_plan: crypto_domain::ids::Digest32::from_hex(&args.approved_plan)?,
        reason: args.reason,
    };
    let now_ms = i64::try_from(
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_millis(),
    )?;
    let result =
        execute_checkpoint_retirement_cancellation(&command, now_ms, &SystemFreeSpaceProbe)?;
    println!("{}", serde_json::to_string(&result)?);
    Ok(ExitCode::SUCCESS)
}
