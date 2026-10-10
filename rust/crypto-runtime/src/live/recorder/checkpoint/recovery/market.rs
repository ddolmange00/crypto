//! Authenticated cold owners enter one controlled market catch-up owner, never an execution session.
use super::*;
use crate::live::endpoint::WsRoute;
use crate::live::ingest::IngestInput;
use crate::live::recorder::core::RecorderTick;
use crate::live::recorder::sink::{SinkCounters, StoreRollupSink};
use crypto_store::lake::PublicationHistory;
use std::collections::BTreeMap;
mod checkpoint;
mod native_sink;
mod phase;
mod resume;
use native_sink::NativeRecoverySink;
pub use phase::{RecoveryDecisionRun, RecoveryRunPhase, RecoveryRunReport};
pub use resume::RecoveredDecisionRecorder;

pub struct RecorderMarketRecovery<'a> {
    recovery: RecorderRecovery<'a>,
    sink: StoreRollupSink,
    epoch_seeds: BTreeMap<WsRoute, u64>,
    started_at: Ts,
    tape_failures_before: u64,
    dropped_watermark_before: u64,
    dropped_error_before: u64,
    failed: Option<String>,
    transport_observed: bool,
}

impl<'a> RecorderRecovery<'a> {
    /// Own the unchanged physical Tape source and jointly adopt its authenticated held output,
    /// original selection/ID state and interrupted transport generations. No network is started.
    /// Consumes owners on failure: an uncertain attempt requires fresh cold recovery.
    pub fn begin_market_reconciliation(
        self,
        sink: StoreRollupSink,
        history: PublicationHistory,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<RecorderMarketRecovery<'a>, RecoveryError> {
        self.begin_market_reconciliation_controlled(sink, history, at, limits, &Default::default())
    }

    pub fn begin_market_reconciliation_controlled(
        mut self,
        mut sink: StoreRollupSink,
        history: PublicationHistory,
        at: Ts,
        limits: SnapshotLimits,
        control: &crypto_store::checkpoint::CheckpointReadControl,
    ) -> Result<RecorderMarketRecovery<'a>, RecoveryError> {
        control.check().map_err(lineage)?;
        self.validate_market_entry(at)?;
        sink.validate_recovery_tape(self.recovered.tape_prefix, self.recovered.tape_range)
            .map_err(lineage)?;
        let mut checkpoint_buffers = self
            .checkpoint_buffers
            .take()
            .ok_or_else(|| lineage("checkpoint has no authenticated Store buffers"))?;
        let mut saved_reconciliation = checkpoint_buffers.take_reconciliation();
        if let Some(saved) = &saved_reconciliation {
            history
                .validate_checkpoint_history(&saved.history)
                .map_err(lineage)?;
        }
        let buffers = sink
            .prepare_checkpoint_buffers_controlled(checkpoint_buffers, &history, at, control)
            .map_err(lineage)?;
        control.check().map_err(lineage)?;
        let mut publications = self
            .checkpoint_core
            .prepare_publication_reconciliation(&history, at, limits)
            .map_err(lineage)?;
        control.check().map_err(lineage)?;
        if let Some(saved) = &mut saved_reconciliation
            && let Some(replay) = saved.replay.take()
        {
            publications
                .adopt_checkpoint_replay(replay, &self.checkpoint_core, &history, at, limits)
                .map_err(lineage)?;
        }
        let held = publications.unpublished_marks(limits).map_err(lineage)?;
        let mut guard = StoreRollupSink::prepare_recovery_publications(held, limits.max_entries)
            .map_err(lineage)?;
        if let Some(saved) = saved_reconciliation
            && let Some(recovery) = saved.recovery
        {
            guard
                .adopt_checkpoint(recovery, &history, at, limits)
                .map_err(lineage)?;
        }
        publications
            .validate_guard_budget(guard.entry_count().map_err(lineage)?, limits)
            .map_err(lineage)?;
        let input_restart = self.durable_pending.prepare_restart(at).map_err(lineage)?;
        control.check().map_err(lineage)?;
        // This last fallible operation prepares all its minute owners before mutation. Every
        // remaining operation is an infallible assignment under these exclusively owned values.
        let epoch_seeds = self
            .checkpoint_core
            .prepare_transport_restart(at)
            .map_err(lineage)?;
        control.check().map_err(lineage)?;
        let replay = self
            .checkpoint_core
            .apply_publication_reconciliation(publications);
        self.durable_pending.apply_restart(input_restart);
        sink.apply_checkpoint_buffers(buffers);
        sink.apply_recovery_publications(history, replay, guard);
        let tape_failures_before = self.checkpoint_core.counters().tape_failures;
        let dropped_watermark_before = sink.counters().rows_dropped_watermark;
        let dropped_error_before = sink.counters().rows_dropped_error;
        Ok(RecorderMarketRecovery {
            recovery: self,
            sink,
            epoch_seeds,
            started_at: at,
            tape_failures_before,
            dropped_watermark_before,
            dropped_error_before,
            failed: None,
            transport_observed: false,
        })
    }

    fn validate_market_entry(&self, at: Ts) -> Result<(), RecoveryError> {
        let confirmation = self.recovered.kernel.confirmation();
        let tail = self.recovered.ledger_tail;
        if self.inputs.write_ahead_cuts() != 0
            || self
                .checkpoint_cut_count
                .checked_add(self.inputs.applied_cuts())
                != Some(self.recovered.completed_steps)
            || (self.recovered.completed_steps == 0) != self.recovered.last_cut.is_none()
            || self.recovered.kernel.state().last_decision_at
                != self.recovered.last_cut.as_ref().map(|cut| cut.decision_at)
            || self
                .recovered
                .last_cut
                .as_ref()
                .map_or(at < self.recovered.kernel.genesis_at(), |cut| {
                    cut.decision_at > at
                })
            || confirmation.queued_rows != 0
            || confirmation.failed.is_some()
            || self.recovered.kernel.chain().count() != tail.chain.last_seq
            || self.recovered.kernel.chain().head() != tail.chain.head
        {
            return Err(lineage(
                "unapplied WAL, unconfirmed ledger or invalid market cutoff",
            ));
        }
        Ok(())
    }
}

