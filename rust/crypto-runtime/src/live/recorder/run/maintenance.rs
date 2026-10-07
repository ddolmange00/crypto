//! Single-loop P3 admission and drain. Storage debt never rewrites an ordinary decision result.
use super::driver::RecorderLoopDriver;
use super::seal::{P0Pressure, SealDebt, SealSupervisor, SealWorkerEvent};
use crypto_domain::num::Ts;
use crypto_store::tape::UninterruptedTapeSeal;
use std::sync::Arc;
use tokio::sync::watch;

pub(super) struct LoopTapeMaintenance {
    pub pressure: P0Pressure,
    supervisor: Option<SealSupervisor>,
}

impl LoopTapeMaintenance {
    pub fn new(driver: &impl RecorderLoopDriver, stop: watch::Receiver<bool>) -> Self {
        let pressure = P0Pressure::default();
        let supervisor = driver
            .read_tape_seal_watermark()
            .map(|watermark| SealSupervisor::new(watermark, stop, pressure.clone()));
        Self {
            pressure,
            supervisor,
        }
    }

    pub fn poll(&mut self, driver: &mut impl RecorderLoopDriver, now: Ts) {
        let Some(supervisor) = self.supervisor.as_mut() else {
            return;
        };
        let mut failure = supervisor
            .try_take_completion()
            .and_then(|event| driver.accept_tape_seal(event).err())
            .map(|error| error.to_string());
        // Reuse the original stop/watermark/backlog/busy/single-job admission. WAL work
        // finishes on this same writer before return; one attempted job yields this poll.
        let wal_attempted = driver.observe_ledger_wal(now, supervisor.can_dispatch());
        if wal_attempted {
            driver.record_tape_seal_status(supervisor.status(), failure);
            return;
        }
        if supervisor.can_dispatch() {
            match driver.prepare_tape_seal(now) {
                Ok(Some(dispatch)) => {
                    if let Err(error) = supervisor.dispatch(
                        dispatch.job,
                        dispatch.budget,
                        Arc::new(UninterruptedTapeSeal),
                    ) {
                        failure = Some(error.to_string());
                        let reason = supervisor
                            .status()
                            .last_failure
                            .unwrap_or(SealDebt::WorkerFailure);
                        if let Err(error) =
                            driver.accept_tape_seal(SealWorkerEvent::Terminated(reason))
                        {
                            failure = Some(error.to_string());
                        }
                    }
                }
                Ok(None) => {}
                Err(error) => failure = Some(error.to_string()),
            }
        }
        driver.record_tape_seal_status(supervisor.status(), failure);
    }

    /// Called before transport shutdown or returning the unchanged ordinary decision outcome.
    pub async fn drain(&mut self, driver: &mut impl RecorderLoopDriver) {
        let Some(supervisor) = self.supervisor.as_mut() else {
            return;
        };
        supervisor.cancel();
        let failure = supervisor
            .drain()
            .await
            .and_then(|event| driver.accept_tape_seal(event).err())
            .map(|error| error.to_string());
        driver.record_tape_seal_status(supervisor.status(), failure);
    }
}
