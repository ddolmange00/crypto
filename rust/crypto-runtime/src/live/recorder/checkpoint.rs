//! One bounded authenticated artifact for all dequeue/decision owners at a shared observation cut.
//! Loading is not WAL reconciliation or permission to attach a writer/start transport.
pub mod recovery;
use std::path::Path;

use crypto_domain::{fingerprint::RunKey, num::Ts, snapshot::SnapshotLimits};
use crypto_store::checkpoint::{CheckpointBasis, CheckpointLimits};
use crypto_store::ledger::{CheckpointFile, LedgerReader};
use serde::{Deserialize, Serialize};

use super::core::{RecorderCore, RecorderCoreSnapshot};
use super::resident::ResidentPolicy;
use super::session::{DecisionSessionSnapshot, PreparedDecisionSession};
use super::sink::{PreparedStoreBuffers, StoreSinkSnapshot};
use crate::kernel::snapshot::artifact::{
    LoadedKernelCheckpoint, read_kernel_checkpoint_with_companion_bounded,
};
use crate::kernel::snapshot::{CapturedKernelState, KernelSnapshotLimits};
use crate::live::error::LiveError;

const SCHEMA: &str = "crypto.v3.RecorderCheckpointCompanion.v3";

#[derive(Debug, Clone, Copy)]
pub struct RecorderCheckpointLimits {
    pub artifact: CheckpointLimits,
    pub kernel: KernelSnapshotLimits,
    /// Combined core, session and optional store buffers; separate from native kernel owners.
    pub live: SnapshotLimits,
}

/// One publication policy for both decision and quarantined recovery owners. The optional basis
/// changes storage representation only; native capture and pointer commit use the same path.
#[derive(Clone, Copy)]
pub struct RecorderCheckpointPublication<'a> {
    pub limits: RecorderCheckpointLimits,
    pub basis: Option<&'a CheckpointBasis>,
}
impl From<RecorderCheckpointLimits> for RecorderCheckpointPublication<'_> {
    fn from(limits: RecorderCheckpointLimits) -> Self {
        Self {
            limits,
            basis: None,
        }
    }
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct RecorderCompanion {
    schema: String,
    pub observation_at: Ts,
    /// Attested from the native sequencer while the session/core exclusive borrow is held.
    /// This is an ingest high-water mark, never a physical Tape row number.
    pub last_allocated_input_sequence: Option<u64>,
    pub core: RecorderCoreSnapshot,
    pub session: DecisionSessionSnapshot,
    /// Legacy owner-only artifacts have no durable output-buffer claim.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sink: Option<StoreSinkSnapshot>,
}

/// Only a healthy native session can create this handle; arbitrary DTOs cannot mint it.
pub struct CapturedRecorderCheckpoint {
    kernel: CapturedKernelState,
    companion: RecorderCompanion,
}

pub(super) fn refuse(detail: impl std::fmt::Display) -> LiveError {
    LiveError::frame(format!("recorder checkpoint: {detail}"))
}

pub(super) fn session_budget(
    core: &RecorderCoreSnapshot,
    sink: Option<&StoreSinkSnapshot>,
    limits: SnapshotLimits,
) -> Result<SnapshotLimits, LiveError> {
    let usage = core.budget_usage()?;
    let sink_usage = sink
        .map(StoreSinkSnapshot::budget_usage)
        .transpose()?
        .unwrap_or(SnapshotLimits {
            max_entries: 0,
            max_string_bytes: 0,
        });
    Ok(SnapshotLimits {
        max_entries: limits
            .max_entries
            .checked_sub(usage.max_entries)
            .and_then(|n| n.checked_sub(sink_usage.max_entries))
            .and_then(|n| n.checked_sub(1))
            .ok_or_else(|| refuse("joint live entry budget"))?,
        max_string_bytes: limits
            .max_string_bytes
            .checked_sub(usage.max_string_bytes)
            .and_then(|n| n.checked_sub(sink_usage.max_string_bytes))
            .and_then(|n| n.checked_sub(SCHEMA.len()))
            .ok_or_else(|| refuse("joint live string budget"))?,
    })
}

impl CapturedRecorderCheckpoint {
    /// The resident position loop owns the same native components as DecisionSession.
    /// Capture them at one completed physical cut, including between-minute quote cuts.
    #[allow(clippy::too_many_arguments)]
    pub(in crate::live::recorder) fn capture_current(
        kernel: &crate::kernel::Kernel<'_>,
        core: &RecorderCore,
        inputs: &super::inputs::DecisionInputs,
        cuts: u64,
        sink: &super::sink::StoreRollupSink,
        observation_at: Ts,
        limits: RecorderCheckpointLimits,
    ) -> Result<Self, LiveError> {
        core.validate_backfill_binding(inputs.read_backfill_proofs())?;
        let position = core.last_decision_position_checked()?;
        sink.validate_checkpoint_position(position, observation_at)?;
        let buffers = sink.capture_snapshot_checked(observation_at, limits.live)?;
        let core_snapshot = core.capture_snapshot_checked(observation_at, limits.live)?;
        let session = DecisionSessionSnapshot::capture_recovery_checked(
            kernel,
            core,
            inputs,
            cuts,
            position,
            observation_at,
            session_budget(&core_snapshot, Some(&buffers), limits.live)?,
        )?;
        let captured = kernel
            .capture_full_state(session.reference_at(), limits.kernel.campaign)
            .map_err(refuse)?;
        Self::from_native(captured, core_snapshot, session, Some(buffers))
    }

