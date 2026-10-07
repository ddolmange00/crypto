//! Bounded native seal observations published in the resident's ordinary report.
use super::*;
use crate::kernel::ledger::LedgerWalAttempt;
use crypto_store::ledger::{LedgerHealth, WalCheckpoint};
use std::time::Instant;

/// ARCHITECTURE §4-2: unresolved actual checkpoint failures degrade after ten minutes.
const WAL_FAILURE_DEGRADED_AFTER: Dur = Dur(10 * Dur::MINUTE.0);
const WAL_ERROR_TEXT_LIMIT: usize = 2048;

pub(super) trait LedgerWalOwner {
    /// Mutable observation seals an actual original-writer failure in its existing owner latch.
    fn read_health(&mut self) -> Result<Option<LedgerHealth>, LiveError>;
    fn try_checkpoint(&mut self) -> Result<LedgerWalAttempt, LiveError>;
}

impl LedgerWalOwner for DecisionSession<'_, '_> {
    fn read_health(&mut self) -> Result<Option<LedgerHealth>, LiveError> {
        self.probe_ledger_health()
    }
    fn try_checkpoint(&mut self) -> Result<LedgerWalAttempt, LiveError> {
        self.try_ledger_wal_maintenance()
    }
}
impl LedgerWalOwner for RecoveryDecisionRun<'_> {
    fn read_health(&mut self) -> Result<Option<LedgerHealth>, LiveError> {
        self.probe_ledger_health()
    }
    fn try_checkpoint(&mut self) -> Result<LedgerWalAttempt, LiveError> {
        self.try_ledger_wal_maintenance()
    }
}

/// Bounded observations, not native decision state or a second ledger owner. Cold startup
/// begins unobserved; only a fresh probe and actual attempt can establish current health.
#[derive(Default)]
pub(super) struct LedgerWalMaintenance {
    last_probe: Option<Ts>,
    last_poll: Option<Ts>,
    health: Option<LedgerHealth>,
    wal_supported: Option<bool>,
    before: Option<LedgerHealth>,
    last_attempt_hour: Option<i64>,
    last_attempt: Option<Ts>,
    last_success: Option<Ts>,
    failure_since: Option<Ts>,
    last_checkpoint: Option<WalCheckpoint>,
    probe_error: Option<String>,
    checkpoint_error: Option<String>,
    writer_error: Option<String>,
    last_outcome: &'static str,
    attempts: u64,
    busy_attempts: u64,
    failed_attempts: u64,
    last_elapsed_ns: u64,
    max_elapsed_ns: u64,
}

