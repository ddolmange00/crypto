//! Current native maintenance failure is distinct from bounded historical failure evidence.
use super::{ResidentServices, SealSupervisorStatus};
use crate::live::recorder::run::seal::SealWorkerOutcome;

const ERROR_TEXT_LIMIT: usize = 2048;

#[derive(Default)]
pub(super) struct TapeMaintenanceObservation {
    status: Option<SealSupervisorStatus>,
    error: Option<String>,
    last_error: Option<String>,
}

impl TapeMaintenanceObservation {
    fn record(&mut self, status: SealSupervisorStatus, error: Option<String>) {
        let new_completion = self
            .status
            .is_none_or(|before| status.worker_terminations > before.worker_terminations);
        if let Some(error) = error {
            let error: String = error.chars().take(ERROR_TEXT_LIMIT).collect();
            self.last_error = Some(error.clone());
            self.error = Some(error);
        } else if new_completion && status.last_outcome == Some(SealWorkerOutcome::Published) {
            // Only a new successful completion accepted by the original TapeWriter can
            // resolve the prior failure. Idle polls and dispatch alone prove no repair.
            self.error = None;
        }
        self.status = Some(status);
    }

    fn report(&self) -> serde_json::Value {
        let Some(status) = self.status else {
            return serde_json::json!({"observed":false, "error":self.error,
                "last_error":self.last_error});
        };
        serde_json::json!({
            "observed": true, "in_flight": status.in_flight,
            "completion_ready": status.completion_ready,
            "cancel_requested": status.cancel_requested,
            "dispatches": status.dispatches,
            "worker_terminations": status.worker_terminations,
            "worker_failures": status.worker_failures,
            "last_outcome": status.last_outcome.map(|value| format!("{value:?}")),
            "last_failure": status.last_failure.map(|value| format!("{value:?}")),
            "error": self.error, "last_error": self.last_error,
        })
    }
}

impl ResidentServices {
    pub(in crate::live::recorder::resident) fn record_tape_maintenance(
        &mut self,
        status: SealSupervisorStatus,
        error: Option<String>,
    ) {
        self.tape_maintenance.record(status, error);
    }

    pub(in crate::live::recorder::resident) fn read_tape_maintenance_report(
        &self,
    ) -> serde_json::Value {
        self.tape_maintenance.report()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::live::recorder::run::seal::SealDebt;

    #[test]
    fn only_a_new_accepted_completion_resolves_error_and_preserves_history() {
        let mut observation = TapeMaintenanceObservation::default();
        let failed = SealSupervisorStatus {
            in_flight: false,
            completion_ready: false,
            cancel_requested: false,
            dispatches: 1,
            worker_terminations: 1,
            worker_failures: 1,
            last_outcome: Some(SealWorkerOutcome::Failed(SealDebt::P0Pressure)),
            last_failure: Some(SealDebt::P0Pressure),
        };
        observation.record(failed, Some("P0 busy".into()));
        observation.record(failed, None);
        assert_eq!(observation.report()["error"], "P0 busy");
        let success = SealSupervisorStatus {
            dispatches: 2,
            worker_terminations: 2,
            last_outcome: Some(SealWorkerOutcome::Published),
            ..failed
        };
        observation.record(success, None);
        let report = observation.report();
        assert!(report["error"].is_null());
        assert_eq!(report["last_error"], "P0 busy");
        assert_eq!(report["worker_failures"], 1);
        assert_eq!(report["last_failure"], "P0Pressure");
        // A later prepare/owner-accept error must not disappear under an old success.
        observation.record(success, Some("original source is torn".into()));
        observation.record(success, None);
        assert_eq!(observation.report()["error"], "original source is torn");
        let next = SealSupervisorStatus {
            dispatches: 3,
            worker_terminations: 3,
            ..success
        };
        observation.record(next, Some("owner acceptance failed".into()));
        observation.record(next, None);
        assert_eq!(observation.report()["error"], "owner acceptance failed");
    }
}