    pub(super) fn from_native(
        kernel: CapturedKernelState,
        core: RecorderCoreSnapshot,
        session: DecisionSessionSnapshot,
        sink: Option<StoreSinkSnapshot>,
    ) -> Result<Self, LiveError> {
        if kernel.sections().ledger != session.kernel_ledger
            || kernel.sections().captured_at != session.reference_at()
            || core.captured_at != session.captured_at
            || core.last_decision_position != session.last_position
            || core.sequencer.next != session.next_input_sequence
        {
            return Err(refuse("native owners differ at capture"));
        }
        if let Some(sink) = &sink {
            validate_sink_binding(sink, &core, &session)?;
        }
        Ok(Self {
            kernel,
            companion: RecorderCompanion {
                schema: SCHEMA.into(),
                observation_at: session.captured_at,
                last_allocated_input_sequence: core.sequencer.next.checked_sub(1),
                core,
                session,
                sink,
            },
        })
    }

    pub fn observation_at(&self) -> Ts {
        self.companion.observation_at
    }
    pub fn decision_at(&self) -> Option<Ts> {
        self.companion
            .session
            .last_position
            .as_ref()
            .map(|p| p.decision_at)
    }
    pub fn reference_at(&self) -> Ts {
        self.kernel.sections().captured_at
    }

    /// Uses the existing typed Arrow IPC/ZSTD store codec; no JSON snapshot tree/copy.
    /// Publish the returned file pointer only after this fsynced file succeeds.
    pub fn write_file(
        &self,
        root: &Path,
        relative_dir: &str,
        limits: CheckpointLimits,
    ) -> Result<CheckpointFile, LiveError> {
        self.write_file_with_basis(root, relative_dir, limits, None)
    }

    pub fn write_file_with_basis(
        &self,
        root: &Path,
        relative_dir: &str,
        limits: CheckpointLimits,
        basis: Option<&CheckpointBasis>,
    ) -> Result<CheckpointFile, LiveError> {
        let began = std::time::Instant::now();
        let file = self
            .kernel
            .write_file_with_companion_and_basis(
                root,
                relative_dir,
                self.companion.session.cuts,
                self.companion.session.last_position.as_ref(),
                &self.companion,
                limits,
                basis,
            )
            .map_err(|error| match error {
                crate::kernel::KernelError::CheckpointBudget => LiveError::CheckpointBudget,
                error => refuse(error),
            })?;
        // These are measurements of this actual native encoder pass. Artifact publication
        // precedes the ledger pointer; do not report this line as a committed checkpoint.
        eprintln!(
            "recorder checkpoint artifact sha256={} bytes={} size_alert={} alert_bytes={} encode_publish_ms={} observation_at_us={} decision_at_us={:?} basis={} ledger_pointer=pending",
            file.sha256.to_hex(),
            file.bytes,
            file.bytes > crypto_store::checkpoint::CheckpointRetentionPolicy::INITIAL.alert_bytes,
            crypto_store::checkpoint::CheckpointRetentionPolicy::INITIAL.alert_bytes,
            began.elapsed().as_millis(),
            self.observation_at().0,
            self.decision_at().map(|at| at.0),
            basis.map_or_else(
                || "standalone".into(),
                |basis| basis.pointer().sha256.to_hex()
            )
        );
        Ok(file)
    }
}

/// Authenticated checkpoint owners only. The caller must restore the original kernel and
/// validate the returned session against it; later Tape/ledger suffixes remain unapplied here.
pub struct LoadedRecorderCheckpoint {
    kernel: LoadedKernelCheckpoint,
    core: RecorderCore,
    session: PreparedDecisionSession,
    sink: Option<PreparedStoreBuffers>,
}
impl LoadedRecorderCheckpoint {
    pub fn kernel(&self) -> &LoadedKernelCheckpoint {
        &self.kernel
    }
    pub fn core(&self) -> &RecorderCore {
        &self.core
    }
    /// No writer or suffix authority is added. Bind the prepared session only to this restored cut.
    pub fn into_parts(
        self,
    ) -> (
        LoadedKernelCheckpoint,
        RecorderCore,
        PreparedDecisionSession,
        Option<PreparedStoreBuffers>,
    ) {
        (self.kernel, self.core, self.session, self.sink)
    }
}

