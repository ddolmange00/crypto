//! Capture under the same exclusive native owner borrow, then fsync before pointer publication.
use super::*;
use crate::live::recorder::checkpoint::{
    CapturedRecorderCheckpoint, RecorderCheckpointLimits, RecorderCheckpointPublication, refuse,
    session_budget,
};
use crate::live::recorder::sink::{StoreRollupSink, StoreSinkSnapshot};
use std::path::Path;

impl DecisionSession<'_, '_> {
    /// Core/session-only capture. Store-backed callers use capture_store_checkpoint so held
    /// output rows share the artifact; this owner-only form attests no sink continuity.
    pub fn capture_recorder_checkpoint(
        &self,
        core: &RecorderCore,
        observation_at: Ts,
        limits: RecorderCheckpointLimits,
    ) -> Result<CapturedRecorderCheckpoint, LiveError> {
        self.capture_checkpoint_owners(core, None, observation_at, limits)
    }

    /// Same observation boundary, including native output not yet released to staging.
    pub fn capture_store_checkpoint(
        &self,
        core: &RecorderCore,
        sink: &StoreRollupSink,
        observation_at: Ts,
        limits: RecorderCheckpointLimits,
    ) -> Result<CapturedRecorderCheckpoint, LiveError> {
        self.validate_recorder_binding(core)?;
        sink.validate_checkpoint_position(self.last_position.as_ref(), observation_at)?;
        let buffers = sink.capture_snapshot_checked(observation_at, limits.live)?;
        self.capture_checkpoint_owners(core, Some(buffers), observation_at, limits)
    }

    fn capture_checkpoint_owners(
        &self,
        core: &RecorderCore,
        sink: Option<StoreSinkSnapshot>,
        observation_at: Ts,
        limits: RecorderCheckpointLimits,
    ) -> Result<CapturedRecorderCheckpoint, LiveError> {
        self.validate_recorder_binding(core)?;
        let core_snapshot = core.capture_snapshot_checked(observation_at, limits.live)?;
        let session = self.capture_snapshot_checked(
            core,
            observation_at,
            session_budget(&core_snapshot, sink.as_ref(), limits.live)?,
        )?;
        let kernel = self
            .kernel
            .capture_full_state(session.reference_at(), limits.kernel.campaign)
            .map_err(refuse)?;
        CapturedRecorderCheckpoint::from_native(kernel, core_snapshot, session, sink)
    }

    /// Publishes an owner-only checkpoint; Store-backed callers use record_store_checkpoint.
    /// The caller owns cadence/retention. A refused file is never published as a pointer.
    pub fn record_recorder_checkpoint(
        &mut self,
        core: &mut RecorderCore,
        root: &Path,
        relative_dir: &str,
        observation_at: Ts,
        limits: RecorderCheckpointLimits,
    ) -> Result<(), LiveError> {
        let captured = self.capture_recorder_checkpoint(core, observation_at, limits)?;
        self.publish_checkpoint(core, captured, root, relative_dir, limits.into())
            .map(|_| ())
    }

    pub fn record_store_checkpoint<'a>(
        &mut self,
        core: &mut RecorderCore,
        sink: &StoreRollupSink,
        root: &Path,
        relative_dir: &str,
        observation_at: Ts,
        publication: impl Into<RecorderCheckpointPublication<'a>>,
    ) -> Result<crypto_store::ledger::CheckpointFile, LiveError> {
        let publication = publication.into();
        let limits = publication.limits;
        let began = std::time::Instant::now();
        let captured = self.capture_store_checkpoint(core, sink, observation_at, limits)?;
        let capture_ms = began.elapsed().as_millis();
        let file = self.publish_checkpoint(core, captured, root, relative_dir, publication)?;
        eprintln!(
            "recorder decision checkpoint committed capture_validate_ms={} total_ms={}",
            capture_ms,
            began.elapsed().as_millis()
        );
        Ok(file)
    }

    fn publish_checkpoint(
        &mut self,
        core: &mut RecorderCore,
        captured: CapturedRecorderCheckpoint,
        root: &Path,
        relative_dir: &str,
        publication: RecorderCheckpointPublication<'_>,
    ) -> Result<crypto_store::ledger::CheckpointFile, LiveError> {
        let file = captured.write_file_with_basis(
            root,
            relative_dir,
            publication.limits.artifact,
            publication.basis,
        )?;
        if let Err(error) = self
            .kernel
            .record_checkpoint(file.clone(), captured.reference_at())
        {
            let detail = error.to_string();
            self.failed = Some(detail.clone());
            core.decision_failure = Some(detail);
            return Err(refuse(error));
        }
        Ok(file)
    }
}
