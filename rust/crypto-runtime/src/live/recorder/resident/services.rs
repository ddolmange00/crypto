//! Single native dequeue also owns periodic control, storage and full checkpoint publication.
use std::path::PathBuf;

use crypto_domain::authority::AuthorityState;
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Ts};
use crypto_store::holdout::HoldoutLedger;
use crypto_store::ledger::Watermark;
use tokio::sync::watch;

use crate::control::{ControlReader, ControlStatus};
use crate::kernel::{
    Kernel,
    event::{CapabilityFact, EventPayload, InboxAvailability},
};
use crate::live::recorder::run::{
    driver::TapeSealDispatch,
    seal::{SealSupervisorStatus, SealWorkerEvent},
};
use crate::live::recorder::{
    checkpoint::{
        RecorderCheckpointLimits, RecorderCheckpointPublication, recovery::RecoveryDecisionRun,
    },
    core::{RecorderCore, RecorderTick},
    inputs::FrameObserver,
    run::driver::RecorderLoopDriver,
    session::{DecisionSession, RecorderConsumer},
    sink::StoreRollupSink,
};
use crate::live::{error::LiveError, normalize::SequencedFrame};
use crate::projection::ProjectionPublisher;
use crate::projection::observation::{ResidentHealthObservation, StorageObservation};
mod activation;
mod maintenance;
#[cfg(test)]
mod restart_tests;
mod retention;
mod tape_maintenance;

/// Committed checkpoints kept besides their basis: the latest, and its predecessor as a fallback.
pub const RETAINED_CHECKPOINTS: usize = 2;

pub struct ResidentServices {
    pub publisher: ProjectionPublisher,
    pub control: ControlReader,
    pub watermark: watch::Receiver<Watermark>,
    pub checkpoint_root: PathBuf,
    pub checkpoint_directory: String,
    pub checkpoint_limits: RecorderCheckpointLimits,
    checkpoint_basis: Option<crypto_store::checkpoint::CheckpointBasis>,
    pub checkpoint_every: Dur,
    /// # unverified initial resource cadence; no additional background poll loop.
    pub control_every: Dur,
    pub checkpoint_writes: u64,
    pub control_reason: Option<String>,
    retention_reason: Option<String>,
    retention_deferred: bool,
    last_control: Option<Ts>,
    last_checkpoint: Option<Ts>,
    /// Scheduling starts at boot; this is not a newly published checkpoint observation.
    checkpoint_schedule_at: Option<Ts>,
    checkpoint_deferred_at: Option<Ts>,
    last_checkpoint_file: Option<crypto_store::ledger::CheckpointFile>,
    /// Standalone basis every checkpoint of this process references (bound at boot).
    checkpoint_basis_file: Option<crypto_store::ledger::CheckpointFile>,
    /// The latest committed checkpoints (at most [`RETAINED_CHECKPOINTS`]), seeded at boot with the
    /// checkpoint this process restored from; recovery always reads the latest one.
    retained_checkpoints: Vec<crypto_store::ledger::CheckpointFile>,
    checkpoint_retired: u64,
    checkpoint_retired_bytes: u64,
    checkpoint_retirement_error: Option<String>,
    fresh_report: Option<FreshConfirmedReport>,
    storage: crypto_store::retention::StoragePolicy,
    /// The policy file, re-read with ARCHITECTURE.md at each checkpoint check (see below).
    storage_policy_path: Option<PathBuf>,
    architecture: PathBuf,
    repo_root: PathBuf,
    pub(super) closed_minute_guard: HoldoutLedger,
    pub(super) closed_minute_maximum_rows: u16,
    tape_maintenance: tape_maintenance::TapeMaintenanceObservation,
    ledger_wal: maintenance::LedgerWalMaintenance,
    storage_observation: Option<watch::Receiver<StorageObservation>>,
    operator_receipts: crate::projection::operator::OperatorReceiptCache,
    activation: Option<activation::ActivationIngress>,
    stop_file: Option<PathBuf>,
}

#[derive(Clone)]
pub(super) struct FreshConfirmedReport {
    pub decision_at: Option<Ts>,
    pub committed_cuts: u64,
    pub pending_events: usize,
    pub decision_hash: Digest32,
    pub authority: AuthorityState,
    pub economics: crate::kernel::economics::EconomicReport,
}

