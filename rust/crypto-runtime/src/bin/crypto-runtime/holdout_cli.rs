//! `crypto-runtime holdout {verify,declare}` (ARCHITECTURE.md §3-2 row d: after the seed this
//! binary is the ledger's single writer; STRATEGY EVID-00 "분류 4값"). `declare` appends one
//! RESEARCH or VALIDATION row through `crypto_store::holdout::append_declaration`, which verifies
//! the whole new ledger before writing. The opening events (`open`, `freeze`, `declare-forward`)
//! are later slices (PLAN I33-p).
use std::path::PathBuf;
use std::process::ExitCode;
use std::time::{SystemTime, UNIX_EPOCH};

use clap::{Args, Subcommand, ValueEnum};
use crypto_domain::symbol::Symbol;
use crypto_runtime::dump::parse_minute_instant;
use crypto_store::holdout::{Declaration, DeclaredKind, HoldoutLedger, append_declaration};

#[derive(Debug, Subcommand)]
pub enum HoldoutCommand {
    /// Verify the ledger and print `chain=ok …` (the line `crypto_etl holdout verify` prints).
    Verify(HoldoutVerifyArgs),
    /// Append one RESEARCH or VALIDATION row (closed window, venue `*`, identity null).
    Declare(HoldoutDeclareArgs),
}

#[derive(Debug, Args)]
pub struct HoldoutVerifyArgs {
    #[arg(long, default_value = "config/v3/holdout_ledger.jsonl")]
    ledger: PathBuf,
}

#[derive(Debug, Clone, Copy, ValueEnum)]
enum KindArg {
    Research,
    Validation,
}

#[derive(Debug, Args)]
pub struct HoldoutDeclareArgs {
    #[arg(long, default_value = "config/v3/holdout_ledger.jsonl")]
    ledger: PathBuf,
    #[arg(long, value_enum)]
    kind: KindArg,
    /// Row id `[A-Z0-9][A-Z0-9-]*`, unique in the ledger.
    #[arg(long)]
    id: String,
    /// Opening unit (VALIDATION only).
    #[arg(long)]
    unit: Option<String>,
    /// Core codes in rank order, comma separated (`BTC,ETH,SOL,XRP`).
    #[arg(long, value_delimiter = ',')]
    symbols: Vec<String>,
    /// Window start, RFC 3339 UTC on the 1-minute grid (`2021-08-01T00:00:00Z`).
    #[arg(long)]
    from: String,
    /// Window end (exclusive), same form.
    #[arg(long)]
    to: String,
    #[arg(long)]
    reason: String,
    /// Evidence path(s) of the decision.
    #[arg(long)]
    source: String,
}

pub fn execute_holdout(command: HoldoutCommand) -> anyhow::Result<ExitCode> {
    match command {
        HoldoutCommand::Verify(args) => {
            let ledger = HoldoutLedger::load(&args.ledger)?;
            println!("{}", ledger.summary().status_line());
            Ok(ExitCode::SUCCESS)
        }
        HoldoutCommand::Declare(args) => {
            let declaration = build_declaration(&args)?;
            let summary = append_declaration(&args.ledger, &declaration)?;
            println!(
                "holdout declare id={} {} last_sha256={}",
                declaration.id,
                summary.status_line(),
                summary.last_sha256
            );
            Ok(ExitCode::SUCCESS)
        }
    }
}

fn build_declaration(args: &HoldoutDeclareArgs) -> anyhow::Result<Declaration> {
    let symbols = args
        .symbols
        .iter()
        .map(|code| Symbol::parse(code.trim()))
        .collect::<Result<Vec<_>, _>>()?;
    let now_us = i64::try_from(SystemTime::now().duration_since(UNIX_EPOCH)?.as_micros())?;
    Ok(Declaration {
        kind: match args.kind {
            KindArg::Research => DeclaredKind::Research,
            KindArg::Validation => DeclaredKind::Validation,
        },
        id: args.id.clone(),
        unit: args.unit.clone(),
        symbols,
        t0_us: parse_minute_instant("from", &args.from)?,
        t1_us: parse_minute_instant("to", &args.to)?,
        reason: args.reason.clone(),
        source: args.source.clone(),
        now_us,
    })
}
