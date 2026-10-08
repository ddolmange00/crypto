//! Persist a quarantined market owner; only a checkpoint pointer may change the ledger.
use super::*;
use crate::kernel::ledger::WriterSink;
use crate::live::recorder::checkpoint::{
    CapturedRecorderCheckpoint, RecorderCheckpointPublication, session_budget,
};
use crate::live::recorder::session::DecisionSessionSnapshot;
use crypto_store::ledger::{LedgerPolicy, LedgerReader};
use std::path::Path;

impl RecorderMarketRecovery<'_> {
    /// Authenticates the actual writer and complete current Tape before publishing one state
    /// pointer. Trade/mark obligations, original pending owner and execution quarantine remain.
    /// An uncertain publication latches this owner; fresh cold recovery must inspect the ledger.
    pub fn record_store_checkpoint<'a>(
        &mut self,
        mut writer: WriterSink,
        root: &Path,
        relative_dir: &str,
        observation_at: Ts,
        publication: impl Into<RecorderCheckpointPublication<'a>>,
    ) -> Result<crypto_store::ledger::CheckpointFile, RecoveryError> {
        let result = self.publish_market_checkpoint(
            &mut writer,
            root,
            relative_dir,
            observation_at,
            publication.into(),
        );
        if let Err(error) = &result {
            let detail = error.to_string();
            self.failed = Some(detail.clone());
            self.recovery.checkpoint_core.decision_failure = Some(detail);
        }
        result
    }

    pub(super) fn publish_market_checkpoint(
        &mut self,
        writer: &mut WriterSink,
        root: &Path,
        relative_dir: &str,
        observation_at: Ts,
        publication: RecorderCheckpointPublication<'_>,
    ) -> Result<crypto_store::ledger::CheckpointFile, RecoveryError> {
        let limits = publication.limits;
        let began = std::time::Instant::now();
        self.check_health().map_err(lineage)?;
        if observation_at < self.started_at
            || observation_at < self.recovery.checkpoint_core.read_observed_through()
        {
            return Err(lineage("market checkpoint precedes observations"));
        }
        self.recovery.validate_market_entry(observation_at)?;
        self.validate_decision_writer(writer)?;
        let cut = self.recovery.recovered.last_cut.clone();
        // A reopened market sink has no append receipt: this verifies the full source stream
        // through actual EOF, including raw records/leases added during this recovery attempt.
        self.sink
            .validate_checkpoint_position(cut.as_ref(), observation_at)
            .map_err(lineage)?;
        let sink = self
            .sink
            .capture_snapshot_checked(observation_at, limits.live)
            .map_err(lineage)?;
        // Bind the confirmed original cut exactly as decision handoff does; no cursor, input,
        // trade obligation, transport epoch or economic owner is reset or consumed here.
        self.recovery.checkpoint_core.last_decision_position = cut.clone();
        let core = self
            .recovery
            .checkpoint_core
            .capture_snapshot_checked(observation_at, limits.live)
            .map_err(lineage)?;
        let session = DecisionSessionSnapshot::capture_recovery_checked(
            &self.recovery.recovered.kernel,
            &self.recovery.checkpoint_core,
            &self.recovery.durable_pending,
            self.recovery.recovered.completed_steps,
            cut.as_ref(),
            observation_at,
            session_budget(&core, Some(&sink), limits.live).map_err(lineage)?,
        )
        .map_err(lineage)?;
        let kernel = self
            .recovery
            .recovered
            .kernel
            .capture_full_state(session.reference_at(), limits.kernel.campaign)
            .map_err(lineage)?;
        let captured = CapturedRecorderCheckpoint::from_native(kernel, core, session, Some(sink))
            .map_err(lineage)?;
        let capture_ms = began.elapsed().as_millis();
        let file = captured
            .write_file_with_basis(root, relative_dir, limits.artifact, publication.basis)
            .map_err(lineage)?;
        let expected_file = file.clone();
        let reference_at = captured.reference_at();
        // The original writer safety/queue contract was checked above. The kernel remains
        // without a writer; this path has no step or order/effect executor access.
        let receipt = writer
            .writer
            .append_checkpoint(file, reference_at, writer.watermark)?;
        let reader = LedgerReader::open(writer.writer.path(), &LedgerPolicy::default())?;
        if receipt.tail != reader.verify()?
            || receipt.tail.chain != self.recovery.recovered.ledger_tail.chain
        {
            return Err(lineage("market checkpoint publication tail changed"));
        }
        let pointer = reader
            .read_row(receipt.tail.last_seq)?
            .ok_or_else(|| lineage("published market checkpoint pointer missing"))?;
        if pointer.available_at != reference_at
            || pointer
                .checkpoint()
                .is_none_or(|row| row.state.as_ref() != Some(&expected_file))
        {
            return Err(lineage("published market checkpoint row is not a pointer"));
        }
        self.recovery.recovered.ledger_tail = receipt.tail;
        self.recovery.checkpoint_pointer = pointer;
        eprintln!(
            "recorder market checkpoint committed seq={} capture_validate_ms={} total_ms={}",
            receipt.tail.last_seq,
            capture_ms,
            began.elapsed().as_millis()
        );
        Ok(expected_file)
    }
}
