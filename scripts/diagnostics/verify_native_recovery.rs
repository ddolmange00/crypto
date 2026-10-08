//! Read-only full original recovery through the resident's native factory and guarded reader.
//! Usage: verify_native_recovery <repo> <config> <cp-seq> <cp-digest> <run-key>
//!        <ledger-last-seq> <chain-ordinal> <chain-head> [tape-stop-after-ms]
//! Holds existing shared writer leases; no transport, writer, fresh source or replica publication.
use std::{
    fs::File,
    path::{Path, PathBuf},
    time::Instant,
};

use anyhow::{Context, ensure};
use crypto_domain::{
    ids::Digest32,
    num::{Dur, Ts},
    symbol::CORE_SYMBOLS,
};
use crypto_runtime::{
    live::recorder::{
        checkpoint::recovery::RecorderRecovery,
        resident::{
            PreparedResident,
            command::{read_resident_inbox_limits, validate_storage_paths},
            config::ResidentConfig,
        },
        start::{build_resident_archive_tape_owner, build_store_sink_config},
    },
    maintain::arch_table::{evaluate_arch_mismatches, read_arch_store_rows},
    recovery::full_state::CheckpointRecovery,
};
use crypto_store::{
    holdout::HoldoutLedger,
    lake::{PublicationBudget, PublicationHistory, PublicationRequest, StagingWindow},
    ledger::{LedgerPolicy, LedgerReader, lock_path_of},
    retention::{compute_file_sha256, parse_storage_policy, validate_storage_policy},
    tape::{TAPE_WRITER_LOCK, TapeReader},
};
use serde_json::{Value, json};

struct Args {
    root: PathBuf,
    config: PathBuf,
    checkpoint_seq: u64,
    checkpoint_digest: Digest32,
    run_key: Digest32,
    last_seq: u64,
    chain_ordinal: u64,
    chain_head: Digest32,
    tape_stop_after_ms: Option<u64>,
}

impl Args {
    fn read() -> anyhow::Result<Self> {
        let args = std::env::args().skip(1).collect::<Vec<_>>();
        ensure!(
            matches!(args.len(), 8 | 9),
            "usage: <repo> <config> <cp-seq> <cp-digest> <run-key> <ledger-last-seq> <chain-ordinal> <chain-head> [tape-stop-after-ms]"
        );
        let root = PathBuf::from(&args[0]).canonicalize()?;
        let out = Self {
            config: ResidentConfig::validate_report_path(&root, Path::new(&args[1]))?,
            root,
            checkpoint_seq: args[2].parse()?,
            checkpoint_digest: Digest32::from_hex(&args[3])?,
            run_key: Digest32::from_hex(&args[4])?,
            last_seq: args[5].parse()?,
            chain_ordinal: args[6].parse()?,
            chain_head: Digest32::from_hex(&args[7])?,
            tape_stop_after_ms: args.get(8).map(|ms| ms.parse()).transpose()?,
        };
        ensure!(
            out.checkpoint_seq > 0
                && out.last_seq >= out.checkpoint_seq
                && out.chain_ordinal <= out.last_seq,
            "invalid original physical/chain bounds"
        );
        ensure!(
            out.tape_stop_after_ms != Some(0),
            "stop delay must be positive"
        );
        Ok(out)
    }
}

fn read_lease(root: &Path, path: &Path) -> anyhow::Result<File> {
    let physical = path.canonicalize()?;
    ensure!(
        physical.starts_with(root),
        "writer lease escapes original root"
    );
    let lease = File::open(&physical)?;
    lease
        .try_lock_shared()
        .with_context(|| format!("original writer must be stopped: {}", path.display()))?;
    Ok(lease)
}

fn file_pins(paths: &[PathBuf]) -> anyhow::Result<Value> {
    paths
        .iter()
        .map(|path| {
            let (sha256, bytes) = compute_file_sha256(path)?;
            Ok(json!({"path":path, "sha256":sha256, "bytes":bytes}))
        })
        .collect::<anyhow::Result<Vec<_>>>()
        .map(Value::Array)
}

