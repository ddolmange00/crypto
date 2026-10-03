//! Full bundle compiler/verification command. No runtime activation.
use super::exit_code_for;
use clap::{Args, Subcommand};
use crypto_runtime::bundle_cli::{execute_bundle_compile, execute_bundle_verify};
use crypto_runtime::recipe_cli::PackageStatus;
use std::path::PathBuf;
use std::process::ExitCode;

#[derive(Debug, Subcommand)]
pub(super) enum BundleCommand {
    Compile(BundleArgs),
    Verify(BundleArgs),
}

#[derive(Debug, Args)]
pub(super) struct BundleArgs {
    #[arg(long, default_value = "strategies")]
    root: PathBuf,
}

pub(super) fn execute_bundle(command: BundleCommand) -> anyhow::Result<ExitCode> {
    let results = match command {
        BundleCommand::Compile(args) => execute_bundle_compile(&args.root)?,
        BundleCommand::Verify(args) => execute_bundle_verify(&args.root)?,
    };
    let mut clean = true;
    for result in results {
        println!("{}", result.build_line());
        clean &= matches!(
            result.status,
            PackageStatus::Written | PackageStatus::Unchanged | PackageStatus::Match
        );
    }
    Ok(exit_code_for(clean))
}
