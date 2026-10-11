//! Same phase owner and writer lease receive resident control, watermark and checkpoint work.
use super::*;
use crate::kernel::event::EventPayload;
use crate::kernel::ledger::{LedgerSink, LedgerSinkError, LedgerWalAttempt};
use crypto_store::ledger::Watermark;
use std::path::Path;

impl RecoveryDecisionRun<'_> {
    pub(in crate::live::recorder) fn record_ledger_writer_failure(&mut self, detail: String) {
        match self.phase.as_mut() {
            Some(Phase::Market(owner)) => owner
                .recovery
                .recovered
                .kernel
                .record_ledger_writer_failure(detail.clone()),
            Some(Phase::Decision(owner)) => owner.record_ledger_writer_failure(detail.clone()),
            None => {}
        }
        self.failed.get_or_insert(detail);
    }

    pub(in crate::live::recorder) fn probe_ledger_health(
        &mut self,
    ) -> Result<Option<crypto_store::ledger::LedgerHealth>, LiveError> {
        self.check_health()?;
        let result = match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Market(_) => self
                .writer
                .as_ref()
                .ok_or_else(missing)?
                .read_ledger_health()
                .map_err(|error| LiveError::frame(error.to_string())),
            Phase::Decision(owner) => owner.probe_ledger_health(),
        };
        if let Err(error) = &result {
            self.record_ledger_writer_failure(error.to_string());
        }
        result
    }

    pub fn read_ledger_health(
        &self,
    ) -> Result<Option<crypto_store::ledger::LedgerHealth>, LiveError> {
        self.check_health()?;
        match self.phase.as_ref().ok_or_else(missing)? {
            Phase::Market(_) => self
                .writer
                .as_ref()
                .ok_or_else(missing)?
                .read_ledger_health()
                .map_err(|error| LiveError::frame(error.to_string())),
            Phase::Decision(owner) => owner.read_ledger_health(),
        }
    }

    /// Synchronous original-writer work leaves no worker owner behind during handoff.
    pub fn try_ledger_wal_maintenance(&mut self) -> Result<LedgerWalAttempt, LiveError> {
        self.check_health()?;
        let result =
            match self.phase.as_mut().ok_or_else(missing)? {
                Phase::Market(owner) => {
                    let queued = owner.kernel().ledger_report();
                    if queued.queued != 0 {
                        return Ok(LedgerWalAttempt::DeferredQueued {
                            queued_rows: queued.queued,
                            queued_p0: queued.queued_p0,
                        });
                    }
                    match self.writer.as_mut().ok_or_else(missing)?.try_truncate_wal() {
                        Ok(result) => Ok(result
                            .map_or(LedgerWalAttempt::Unsupported, LedgerWalAttempt::Attempted)),
                        Err(LedgerSinkError::Lagging(detail)) => {
                            Ok(LedgerWalAttempt::CheckpointFailed(detail))
                        }
                        Err(LedgerSinkError::Failed(detail)) => {
                            owner
                                .recovery
                                .recovered
                                .kernel
                                .record_ledger_writer_failure(detail.clone());
                            Err(LiveError::frame(detail))
                        }
                    }
                }
                Phase::Decision(owner) => owner.try_ledger_wal_maintenance(),
            };
        self.latch(result)
    }

    pub(in crate::live::recorder) fn prepare_hourly_tape_seal(
        &mut self,
        at: Ts,
    ) -> Result<Option<crate::live::recorder::run::driver::TapeSealDispatch>, LiveError> {
        self.check_health()?;
        match self.phase.as_mut().ok_or_else(missing)? {
            // A consuming Market->Decision handoff cannot drop a writer with a worker in flight.
            Phase::Market(_) => Ok(None),
            Phase::Decision(owner) => owner.prepare_hourly_tape_seal(at),
        }
    }

    /// Reclaim native storage completion even after a decision failure; no health is cleared.
    pub(in crate::live::recorder) fn accept_hourly_tape_seal(
        &mut self,
        event: crate::live::recorder::run::seal::SealWorkerEvent,
    ) -> Result<(), LiveError> {
        match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Market(_) => Err(LiveError::frame("Market phase has no dispatched Tape job")),
            Phase::Decision(owner) => owner.accept_hourly_tape_seal(event),
        }
    }
    /// Only hand off ownership here. Economic dequeue waits for a genuine startup checkpoint.
    pub(in crate::live::recorder) fn prepare_resident_catchup(
        &mut self,
        at: Ts,
    ) -> Result<bool, LiveError> {
        self.check_health()?;
        // Handoff and arming may change checkpoint owners without taking a new decision.
        self.close_checkpointed = false;
        let result = (|| {
            if !self.prepare_decision_handoff(at)? {
                return Ok(false);
            }
            if !self.resident_catchup_checkpointed {
                let Some(Phase::Decision(owner)) = self.phase.as_mut() else {
                    return Err(missing());
                };
                owner.arm_closed_minute_catchup(at)?;
            }
            Ok(true)
        })();
        self.latch(result)
    }

    pub(in crate::live::recorder) fn requires_resident_catchup_checkpoint(&self) -> bool {
        matches!(self.phase, Some(Phase::Decision(_))) && !self.resident_catchup_checkpointed
    }

    pub(in crate::live::recorder) fn acknowledge_resident_catchup_checkpoint(
        &mut self,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        if !self.close_checkpointed || !matches!(self.phase, Some(Phase::Decision(_))) {
            return Err(LiveError::frame(
                "resident catchup has no genuine checkpoint acknowledgement",
            ));
        }
        self.resident_catchup_checkpointed = true;
        Ok(())
    }

    pub(in crate::live::recorder) fn prepare_closed_minute_command(
        &mut self,
        guard: &crypto_store::holdout::HoldoutLedger,
        maximum_rows: u16,
        at: Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        self.check_health()?;
        self.close_checkpointed = false;
        if matches!(self.phase, Some(Phase::Market(_))) {
            return Ok(crate::live::ingest::ClosedMinutePollCommand::Waiting);
        }
        if !self.resident_catchup_checkpointed {
            return Err(LiveError::frame(
                "resident minute polling precedes startup checkpoint",
            ));
        }
        let result = match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Decision(owner) => owner.prepare_closed_minute_command(guard, maximum_rows, at),
            Phase::Market(_) => Err(missing()),
        };
        self.latch(result)
    }

    pub(in crate::live::recorder) fn read_closed_minute_confirmed_through(
        &self,
    ) -> Result<Option<Ts>, LiveError> {
        self.check_health()?;
        match self.phase.as_ref().ok_or_else(missing)? {
            Phase::Market(_) => Ok(None),
            Phase::Decision(owner) => owner.read_closed_minute_confirmed_through(),
        }
    }

    fn read_resident_market_ceiling(&self) -> Result<Ts, LiveError> {
        let tails = self.kernel()?.read_native_minute_tails();
        if tails.len() != crypto_domain::symbol::CORE_SYMBOLS.len() {
            return Err(LiveError::frame(
                "resident market reconciliation lacks CORE5 native tails",
            ));
        }
        // REST minutes regularly miss their own barrier for some symbols (2026-10-11 00:01 step:
        // BTC/ETH only), so a checkpoint may hold tails one step apart. Publication waits above
        // the least advanced tail; rows of the symbols ahead were already published below their
        // own tail and are re-assessed as AlreadyPublished against the history.
        let mut lowest: Option<Ts> = None;
        for tail in tails.values() {
            let tail = tail.ok_or_else(|| LiveError::frame("resident native tail is unknown"))?;
            lowest = Some(lowest.map_or(tail, |old| old.min(tail)));
        }
        lowest.ok_or_else(missing)
    }

    pub(in crate::live::recorder) fn apply_resident_input(
        &mut self,
        input: IngestInput,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        self.close_checkpointed = false;
        let ceiling = if matches!(self.phase, Some(Phase::Market(_))) {
            Some(self.read_resident_market_ceiling()?)
        } else {
            None
        };
        let result = match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Market(owner) => owner.apply_input_before(input, ceiling.ok_or_else(missing)?),
            Phase::Decision(owner) => owner.apply_input(input),
        };
        self.latch(result)
    }

    pub(in crate::live::recorder) fn evaluate_resident(
        &mut self,
        at: Ts,
    ) -> Result<RecorderTick, LiveError> {
        self.check_health()?;
        self.close_checkpointed = false;
        let ceiling = if matches!(self.phase, Some(Phase::Market(_))) {
            Some(self.read_resident_market_ceiling()?)
        } else {
            None
        };
        let result = match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Market(owner) => owner.evaluate_before(at, ceiling.ok_or_else(missing)?),
            Phase::Decision(owner) => owner.evaluate(at),
        };
        self.latch(result)
    }

    pub(in crate::live::recorder) fn set_watermark(
        &mut self,
        watermark: Watermark,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        if let Some(writer) = &mut self.writer {
            writer.watermark = watermark;
        }
        match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Market(owner) => {
                owner.sink.set_watermark(watermark);
            }
            Phase::Decision(owner) => owner.set_watermark(watermark),
        }
        Ok(())
    }

    pub(in crate::live::recorder) fn append_control(
        &mut self,
        body: EventPayload,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        self.close_checkpointed = false;
        let result = match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Market(owner) => (|| {
                if let EventPayload::RetentionAudit(fact) = &body
                    && owner
                        .recovery
                        .durable_pending
                        .has_pending_retention_audit(fact)?
                {
                    return Ok(());
                }
                let sequence = owner.recovery.checkpoint_core.reserve_input_sequence(
                    1,
                    at,
                    &mut owner.sink,
                )?;
                owner
                    .recovery
                    .durable_pending
                    .append_control(body, at, sequence)
                    .map(|_| ())
            })(),
            Phase::Decision(owner) => owner.append_control(body, at),
        };
        self.latch(result)
    }

    pub(in crate::live::recorder) fn append_package_activation(
        &mut self,
        request: crypto_domain::strategy_activation::PackageActivation,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        self.close_checkpointed = false;
        let result = (|| match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Market(owner) => {
                if owner
                    .recovery
                    .durable_pending
                    .has_pending_activation(&request)?
                {
                    return Ok(());
                }
                let sequence = owner.recovery.checkpoint_core.reserve_input_sequence(
                    1,
                    at,
                    &mut owner.sink,
                )?;
                owner
                    .recovery
                    .durable_pending
                    .append_package_activation(request, at, sequence)
                    .map(|_| ())
            }
            Phase::Decision(owner) => owner.append_package_activation(request, at),
        })();
        self.latch(result)
    }

    pub fn record_store_checkpoint<'a>(
        &mut self,
        root: &Path,
        directory: &str,
        at: Ts,
        publication: impl Into<crate::live::recorder::checkpoint::RecorderCheckpointPublication<'a>>,
    ) -> Result<crypto_store::ledger::CheckpointFile, LiveError> {
        let publication = publication.into();
        self.check_health()?;
        let result = match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Market(owner) => owner
                .publish_market_checkpoint(
                    self.writer.as_mut().ok_or_else(missing)?,
                    root,
                    directory,
                    at,
                    publication,
                )
                .map_err(|e| LiveError::frame(e.to_string())),
            Phase::Decision(owner) => {
                owner.record_store_checkpoint(root, directory, at, publication)
            }
        };
        let result = if matches!(&result, Err(LiveError::CheckpointBudget)) {
            result
        } else {
            self.latch(result)
        };
        self.close_checkpointed = result.is_ok();
        result
    }

    /// Ordinary termination commits the latest joint state first, then releases accepted current
    /// Store windows and closes the original Tape. Waiting quarantine is retained by that artifact;
    /// this path does not prove catchup, release held rows or append any economic work.
    pub fn close(&mut self, at: Ts) -> Result<SinkCounters, LiveError> {
        self.check_health()?;
        let result = self.close_owned(at, true);
        self.latch(result)
    }

    /// Stop the resident at a confirmed economic cut without publishing provisional windows.
    /// The original checkpoint plus fsynced Tape/ledger suffix is the restart authority. Unlike
    /// `close`, this does not export uncheckpointed Store buffers or attest market continuity.
    pub(in crate::live::recorder) fn seal_for_restart(
        &mut self,
        at: Ts,
    ) -> Result<SinkCounters, LiveError> {
        self.check_health()?;
        let result = self.close_owned(at, false);
        self.latch(result)
    }

    fn close_owned(&mut self, at: Ts, publish_windows: bool) -> Result<SinkCounters, LiveError> {
        if publish_windows && !self.close_checkpointed {
            return Err(LiveError::frame(
                "recovery close requires the latest joint checkpoint",
            ));
        }
        let confirmation = self.kernel()?.confirmation();
        if confirmation.queued_rows != 0
            || confirmation.pending_boundaries != 0
            || confirmation.failed.is_some()
        {
            return Err(LiveError::frame(
                "restart seal requires a confirmed economic cut",
            ));
        }
        match self.phase.as_ref().ok_or_else(missing)? {
            Phase::Market(owner) => {
                owner.check_health()?;
                owner
                    .validate_decision_writer(self.writer.as_ref().ok_or_else(missing)?)
                    .map_err(|error| LiveError::frame(error.to_string()))?;
                if at < owner.started_at || at < owner.core().read_observed_through() {
                    return Err(LiveError::frame("market close precedes observations"));
                }
                let cut = owner.recovery.recovered.last_cut.as_ref();
                owner.sink.validate_checkpoint_position(cut, at)?;
            }
            Phase::Decision(owner) => owner.validate_close(at)?,
        }
        self.refresh_report();
        let result = match self.phase.take().ok_or_else(missing)? {
            Phase::Market(owner) => {
                let before = owner.sink.counters().clone();
                let sealed = if publish_windows {
                    owner.sink.close(at)
                } else {
                    owner.sink.seal_for_restart()
                };
                sealed.and_then(|done| {
                    super::super::resume::validate_close_counters(&before, &done)?;
                    Ok(done)
                })
            }
            Phase::Decision(owner) => {
                if publish_windows {
                    owner.close_store(at)
                } else {
                    owner.seal_store_for_restart()
                }
            }
        };
        self.writer.take();
        self.close_checkpointed = false;
        self.closed = result.is_ok();
        result
    }
}