/// Measures the original reader only. This neither attaches a writer nor certifies bootstrap stop.
fn verify_tape_interruption(tape: TapeReader, stop_after_ms: u64) -> anyhow::Result<Value> {
    use crypto_store::checkpoint::CheckpointReadControl;
    use std::sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    };
    use std::time::Duration;
    let paths: Vec<_> = tape
        .segments()
        .iter()
        .map(|(_, path)| path.clone())
        .collect();
    let before = file_pins(&paths)?;
    let refused = Arc::new(AtomicBool::new(false));
    let observed = refused.clone();
    let began = Instant::now();
    let control = CheckpointReadControl::new(move || {
        if began.elapsed() >= Duration::from_millis(stop_after_ms) {
            observed.store(true, Ordering::Relaxed);
            Err(std::io::Error::other("diagnostic timed Tape read stop"))
        } else {
            Ok(())
        }
    });
    let result = tape
        .with_read_control(&control)
        .records()
        .try_fold(0, |_, row| row.map(|row| row.tape_seq));
    let elapsed_ms = began.elapsed().as_millis();
    ensure!(
        refused.load(Ordering::Relaxed),
        "original Tape ended before timed stop"
    );
    let error = result
        .err()
        .context("stopped original Tape returned a successful prefix")?;
    ensure!(
        file_pins(&paths)? == before,
        "original Tape bytes changed during interrupted read"
    );
    Ok(
        json!({"stop_after_ms":stop_after_ms, "elapsed_ms":elapsed_ms,
        "stop_to_return_ms":elapsed_ms.saturating_sub(u128::from(stop_after_ms)),
        "error":error.to_string(), "successful_prefix_returned":false,
        "physical_source_pins":before, "physical_source_pins_unchanged":true}),
    )
}

fn read_pin_paths(config: &ResidentConfig, config_path: &Path) -> anyhow::Result<Vec<PathBuf>> {
    let mut paths = vec![
        config_path.to_path_buf(),
        config.genesis_path.clone(),
        config.origin_path.clone(),
        config.ledger_path.clone(),
        config.holdout_ledger.clone(),
        config.storage_policy.clone(),
        config.architecture.clone(),
    ];
    let mut wal = config.ledger_path.clone().into_os_string();
    wal.push("-wal");
    let wal = PathBuf::from(wal);
    if wal.try_exists()? {
        paths.push(wal);
    }
    Ok(paths)
}

fn recovered_report(recovery: &RecorderRecovery<'_>) -> Value {
    let tail = recovery.verified_ledger_tail();
    let inputs = recovery.inputs();
    let state = recovery.kernel().state();
    json!({
        "checkpoint":{
            "seq":recovery.read_checkpoint_pointer().seq,
            "file":recovery.read_checkpoint_pointer().checkpoint().and_then(|cp| cp.state),
            "cut":recovery.read_checkpoint_cut(), "cuts":recovery.checkpoint_cut_count()},
        "ledger_eof":{"physical_last_seq":tail.last_seq, "chain_ordinal":tail.chain.last_seq,
            "chain_head":tail.chain.head},
        "tape_eof":{"physical_range":recovery.verified_tape_range(),
            "prefix":recovery.verified_tape_prefix()},
        "native_state":{
            "completed_steps":recovery.completed_steps(), "last_cut":recovery.last_cut(),
            "matched_suffix_rows":recovery.matched_suffix_rows(),
            "checkpoint_pending_count":inputs.checkpoint_pending_count(),
            "consumed_pending_count":inputs.consumed_pending_count(),
            "applied_suffix_cuts":inputs.applied_cuts(),
            "quarantined_write_ahead_cuts":inputs.write_ahead_cuts(),
            "observed_ingest_seq_lower_bound":inputs.observed_sequence_lower_bound(),
            "has_authenticated_sink_buffers":recovery.has_sink_buffer_checkpoint(),
            "required_publication_start":recovery.required_publication_start(),
            "awaiting_market_reconciliation":recovery.awaiting_market_reconciliation(),
            "open_campaigns":state.campaigns.values().filter(|row| row.is_open()).count(),
            "summary":state.build_summary()},
    })
}

