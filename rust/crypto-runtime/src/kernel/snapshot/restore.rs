use super::*;
use crate::kernel::ledger::snapshot::VerifiedLedgerCheckpoint;
use crypto_store::ledger::LedgerReader;

impl<'a> Kernel<'a> {
    /// Reconstitute all owners in a fresh sinkless kernel from a trusted in-memory capture.
    /// The physical checkpoint row authenticates the ledger cut, not an arbitrary state file.
    /// The caller must reconcile every later durable row before attaching any writer.
    pub fn restore_captured_state(
        config: &'a KernelConfig,
        sources: Vec<SymbolSource<'a>>,
        captured: CapturedKernelState,
        original_ledger: &LedgerReader,
        checkpoint_seq: u64,
        limits: KernelSnapshotLimits,
    ) -> Result<Self, KernelError> {
        Self::create(config, sources, None)?.apply_captured_state(
            captured,
            original_ledger,
            checkpoint_seq,
            limits,
        )
    }

    /// Same reconstruction for resident, owned bar/producers using the original trusted seed.
    pub fn restore_captured_owned_state(
        config: &'a KernelConfig,
        sources: Vec<OwnedSymbolSource<'a>>,
        captured: CapturedKernelState,
        original_ledger: &LedgerReader,
        checkpoint_seq: u64,
        limits: KernelSnapshotLimits,
    ) -> Result<Self, KernelError> {
        Self::create_owned(config, sources, None)?.apply_captured_state(
            captured,
            original_ledger,
            checkpoint_seq,
            limits,
        )
    }

    fn apply_captured_state(
        mut self,
        captured: CapturedKernelState,
        reader: &LedgerReader,
        checkpoint_seq: u64,
        limits: KernelSnapshotLimits,
    ) -> Result<Self, KernelError> {
        let s = captured.sections;
        let at = s.captured_at;
        self.validate_snapshot_binding(&s.binding)?;
        if s.schema != SCHEMA
            || s.engine != crate::replay::kernel_run::KERNEL_ENGINE_VERSION
            || s.run_key != self.config.run_key
            || s.history.len() != self.lanes.len()
            || s.history.len() > limits.owner.max_entries
        {
            return Err(refuse(
                "schema/engine/run/immutable source/history count differs",
            ));
        }
        let anchor = VerifiedLedgerCheckpoint::read(reader, checkpoint_seq, self.config.run_key)?;
        let decision = DecisionState::restore_snapshot_checked(
            s.decision,
            self.config,
            at,
            limits.campaign,
            Some(reader),
        )?;
        let pending = decision
            .last_decision_at
            .map(|_| boundary::pending_digest(&decision))
            .transpose()?;
        let ledger = LedgerTask::restore_snapshot_checked(
            s.ledger,
            &anchor,
            pending,
            self.config.policies.ledger_queue,
        )?;
        // This object was constructed here and cannot be observed until every section validates.
        // Errors drop the private candidate; the source kernel/ledger are never mutated.
        self.state = decision;
        self.ledger = ledger;
        self.last_decision_at = self.state.last_decision_at;
        self.restore_books_snapshot_checked(s.books, at, limits.owner)?;
        self.restore_input_snapshot_checked(s.inputs, at, limits.owner)?;
        self.restore_aux_snapshot_checked(s.auxiliary, at, limits.owner)?;
        let history = s
            .history
            .into_iter()
            .zip(&self.lanes)
            .map(|(saved, lane)| {
                lane.driver
                    .prepare_history_snapshot(saved, at, limits.owner)
            })
            .collect::<Result<Vec<_>, _>>()?;
        for (lane, history) in self.lanes.iter_mut().zip(history) {
            lane.driver.apply_history_snapshot(history);
        }
        Ok(self)
    }
}