impl RecorderMarketRecovery<'_> {
    pub fn kernel(&self) -> &Kernel<'_> {
        self.recovery.kernel()
    }
    pub fn core(&self) -> &RecorderCore {
        &self.recovery.checkpoint_core
    }
    pub fn epoch_seeds(&self) -> &BTreeMap<WsRoute, u64> {
        &self.epoch_seeds
    }
    pub fn sink_counters(&self) -> &SinkCounters {
        self.sink.counters()
    }
    pub fn pending_trade_publications(&self) -> Option<usize> {
        self.sink.read_pending_trade_publications()
    }
    pub fn quarantined_trade_count(&self) -> usize {
        self.sink.quarantined_trade_count()
    }
    pub fn held_mark_count(&self) -> usize {
        self.sink.held_mark_count()
    }

    pub fn pending_snapshot(
        &self,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<DecisionInputsSnapshot, LiveError> {
        self.recovery
            .durable_pending
            .capture_snapshot_checked(at, limits)
    }

    /// Native public normalization, durable ingest allocation and original input identity rules.
    /// No kernel step or decision append is exposed while these market owners are quarantined.
    pub fn apply_input(&mut self, input: IngestInput) -> Result<(), LiveError> {
        self.apply_input_with_ceiling(input, None)
    }

    pub(in crate::live::recorder) fn apply_input_before(
        &mut self,
        input: IngestInput,
        ceiling: Ts,
    ) -> Result<(), LiveError> {
        self.apply_input_with_ceiling(input, Some(ceiling))
    }

    fn apply_input_with_ceiling(
        &mut self,
        input: IngestInput,
        ceiling: Option<Ts>,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        // Equal-epoch input can still originate from an already started connection.
        self.transport_observed |= !matches!(
            &input,
            IngestInput::WorkerTerminated { .. }
                | IngestInput::RestPolled { .. }
                | IngestInput::RestFailed { .. }
                | IngestInput::HlPolled { .. }
                | IngestInput::HlFailed { .. }
        );
        let bar_floor = self
            .recovery
            .checkpoint_core
            .read_native_bar_floor(&input)?;
        let context_boundary = self
            .recovery
            .checkpoint_core
            .read_native_context_boundary(&input)?;
        let mark_boundary = self
            .recovery
            .checkpoint_core
            .read_native_mark_boundary(&input)?;
        let mut sink = NativeRecoverySink::new(
            &mut self.sink,
            self.recovery
                .checkpoint_core
                .read_policy()
                .mark_official_window,
            bar_floor,
            context_boundary,
            mark_boundary,
        );
        let core = &mut self.recovery.checkpoint_core;
        let observer = &mut self.recovery.durable_pending;
        observer.bind_selected_minutes(bar_floor, core.read_native_mark_floor(&input)?);
        let result = match ceiling {
            Some(ceiling) => core.apply_input_observed_before(input, ceiling, &mut sink, observer),
            None => core.apply_input_observed(input, &mut sink, observer),
        }
        .map(|_| ());
        self.latch_capture(result)
    }

    pub fn evaluate(&mut self, now: Ts) -> Result<RecorderTick, LiveError> {
        self.evaluate_with_ceiling(now, None)
    }

    pub(in crate::live::recorder) fn evaluate_before(
        &mut self,
        now: Ts,
        ceiling: Ts,
    ) -> Result<RecorderTick, LiveError> {
        self.evaluate_with_ceiling(now, Some(ceiling))
    }

    fn evaluate_with_ceiling(
        &mut self,
        now: Ts,
        ceiling: Option<Ts>,
    ) -> Result<RecorderTick, LiveError> {
        self.check_health()?;
        if now < self.started_at {
            return Err(LiveError::frame("market timer precedes recovery"));
        }
        let mut sink = NativeRecoverySink::new(
            &mut self.sink,
            self.recovery
                .checkpoint_core
                .read_policy()
                .mark_official_window,
            None,
            None,
            None,
        );
        let core = &mut self.recovery.checkpoint_core;
        let result = match ceiling {
            Some(ceiling) => core.evaluate_observed_before(now, ceiling, &mut sink, &mut ()),
            None => core.evaluate(now, &mut sink),
        }
        .and_then(|tick| {
            let core = &mut self.recovery.checkpoint_core;
            if let Some(ceiling) = ceiling {
                self.recovery
                    .durable_pending
                    .close_due_marks_before(now, ceiling, || {
                        core.reserve_input_sequence(1, now, &mut sink)
                    })?;
            } else {
                self.recovery
                    .durable_pending
                    .close_due_marks(now, || core.reserve_input_sequence(1, now, &mut sink))?;
            }
            Ok(tick)
        });
        self.latch_capture(result)
    }

    /// A trade-only attestation releases proved native rows. Incomplete coverage can be retried
    /// after real additional polls; this still cannot return a runnable economic session.
    pub fn confirm_trade_catchup(&mut self) -> Result<(), LiveError> {
        self.check_health()?;
        self.sink
            .release_recovered_trades(&self.recovery.checkpoint_core)?;
        self.check_health()
    }

    fn check_health(&self) -> Result<(), LiveError> {
        if let Some(failed) = &self.failed {
            return Err(LiveError::frame(failed));
        }
        self.recovery
            .checkpoint_core
            .last_decision_position_checked()?;
        let counts = self.sink.counters();
        if self.recovery.checkpoint_core.counters().tape_failures != self.tape_failures_before
            || counts.rows_dropped_watermark != self.dropped_watermark_before
            || counts.rows_dropped_error != self.dropped_error_before
        {
            return Err(LiveError::frame(
                "market recovery capture lost durable output",
            ));
        }
        Ok(())
    }

    fn latch_capture<T>(&mut self, result: Result<T, LiveError>) -> Result<T, LiveError> {
        let result = result.and_then(|value| self.check_health().map(|()| value));
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
            self.recovery.checkpoint_core.decision_failure = Some(error.to_string());
        }
        result
    }
}
