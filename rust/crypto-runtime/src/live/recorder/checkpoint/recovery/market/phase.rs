//! One dequeue owner changes phase; transport, Core, Store and input namespace stay owned.
use super::*;
use crate::kernel::ledger::WriterSink;
use crate::live::recorder::core::publication::TradeRecoveryReadiness;
use crate::live::recorder::run::driver::RecorderLoopDriver;

mod report;
mod services;
mod transport;
pub use report::RecoveryRunReport;
use transport::TransportClaim;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecoveryRunPhase {
    Market,
    Decision,
    Closed,
    Failed,
}

enum Phase<'a> {
    Market(Box<RecorderMarketRecovery<'a>>),
    Decision(Box<RecoveredDecisionRecorder<'a>>),
}

pub struct RecoveryDecisionRun<'a> {
    phase: Option<Phase<'a>>,
    writer: Option<WriterSink>,
    transport: TransportClaim,
    failed: Option<String>,
    last_confirmed: RecoveryRunReport,
    closed: bool,
    close_checkpointed: bool,
    resident_catchup_checkpointed: bool,
    /// Last printed handoff wait (the resident writes no other progress while it waits).
    handoff_wait: Option<String>,
    recovered_operator_receipts: Option<crate::projection::operator::OperatorReceiptCache>,
    recovered_activation_receipts: Option<crate::projection::activation::ActivationReceiptCache>,
}

impl<'a> RecoveryDecisionRun<'a> {
    /// Own one writer throughout catchup; final handoff rechecks its physical tail/pointer.
    /// This constructor starts no transport and appends no economic decision.
    pub fn new(
        mut market: RecorderMarketRecovery<'a>,
        writer: WriterSink,
    ) -> Result<Self, RecoveryError> {
        market.check_health().map_err(lineage)?;
        market.validate_decision_writer(&writer)?;
        let last_confirmed = RecoveryRunReport::capture_market(&market).map_err(lineage)?;
        let recovered_operator_receipts = market.recovery.operator_receipts.take();
        let recovered_activation_receipts = market.recovery.take_recovered_activation_receipts();
        // An active startup proof already passed full checkpoint/suffix authentication.
        // Reusing that owner requires no new arm or redundant whole-state publication.
        let resident_catchup_checkpointed = market.recovery.durable_pending.is_catchup_active();
        Ok(Self {
            phase: Some(Phase::Market(Box::new(market))),
            writer: Some(writer),
            transport: TransportClaim::new(),
            failed: None,
            last_confirmed,
            closed: false,
            close_checkpointed: false,
            resident_catchup_checkpointed,
            handoff_wait: None,
            recovered_operator_receipts,
            recovered_activation_receipts,
        })
    }