pub fn read_recorder_checkpoint(
    root: &Path,
    ledger: &LedgerReader,
    checkpoint_seq: u64,
    run_key: RunKey,
    seed_at: Ts,
    policy: &ResidentPolicy,
    limits: RecorderCheckpointLimits,
) -> Result<LoadedRecorderCheckpoint, LiveError> {
    let loaded = read_kernel_checkpoint_with_companion_bounded::<RecorderCompanion>(
        root,
        ledger,
        checkpoint_seq,
        run_key,
        limits.artifact,
        limits.kernel.owner,
    )
    .map_err(refuse)?;
    let (kernel, companion) = loaded.into_parts();
    let (core, session, sink) = prepare_owners(&kernel, companion, seed_at, policy, limits.live)?;
    Ok(LoadedRecorderCheckpoint {
        kernel,
        core,
        session,
        sink,
    })
}

pub(in crate::live::recorder) fn prepare_owners(
    kernel: &LoadedKernelCheckpoint,
    companion: RecorderCompanion,
    seed_at: Ts,
    policy: &ResidentPolicy,
    live_limits: SnapshotLimits,
) -> Result<
    (
        RecorderCore,
        PreparedDecisionSession,
        Option<PreparedStoreBuffers>,
    ),
    LiveError,
> {
    prepare_owners_with_locations(kernel, companion, seed_at, policy, live_limits, None)
}

fn prepare_owners_with_locations(
    kernel: &LoadedKernelCheckpoint,
    companion: RecorderCompanion,
    seed_at: Ts,
    policy: &ResidentPolicy,
    live_limits: SnapshotLimits,
    replica: Option<&crypto_store::retention::CheckedColdReplica>,
) -> Result<
    (
        RecorderCore,
        PreparedDecisionSession,
        Option<PreparedStoreBuffers>,
    ),
    LiveError,
> {
    let session_limits = session_budget(&companion.core, companion.sink.as_ref(), live_limits)?;
    let legacy = companion.session.last_position.is_some()
        && (companion.schema == "crypto.v3.RecorderCheckpointCompanion.v2"
            || (companion.schema == "crypto.v3.RecorderCheckpointCompanion.v1"
                && companion.sink.is_none()));
    if (companion.schema != SCHEMA && !legacy)
        || companion.observation_at != companion.core.captured_at
        || companion.observation_at != companion.session.captured_at
        || companion.observation_at < kernel.captured().sections().captured_at
        || kernel.last_cut() != companion.session.last_position.as_ref()
        || kernel.captured().sections().captured_at != companion.session.reference_at()
        || kernel.completed_steps() != companion.session.cuts
        || kernel.captured().sections().ledger != companion.session.kernel_ledger
        || companion.session.next_input_sequence != companion.core.sequencer.next
        || companion.last_allocated_input_sequence != companion.core.sequencer.next.checked_sub(1)
    {
        return Err(refuse(
            "authenticated companion/kernel cut or cursor differs",
        ));
    }
    if let Some(sink) = &companion.sink {
        validate_sink_binding(sink, &companion.core, &companion.session)?;
    }
    let sink = companion
        .sink
        .map(|s| match replica {
            Some(replica) => {
                s.validate_checked_with_cold_replica(companion.observation_at, live_limits, replica)
            }
            None => s.validate_checked(companion.observation_at, live_limits),
        })
        .transpose()?;
    let core = RecorderCore::restore_snapshot_checked(
        companion.core,
        companion.observation_at,
        &policy.live,
        &policy.recorder,
        kernel.last_cut(),
        companion.last_allocated_input_sequence,
        live_limits,
    )?;
    let session = companion
        .session
        .prepare_restoration(
            &core,
            companion.observation_at,
            seed_at,
            policy.inputs,
            session_limits,
        )?
        .with_kernel_binding(kernel.captured().sections().binding.clone());
    Ok((core, session, sink))
}

fn validate_sink_binding(
    sink: &StoreSinkSnapshot,
    core: &RecorderCoreSnapshot,
    session: &DecisionSessionSnapshot,
) -> Result<(), LiveError> {
    if let Some(saved) = &sink.reconciliation {
        if let Some(replay) = &saved.replay {
            replay.validate_native_checkpoint(core)?;
        }
        if let Some(recovery) = &saved.recovery {
            recovery.validate_native_checkpoint(core)?;
        }
    }
    let valid_tape = match &session.last_position {
        Some(cut) => {
            sink.next_tape_seq > cut.last_seq
                && sink.tape_prefix.first_seq == cut.prefix_first_seq
                && (sink.next_tape_seq != cut.last_seq.saturating_add(1)
                    || sink.tape_prefix.digest == cut.prefix_digest)
        }
        None => session.cuts == 0 && sink.next_tape_seq >= 1 && sink.tape_prefix.first_seq == 1,
    };
    let settle = core
        .policy
        .rollup_close_grace
        .checked_add(core.policy.mark_official_window)?;
    if sink.captured_at != core.captured_at || sink.settle != settle || !valid_tape {
        return Err(refuse("sink buffer policy/Tape/cut binding differs"));
    }
    Ok(())
}