impl ResidentServices {
    pub(super) fn observe_position_ledger(
        &mut self,
        kernel: &mut Kernel<'_>,
        at: Ts,
        admitted: bool,
    ) -> bool {
        self.ledger_wal
            .observe(kernel, at, admitted, self.control_every)
    }

    pub(super) fn probe_position_ledger(
        &mut self,
        kernel: &mut Kernel<'_>,
        at: Ts,
    ) -> Result<(), LiveError> {
        if self
            .last_control
            .is_none_or(|last| at.0.saturating_sub(last.0) >= self.control_every.0)
        {
            self.ledger_wal.probe(kernel, at)?;
        }
        Ok(())
    }
    pub(super) fn read_closed_minute_guard(&self) -> &HoldoutLedger {
        &self.closed_minute_guard
    }

    fn checkpoint_recovery_catchup(
        &mut self,
        recovery: &mut RecoveryDecisionRun<'_>,
        at: Ts,
    ) -> Result<bool, LiveError> {
        if self.read_stop_requested()? {
            return Ok(false);
        }
        if !recovery.prepare_resident_catchup(at)? {
            return Ok(false);
        }
        if self.read_stop_requested()? {
            return Ok(false);
        }
        if recovery.requires_resident_catchup_checkpoint() {
            let limits = self.checkpoint_publication_limits()?;
            let checkpoint = recovery.record_store_checkpoint(
                &self.checkpoint_root,
                &self.checkpoint_directory,
                at,
                limits,
            )?;
            self.acknowledge_checkpoint(at, checkpoint)?;
            recovery.acknowledge_resident_catchup_checkpoint()?;
        }
        Ok(!self.read_stop_requested()?)
    }
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        publisher: ProjectionPublisher,
        control: ControlReader,
        watermark: watch::Receiver<Watermark>,
        root: PathBuf,
        directory: String,
        limits: RecorderCheckpointLimits,
        checkpoint_every: Dur,
        storage: crypto_store::retention::StoragePolicy,
        architecture: PathBuf,
        repo_root: PathBuf,
        closed_minute_guard: HoldoutLedger,
        closed_minute_maximum_rows: u16,
    ) -> Result<Self, LiveError> {
        if checkpoint_every.0 <= 0
            || closed_minute_maximum_rows == 0
            || closed_minute_maximum_rows > crate::live::endpoint::KLINES_MAX_LIMIT
        {
            return Err(LiveError::frame(
                "invalid resident checkpoint or closed-minute policy",
            ));
        }
        let operator_receipts =
            crate::projection::operator::OperatorReceiptCache::new(control.read_limits());
        Ok(Self {
            publisher,
            control,
            watermark,
            checkpoint_root: root,
            checkpoint_directory: directory,
            checkpoint_limits: limits,
            checkpoint_basis: None,
            checkpoint_every,
            control_every: Dur::SECOND,
            checkpoint_writes: 0,
            control_reason: None,
            retention_reason: None,
            retention_deferred: false,
            last_control: None,
            last_checkpoint: None,
            checkpoint_schedule_at: None,
            checkpoint_deferred_at: None,
            last_checkpoint_file: None,
            checkpoint_basis_file: None,
            retained_checkpoints: Vec::new(),
            checkpoint_retired: 0,
            checkpoint_retired_bytes: 0,
            checkpoint_retirement_error: None,
            fresh_report: None,
            storage,
            storage_policy_path: None,
            architecture,
            repo_root,
            closed_minute_guard,
            closed_minute_maximum_rows,
            tape_maintenance: tape_maintenance::TapeMaintenanceObservation::default(),
            ledger_wal: maintenance::LedgerWalMaintenance::default(),
            storage_observation: None,
            operator_receipts,
            activation: None,
            stop_file: None,
        })
    }

    pub(super) fn bind_stop_file(&mut self, path: PathBuf) {
        self.stop_file = Some(path);
    }

    pub(super) fn read_stop_requested(&self) -> Result<bool, LiveError> {
        self.stop_file.as_ref().map_or(Ok(false), |path| {
            path.try_exists()
                .map_err(|error| LiveError::frame(format!("resident stop observation: {error}")))
        })
    }

    pub(super) fn observe_storage(&mut self, observation: watch::Receiver<StorageObservation>) {
        self.storage_observation = Some(observation);
    }

    pub(super) fn publish_health(&mut self, kernel: &Kernel<'_>, core: &RecorderCore, at: Ts) {
        let storage = self
            .storage_observation
            .as_ref()
            .map(|receiver| receiver.borrow());
        let observation = ResidentHealthObservation {
            observed_at: at,
            watermark: *self.watermark.borrow(),
            watermark_channel_open: self.watermark.has_changed().is_ok(),
            storage: storage.as_deref(),
            wal: self.ledger_wal.read_observation(at),
            control_observed_at: self.last_control,
            control_reason: self.control_reason.as_deref(),
            applied_inbox_seq: kernel.state().last_inbox_seq,
            retention_reason: self.retention_reason.as_deref(),
            retention_deferred: self.retention_deferred,
            retention_cursor: kernel.state().retention_audit,
            operator_receipts: &self.operator_receipts,
            activation_receipts: self.activation.as_ref().map(|value| &value.receipts),
            checkpoint_at: self.last_checkpoint,
            checkpoint_writes: self.checkpoint_writes,
            checkpoint_deferred_at: self.checkpoint_deferred_at,
            checkpoint_file: self.last_checkpoint_file.as_ref(),
            worker_health: core.read_worker_health(),
        };
        let _ = self.publisher.publish_observed(kernel, &observation);
    }

    pub(super) fn read_control(
        &mut self,
        kernel: &Kernel<'_>,
        now: Ts,
    ) -> Result<Vec<EventPayload>, LiveError> {
        if self.last_control.is_some_and(|last| now < last) {
            return Err(LiveError::frame("resident control time moved backward"));
        }
        if self
            .last_control
            .is_some_and(|last| now.0.saturating_sub(last.0) < self.control_every.0)
        {
            return Ok(Vec::new());
        }
        let read = self
            .control
            .read_after(kernel.state().last_inbox_seq, kernel.genesis_at(), now);
        self.last_control = Some(now);
        for command in &read.observed_commands {
            self.operator_receipts.observe_queued(command, now);
        }
        let mut readable = matches!(read.status, ControlStatus::Readable)
            && !read.more_pending
            && read.deferred_sequence.is_none();
        let mut reason = match read.status {
            ControlStatus::Unreadable { reason } => reason,
            ControlStatus::Readable if read.more_pending => {
                "inbox_available_batch_not_drained".into()
            }
            ControlStatus::Readable if read.deferred_sequence.is_some() => {
                "inbox_future_sequence_deferred".into()
            }
            ControlStatus::Readable => "inbox_readable".into(),
        };
        let mut rows = read
            .commands
            .into_iter()
            .map(EventPayload::Operator)
            .collect::<Vec<_>>();
        match self.read_activations(kernel, now) {
            Ok(activations) => {
                rows.extend(activations.rows);
                if let Some(error) = activations.reason {
                    readable = false;
                    reason = error;
                }
            }
            Err(error) => {
                readable = false;
                reason = error;
            }
        }
        self.control_reason = (!readable).then(|| reason.clone());
        rows.extend(self.read_retention_audits(kernel, now));
        rows.push(EventPayload::InboxAvailability(InboxAvailability {
            readable,
            reason,
        }));
        let step = *self.watermark.borrow();
        // The mutable phase owner is probed immediately before this call. File-size errors
        // are sealed in that same writer's failure latch before any control append or cut.
        rows.push(EventPayload::Capability(CapabilityFact {
            capability: Capability::Storage,
            state: if step == Watermark::W0
                && self.watermark.has_changed().is_ok()
                && self.ledger_wal.storage_ready(now)
                && self.retention_reason.is_none()
            {
                CapabilityState::Ready
            } else {
                CapabilityState::Degraded
            },
        }));
        Ok(rows)
    }

    pub(in crate::live::recorder) fn checkpoint_due(&self, now: Ts) -> bool {
        self.checkpoint_schedule_at
            .is_none_or(|last| now.0.saturating_sub(last.0) >= self.checkpoint_every.0)
    }
    pub(super) fn acknowledge_checkpoint(
        &mut self,
        now: Ts,
        file: crypto_store::ledger::CheckpointFile,
    ) -> Result<(), LiveError> {
        self.checkpoint_writes = self
            .checkpoint_writes
            .checked_add(1)
            .ok_or_else(|| LiveError::frame("checkpoint counter exhausted"))?;
        self.last_checkpoint = Some(now);
        self.checkpoint_deferred_at = None;
        self.checkpoint_schedule_at = Some(now);
        eprintln!(
            "recorder checkpoint committed sha256={} bytes={} size_alert={} alert_bytes={}",
            file.sha256.to_hex(),
            file.bytes,
            file.bytes > crypto_store::checkpoint::CheckpointRetentionPolicy::INITIAL.alert_bytes,
            crypto_store::checkpoint::CheckpointRetentionPolicy::INITIAL.alert_bytes
        );
        self.retained_checkpoints.push(file.clone());
        if self.retained_checkpoints.len() > RETAINED_CHECKPOINTS {
            let excess = self.retained_checkpoints.len() - RETAINED_CHECKPOINTS;
            self.retained_checkpoints.drain(..excess);
        }
        self.last_checkpoint_file = Some(file);
        self.retire_superseded_checkpoints(now);
        Ok(())
    }

    pub(super) fn read_checkpoint_report(&self) -> serde_json::Value {
        let alert = crypto_store::checkpoint::CheckpointRetentionPolicy::INITIAL.alert_bytes;
        serde_json::json!({
            "observed_at_us": self.last_checkpoint.map(|at| at.0),
            "file": self.last_checkpoint_file,
            "alert_bytes": alert,
            "size_alert": self.last_checkpoint_file.as_ref().map(|file| file.bytes > alert),
            "writes": self.checkpoint_writes,
            "deferred_at_us": self.checkpoint_deferred_at.map(|at| at.0),
            "deferred_reason": self.checkpoint_deferred_at.map(|_| "PHYSICAL_CHECKPOINT_BYTE_BUDGET"),
            "retained": self.retained_checkpoints.len(),
            "retired": self.checkpoint_retired,
            "retired_bytes": self.checkpoint_retired_bytes,
            "retirement_error": self.checkpoint_retirement_error,
        })
    }

    pub(in crate::live::recorder) fn acknowledge_periodic_checkpoint(
        &mut self,
        at: Ts,
        result: Result<crypto_store::ledger::CheckpointFile, LiveError>,
    ) -> Result<(), LiveError> {
        match result {
            Ok(file) => self.acknowledge_checkpoint(at, file),
            Err(LiveError::CheckpointBudget) => {
                self.checkpoint_deferred_at = Some(at);
                self.checkpoint_schedule_at = Some(at);
                eprintln!(
                    "resident checkpoint deferred at_us={} reason=PHYSICAL_CHECKPOINT_BYTE_BUDGET writes={}",
                    at.0, self.checkpoint_writes
                );
                Ok(())
            }
            Err(error) => Err(error),
        }
    }

    pub(super) fn bind_storage_policy_path(&mut self, path: PathBuf) {
        self.storage_policy_path = Some(path);
    }

    /// The caller supplies a verified native ledger pointer, never a directory-scan candidate.
    pub(super) fn bind_checkpoint_basis(
        &mut self,
        file: &crypto_store::ledger::CheckpointFile,
        started_at: Ts,
        control: &crypto_store::checkpoint::CheckpointReadControl,
    ) -> Result<(), LiveError> {
        let began = std::time::Instant::now();
        let mut dependencies = crypto_store::checkpoint::checkpoint_dependencies_controlled(
            &self.checkpoint_root,
            file,
            self.checkpoint_limits.artifact,
            control,
        )
        .map_err(|error| LiveError::frame(format!("checkpoint basis dependency: {error}")))?;
        let pointer = dependencies.pop().unwrap_or_else(|| file.clone());
        let basis = crypto_store::checkpoint::CheckpointBasis::prepare_controlled(
            &self.checkpoint_root,
            &pointer,
            self.checkpoint_limits.artifact,
            super::config::CHECKPOINT_REUSE_INDEX_BYTES,
            control,
        )
        .map_err(|error| LiveError::frame(format!("checkpoint basis index: {error}")))?;
        eprintln!(
            "recorder checkpoint basis sha256={} bytes={} index_bytes={} prepare_ms={}",
            pointer.sha256.to_hex(),
            pointer.bytes,
            basis.index_bytes(),
            began.elapsed().as_millis()
        );
        self.checkpoint_basis = Some(basis);
        self.checkpoint_basis_file = Some(pointer);
        if !self.retained_checkpoints.contains(file) {
            self.retained_checkpoints.push(file.clone());
        }
        self.checkpoint_schedule_at = Some(started_at);
        Ok(())
    }

    /// Superseded checkpoints are not evidence (the ledger and Tape are) and recovery reads only
    /// the latest; keep the latest two and their standalone basis, retire every other resident
    /// checkpoint file (대표님 2026-10-11). A failure leaves the files and is reported, never fatal.
    fn retire_superseded_checkpoints(&mut self, now: Ts) {
        let Some(basis) = self.checkpoint_basis_file.clone() else {
            return;
        };
        let mut keep = self.retained_checkpoints.clone();
        keep.push(basis);
        let analysis = format!("{}/position-analysis", self.checkpoint_directory);
        let result = crypto_store::checkpoint::retire_superseded_checkpoints(
            &self.checkpoint_root,
            &[self.checkpoint_directory.as_str(), analysis.as_str()],
            &self.checkpoint_directory,
            &keep,
            now.0.div_euclid(1000),
        );
        match result {
            Ok(outcome) => {
                self.checkpoint_retired += outcome.retired.len() as u64;
                self.checkpoint_retired_bytes =
                    self.checkpoint_retired_bytes.saturating_add(outcome.retired_bytes);
                self.checkpoint_retirement_error = None;
                if !outcome.retired.is_empty() {
                    eprintln!(
                        "recorder checkpoint retired superseded files={} bytes={} kept={}",
                        outcome.retired.len(),
                        outcome.retired_bytes,
                        keep.len()
                    );
                }
            }
            Err(error) => {
                eprintln!("recorder checkpoint retirement failed (files kept): {error}");
                self.checkpoint_retirement_error = Some(error.to_string());
            }
        }
    }

    pub(super) fn checkpoint_publication_limits(
        &self,
    ) -> Result<RecorderCheckpointPublication<'_>, LiveError> {
        // ARCHITECTURE.md is read at each check, so the policy is too: a storage row added to both
        // while the resident runs must not compare the new ARCH against the boot copy of the policy
        // (2026-10-07 22:02 checkpoint stop "storage plan is not clean").
        let fresh = self
            .storage_policy_path
            .as_ref()
            .map(|path| crypto_store::retention::load_storage_policy(path))
            .transpose()
            .map_err(|error| LiveError::frame(format!("resident checkpoint budget: {error}")))?;
        let mut limits = self.checkpoint_limits;
        limits.artifact = super::checkpoint_budget::bound_publication(
            fresh.as_ref().unwrap_or(&self.storage),
            &self.architecture,
            &self.repo_root,
            limits.artifact,
            &crypto_store::retention::SystemFreeSpaceProbe,
        )?;
        Ok(RecorderCheckpointPublication {
            limits,
            basis: self.checkpoint_basis.as_ref(),
        })
    }

    pub(super) fn refresh_fresh_report(
        &mut self,
        core: &RecorderCore,
        session: &DecisionSession<'_, '_>,
    ) -> Result<(), LiveError> {
        session.validate_recorder_binding(core)?;
        let kernel = session.kernel();
        let confirmation = kernel.confirmation();
        if confirmation.failed.is_none()
            && confirmation.queued_rows == 0
            && confirmation.pending_boundaries == 0
        {
            let economics = match self.fresh_report.as_ref() {
                Some(previous)
                    if previous.decision_at == kernel.state().last_decision_at
                        && previous.decision_hash == kernel.chain().head() =>
                {
                    previous.economics.clone()
                }
                _ => kernel
                    .read_economic_report()
                    .map_err(|error| LiveError::frame(error.to_string()))?,
            };
            self.fresh_report = Some(FreshConfirmedReport {
                decision_at: kernel.state().last_decision_at,
                committed_cuts: session.committed_cuts(),
                pending_events: session.pending_count(),
                decision_hash: kernel.chain().head(),
                authority: kernel.state().authority.clone(),
                economics,
            });
        }
        Ok(())
    }

    pub(super) fn read_fresh_report(&self) -> Result<FreshConfirmedReport, LiveError> {
        self.fresh_report
            .clone()
            .ok_or_else(|| LiveError::frame("fresh confirmed report missing"))
    }
}