impl LedgerWalMaintenance {
    /// Borrow the actual maintenance owner; projection does not probe or checkpoint the ledger.
    pub(super) fn read_observation(
        &self,
        at: Ts,
    ) -> crate::projection::observation::LedgerWalObservation<'_> {
        crate::projection::observation::LedgerWalObservation {
            observed_at: self.last_probe,
            health: self.health,
            supported: self.wal_supported,
            ready: self.storage_ready(at),
            outcome: if self.last_outcome.is_empty() {
                "UNOBSERVED"
            } else {
                self.last_outcome
            },
            attempts: self.attempts,
            busy_attempts: self.busy_attempts,
            failed_attempts: self.failed_attempts,
            last_attempt: self.last_attempt,
            last_success: self.last_success,
            failure_since: self.failure_since,
            checkpoint: self.last_checkpoint,
            probe_error: self.probe_error.as_deref(),
            checkpoint_error: self.checkpoint_error.as_deref(),
            writer_error: self.writer_error.as_deref(),
        }
    }

    pub fn observe(
        &mut self,
        owner: &mut impl LedgerWalOwner,
        at: Ts,
        admitted: bool,
        probe_every: Dur,
    ) -> bool {
        if probe_every.0 <= 0 || self.last_poll.is_some_and(|last| at < last) {
            self.probe_error = Some("WAL observation clock or cadence invalid".into());
            return false;
        }
        self.last_poll = Some(at);
        if self
            .last_probe
            .is_none_or(|last| at.0.saturating_sub(last.0) >= probe_every.0)
        {
            let _ = self.probe(owner, at);
        }
        // At this actual UTC hour the previous hour is closed. Late polling neither backdates
        // an attempt nor performs a burst of missed checkpoints after downtime.
        let hour = at.0.div_euclid(Dur::HOUR.0);
        if self.last_attempt_hour == Some(hour) {
            return false;
        }
        if !admitted {
            self.last_outcome = "P3_DEFERRED";
            return false;
        }
        if self.writer_error.is_some() || self.health.is_none() || self.probe_error.is_some() {
            self.last_outcome = if self.writer_error.is_some() {
                "WRITER_FAILED"
            } else if self.probe_error.is_some() {
                "PROBE_ERROR"
            } else {
                "UNSUPPORTED"
            };
            return false;
        }
        let started = Instant::now();
        let result = owner.try_checkpoint();
        match result {
            Ok(LedgerWalAttempt::Unsupported) => {
                self.wal_supported = Some(false);
                self.health = None;
                self.last_attempt_hour = Some(hour);
                self.last_outcome = "UNSUPPORTED";
                return false;
            }
            Ok(LedgerWalAttempt::DeferredQueued { .. }) => {
                self.last_outcome = "LEDGER_QUEUE_DEFERRED";
                return false;
            }
            Ok(LedgerWalAttempt::Attempted(checkpoint)) => {
                self.wal_supported = Some(true);
                self.last_checkpoint = Some(checkpoint);
                if checkpoint.busy {
                    self.busy_attempts = self.busy_attempts.saturating_add(1);
                    self.failure_since.get_or_insert(at);
                    self.last_outcome = "BUSY";
                } else {
                    self.last_success = Some(at);
                    self.failure_since = None;
                    self.checkpoint_error = None;
                    self.last_outcome = "TRUNCATED";
                }
            }
            Ok(LedgerWalAttempt::CheckpointFailed(detail)) => {
                // The typed owner proves both an actual transient SQL error and successful
                // restoration. A fresh healthy probe may remain Ready for the ten-minute debt.
                self.wal_supported = Some(true);
                self.last_checkpoint = None;
                self.failed_attempts = self.failed_attempts.saturating_add(1);
                self.failure_since.get_or_insert(at);
                self.checkpoint_error = Some(detail.chars().take(WAL_ERROR_TEXT_LIMIT).collect());
                self.last_outcome = "CHECKPOINT_ERROR";
            }
            Err(error) => {
                self.last_checkpoint = None;
                self.failed_attempts = self.failed_attempts.saturating_add(1);
                self.writer_error.get_or_insert_with(|| {
                    error
                        .to_string()
                        .chars()
                        .take(WAL_ERROR_TEXT_LIMIT)
                        .collect()
                });
                self.last_outcome = "WRITER_FAILED";
            }
        }
        self.before = self.health;
        let _ = self.probe(owner, at);
        self.last_elapsed_ns = u64::try_from(started.elapsed().as_nanos()).unwrap_or(u64::MAX);
        self.max_elapsed_ns = self.max_elapsed_ns.max(self.last_elapsed_ns);
        self.attempts = self.attempts.saturating_add(1);
        self.last_attempt = Some(at);
        self.last_attempt_hour = Some(hour);
        true
    }

    pub fn probe(&mut self, owner: &mut impl LedgerWalOwner, at: Ts) -> Result<(), LiveError> {
        match owner.read_health() {
            Ok(health) => {
                self.observe_health(Ok(health), at);
                Ok(())
            }
            Err(error) => {
                self.observe_health(Err(LiveError::frame(error.to_string())), at);
                Err(error)
            }
        }
    }

    pub fn observe_health(&mut self, result: Result<Option<LedgerHealth>, LiveError>, at: Ts) {
        self.last_probe = Some(at);
        match result {
            Ok(health) => {
                self.health = health;
                self.probe_error = None;
            }
            Err(error) => {
                self.health = None;
                self.probe_error = Some(
                    error
                        .to_string()
                        .chars()
                        .take(WAL_ERROR_TEXT_LIMIT)
                        .collect(),
                );
                self.writer_error.get_or_insert_with(|| {
                    error
                        .to_string()
                        .chars()
                        .take(WAL_ERROR_TEXT_LIMIT)
                        .collect()
                });
            }
        }
    }

    pub fn storage_ready(&self, at: Ts) -> bool {
        self.last_probe.is_some_and(|last| last <= at)
            && self.wal_supported == Some(true)
            && self.health.is_some_and(|health| !health.wal_degraded)
            && self.probe_error.is_none()
            && self.writer_error.is_none()
            && self
                .failure_since
                .is_none_or(|first| at.0.saturating_sub(first.0) <= WAL_FAILURE_DEGRADED_AFTER.0)
    }

    pub fn report(&self) -> serde_json::Value {
        let bytes = |health: Option<LedgerHealth>| {
            health.map(|health| {
                serde_json::json!({
                    "db_bytes": health.db_bytes, "wal_bytes": health.wal_bytes,
                    "wal_alarm": health.wal_alarm, "wal_degraded": health.wal_degraded,
                })
            })
        };
        serde_json::json!({
            "observed_at_us": self.last_probe.map(|at| at.0), "health": bytes(self.health),
            "wal_supported": self.wal_supported,
            "before_attempt": bytes(self.before),
            "last_outcome": if self.last_outcome.is_empty() { "UNOBSERVED" } else { self.last_outcome },
            "attempts": self.attempts, "busy_attempts": self.busy_attempts,
            "failed_attempts": self.failed_attempts,
            "last_attempt_at_us": self.last_attempt.map(|at| at.0),
            "last_success_at_us": self.last_success.map(|at| at.0),
            "actual_failure_since_us": self.failure_since.map(|at| at.0),
            "last_elapsed_ns": self.last_elapsed_ns, "max_elapsed_ns": self.max_elapsed_ns,
            "last_checkpoint": self.last_checkpoint.map(|row| serde_json::json!({
                "busy": row.busy, "wal_frames": row.wal_frames, "checkpointed_frames": row.checkpointed_frames,
            })),
            "probe_error": self.probe_error, "checkpoint_error": self.checkpoint_error,
            "writer_error": self.writer_error,
        })
    }
}

