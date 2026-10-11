//! Explicit resident assembly. Source authentication precedes writer attachment or public IO.
mod bootstrap;
mod checkpoint_cancellation;
mod checkpoint_retention;
mod checkpoint_retirement;
mod packing;
mod position_config;
mod position_run;
mod preparation;
use bootstrap::BootstrapProgress;
pub use checkpoint_cancellation::{
    CheckpointCancelCommand, execute_checkpoint_retirement_cancellation,
};
pub use checkpoint_retention::{
    CheckpointMaintenanceItem, CheckpointMaintenancePlan, build_checkpoint_maintenance_plan,
};
pub use checkpoint_retirement::{CheckpointRetireCommand, execute_approved_checkpoint_retirement};
pub use packing::{
    CheckpointPackCommand, PackedCheckpointPublication, publish_checkpoint_packed_copy,
};
use preparation::{checkpoint_limits, prepare, publish_original_inputs, read_pinned};
#[cfg(test)]
pub(super) use position_run::arm_restart_catchup;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use crypto_domain::{
    num::{Dur, Ts},
    snapshot::SnapshotLimits,
};
use crypto_store::checkpoint::CheckpointLimits;
use crypto_store::holdout::HoldoutLedger;
use crypto_store::lake::{
    PublicationBudget, PublicationHistory, PublicationRequest, StagingWindow,
};
use crypto_store::ledger::{
    LedgerOptions, LedgerPolicy, LedgerReader, LedgerWriter, LockOwner, Watermark,
};
use crypto_store::readmodel::{ReadModelPolicy, ReadModelWriter};
use crypto_store::retention::{StoragePolicy, SystemFreeSpaceProbe, load_storage_policy};
use serde::Serialize;
use tokio::sync::watch;

use super::{
    PreparedResident, ResidentGenesis, ResidentSeed,
    config::ResidentConfig,
    services::{FreshResidentSession, ResidentFresh, ResidentRecovery, ResidentServices},
};
use crate::control::{ControlReadLimits, ControlReader};
use crate::kernel::{
    ledger::WriterSink, snapshot::KernelSnapshotLimits, state::snapshot::CampaignSnapshotLimits,
};
use crate::live::recorder::{
    checkpoint::{RecorderCheckpointLimits, recovery::RecoveryDecisionRun},
    core::RecorderCore,
    run::{RecorderRunEnd, driver::RecorderLoopDriver, execute_recorder_loop},
    session::DecisionSession,
    sink::StoreRollupSink,
    start::{
        STOP_FILE_POLL, StopConditions, StopReason, StorageWatch,
        build_resident_archive_tape_owner, build_storage_watch, build_store_sink_config,
        read_watermark_sample,
    },
};
use crate::live::{
    clock::{SystemWallClock, WallClock},
    error::LiveError,
};
use crate::projection::{ProjectionPolicy, ProjectionPublisher};
use crate::recovery::full_state::CheckpointRecovery;
use crypto_shadow::protection::ProtectionSnapshotLimits;

fn fail(error: impl std::fmt::Display) -> LiveError {
    LiveError::frame(format!("resident: {error}"))
}

/// Shared native inbox reader bounds; returning them opens no inbox or connection.
pub fn read_resident_inbox_limits() -> ControlReadLimits {
    ControlReadLimits {
        max_file_bytes: 50 << 20,
        max_rows: 256,
        max_text_bytes: 256 << 10,
        max_single_text_bytes: 8192,
        busy_timeout: std::time::Duration::from_millis(50),
    }
}

pub struct ResidentRunCommand {
    pub config_path: PathBuf,
    pub repo_root: PathBuf,
    pub duration: Dur,
    pub stop_file: PathBuf,
}

#[derive(Serialize)]
pub struct ResidentRunReport {
    pub schema: &'static str,
    pub capture_id: String,
    pub run_key: String,
    pub started_at_us: i64,
    pub ended_at_us: i64,
    pub stop_reason: String,
    pub phase: String,
    pub confirmed_phase: String,
    pub decision_at_us: Option<i64>,
    pub committed_cuts: u64,
    pub pending_events: usize,
    pub decision_hash: String,
    pub kill_epoch: u64,
    pub authority_mode: String,
    pub checkpoint_writes: u64,
    pub projection_error: Option<String>,
    pub control_reason: Option<String>,
    pub runtime_error: Option<String>,
    pub economics: crate::kernel::economics::EconomicReport,
    pub tape_maintenance: serde_json::Value,
    pub ledger_maintenance: serde_json::Value,
    pub checkpoint_observation: serde_json::Value,
}

