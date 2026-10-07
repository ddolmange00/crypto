//! Storage terminal reclaim is distinct from failed decision health and grants no execution.
use super::*;
use crate::live::recorder::run::{driver::TapeSealDispatch, seal::SealWorkerEvent};

impl RecoveredDecisionRecorder<'_> {
    pub(in crate::live::recorder) fn record_ledger_writer_failure(&mut self, detail: String) {
        self.kernel.record_ledger_writer_failure(detail.clone());
        self.failed.get_or_insert(detail);
    }

    pub(in crate::live::recorder) fn probe_ledger_health(
        &mut self,
    ) -> Result<Option<crypto_store::ledger::LedgerHealth>, LiveError> {
        let result = self.read_ledger_health();
        if let Err(error) = &result {
            self.record_ledger_writer_failure(error.to_string());
        }
        result
    }

    pub(in crate::live::recorder) fn read_ledger_health(
        &self,
    ) -> Result<Option<crypto_store::ledger::LedgerHealth>, LiveError> {
        self.check_health()?;
        self.kernel
            .read_ledger_health()
            .map_err(|error| LiveError::frame(error.to_string()))
    }

    pub(in crate::live::recorder) fn try_ledger_wal_maintenance(
        &mut self,
    ) -> Result<crate::kernel::ledger::LedgerWalAttempt, LiveError> {
        self.check_health()?;
        let result = self
            .kernel
            .try_ledger_wal_maintenance()
            .map_err(|error| LiveError::frame(error.to_string()));
        self.latch(result)
    }

    pub(in crate::live::recorder) fn prepare_hourly_tape_seal(
        &mut self,
        now: Ts,
    ) -> Result<Option<TapeSealDispatch>, LiveError> {
        self.check_health()?;
        self.sink.prepare_hourly_tape_seal(now)
    }

    pub(in crate::live::recorder) fn accept_hourly_tape_seal(
        &mut self,
        event: SealWorkerEvent,
    ) -> Result<(), LiveError> {
        self.sink.accept_hourly_tape_seal(event)
    }
}