#[cfg(test)]
mod wal_tests {
    use super::*;

    #[derive(Clone, Copy)]
    enum Reply {
        Busy,
        Done,
        CheckpointError,
        WriterError,
        HealthError,
        Unsupported,
        Queued,
    }
    struct Owner {
        health: Option<LedgerHealth>,
        reply: Reply,
        calls: u64,
    }
    impl Owner {
        fn new(reply: Reply, bytes: u64) -> Self {
            Self {
                health: Some(LedgerHealth {
                    db_bytes: 4096,
                    wal_bytes: bytes,
                    wal_alarm: bytes > (64 << 20),
                    wal_degraded: bytes > (256 << 20),
                }),
                reply,
                calls: 0,
            }
        }
    }
    impl LedgerWalOwner for Owner {
        fn read_health(&mut self) -> Result<Option<LedgerHealth>, LiveError> {
            if matches!(self.reply, Reply::HealthError) {
                Err(LiveError::frame("injected original-writer health failure"))
            } else {
                Ok(self.health)
            }
        }
        fn try_checkpoint(&mut self) -> Result<LedgerWalAttempt, LiveError> {
            self.calls += 1;
            match self.reply {
                Reply::CheckpointError => Ok(LedgerWalAttempt::CheckpointFailed(
                    "injected restored-policy transient checkpoint SQL failure".into(),
                )),
                Reply::WriterError | Reply::HealthError => Err(LiveError::frame(
                    "injected terminal original-writer failure",
                )),
                Reply::Unsupported => Ok(LedgerWalAttempt::Unsupported),
                Reply::Queued => Ok(LedgerWalAttempt::DeferredQueued {
                    queued_rows: 1,
                    queued_p0: 1,
                }),
                Reply::Busy | Reply::Done => Ok(LedgerWalAttempt::Attempted(WalCheckpoint {
                    busy: matches!(self.reply, Reply::Busy),
                    wal_frames: 1,
                    checkpointed_frames: 0,
                })),
            }
        }
    }
    const AT: Ts = Ts(10 * Dur::HOUR.0);