/// Read-only authenticated plan. No lock, file publication, control command or transport.
pub fn build_resident_plan(
    config_path: &Path,
    root: &Path,
) -> Result<serde_json::Value, LiveError> {
    let config = ResidentConfig::read(config_path, root).map_err(fail)?;
    let repo_root = root.canonicalize().map_err(fail)?;
    let storage = load_storage_policy(&config.storage_policy).map_err(fail)?;
    validate_storage_paths(&config, &storage, &repo_root)?;
    let pinned = read_pinned(&config)?;
    let prepared = prepare(&config, pinned.as_ref(), &Default::default())?;
    let observed = SystemWallClock.read_now();
    let seed_readiness = prepared.read_seed_readiness().map_err(fail)?;
    let sample = read_watermark_sample(
        &storage,
        &config.architecture,
        &repo_root,
        &SystemFreeSpaceProbe,
        observed,
    );
    let bootstrap_budget = if pinned.is_some() {
        None
    } else {
        Some(
            preparation::validate_original_budget(
                &config,
                &storage,
                &repo_root,
                &SystemFreeSpaceProbe,
            )
            .map(|()| "PASS".to_string())
            .unwrap_or_else(|error| format!("REFUSED: {error}")),
        )
    };
    Ok(
        serde_json::json!({"schema":"crypto.v3.resident_plan.v1","run_key":prepared.genesis().run_key().0.to_hex(),
        "seed_at_us":prepared.genesis().seed_at().0,"fingerprint":prepared.genesis().fingerprint().digest().map_err(fail)?.to_hex(),
        "symbols":crypto_domain::symbol::CORE_SYMBOLS,"stfs":config.stfs,
        "ledger":config.ledger_path,"checkpoint_root":config.checkpoint_root,"readmodel_root":config.readmodel_root,
        "genesis_pinned":pinned.is_some(),"fresh_authority":"KILL_ENTRIES","private_execution":false,
        "observed_at_us":observed.0,"seed_age_us":observed.0.checked_sub(config.seed_at_us),
        "seed_readiness":seed_readiness,
        "storage_watermark":format!("{:?}",sample.watermark),"storage_reasons":sample.reasons,
        "free_bytes":sample.free_bytes,"budget_used":sample.budget_used,"budget_total":sample.budget_total,
        "bootstrap_publication_budget":bootstrap_budget,"storage_runway":"UNMEASURED",
        "readiness_scope":"AUTHENTICATED_SEED_ONLY;CURRENT_PUBLIC_INPUTS_NOT_OBSERVED"}),
    )
}

pub fn execute_resident_command(
    command: &ResidentRunCommand,
) -> Result<ResidentRunReport, LiveError> {
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()
        .map_err(fail)?;
    runtime.block_on(execute_resident_run(command))
}

fn open_writer(
    config: &ResidentConfig,
    genesis: &ResidentGenesis,
    storage: &StoragePolicy,
    capture_id: &str,
    watermark: Watermark,
) -> Result<WriterSink, LiveError> {
    let writer = LedgerWriter::open(
        &config.ledger_path,
        LedgerOptions {
            genesis: genesis.run_key(),
            owner: LockOwner::current(capture_id),
            policy: LedgerPolicy::default(),
            preflight: storage.preflight.clone(),
            free_space: Box::new(SystemFreeSpaceProbe),
        },
    )
    .map_err(fail)?;
    Ok(WriterSink { writer, watermark })
}

/// One capture identity per genesis lineage. Every path that writes this lineage (fresh, common
/// recovery, position resume) must use it: the store sink checkpoints it and the common recovery
/// refuses a buffer of another capture ("buffer root/policy/source/cutoff differs", 2026-10-10
/// 20:16, after position resume had used a per-start id), and lake publication history is scoped
/// by it (`source_revision`).
pub(super) fn build_capture_id(genesis: &ResidentGenesis) -> String {
    format!("resident-{}", genesis.run_key().0.to_hex())
}