fn read_publications(
    config: &ResidentConfig,
    recovery: &RecorderRecovery<'_>,
    tape: &TapeReader,
    guard: &HoldoutLedger,
    observed_at: Ts,
) -> anyhow::Result<Value> {
    let began = Instant::now();
    let origin = recovery
        .required_publication_start()
        .unwrap_or(Ts(config.seed_at_us));
    let lineage_started = tape
        .records()
        .next()
        .transpose()?
        .context("original Tape lineage start missing")?
        .record
        .envelope
        .received_at;
    let request = PublicationRequest {
        lake_root: &config.lake_root,
        window: StagingWindow {
            t0_us: origin.0.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
            t1_us: observed_at.0.div_euclid(Dur::MINUTE.0) * Dur::MINUTE.0,
        },
        cutoff_us: observed_at.0,
        budget: PublicationBudget {
            max_rows: config.max_snapshot_entries,
            max_files: config.max_snapshot_entries,
            max_jobs: config.max_snapshot_entries,
            max_bytes: config.max_checkpoint_file_bytes,
        },
    };
    let history = PublicationHistory::load_for_capture_controlled(
        &request,
        guard,
        &format!("resident-{}", recovery.kernel().read_run_key().0.to_hex()),
        lineage_started.0,
        &Default::default(),
    )?;
    let trades = CORE_SYMBOLS
        .into_iter()
        .map(|symbol| history.trade_rows(symbol).count())
        .sum::<usize>();
    Ok(
        json!({"status":"AUTHENTICATED_POSITIVE_PUBLICATIONS_READ_ONLY",
        "window":history.window(), "row_availability_cutoff_us":history.availability_cutoff_us(),
        "lineage_started_us":lineage_started.0, "retained_trade_rows":trades,
        "elapsed_ms":began.elapsed().as_millis(),
        "missing_rows_are_not_coverage_proof":true, "attached_to_store":false,
        "market_reconciliation_completed":false}),
    )
}