pub(in crate::live::recorder) struct ResidentFresh<'p, 'k, 'a> {
    pub core: &'p mut RecorderCore,
    pub sink: &'p mut StoreRollupSink,
    pub consumer: FreshResidentSession<'p, 'k, 'a>,
}
impl RecorderLoopDriver for ResidentFresh<'_, '_, '_> {
    fn read_stop_requested(&self) -> Result<bool, LiveError> {
        self.consumer.services.read_stop_requested()
    }
    fn observe_ledger_wal(&mut self, at: Ts, admitted: bool) -> bool {
        let services = &mut self.consumer.services;
        services
            .ledger_wal
            .observe(self.consumer.session, at, admitted, services.control_every)
    }
    fn read_tape_seal_watermark(&self) -> Option<watch::Receiver<Watermark>> {
        Some(self.consumer.services.watermark.clone())
    }
    fn prepare_tape_seal(&mut self, at: Ts) -> Result<Option<TapeSealDispatch>, LiveError> {
        self.sink.prepare_hourly_tape_seal(at)
    }
    fn accept_tape_seal(&mut self, event: SealWorkerEvent) -> Result<(), LiveError> {
        self.sink.accept_hourly_tape_seal(event)
    }
    fn record_tape_seal_status(&mut self, status: SealSupervisorStatus, error: Option<String>) {
        self.consumer
            .services
            .record_tape_maintenance(status, error);
    }
    fn prepare_closed_minute_poll(
        &mut self,
        at: Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        self.consumer
            .prepare_closed_minute_command(self.core, self.sink, at)
    }

    fn read_closed_minute_confirmed_through(&self) -> Result<Option<Ts>, LiveError> {
        self.consumer.read_closed_minute_confirmed_through()
    }

    fn read_core(&self) -> Result<&RecorderCore, LiveError> {
        Ok(self.core)
    }
    fn read_core_mut(&mut self) -> Result<&mut RecorderCore, LiveError> {
        Ok(self.core)
    }
    fn prepare_transport(
        &mut self,
        at: Ts,
    ) -> Result<std::collections::BTreeMap<crate::live::endpoint::WsRoute, u64>, LiveError> {
        self.consumer.prepare_restart(self.core, at)
    }
    fn apply_input(&mut self, input: crate::live::ingest::IngestInput) -> Result<(), LiveError> {
        self.sink
            .set_watermark(*self.consumer.services.watermark.borrow());
        self.core
            .apply_input_observed(input, self.sink, &mut self.consumer)
            .map(|_| ())
    }
    fn evaluate(&mut self, at: Ts) -> Result<RecorderTick, LiveError> {
        self.sink
            .set_watermark(*self.consumer.services.watermark.borrow());
        self.core
            .evaluate_observed(at, self.sink, &mut self.consumer)
    }
    fn advance(&mut self, at: Ts) -> Result<(), LiveError> {
        self.consumer.advance(self.core, self.sink, at)
    }
}