    pub fn phase(&self) -> RecoveryRunPhase {
        if self.failed.is_some() {
            return RecoveryRunPhase::Failed;
        }
        if self.closed {
            return RecoveryRunPhase::Closed;
        }
        match &self.phase {
            Some(Phase::Market(_)) => RecoveryRunPhase::Market,
            Some(Phase::Decision(_)) => RecoveryRunPhase::Decision,
            None => RecoveryRunPhase::Failed,
        }
    }
    pub(in crate::live::recorder) fn take_recovered_operator_receipts(
        &mut self,
    ) -> Option<crate::projection::operator::OperatorReceiptCache> {
        self.recovered_operator_receipts.take()
    }
    pub fn core(&self) -> Result<&RecorderCore, LiveError> {
        self.check_health()?;
        match self.phase.as_ref().ok_or_else(missing)? {
            Phase::Market(owner) => Ok(owner.core()),
            Phase::Decision(owner) => Ok(owner.core()),
        }
    }
    pub(in crate::live::recorder) fn take_recovered_activation_receipts(
        &mut self,
    ) -> Option<crate::projection::activation::ActivationReceiptCache> {
        self.recovered_activation_receipts.take()
    }
    pub fn kernel(&self) -> Result<&Kernel<'_>, LiveError> {
        self.check_health()?;
        match self.phase.as_ref().ok_or_else(missing)? {
            Phase::Market(owner) => Ok(owner.kernel()),
            Phase::Decision(owner) => Ok(owner.kernel()),
        }
    }
    pub fn committed_cuts(&self) -> Result<u64, LiveError> {
        self.check_health()?;
        match self.phase.as_ref().ok_or_else(missing)? {
            Phase::Market(owner) => Ok(owner.recovery.completed_steps()),
            Phase::Decision(owner) => owner.committed_cuts(),
        }
    }
    pub fn pending_count(&self) -> Result<usize, LiveError> {
        self.check_health()?;
        match self.phase.as_ref().ok_or_else(missing)? {
            Phase::Market(owner) => Ok(owner.recovery.durable_pending.pending_count()),
            Phase::Decision(owner) => owner.pending_count(),
        }
    }

    pub fn apply_input(&mut self, input: IngestInput) -> Result<(), LiveError> {
        self.check_health()?;
        self.close_checkpointed = false;
        let result = match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Market(owner) => owner.apply_input(input),
            Phase::Decision(owner) => owner.apply_input(input),
        };
        self.latch(result)
    }
    pub fn evaluate(&mut self, now: Ts) -> Result<RecorderTick, LiveError> {
        self.check_health()?;
        self.close_checkpointed = false;
        let result = match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Market(owner) => owner.evaluate(now),
            Phase::Decision(owner) => owner.evaluate(now),
        };
        self.latch(result)
    }
    /// Waiting is explicit and may retry; a failed proof never becomes a readiness fallback.
    pub fn advance(&mut self, now: Ts) -> Result<bool, LiveError> {
        self.check_health()?;
        self.close_checkpointed = false;
        let result = self.advance_phase(now);
        self.latch(result)
    }
    pub(in crate::live::recorder) fn advance_observed<
        R: crate::projection::command_receipts::NativeCutReceiptObserver,
    >(
        &mut self,
        now: Ts,
        receipts: &mut R,
    ) -> Result<bool, LiveError> {
        self.check_health()?;
        self.close_checkpointed = false;
        let result = (|| {
            if !self.prepare_decision_handoff(now)? {
                return Ok(false);
            }
            match self.phase.as_mut().ok_or_else(missing)? {
                Phase::Decision(owner) => owner.execute_ready_observed(now, receipts),
                Phase::Market(_) => Err(missing()),
            }
        })();
        if let Err(error) = &result {
            receipts.abort(&error.to_string());
        }
        self.latch(result)
    }
    fn advance_phase(&mut self, now: Ts) -> Result<bool, LiveError> {
        if !self.prepare_decision_handoff(now)? {
            return Ok(false);
        }
        match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Decision(owner) => owner.execute_ready(now),
            Phase::Market(_) => Err(missing()),
        }
    }

    /// The resident caller seals startup state before any newly scheduled decision.
    fn prepare_decision_handoff(&mut self, now: Ts) -> Result<bool, LiveError> {
        if let Some(Phase::Market(owner)) = &self.phase {
            owner.check_health()?;
            let readiness = owner.sink.read_trade_recovery_readiness(owner.core())?;
            if readiness == TradeRecoveryReadiness::Ready {
                // Held marks the unfinished startup backfill blocks can only resolve after the
                // handoff (closed-minute polling waits in Market), so carry them instead of
                // waiting for them forever (2026-10-08 01:1x-01:3x resumes stalled on 53-63).
                let Some(Phase::Market(owner)) = self.phase.as_mut() else {
                    return Err(missing());
                };
                let core = &owner.recovery.checkpoint_core;
                let moved = owner.sink.defer_backfill_held_marks(|symbol, open| {
                    core.is_mark_minute_blocked_by_backfill(symbol, open)
                });
                if moved > 0 {
                    eprintln!(
                        "{} recovery handoff: {moved} held marks deferred to the unfinished startup backfill (total {})",
                        now.0,
                        owner.sink.deferred_mark_count(),
                    );
                }
            }
            let Some(Phase::Market(owner)) = &self.phase else {
                return Err(missing());
            };
            if readiness == TradeRecoveryReadiness::Waiting || owner.held_mark_count() != 0 {
                // Coverage instants move every poll; print when the waiting condition itself changes.
                let wait = format!(
                    "recovery handoff waiting: trade={readiness:?} held_marks={}{}",
                    owner.held_mark_count(),
                    owner.sink.describe_held_marks(),
                );
                let detail = format!(
                    "{}{}",
                    owner.sink.describe_trade_recovery_wait(owner.core()),
                    owner.core().describe_mark_selectors(),
                );
                if self.handoff_wait.as_deref() != Some(wait.as_str()) {
                    eprintln!("{} {wait} {detail}", now.0);
                    self.handoff_wait = Some(wait);
                }
                return Ok(false);
            }
            let Some(Phase::Market(owner)) = self.phase.take() else {
                return Err(missing());
            };
            let writer = self.writer.take().ok_or_else(missing)?;
            let ready = owner
                .resume_decisions(writer, now)
                .map_err(|error| LiveError::frame(error.to_string()))?;
            self.phase = Some(Phase::Decision(Box::new(ready)));
        }
        Ok(matches!(self.phase, Some(Phase::Decision(_))))
    }
    fn check_health(&self) -> Result<(), LiveError> {
        if let Some(error) = &self.failed {
            return Err(LiveError::frame(error));
        }
        if self.closed {
            return Err(LiveError::frame("recovery run already closed"));
        }
        if self.phase.is_none() {
            return Err(missing());
        }
        Ok(())
    }
    fn latch<T>(&mut self, result: Result<T, LiveError>) -> Result<T, LiveError> {
        if result.is_ok() && !self.closed {
            self.refresh_report();
        }
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }
}

fn missing() -> LiveError {
    LiveError::frame("recovery run owner missing")
}

impl RecorderLoopDriver for RecoveryDecisionRun<'_> {
    fn read_core(&self) -> Result<&RecorderCore, LiveError> {
        self.core()
    }
    fn read_core_mut(&mut self) -> Result<&mut RecorderCore, LiveError> {
        self.check_health()?;
        self.close_checkpointed = false;
        match self.phase.as_mut().ok_or_else(missing)? {
            Phase::Market(owner) => {
                owner.check_health()?;
                Ok(&mut owner.recovery.checkpoint_core)
            }
            Phase::Decision(owner) => owner.read_loop_core_mut(),
        }
    }
    fn prepare_transport(&mut self, at: Ts) -> Result<BTreeMap<WsRoute, u64>, LiveError> {
        self.check_health()?;
        let Some(Phase::Market(owner)) = &self.phase else {
            return Err(missing());
        };
        owner.check_health()?;
        self.transport.claim(
            owner.core(),
            &owner.epoch_seeds,
            owner.transport_observed,
            owner.started_at,
            at,
        )
    }
    fn apply_input(&mut self, input: IngestInput) -> Result<(), LiveError> {
        Self::apply_input(self, input)
    }
    fn evaluate(&mut self, at: Ts) -> Result<RecorderTick, LiveError> {
        Self::evaluate(self, at)
    }
    fn advance(&mut self, at: Ts) -> Result<(), LiveError> {
        Self::advance(self, at).map(|_| ())
    }
}
