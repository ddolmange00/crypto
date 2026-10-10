//! Same authenticated economic/input owners continue through the original decision path.
//! This synchronous handoff neither starts transport nor asserts complete live context readiness.
use super::*;
use crate::kernel::ledger::WriterSink;
use crate::live::recorder::session::RecoveredDecisionSession;
use crypto_store::ledger::{LedgerPolicy, LedgerReader};
mod maintenance;

pub struct RecoveredDecisionRecorder<'a> {
    kernel: Kernel<'a>,
    core: RecorderCore,
    sink: StoreRollupSink,
    session: RecoveredDecisionSession,
    epoch_seeds: BTreeMap<WsRoute, u64>,
    tape_failures_before: u64,
    dropped_watermark_before: u64,
    dropped_error_before: u64,
    failed: Option<String>,
}

impl<'a> RecorderMarketRecovery<'a> {
    /// Attach one actual ledger writer only after rechecking the original physical pointer/tail
    /// and latest decision Tape cut. Market observations may have added raw records/leases;
    /// those remain in this owned Tape and never rewind the current ingest allocator.
    /// Consumes owners on refusal; production use still requires runtime-start authorization.
    pub fn resume_decisions(
        mut self,
        writer: WriterSink,
        at: Ts,
    ) -> Result<RecoveredDecisionRecorder<'a>, RecoveryError> {
        self.check_health().map_err(lineage)?;
        if at < self.started_at || at < self.recovery.checkpoint_core.read_observed_through() {
            return Err(lineage("decision handoff precedes market observations"));
        }
        self.recovery.validate_market_entry(at)?;
        self.sink
            .confirm_trade_publications(&self.recovery.checkpoint_core)
            .map_err(lineage)?;
        if self.sink.held_mark_count() != 0 {
            return Err(lineage("unresolved recovery publication output"));
        }
        let cut = self.recovery.recovered.last_cut.clone();
        self.sink
            .validate_checkpoint_position(cut.as_ref(), at)
            .map_err(lineage)?;
        self.validate_decision_writer(&writer)?;
        // Only the cut cursor is rebound. Original market owners, current sequence/epoch and
        // durable pending observations accumulated during catchup are moved unchanged.
        self.recovery.checkpoint_core.last_decision_position = cut.clone();
        let session = RecoveredDecisionSession::prepare(
            self.recovery.durable_pending,
            self.recovery.recovered.completed_steps,
            cut,
            &self.recovery.recovered.kernel,
            &self.recovery.checkpoint_core,
        )
        .map_err(lineage)?;
        self.sink
            .release_recovered_trades(&self.recovery.checkpoint_core)
            .map_err(lineage)?;
        let counts = self.sink.counters();
        if counts.rows_dropped_watermark != self.dropped_watermark_before
            || counts.rows_dropped_error != self.dropped_error_before
            || self.sink.quarantined_trade_count() != 0
        {
            return Err(lineage(
                "decision handoff lost recovered publication output",
            ));
        }
        self.recovery
            .recovered
            .kernel
            .replace_sink(Some(Box::new(writer)));
        Ok(RecoveredDecisionRecorder {
            kernel: self.recovery.recovered.kernel,
            core: self.recovery.checkpoint_core,
            sink: self.sink,
            session,
            epoch_seeds: self.epoch_seeds,
            tape_failures_before: self.tape_failures_before,
            dropped_watermark_before: self.dropped_watermark_before,
            dropped_error_before: self.dropped_error_before,
            failed: None,
        })
    }

    pub(super) fn validate_decision_writer(
        &self,
        writer: &WriterSink,
    ) -> Result<(), RecoveryError> {
        if writer.writer.meta().genesis != self.recovery.run_key
            || writer.writer.tail() != self.recovery.recovered.ledger_tail
        {
            return Err(lineage(
                "decision writer run or current ledger tail changed",
            ));
        }
        let reader = LedgerReader::open(writer.writer.path(), &LedgerPolicy::default())?;
        if reader
            .read_row(self.recovery.checkpoint_pointer.seq)?
            .as_ref()
            != Some(&self.recovery.checkpoint_pointer)
            || reader.verify()? != writer.writer.tail()
        {
            return Err(lineage(
                "decision writer original checkpoint or physical tail differs",
            ));
        }
        Ok(())
    }
}