pub(in crate::live::recorder) struct FreshResidentSession<'p, 'k, 'a> {
    pub session: &'p mut DecisionSession<'k, 'a>,
    pub services: &'p mut ResidentServices,
}
impl FreshResidentSession<'_, '_, '_> {
    fn prepare_closed_minute_command(
        &mut self,
        core: &mut RecorderCore,
        sink: &mut StoreRollupSink,
        at: Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        if self.services.read_stop_requested()? {
            return Ok(crate::live::ingest::ClosedMinutePollCommand::Waiting);
        }
        let command = self.session.prepare_closed_minute_command(
            core,
            &self.services.closed_minute_guard,
            self.services.closed_minute_maximum_rows,
            at,
        )?;
        if let Some(pending) = self.session.read_pending_closed_minute_admission()? {
            if pending != command {
                return Err(LiveError::frame("resident pending minute command differs"));
            }
            let through = self
                .session
                .read_closed_minute_confirmed_through()?
                .ok_or_else(|| LiveError::frame("resident minute consumer cursor missing"))?;
            let receipt = super::minute_admission::append_closed_minute_admission(
                core,
                sink,
                self.session.kernel(),
                &self.services.closed_minute_guard,
                command,
                through,
                at,
            )?;
            self.session
                .acknowledge_closed_minute_admission(core, command, receipt)?;
            // The authenticated, fsynced Tape marker above is the pre-HTTP authority.
            // Recovery replays it against the checkpoint's startup proof; another full
            // snapshot here duplicates history for every bounded backfill page.
        }
        Ok(command)
    }
}
impl FrameObserver for FreshResidentSession<'_, '_, '_> {
    fn observe_closed_minute_page(
        &mut self,
        endpoint: crate::live::endpoint::RestEndpoint,
        symbol: crypto_domain::symbol::Symbol,
        plan: crate::live::ingest::ClosedMinutePlan,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.session
            .observe_closed_minute_page(endpoint, symbol, plan, at)
    }
    fn observe_trade_minute(
        &mut self,
        symbol: crypto_domain::symbol::Symbol,
        minute: &crate::live::rollup::TradeMinute,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.session.observe_trade_minute(symbol, minute, sequence)
    }
    fn observe_liquidation_fact(
        &mut self,
        symbol: crypto_domain::symbol::Symbol,
        fact: crate::kernel::event::LiquidationFact,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.session
            .observe_liquidation_fact(symbol, fact, sequence)
    }
    fn observe_frame(&mut self, frame: &SequencedFrame) -> Result<(), LiveError> {
        self.session.observe_frame(frame)
    }
    fn observe_context_row(
        &mut self,
        row: &crate::live::recorder::context::ContextRow,
        receipt: Ts,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.session.observe_context_row(row, receipt, sequence)
    }
}
impl RecorderConsumer<StoreRollupSink> for FreshResidentSession<'_, '_, '_> {
    fn read_closed_minute_confirmed_through(&self) -> Result<Option<Ts>, LiveError> {
        self.session.read_closed_minute_confirmed_through()
    }

    fn prepare_restart(
        &mut self,
        core: &mut RecorderCore,
        at: Ts,
    ) -> Result<std::collections::BTreeMap<crate::live::endpoint::WsRoute, u64>, LiveError> {
        self.session.prepare_transport_restart(core, at)
    }
    fn advance(
        &mut self,
        core: &mut RecorderCore,
        sink: &mut StoreRollupSink,
        now: Ts,
    ) -> Result<(), LiveError> {
        let step = *self.services.watermark.borrow();
        sink.set_watermark(step);
        self.session.set_watermark(step);
        self.services.publisher.set_watermark(step);
        if self
            .services
            .last_control
            .is_none_or(|last| now.0.saturating_sub(last.0) >= self.services.control_every.0)
        {
            self.services.ledger_wal.probe(self.session, now)?;
        }
        for body in self.services.read_control(self.session.kernel(), now)? {
            match body {
                EventPayload::PackageActivation(request) => {
                    self.session
                        .append_package_activation(core, sink, request, now)?;
                }
                body => self.session.append_control(core, sink, body, now)?,
            }
        }
        if let Some(activation) = &mut self.services.activation {
            let mut receipts = crate::projection::command_receipts::CombinedCommandReceipts {
                operator: &mut self.services.operator_receipts,
                activation: &mut activation.receipts,
            };
            self.session
                .execute_ready_observed(core, sink, now, &mut receipts)?;
        } else {
            self.session.execute_ready_observed(
                core,
                sink,
                now,
                &mut self.services.operator_receipts,
            )?;
        }
        self.services.refresh_fresh_report(core, self.session)?;
        if self.session.committed_cuts() > 0 {
            self.services
                .publish_health(self.session.kernel(), core, now);
        }
        if !self.services.read_stop_requested()?
            && self.services.checkpoint_due(now)
            && self.session.kernel().confirmation().queued_rows == 0
            && self.session.kernel().confirmation().pending_boundaries == 0
        {
            let result = (|| {
                let limits = self.services.checkpoint_publication_limits()?;
                self.session.record_store_checkpoint(
                    core,
                    sink,
                    &self.services.checkpoint_root,
                    &self.services.checkpoint_directory,
                    now,
                    limits,
                )
            })();
            self.services.acknowledge_periodic_checkpoint(now, result)?;
        }
        Ok(())
    }
}