fn main() -> anyhow::Result<()> {
    use crypto_runtime::live::clock::{SystemWallClock, WallClock};
    let args = Args::read()?;
    let began = Instant::now();
    let observed_at = SystemWallClock.read_now();
    let (config, config_sha, config_bytes) =
        ResidentConfig::read_source_config_pin(&args.config, &args.root)?;
    let storage = parse_storage_policy(&std::fs::read_to_string(&config.storage_policy)?)?;
    ensure!(
        validate_storage_policy(&storage).is_empty(),
        "invalid storage policy"
    );
    let arch = read_arch_store_rows(&std::fs::read_to_string(&config.architecture)?)
        .map_err(anyhow::Error::msg)?;
    ensure!(
        evaluate_arch_mismatches(&storage, &arch)
            .mismatches
            .is_empty(),
        "storage policy differs from ARCH"
    );
    validate_storage_paths(&config, &storage, &args.root)?;
    let sink_config = build_store_sink_config(&storage, &args.root, "readonly-recovery")?;
    let archive = build_resident_archive_tape_owner(&storage, &args.root, &sink_config)?;
    let _ledger_lease = read_lease(&args.root, &lock_path_of(&config.ledger_path))?;
    let _tape_lease = read_lease(&args.root, &sink_config.tape_root.join(TAPE_WRITER_LOCK))?;
    let archive_lock = archive.archive.root.join(TAPE_WRITER_LOCK);
    let _archive_lease = if archive_lock.try_exists()? {
        Some(read_lease(&args.root, &archive_lock)?)
    } else {
        None
    };
    let paths = read_pin_paths(&config, &args.config)?;
    let before = file_pins(&paths)?;
    let ledger = LedgerReader::open(&config.ledger_path, &LedgerPolicy::default())?;
    let original_tail = ledger.verify()?;
    ensure!(
        ledger.meta().genesis.0 == args.run_key
            && original_tail.last_seq == args.last_seq
            && original_tail.chain.last_seq == args.chain_ordinal
            && original_tail.chain.head == args.chain_head,
        "original RunKey/ledger pin differs"
    );
    let pointer = ledger
        .read_row(args.checkpoint_seq)?
        .and_then(|row| row.checkpoint())
        .and_then(|cp| cp.state)
        .context("original full checkpoint pointer missing")?;
    ensure!(
        pointer.sha256 == args.checkpoint_digest,
        "original checkpoint digest pin differs"
    );
    let source_started = Instant::now();
    let mut prepared = PreparedResident::read_original(&config, &Default::default())?;
    let original_ms = source_started.elapsed().as_millis();
    prepared.genesis().validate_ledger(&ledger)?;
    let identity = json!({"run_key":prepared.genesis().run_key(),
        "fingerprint":prepared.genesis().fingerprint().digest()?,
        "seed_at_us":prepared.genesis().seed_at().0});
    eprintln!("read-only recovery phase=original-owners elapsed_ms={original_ms}");
    let tape_started = Instant::now();
    let tape = TapeReader::open_with_archive(
        &sink_config.tape_root,
        &archive.sealed_root,
        &archive.limits,
        &archive.archive,
    )?;
    if let Some(stop_after_ms) = args.tape_stop_after_ms {
        let interruption = verify_tape_interruption(tape, stop_after_ms)?;
        ensure!(
            ledger.verify()? == original_tail,
            "original ledger changed during interrupted read"
        );
        ensure!(
            file_pins(&read_pin_paths(&config, &args.config)?)? == before,
            "original durable sources changed during interrupted read"
        );
        ensure!(
            compute_file_sha256(&args.config)? == (config_sha, config_bytes),
            "config changed after bounded parse"
        );
        println!(
            "{}",
            json!({"schema":"crypto.diagnostic.native_tape_interruption.v1",
            "status":"VERIFIED_READ_ONLY", "scope":"ORIGINAL_TAPE_RECORD_READER_ONLY",
            "native_identity":identity, "interruption":interruption,
            "source_file_pins":before, "source_pins_unchanged":true,
            "original_or_ledger_writes":0, "writer_attached":false, "transport_started":false,
            "whole_bootstrap_stop_verified":false, "operating_resume_verified":false})
        );
        return Ok(());
    }
    let tape_last = tape
        .records()
        .try_fold(0, |_, row| row.map(|row| row.tape_seq))?;
    ensure!(tape_last > 0, "original Tape must be nonempty");
    let tape_ms = tape_started.elapsed().as_millis();
    eprintln!("read-only recovery phase=tape-range elapsed_ms={tape_ms}");
    let guard = HoldoutLedger::load(&config.holdout_ledger)?;
    let limits = config.checkpoint_limits();
    let recovery_started = Instant::now();
    let recovery = prepared.recover_recorder_guarded_observed(
        &CheckpointRecovery {
            ledger: &ledger,
            checkpoint_root: &config.checkpoint_root,
            checkpoint_seq: args.checkpoint_seq,
            tape: &tape,
            tape_range: Some((1, tape_last)),
            artifact_limits: limits.artifact,
            kernel_limits: limits.kernel,
            read_control: Default::default(),
        },
        limits.live,
        &guard,
        read_resident_inbox_limits(),
    )?;
    let recovery_ms = recovery_started.elapsed().as_millis();
    let publications = read_publications(&config, &recovery, &tape, &guard, observed_at)?;
    ensure!(
        recovery.verified_ledger_tail() == original_tail && ledger.verify()? == original_tail,
        "original ledger changed during recovery"
    );
    ensure!(
        file_pins(&read_pin_paths(&config, &args.config)?)? == before,
        "original durable source files changed during recovery"
    );
    ensure!(
        compute_file_sha256(&args.config)? == (config_sha, config_bytes),
        "config changed after bounded parse"
    );
    println!(
        "{}",
        json!({
            "schema":"crypto.diagnostic.native_original_recovery.v1", "status":"VERIFIED_READ_ONLY",
            "scope":"ORIGINAL_DURABLE_RECOVERY_BEFORE_MARKET_RECONCILIATION",
            "native_identity":identity, "recovery":recovered_report(&recovery),
            "positive_publications":publications,
            "source_file_pins":before, "source_pins_unchanged":true,
            "original_or_ledger_writes":0, "writer_attached":false, "transport_started":false,
            "cold_replica_verified":false, "operating_resume_verified":false,
            "timings_ms":{"original_owners":original_ms, "tape_range":tape_ms,
                "recorder_recovery":recovery_ms, "total":began.elapsed().as_millis()},
        })
    );
    Ok(())
}
