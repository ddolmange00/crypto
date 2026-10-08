//! The existing transport loop borrows one recorder owner through this interface.
use super::seal::{OwnedSealBudget, SealSupervisorStatus, SealWorkerEvent};
use super::*;
use crate::live::recorder::core::RecorderTick;
use crypto_store::ledger::Watermark;
use crypto_store::tape::TapeSealJob;

pub(in crate::live::recorder) struct TapeSealDispatch {
    pub job: TapeSealJob,
    pub budget: OwnedSealBudget,
}

pub(in crate::live::recorder) trait RecorderLoopDriver {
    /// Observe the operator's existing stop file at synchronous work boundaries too.
    /// This cannot grant any authority or interrupt an atomic native cut.
    fn read_stop_requested(&self) -> Result<bool, LiveError> {
        Ok(false)
    }
    fn read_tape_seal_watermark(&self) -> Option<watch::Receiver<Watermark>> {
        None
    }
    fn prepare_tape_seal(
        &mut self,
        _: crypto_domain::num::Ts,
    ) -> Result<Option<TapeSealDispatch>, LiveError> {
        Ok(None)
    }
    /// Reclaim only the original storage job even when ordinary decision health has failed.
    fn accept_tape_seal(&mut self, _: SealWorkerEvent) -> Result<(), LiveError> {
        Err(LiveError::frame("driver has no original Tape seal owner"))
    }
    fn record_tape_seal_status(&mut self, _: SealSupervisorStatus, _: Option<String>) {}
    /// Probe the original ledger owner; return true only after an actual WAL attempt.
    /// `admitted` is the existing P3 admission, never a new execution permission.
    fn observe_ledger_wal(&mut self, _: crypto_domain::num::Ts, _: bool) -> bool {
        false
    }
    fn prepare_closed_minute_poll(
        &mut self,
        _: crypto_domain::num::Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        Ok(crate::live::ingest::ClosedMinutePollCommand::Ordinary)
    }
    fn read_closed_minute_confirmed_through(
        &self,
    ) -> Result<Option<crypto_domain::num::Ts>, LiveError> {
        Ok(None)
    }
    fn read_core(&self) -> Result<&RecorderCore, LiveError>;
    fn read_core_mut(&mut self) -> Result<&mut RecorderCore, LiveError>;
    fn prepare_transport(
        &mut self,
        at: crypto_domain::num::Ts,
    ) -> Result<BTreeMap<WsRoute, u64>, LiveError>;
    fn apply_input(&mut self, input: IngestInput) -> Result<(), LiveError>;
    fn evaluate(&mut self, at: crypto_domain::num::Ts) -> Result<RecorderTick, LiveError>;
    fn advance(&mut self, at: crypto_domain::num::Ts) -> Result<(), LiveError>;
}

pub(super) struct BorrowedDriver<'a, S, C> {
    pub core: &'a mut RecorderCore,
    pub sink: &'a mut S,
    pub consumer: &'a mut C,
}

impl<S: RollupSink, C: RecorderConsumer<S>> RecorderLoopDriver for BorrowedDriver<'_, S, C> {
    fn prepare_closed_minute_poll(
        &mut self,
        at: crypto_domain::num::Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        self.consumer.prepare_closed_minute_poll(self.core, at)
    }
    fn read_closed_minute_confirmed_through(
        &self,
    ) -> Result<Option<crypto_domain::num::Ts>, LiveError> {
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
        at: crypto_domain::num::Ts,
    ) -> Result<BTreeMap<WsRoute, u64>, LiveError> {
        self.consumer.prepare_restart(self.core, at)
    }
    fn apply_input(&mut self, input: IngestInput) -> Result<(), LiveError> {
        self.core
            .apply_input_observed(input, self.sink, self.consumer)
            .map(|_| ())
    }
    fn evaluate(&mut self, at: crypto_domain::num::Ts) -> Result<RecorderTick, LiveError> {
        self.core.evaluate_observed(at, self.sink, self.consumer)
    }
    fn advance(&mut self, at: crypto_domain::num::Ts) -> Result<(), LiveError> {
        self.consumer.advance(self.core, self.sink, at)
    }
}