pub(in crate::live::recorder) struct ResidentRecovery<'p, 'a> {
    pub recovery: &'p mut RecoveryDecisionRun<'a>,
    pub services: &'p mut ResidentServices,
}
impl RecorderLoopDriver for ResidentRecovery<'_, '_> {
    fn read_stop_requested(&self) -> Result<bool, LiveError> {
        self.services.read_stop_requested()
    }
    fn observe_ledger_wal(&mut self, at: Ts, admitted: bool) -> bool {
        self.services
            .ledger_wal
            .observe(self.recovery, at, admitted, self.services.control_every)
    }
    fn read_tape_seal_watermark(&self) -> Option<watch::Receiver<Watermark>> {
        Some(self.services.watermark.clone())
    }
    fn prepare_tape_seal(&mut self, at: Ts) -> Result<Option<TapeSealDispatch>, LiveError> {
        self.recovery.prepare_hourly_tape_seal(at)
    }
    fn accept_tape_seal(&mut self, event: SealWorkerEvent) -> Result<(), LiveError> {
        self.recovery.accept_hourly_tape_seal(event)
    }
    fn record_tape_seal_status(&mut self, status: SealSupervisorStatus, error: Option<String>) {
        self.services.record_tape_maintenance(status, error);
    }
    fn prepare_closed_minute_poll(
        &mut self,
        at: Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        if self.services.read_stop_requested()?
            || !self
                .services
                .checkpoint_recovery_catchup(self.recovery, at)?
            || self.services.read_stop_requested()?
        {
            return Ok(crate::live::ingest::ClosedMinutePollCommand::Waiting);
        }
        self.recovery.prepare_closed_minute_command(
            &self.services.closed_minute_guard,
            self.services.closed_minute_maximum_rows,
            at,
        )
    }