    #[test]
    fn wal_busy_debt_uses_actual_attempt_clock_and_the_exact_ten_minute_boundary() {
        let mut observer = LedgerWalMaintenance::default();
        let mut owner = Owner::new(Reply::Busy, (64 << 20) + 1);
        assert!(!observer.observe(&mut owner, AT, false, Dur::SECOND));
        assert_eq!(owner.calls, 0);
        assert!(observer.failure_since.is_none());
        assert!(!observer.storage_ready(AT));
        assert!(observer.observe(&mut owner, AT, true, Dur::SECOND));
        assert_eq!(observer.failure_since, Some(AT));
        let threshold = Ts(AT.0 + WAL_FAILURE_DEGRADED_AFTER.0);
        assert!(!observer.observe(&mut owner, threshold, true, Dur::SECOND));
        assert!(
            observer.storage_ready(threshold),
            "64MiB alarm and ten minutes are not > thresholds"
        );
        assert!(!observer.storage_ready(Ts(threshold.0 + 1)));
        assert_eq!(
            owner.calls, 1,
            "one actual UTC hour attempt, no timer retries"
        );
        assert_eq!(observer.busy_attempts, 1);
    }

    #[test]
    fn wal_restored_sql_error_preserves_ten_minute_debt_and_later_success_clears_it() {
        let mut observer = LedgerWalMaintenance::default();
        let mut owner = Owner::new(Reply::CheckpointError, 4096);
        assert!(observer.observe(&mut owner, AT, true, Dur::SECOND));
        assert_eq!(observer.failed_attempts, 1);
        assert!(observer.storage_ready(AT));
        observer.observe_health(owner.read_health(), Ts(AT.0 + Dur::MINUTE.0));
        assert!(observer.storage_ready(Ts(AT.0 + Dur::MINUTE.0)));
        assert_eq!(
            observer.failure_since,
            Some(AT),
            "file metadata cannot clear SQL debt"
        );
        assert!(observer.checkpoint_error.is_some());
        let threshold = Ts(AT.0 + WAL_FAILURE_DEGRADED_AFTER.0);
        assert!(!observer.observe(&mut owner, threshold, true, Dur::SECOND));
        assert!(observer.storage_ready(threshold));
        assert!(!observer.storage_ready(Ts(threshold.0 + 1)));
        owner.reply = Reply::Done;
        let later = Ts(AT.0 + 20 * Dur::HOUR.0);
        assert!(observer.observe(&mut owner, later, true, Dur::SECOND));
        assert_eq!(
            owner.calls, 2,
            "downtime must not replay missed physical checkpoint jobs"
        );
        assert_eq!(observer.attempts, 2);
        assert!(observer.storage_ready(later));
        assert!(observer.failure_since.is_none());
        assert!(observer.checkpoint_error.is_none());
    }

