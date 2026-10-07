//! Independent original Tape pins; no writer, transport, recovery, or replica receipt.
use std::fs::File;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use anyhow::{Context, ensure};
use clap::Args;
use crypto_runtime::live::recorder::resident::command::validate_storage_paths;
use crypto_runtime::live::recorder::resident::config::ResidentConfig;
use crypto_runtime::live::recorder::start::{
    build_resident_archive_tape_owner, build_store_sink_config,
};
use crypto_store::ledger::lock_path_of;
use crypto_store::retention::compute_file_sha256;
use crypto_store::tape::{SegmentEnd, TAPE_CATALOG_FILE, TAPE_WRITER_LOCK, TapePrefix, TapeReader};
use serde_json::{Value, json};

use super::cold_verify_cli::{read_control_file, read_storage_authority};

#[derive(Debug, Args)]
pub struct ColdSourcePinsArgs {
    /// Accessible original repository, containing the closed native writer leases.
    #[arg(long)]
    root: PathBuf,
    /// Original config, relative to the original repository.
    #[arg(long)]
    config: PathBuf,
    #[arg(long)]
    policy: PathBuf,
    #[arg(long)]
    arch: PathBuf,
}

fn read_confined_original(root: &Path, path: &Path) -> anyhow::Result<PathBuf> {
    let physical = path
        .canonicalize()
        .with_context(|| format!("existing original path {}", path.display()))?;
    ensure!(
        physical.starts_with(root),
        "original path escapes repository"
    );
    Ok(physical)
}

fn read_shared_writer_lease(root: &Path, path: &Path) -> anyhow::Result<File> {
    let physical = read_confined_original(root, path)?;
    let lease = File::open(&physical)
        .with_context(|| format!("existing native writer lease {}", path.display()))?;
    lease
        .try_lock_shared()
        .with_context(|| format!("native source writer must be closed: {}", path.display()))?;
    Ok(lease)
}

fn read_original_file_pins(
    root: &Path,
    mut paths: Vec<PathBuf>,
    max_files: usize,
) -> anyhow::Result<Vec<Value>> {
    paths.sort();
    paths.dedup();
    ensure!(
        paths.len() <= max_files,
        "original file pin count exceeds caller budget"
    );
    paths
        .into_iter()
        .map(|path| {
            let physical = read_confined_original(root, &path)?;
            let relative = physical
                .strip_prefix(root)
                .context("original pinned file escapes repository")?;
            let (sha256, bytes) = compute_file_sha256(&physical)?;
            Ok(json!({"path":relative, "sha256":sha256, "bytes":bytes}))
        })
        .collect()
}

/// The existing scan authenticates catalogs, native containers, physical continuity and
/// prefix bytes. The OS leases prevent a concurrent native writer for the whole inspection.
pub fn read_closed_native_tape_pins(args: &ColdSourcePinsArgs) -> anyhow::Result<ExitCode> {
    let root = args.root.canonicalize().context("original repository")?;
    ensure!(root.is_dir(), "original repository must be a directory");
    let config_path = read_control_file(&root, &args.config, None)?;
    let (config, config_sha256, config_bytes) =
        ResidentConfig::read_source_config_pin(&config_path, &root)?;
    let policy_path = read_control_file(&root, &args.policy, None)?;
    let arch_path = read_control_file(&root, &args.arch, None)?;
    let storage = read_storage_authority(&policy_path, &arch_path, config.max_snapshot_text_bytes)?;
    validate_storage_paths(&config, &storage, &root)?;
    let sink = build_store_sink_config(&storage, &root, "cold-source-pins")?;
    let archive = build_resident_archive_tape_owner(&storage, &root, &sink)?;
    for path in [&sink.tape_root, &archive.sealed_root] {
        ensure!(
            read_confined_original(&root, path)?.is_dir(),
            "original Tape owner must be a directory"
        );
    }
    if archive.archive.root.try_exists()? {
        ensure!(
            read_confined_original(&root, &archive.archive.root)?.is_dir(),
            "original archive owner must be a directory"
        );
    }
    let _ledger_lease = read_shared_writer_lease(&root, &lock_path_of(&config.ledger_path))?;
    let _tape_lease = read_shared_writer_lease(&root, &sink.tape_root.join(TAPE_WRITER_LOCK))?;
    let archive_lock = archive.archive.root.join(TAPE_WRITER_LOCK);
    let _archive_lease = match archive_lock.try_exists()? {
        true => Some(read_shared_writer_lease(&root, &archive_lock)?),
        false => None,
    };
    let reader = TapeReader::open_with_archive(
        &sink.tape_root,
        &archive.sealed_root,
        &archive.limits,
        &archive.archive,
    )?;
    ensure!(
        reader.segments().len() <= config.max_snapshot_entries.saturating_sub(4),
        "original segment pin count exceeds caller budget"
    );
    let mut prefix = TapePrefix::new(1)?;
    let segments = reader.scan_with_prefix(Some(&mut prefix))?;
    ensure!(
        !segments.is_empty() && segments.iter().all(|s| s.end == SegmentEnd::Terminated),
        "native Tape must contain only terminated original segments"
    );
    let first = segments
        .iter()
        .find_map(|segment| segment.seqs.map(|range| range.0));
    let last = segments
        .iter()
        .rev()
        .find_map(|segment| segment.seqs.map(|range| range.1))
        .context("native Tape EOF must be nonempty")?;
    ensure!(first == Some(1), "native Tape must begin at physical seq1");
    let mut pin_paths = vec![
        config_path.clone(),
        config.genesis_path.clone(),
        config.origin_path.clone(),
        archive.sealed_root.join(TAPE_CATALOG_FILE),
    ];
    ensure!(
        segments.len() <= config.max_snapshot_entries.saturating_sub(pin_paths.len()),
        "original segment pin count exceeds caller budget"
    );
    pin_paths.extend(segments.iter().map(|segment| segment.path.clone()));
    let source_files = read_original_file_pins(&root, pin_paths, config.max_snapshot_entries)?;
    let config_relative = config_path
        .strip_prefix(&root)
        .context("original config namespace")?;
    let config_pin = source_files
        .iter()
        .find(|file| file["path"] == json!(config_relative))
        .context("original config file pin missing")?;
    ensure!(
        config_pin["sha256"] == config_sha256 && config_pin["bytes"] == config_bytes,
        "original config changed after its bounded parse"
    );
    let report = json!({
        "schema":"crypto.v3.native_tape_pins.v1",
        "status":"ORIGINAL_CLOSED_TAPE_VERIFIED",
        "repository_origin":root,
        "config_origin":args.config,
        "config_sha256":config_sha256,
        "config_bytes":config_bytes,
        "active_tape_origin":sink.tape_root,
        "sealed_tape_origin":archive.sealed_root,
        "archive_origin":archive.archive.root,
        "tape_first":1,
        "tape_last":last,
        "tape_prefix_digest":prefix.digest,
        "physical_segments":segments.len(),
        "all_segments_terminated":true,
        "source_files":source_files,
        "ledger_snapshot_verified":false,
        "resident_recovery_verified":false,
        "replica_receipt_consumed":false,
    });
    let mut stdout = std::io::stdout().lock();
    serde_json::to_writer(&mut stdout, &report)?;
    writeln!(stdout)?;
    Ok(ExitCode::SUCCESS)
}