impl RecoveredDecisionRecorder<'_> {
    pub(super) fn arm_closed_minute_catchup(&mut self, at: Ts) -> Result<(), LiveError> {
        self.check_health()?;
        let result = self
            .session
            .arm_closed_minute_catchup(&mut self.kernel, &mut self.core, at);
        self.latch(result)
    }

    pub(super) fn prepare_closed_minute_command(
        &mut self,
        guard: &crypto_store::holdout::HoldoutLedger,
        maximum_rows: u16,
        at: Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        self.check_health()?;
        let result = self.prepare_closed_minute_admission(guard, maximum_rows, at);
        self.latch(result)
    }

    fn prepare_closed_minute_admission(
        &mut self,
        guard: &crypto_store::holdout::HoldoutLedger,
        maximum_rows: u16,
        at: Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        let command = self.session.prepare_closed_minute_command(
            &mut self.kernel,
            &mut self.core,
            guard,
            maximum_rows,
            at,
        )?;
        let Some(pending) = self.session.read_pending_closed_minute_admission()? else {
            return Ok(command);
        };
        if pending != command {
            return Err(LiveError::frame("recovered pending minute command differs"));
        }
        let through = self
            .session
            .read_closed_minute_confirmed_through()?
            .ok_or_else(|| LiveError::frame("recovered minute consumer cursor missing"))?;
        let receipt =
            crate::live::recorder::resident::minute_admission::append_closed_minute_admission(
                &mut self.core,
                &mut self.sink,
                &self.kernel,
                guard,
                command,
                through,
                at,
            )?;
        self.session.acknowledge_closed_minute_admission(
            &mut self.kernel,
            &mut self.core,
            command,
            receipt,
        )?;
        Ok(command)
    }

    pub(super) fn read_closed_minute_confirmed_through(&self) -> Result<Option<Ts>, LiveError> {
        self.check_health()?;
        self.session.read_closed_minute_confirmed_through()
    }
    pub(super) fn validate_report_health(&self) -> Result<(), LiveError> {
        self.check_health()
    }

    pub(super) fn validate_close(&self, now: Ts) -> Result<(), LiveError> {
        self.check_health()?;
        if now < self.core.read_observed_through() {
            return Err(LiveError::frame("recovered close precedes observations"));
        }
        self.sink
            .validate_checkpoint_position(self.core.last_decision_position_checked()?, now)
    }

    pub(super) fn close_store(self, now: Ts) -> Result<SinkCounters, LiveError> {
        let before = self.sink.counters().clone();
        let done = self.sink.close(now)?;
        validate_close_counters(&before, &done)?;
        Ok(done)
    }
    pub(super) fn seal_store_for_restart(self) -> Result<SinkCounters, LiveError> {
        let before = self.sink.counters().clone();
        let done = self.sink.seal_for_restart()?;
        validate_close_counters(&before, &done)?;
        Ok(done)
    }
    pub(in crate::live::recorder) fn set_watermark(
        &mut self,
        watermark: crypto_store::ledger::Watermark,
    ) {
        self.sink.set_watermark(watermark);
        self.kernel.set_storage_watermark(watermark);
    }
    pub(in crate::live::recorder) fn append_control(
        &mut self,
        body: crate::kernel::event::EventPayload,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        let result =
            self.session
                .append_control(&mut self.kernel, &mut self.core, &mut self.sink, body, at);
        self.latch(result)
    }
    pub(in crate::live::recorder) fn append_package_activation(
        &mut self,
        request: crypto_domain::strategy_activation::PackageActivation,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        let result = self.session.append_package_activation(
            &mut self.kernel,
            &mut self.core,
            &mut self.sink,
            request,
            at,
        );
        self.latch(result)
    }
    /// Same native joint artifact and pointer path, including retained reconciliation guards.
    pub fn record_store_checkpoint<'a>(
        &mut self,
        root: &std::path::Path,
        relative_dir: &str,
        observation_at: Ts,
        publication: impl Into<crate::live::recorder::checkpoint::RecorderCheckpointPublication<'a>>,
    ) -> Result<crypto_store::ledger::CheckpointFile, LiveError> {
        self.check_health()?;
        let result = self.session.record_store_checkpoint(
            &mut self.kernel,
            &mut self.core,
            &self.sink,
            root,
            relative_dir,
            observation_at,
            publication,
        );
        if matches!(&result, Err(LiveError::CheckpointBudget)) {
            result
        } else {
            self.latch(result)
        }
    }

    pub(super) fn read_loop_core_mut(&mut self) -> Result<&mut RecorderCore, LiveError> {
        self.check_health()?;
        Ok(&mut self.core)
    }
    pub fn kernel(&self) -> &Kernel<'_> {
        &self.kernel
    }
    pub fn core(&self) -> &RecorderCore {
        &self.core
    }
    pub fn epoch_seeds(&self) -> &BTreeMap<WsRoute, u64> {
        &self.epoch_seeds
    }
    pub fn sink_counters(&self) -> &SinkCounters {
        self.sink.counters()
    }
    pub fn committed_cuts(&self) -> Result<u64, LiveError> {
        self.session.committed_cuts()
    }
    pub fn pending_count(&self) -> Result<usize, LiveError> {
        self.session.pending_count()
    }

    pub fn apply_input(&mut self, input: IngestInput) -> Result<(), LiveError> {
        self.check_health()?;
        let bar_floor = self.core.read_native_bar_floor(&input)?;
        self.session
            .bind_selected_minutes(bar_floor, self.core.read_native_mark_floor(&input)?)?;
        let context_boundary = self.core.read_native_context_boundary(&input)?;
        let mark_boundary = self.core.read_native_mark_boundary(&input)?;
        let mut sink = NativeRecoverySink::new(
            &mut self.sink,
            self.core.read_policy().mark_official_window,
            bar_floor,
            context_boundary,
            mark_boundary,
        );
        let result = self
            .core
            .apply_input_observed(input, &mut sink, &mut self.session)
            .map(|_| ());
        self.latch(result)
    }

    pub fn evaluate(&mut self, now: Ts) -> Result<RecorderTick, LiveError> {
        self.check_health()?;
        let result = self
            .core
            .evaluate_observed(now, &mut self.sink, &mut self.session);
        self.latch(result)
    }

    /// Same minute barrier, book/capability enrichment, write-ahead and single Kernel::step.
    pub fn execute_ready(&mut self, now: Ts) -> Result<bool, LiveError> {
        self.check_health()?;
        let result =
            self.session
                .execute_ready(&mut self.kernel, &mut self.core, &mut self.sink, now);
        self.latch(result)
    }

    pub(super) fn execute_ready_observed<
        R: crate::projection::command_receipts::NativeCutReceiptObserver,
    >(
        &mut self,
        now: Ts,
        receipts: &mut R,
    ) -> Result<bool, LiveError> {
        self.check_health()?;
        let result = self.session.execute_ready_observed(
            &mut self.kernel,
            &mut self.core,
            &mut self.sink,
            now,
            receipts,
        );
        self.latch(result)
    }

    fn check_health(&self) -> Result<(), LiveError> {
        if let Some(error) = &self.failed {
            return Err(LiveError::frame(error));
        }
        self.core.last_decision_position_checked()?;
        let counts = self.sink.counters();
        if self.core.counters().tape_failures != self.tape_failures_before
            || counts.rows_dropped_watermark != self.dropped_watermark_before
            || counts.rows_dropped_error != self.dropped_error_before
        {
            return Err(LiveError::frame("resumed recorder lost durable output"));
        }
        Ok(())
    }

    fn latch<T>(&mut self, result: Result<T, LiveError>) -> Result<T, LiveError> {
        let result = result.and_then(|value| self.check_health().map(|()| value));
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
            self.core.decision_failure = Some(error.to_string());
        }
        result
    }
}

pub(super) fn validate_close_counters(
    before: &SinkCounters,
    done: &SinkCounters,
) -> Result<(), LiveError> {
    if done.rows_dropped_watermark != before.rows_dropped_watermark
        || done.rows_dropped_error != before.rows_dropped_error
    {
        return Err(LiveError::frame("recovered close lost accepted Store rows"));
    }
    Ok(())
}