    #[test]
    fn wal_terminal_writer_and_health_failures_never_become_ten_minute_debt() {
        for reply in [Reply::WriterError, Reply::HealthError] {
            let mut observer = LedgerWalMaintenance::default();
            let mut owner = Owner::new(reply, 4096);
            observer.observe(&mut owner, AT, true, Dur::SECOND);
            assert!(!observer.storage_ready(AT));
            assert!(observer.writer_error.is_some());
            assert!(observer.failure_since.is_none());
            owner.reply = Reply::Done;
            observer.observe_health(owner.read_health(), AT);
            let later = Ts(AT.0 + Dur::HOUR.0);
            assert!(!observer.observe(&mut owner, later, true, Dur::SECOND));
            assert!(
                !observer.storage_ready(later),
                "file metadata cannot clear a failed owner"
            );
            assert_eq!(observer.report()["last_outcome"], "WRITER_FAILED");
            assert_eq!(owner.calls, u64::from(matches!(reply, Reply::WriterError)));
        }
    }

    #[test]
    fn wal_unsupported_queued_and_cold_unobserved_states_never_fabricate_success() {
        let mut observer = LedgerWalMaintenance::default();
        let mut owner = Owner::new(Reply::Unsupported, 4096);
        assert!(!observer.storage_ready(AT));
        assert!(!observer.observe(&mut owner, AT, true, Dur::SECOND));
        observer.observe_health(owner.read_health(), AT);
        assert!(!observer.storage_ready(AT));
        assert_eq!(observer.attempts, 0);
        assert!(observer.failure_since.is_none());
        let mut observer = LedgerWalMaintenance::default();
        owner.reply = Reply::Queued;
        assert!(!observer.observe(&mut owner, AT, true, Dur::SECOND));
        assert_eq!(observer.attempts, 0);
        assert!(observer.failure_since.is_none());
        owner.reply = Reply::Done;
        assert!(observer.observe(&mut owner, AT, true, Dur::SECOND));
        assert!(observer.storage_ready(AT));
        let cold = LedgerWalMaintenance::default();
        assert!(
            !cold.storage_ready(AT),
            "a historical ready flag is not a fresh original-writer observation"
        );
    }

    #[test]
    fn wal_health_thresholds_and_observation_errors_are_explicit() {
        let mut observer = LedgerWalMaintenance::default();
        let mut owner = Owner::new(Reply::Done, 256 << 20);
        assert!(observer.observe(&mut owner, AT, true, Dur::SECOND));
        assert!(observer.storage_ready(AT));
        owner.health = Owner::new(Reply::Done, (256 << 20) + 1).health;
        observer.observe_health(owner.read_health(), AT);
        assert!(!observer.storage_ready(AT));
        observer.observe_health(Err(LiveError::frame("probe unavailable")), AT);
        assert!(observer.report()["probe_error"].is_string());
        assert!(!observer.storage_ready(AT));
        assert!(!observer.observe(&mut owner, Ts(AT.0 - 1), true, Dur::SECOND));
        assert_eq!(observer.attempts, 1);
    }
}

impl ResidentServices {
    pub(super) fn record_tape_maintenance(
        &mut self,
        status: SealSupervisorStatus,
        error: Option<String>,
    ) {
        self.tape_seal_status = Some(status);
        if let Some(error) = error {
            self.tape_seal_error = Some(error.chars().take(2048).collect());
        }
    }

    pub(in crate::live::recorder::resident) fn read_tape_maintenance_report(
        &self,
    ) -> serde_json::Value {
        let Some(status) = self.tape_seal_status else {
            return serde_json::json!({"observed": false, "error": self.tape_seal_error});
        };
        serde_json::json!({
            "observed": true, "in_flight": status.in_flight,
            "completion_ready": status.completion_ready,
            "cancel_requested": status.cancel_requested,
            "dispatches": status.dispatches,
            "worker_terminations": status.worker_terminations,
            "worker_failures": status.worker_failures,
            "last_outcome": status.last_outcome.map(|outcome| format!("{outcome:?}")),
            "last_failure": status.last_failure.map(|reason| format!("{reason:?}")),
            "error": self.tape_seal_error,
        })
    }

    pub(in crate::live::recorder::resident) fn read_ledger_maintenance_report(
        &self,
    ) -> serde_json::Value {
        self.ledger_wal.report()
    }
}