pub async fn execute_resident_run(
    command: &ResidentRunCommand,
) -> Result<ResidentRunReport, LiveError> {
    if command.duration.0 <= 0 || command.stop_file.try_exists().map_err(fail)? {
        return Err(fail(
            "resident duration invalid or stop file already exists",
        ));
    }
    let mut progress = BootstrapProgress::new(&command.stop_file);
    let read_control = progress.read_control();
    let config = ResidentConfig::read(&command.config_path, &command.repo_root).map_err(fail)?;
    let repo_root = command.repo_root.canonicalize().map_err(fail)?;
    let storage = load_storage_policy(&config.storage_policy).map_err(fail)?;
    validate_storage_paths(&config, &storage, &repo_root)?;
    let pinned = read_pinned(&config)?;
    let limits = checkpoint_limits(&config);
    limits.artifact.validate().map_err(fail)?;
    let clock: Arc<dyn WallClock> = Arc::new(SystemWallClock);
    let started = clock.read_now();
    if started < Ts(config.seed_at_us) {
        return Err(fail("resident observation precedes original seed"));
    }
    let first = read_watermark_sample(
        &storage,
        &config.architecture,
        &repo_root,
        &SystemFreeSpaceProbe,
        started,
    );
    if first.watermark.is_ledger_p0_p1_only() {
        return Err(fail("resident start refused by storage watermark"));
    }
    progress.enter("original-input-authentication")?;
    if let Some(original) = &pinned
        && let Some(report) = position_run::try_resume_positions(
            command,
            &config,
            original,
            &storage,
            &repo_root,
            started,
            first.clone(),
            &clock,
            &read_control,
        )
        .await?
    {
        return Ok(report);
    }
    let mut prepared = match &pinned {
        Some(original) => prepare(&config, Some(original), &read_control)?,
        None => publish_original_inputs(&config, &storage, &repo_root, &SystemFreeSpaceProbe)?,
    };
    progress.enter("ledger-and-store-attachment")?;
    let genesis = prepared.genesis().clone();
    let policy = prepared.policy().clone();
    let capture_id = build_capture_id(&genesis);
    std::fs::create_dir_all(
        config
            .genesis_path
            .parent()
            .ok_or_else(|| fail("genesis directory missing"))?,
    )
    .map_err(fail)?;
    genesis
        .publish(&config.genesis_path, 128 << 10)
        .map_err(fail)?;
    let writer = open_writer(&config, &genesis, &storage, &capture_id, first.watermark)?;
    let reader = LedgerReader::open(&config.ledger_path, &LedgerPolicy::default()).map_err(fail)?;
    let tail = reader.verify().map_err(fail)?;
    let sink_config = build_store_sink_config(&storage, &repo_root, &capture_id)?;
    if sink_config.lake_root != config.lake_root {
        return Err(fail("resident source and recorder lake roots differ"));
    }
    let archive_owner = build_resident_archive_tape_owner(&storage, &repo_root, &sink_config)?;
    let sink = StoreRollupSink::open_with_archive_controlled(
        sink_config,
        &policy.recorder,
        Box::new(SystemFreeSpaceProbe),
        archive_owner,
        &read_control,
    )?;
    let publisher = ProjectionPublisher::new(
        ReadModelWriter::open(
            &config.readmodel_root,
            ReadModelPolicy::default(),
            storage.preflight.clone(),
            Box::new(SystemFreeSpaceProbe),
            LockOwner::current(&capture_id),
        )
        .map_err(fail)?,
        genesis.fingerprint().digest().map_err(fail)?,
        ProjectionPolicy::default(),
    )
    .map_err(fail)?;
    let (watermark_tx, watermark_rx) = watch::channel(first.watermark);
    // The existing inbox remains a readonly source. Missing means native protection-only health.
    let control = ControlReader::new(config.control_inbox.clone(), read_resident_inbox_limits());
    let mut services = ResidentServices::new(
        publisher,
        control,
        watermark_rx,
        config.checkpoint_root.clone(),
        config.checkpoint_directory.clone(),
        limits,
        Dur(config.checkpoint_every_us),
        storage.clone(),
        config.architecture.clone(),
        repo_root.clone(),
        HoldoutLedger::load(&config.holdout_ledger).map_err(fail)?,
        policy.live.rest_poll.one_minute_catchup_limit,
    )?;
    services.bind_storage_policy_path(config.storage_policy.clone());
    let conditions = StopConditions {
        duration: command.duration,
        stop_file: command.stop_file.clone(),
        census_every: Dur(storage.census.zone_bytes_interval.0).checked_mul(Dur::MILLISECOND.0)?,
        stop_file_poll: STOP_FILE_POLL,
    };
    let storage_watch = build_storage_watch(
        storage.clone(),
        config.architecture.clone(),
        repo_root.clone(),
    )?;
    let (storage_observation_tx, storage_observation_rx) = watch::channel(
        crate::live::recorder::start::StorageObservation::from_startup(
            first.clone(),
            conditions.census_every,
            storage_watch.free_space_every,
        ),
    );
    services.observe_storage(storage_observation_rx);
    services.bind_stop_file(command.stop_file.clone());
    let initial_watermark = first.watermark;
    let mut latest_watermark = first;
    if tail.last_seq == 0 {
        progress.enter("fresh-kernel")?;
        if sink
            .tape_writer()
            .with_locked_reader_controlled(&read_control, |tape| tape.records().next().transpose())
            .map_err(fail)?
            .map_err(fail)?
            .is_some()
        {
            return Err(fail(
                "empty ledger has an existing Tape; authenticated origin adoption required",
            ));
        }
        let mut kernel = prepared.create_fresh_kernel(&reader).map_err(fail)?;
        progress.enter("initial-checkpoint")?;
        kernel.replace_sink(Some(Box::new(writer)));
        let mut sink = sink;
        // The lake owns every minute before the seed. The genesis catch-up reconstructs the
        // seed-tail minute (seed - 1 min) and must find it AlreadyPublished there instead of
        // staging a second original with a later receipt, which every later recovery refuses as
        // "duplicate publication identity differs" (2026-10-10 22:34, 08:59 vs lake 09:00:00.25).
        // Rows from the seed onward are this lineage's own publications (window end = seed).
        let seed = genesis.seed_at();
        let pre_seed = seed.checked_sub(Dur::MINUTE).map_err(fail)?;
        sink.reconcile_publications(
            PublicationHistory::load_for_capture_controlled(
                &PublicationRequest {
                    lake_root: &config.lake_root,
                    window: StagingWindow {
                        t0_us: pre_seed.0.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
                        t1_us: seed.0,
                    },
                    cutoff_us: started.0,
                    budget: PublicationBudget {
                        max_rows: config.max_snapshot_entries,
                        max_files: config.max_snapshot_entries,
                        max_jobs: config.max_snapshot_entries,
                        max_bytes: config.max_checkpoint_file_bytes,
                    },
                },
                &HoldoutLedger::load(&config.holdout_ledger).map_err(fail)?,
                &capture_id,
                started.0,
                &read_control,
            )
            .map_err(fail)?,
        )?;
        let mut core = RecorderCore::new(policy.live.clone(), policy.recorder.clone(), started);
        let mut session = DecisionSession::new(&mut kernel, genesis.seed_at(), policy.inputs)?;
        session.arm_closed_minute_catchup(&mut core, started)?;
        services.refresh_fresh_report(&core, &session)?;
        // Genuine zero-cut state is durable before any market/control intake or transport.
        let publication_limits = services.checkpoint_publication_limits()?;
        // A genesis checkpoint already binds current positions and analysis in one full state, so
        // it is published in the migrated `position-analysis/` namespace. That namespace routes
        // every restart of this lineage to the common recovery owner (`try_resume_positions`) and
        // selects the anchored Tape reader (`recovery::full_state`). Without it the one-time legacy
        // position handoff ran on each fresh lineage's first restart and, lacking the lineage's
        // publication history, re-published staged windows under the same capture (2026-10-10
        // 20:41 "duplicate publication identity differs").
        let checkpoint = session.record_store_checkpoint(
            &mut core,
            &sink,
            &config.checkpoint_root,
            &format!("{}/position-analysis", config.checkpoint_directory),
            started,
            publication_limits,
        )?;
        services.acknowledge_checkpoint(started, checkpoint)?;
        let initial_file = reader
            .checkpoints()
            .map_err(fail)?
            .into_iter()
            .rev()
            .find_map(|(_, checkpoint)| checkpoint.state)
            .ok_or_else(|| fail("initial checkpoint pointer missing after publication"))?;
        progress.enter("checkpoint-basis-index")?;
        services.bind_checkpoint_basis(&initial_file, started, &read_control)?;
        progress.enter("public-market-loop")?;
        let (result, reason) = {
            let mut driver = ResidentFresh {
                core: &mut core,
                sink: &mut sink,
                consumer: FreshResidentSession {
                    session: &mut session,
                    services: &mut services,
                },
            };
            drive(
                &mut driver,
                &policy,
                &conditions,
                storage_watch,
                &clock,
                StorageChannels {
                    watermark: &watermark_tx,
                    observations: &storage_observation_tx,
                },
                &mut latest_watermark,
            )
            .await
        };
        let mut error = result.err();
        if error.is_none() {
            let confirmation = session.kernel().confirmation();
            if confirmation.queued_rows != 0
                || confirmation.pending_boundaries != 0
                || confirmation.failed.is_some()
            {
                error = Some(fail(
                    "resident stopped without a fully confirmed checkpointable cut",
                ));
            } else {
                error = (|| -> Result<(), LiveError> {
                    session.validate_recorder_binding(&core)?;
                    sink.validate_checkpoint_position(
                        core.last_decision_position_checked()?,
                        clock.read_now(),
                    )?;
                    sink.seal_for_restart()?;
                    Ok(())
                })()
                .err();
            }
        }
        let view = services.read_fresh_report()?;
        Ok(build_report(
            &capture_id,
            &genesis,
            started,
            clock.read_now(),
            reason,
            if error.is_some() { "FAILED" } else { "CLOSED" },
            &view,
            &services,
            error,
        ))
    } else {
        progress.enter("checkpoint-and-tape-authentication")?;
        let (seq, checkpoint) = reader
            .checkpoints()
            .map_err(fail)?
            .into_iter()
            .rev()
            .find(|(_, cp)| {
                cp.state
                    .as_ref()
                    .is_some_and(|file| !file.path.contains("/positions/"))
            })
            .ok_or_else(|| fail("nonempty resident ledger has no full state checkpoint"))?;
        let mut recovery = sink
            .tape_writer()
            .with_locked_reader_controlled(&read_control, |tape| {
                let end = tape.records().try_fold(0, |_, row| {
                    read_control.check().map_err(fail)?;
                    row.map(|r| r.tape_seq).map_err(fail)
                })?;
                progress.enter("recorder-recovery")?;
                prepared
                    .recover_recorder_guarded_observed(
                        &CheckpointRecovery {
                            read_control: read_control.clone(),
                            ledger: &reader,
                            checkpoint_root: &config.checkpoint_root,
                            checkpoint_seq: seq,
                            tape,
                            tape_range: (end > 0).then_some((1, end)),
                            artifact_limits: limits.artifact,
                            kernel_limits: limits.kernel,
                        },
                        limits.live,
                        services.read_closed_minute_guard(),
                        services.control.read_limits(),
                    )
                    .map_err(fail)
            })
            .map_err(fail)??;
        progress.enter("checkpoint-basis-index")?;
        services.bind_checkpoint_basis(
            checkpoint
                .state
                .as_ref()
                .ok_or_else(|| fail("recovered checkpoint state pointer missing"))?,
            started,
            &read_control,
        )?;
        eprintln!(
            "native recovery cursor completed_steps={} applied_cuts={} write_ahead_cuts={} tails={:?}",
            recovery.completed_steps(),
            recovery.inputs().applied_cuts(),
            recovery.inputs().write_ahead_cuts(),
            recovery
                .kernel()
                .read_native_minute_tails()
                .values()
                .map(|tail| tail.map(|at| at.0))
                .collect::<Vec<_>>(),
        );
        progress.enter("write-ahead-recovery")?;
        let writer = if recovery.inputs().write_ahead_cuts() > 0 {
            recovery = recovery
                .apply_write_ahead_guarded(
                    sink.tape_writer(),
                    writer,
                    services.read_closed_minute_guard(),
                )
                .map_err(fail)?;
            open_writer(&config, &genesis, &storage, &capture_id, initial_watermark)?
        } else {
            writer
        };
        progress.enter("publication-history")?;
        let origin = recovery
            .required_publication_start()
            .unwrap_or(genesis.seed_at());
        // This lineage began with its first Tape record; staging jobs created earlier belong to an
        // earlier genesis of the same deterministic run key or to another run.
        let lineage_started = sink
            .tape_writer()
            .with_locked_reader_controlled(&read_control, |tape| {
                tape.records()
                    .next()
                    .transpose()
                    .map(|first| first.map_or(started, |row| row.record.envelope.received_at))
            })
            .map_err(fail)?
            .map_err(fail)?;
        let history = PublicationHistory::load_for_capture_controlled(
            &PublicationRequest {
                lake_root: &config.lake_root,
                window: StagingWindow {
                    t0_us: origin.0.div_euclid(Dur::HOUR.0) * Dur::HOUR.0,
                    t1_us: started.0.div_euclid(Dur::MINUTE.0) * Dur::MINUTE.0,
                },
                cutoff_us: started.0,
                budget: PublicationBudget {
                    max_rows: config.max_snapshot_entries,
                    max_files: config.max_snapshot_entries,
                    max_jobs: config.max_snapshot_entries,
                    max_bytes: config.max_checkpoint_file_bytes,
                },
            },
            &HoldoutLedger::load(&config.holdout_ledger).map_err(fail)?,
            &capture_id,
            lineage_started.0,
            &read_control,
        )
        .map_err(fail)?;
        progress.enter("market-reconciliation")?;
        let market = recovery
            .begin_market_reconciliation_controlled(
                sink,
                history,
                started,
                limits.live,
                &read_control,
            )
            .map_err(fail)?;
        let mut recovery = RecoveryDecisionRun::new(market, writer).map_err(fail)?;
        progress.enter("public-market-loop")?;
        let (result, reason) = {
            let mut driver = ResidentRecovery {
                recovery: &mut recovery,
                services: &mut services,
            };
            drive(
                &mut driver,
                &policy,
                &conditions,
                storage_watch,
                &clock,
                StorageChannels {
                    watermark: &watermark_tx,
                    observations: &storage_observation_tx,
                },
                &mut latest_watermark,
            )
            .await
        };
        let mut error = result.err();
        if error.is_none() {
            error = (|| -> Result<(), LiveError> {
                recovery.seal_for_restart(clock.read_now())?;
                Ok(())
            })()
            .err();
        }
        let view = recovery.report();
        Ok(ResidentRunReport {
            schema: "crypto.v3.resident_run.v1",
            capture_id,
            run_key: genesis.run_key().0.to_hex(),
            started_at_us: started.0,
            ended_at_us: clock.read_now().0,
            stop_reason: format!("{reason:?}"),
            phase: if error.is_some() {
                "FAILED".into()
            } else {
                format!("{:?}", view.phase)
            },
            confirmed_phase: format!("{:?}", view.confirmed_phase),
            decision_at_us: view.decision_at.map(|at| at.0),
            committed_cuts: view.committed_cuts,
            pending_events: view.pending_events,
            decision_hash: view.decision_hash.to_hex(),
            kill_epoch: view.authority.kill_epoch,
            authority_mode: format!("{:?}", view.authority.mode),
            checkpoint_writes: services.checkpoint_writes,
            projection_error: services.publisher.last_error().map(str::to_owned),
            control_reason: services.control_reason.clone(),
            runtime_error: error.map(|e| e.to_string()).or(view.failure),
            economics: view.economics,
            tape_maintenance: services.read_tape_maintenance_report(),
            ledger_maintenance: services.read_ledger_maintenance_report(),
            checkpoint_observation: services.read_checkpoint_report(),
        })
    }
}