    fn read_closed_minute_confirmed_through(&self) -> Result<Option<Ts>, LiveError> {
        self.recovery.read_closed_minute_confirmed_through()
    }

    fn read_core(&self) -> Result<&RecorderCore, LiveError> {
        self.recovery.core()
    }
    fn read_core_mut(&mut self) -> Result<&mut RecorderCore, LiveError> {
        RecorderLoopDriver::read_core_mut(self.recovery)
    }
    fn prepare_transport(
        &mut self,
        at: Ts,
    ) -> Result<std::collections::BTreeMap<crate::live::endpoint::WsRoute, u64>, LiveError> {
        RecorderLoopDriver::prepare_transport(self.recovery, at)
    }
    fn apply_input(&mut self, input: crate::live::ingest::IngestInput) -> Result<(), LiveError> {
        self.recovery
            .set_watermark(*self.services.watermark.borrow())?;
        self.recovery.apply_resident_input(input)
    }
    fn evaluate(&mut self, at: Ts) -> Result<RecorderTick, LiveError> {
        self.recovery
            .set_watermark(*self.services.watermark.borrow())?;
        self.recovery.evaluate_resident(at)
    }
    fn advance(&mut self, at: Ts) -> Result<(), LiveError> {
        if self.services.read_stop_requested()? {
            return Ok(());
        }
        if let Some(receipts) = self.recovery.take_recovered_operator_receipts() {
            self.services.operator_receipts.merge_recovered(receipts);
        }
        self.services
            .bind_activation(self.recovery.kernel()?)
            .map_err(LiveError::frame)?;
        if let Some(receipts) = self.recovery.take_recovered_activation_receipts()
            && let Some(activation) = &mut self.services.activation
        {
            activation.receipts.merge_recovered(receipts);
        }
        let step = *self.services.watermark.borrow();
        self.recovery.set_watermark(step)?;
        self.services.publisher.set_watermark(step);
        if self
            .services
            .last_control
            .is_none_or(|last| at.0.saturating_sub(last.0) >= self.services.control_every.0)
        {
            self.services.ledger_wal.probe(self.recovery, at)?;
        }
        for body in self.services.read_control(self.recovery.kernel()?, at)? {
            match body {
                EventPayload::PackageActivation(request) => {
                    self.recovery.append_package_activation(request, at)?
                }
                body => self.recovery.append_control(body, at)?,
            }
        }
        if self
            .services
            .checkpoint_recovery_catchup(self.recovery, at)?
        {
            if let Some(activation) = &mut self.services.activation {
                let mut receipts = crate::projection::command_receipts::CombinedCommandReceipts {
                    operator: &mut self.services.operator_receipts,
                    activation: &mut activation.receipts,
                };
                self.recovery.advance_observed(at, &mut receipts)?;
            } else {
                self.recovery
                    .advance_observed(at, &mut self.services.operator_receipts)?;
            }
        }
        self.services
            .publish_health(self.recovery.kernel()?, self.recovery.core()?, at);
        if !self.services.read_stop_requested()?
            && self.recovery.phase()
                == crate::live::recorder::checkpoint::recovery::RecoveryRunPhase::Decision
            && self.services.checkpoint_due(at)
            && self.recovery.kernel()?.confirmation().queued_rows == 0
        {
            let result = (|| {
                let limits = self.services.checkpoint_publication_limits()?;
                self.recovery.record_store_checkpoint(
                    &self.services.checkpoint_root,
                    &self.services.checkpoint_directory,
                    at,
                    limits,
                )
            })();
            self.services.acknowledge_periodic_checkpoint(at, result)?;
        }
        Ok(())
    }
}