/// Validate immutable namespace ownership only; no filesystem census or writer attachment.
pub fn validate_storage_paths(
    config: &ResidentConfig,
    storage: &StoragePolicy,
    root: &Path,
) -> Result<(), LiveError> {
    for (row, path) in [
        ("a", config.ledger_path.clone()),
        (
            "b",
            config
                .checkpoint_root
                .join(&config.checkpoint_directory)
                .join("planned.arrow.zst"),
        ),
        ("b", config.genesis_path.clone()),
        ("b", config.origin_path.clone()),
        ("c", config.readmodel_root.join("health/gen-1.arrow")),
        ("e", config.control_inbox.clone()),
    ] {
        let store = crate::archive::find_policy_store(storage, row).map_err(fail)?;
        crate::archive::validate_source_locations(store, &[path], root).map_err(fail)?;
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn build_report(
    capture: &str,
    genesis: &ResidentGenesis,
    started: Ts,
    ended: Ts,
    reason: StopReason,
    phase: &str,
    view: &super::services::FreshConfirmedReport,
    services: &ResidentServices,
    error: Option<LiveError>,
) -> ResidentRunReport {
    ResidentRunReport {
        schema: "crypto.v3.resident_run.v1",
        capture_id: capture.into(),
        run_key: genesis.run_key().0.to_hex(),
        started_at_us: started.0,
        ended_at_us: ended.0,
        stop_reason: format!("{reason:?}"),
        phase: phase.into(),
        confirmed_phase: if view.decision_at.is_some() {
            "DECISION"
        } else {
            "SEED"
        }
        .into(),
        decision_at_us: view.decision_at.map(|at| at.0),
        committed_cuts: view.committed_cuts,
        pending_events: view.pending_events,
        decision_hash: view.decision_hash.to_hex(),
        kill_epoch: view.authority.kill_epoch,
        authority_mode: format!("{:?}", view.authority.mode),
        checkpoint_writes: services.checkpoint_writes,
        projection_error: services.publisher.last_error().map(str::to_owned),
        control_reason: services.control_reason.clone(),
        runtime_error: error.map(|e| e.to_string()),
        economics: view.economics.clone(),
        tape_maintenance: services.read_tape_maintenance_report(),
        ledger_maintenance: services.read_ledger_maintenance_report(),
        checkpoint_observation: services.read_checkpoint_report(),
    }
}

struct StorageChannels<'a> {
    watermark: &'a watch::Sender<Watermark>,
    observations: &'a watch::Sender<crate::live::recorder::start::StorageObservation>,
}

async fn drive<D: RecorderLoopDriver>(
    driver: &mut D,
    policy: &super::ResidentPolicy,
    conditions: &StopConditions,
    storage_watch: StorageWatch,
    clock: &Arc<dyn WallClock>,
    channels: StorageChannels<'_>,
    latest: &mut crate::live::recorder::start::WatermarkSample,
) -> (Result<RecorderRunEnd, LiveError>, StopReason) {
    let (stop_tx, stop_rx) = watch::channel(false);
    let run = execute_recorder_loop(
        policy.live.clone(),
        policy.recorder.clone(),
        Arc::clone(clock),
        stop_rx,
        driver,
    );
    tokio::pin!(run);
    let supervisor = crate::live::recorder::start::watch_stop_latest_with_storage_observation(
        conditions,
        storage_watch,
        Arc::clone(clock),
        channels.watermark,
        latest,
        channels.observations,
    );
    tokio::pin!(supervisor);
    tokio::select! {
        biased;
        reason = &mut supervisor => {
            stop_tx.send_replace(true);
            (run.await, reason)
        }
        result = &mut run => match conditions.stop_file.try_exists() {
            Ok(true) => (result, StopReason::StopFile),
            Ok(false) => (result, StopReason::RecorderEnded),
            Err(error) => (Err(fail(error)), StopReason::RecorderEnded),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stop_arriving_during_bootstrap_prevents_next_owner_or_public_intake()
    -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::Builder::new()
            .prefix("framework-startup-stop-")
            .tempdir_in(Path::new(env!("CARGO_MANIFEST_DIR")).join("../../pipeline/scratch"))?;
        let stop_file = root.path().join("operator-stop");
        let original = root.path().join("original-state");
        std::fs::write(&original, b"original")?;
        let mut progress = BootstrapProgress::new(&stop_file);
        progress.enter("recorder-recovery")?;
        std::fs::write(&stop_file, b"stop")?;
        let error = progress.enter("public-market-loop").unwrap_err();
        assert!(
            error
                .to_string()
                .contains("bootstrap stopped after recorder-recovery")
        );
        assert_eq!(progress.phase, "recorder-recovery");
        assert_eq!(std::fs::read(&original)?, b"original");
        assert!(
            stop_file.exists(),
            "the engine does not clear the operator stop request"
        );
        Ok(())
    }
}
