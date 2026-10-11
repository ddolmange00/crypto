//! One explicit P3 worker, kept separate from transport tasks and the decision outcome.
//! The dequeue owner must drain this holder before dropping or closing its original TapeWriter.
use std::sync::{
    Arc,
    atomic::{AtomicBool, AtomicU8, AtomicUsize, Ordering},
};

use crypto_store::lake::ZoneCap;
use crypto_store::ledger::Watermark;
use crypto_store::retention::{FreeSpaceProbe, Preflight};
use crypto_store::tape::{
    TapeError, TapeSealBudget, TapeSealCompletion, TapeSealControl, TapeSealJob, TapeSealStage,
};
use std::time::{Duration, Instant};
use tokio::sync::{oneshot, watch};
use tokio::task::JoinHandle;

/// How long one worker checkpoint yields to a busy P0 before it refuses (`TapeSealControl` "may yield
/// inside this callback"). The dequeue owner is busy on every original input (five 100ms depth
/// streams), so refusing at the first busy observation failed every seal: 3,590/3,590 and 13,485/13,485
/// dispatches `Failed(P0Pressure)` in the 2026-10-07 resident runs. # unverified initial
pub(crate) const P0_YIELD_LIMIT: Duration = Duration::from_secs(30);
/// Re-observation interval while yielding (the worker is a blocking thread, never the dequeue owner).
const P0_YIELD_POLL: Duration = Duration::from_millis(2);

/// The caller's existing storage policy and probe, owned until this single job terminates.
pub(crate) struct OwnedSealBudget {
    pub zone: ZoneCap,
    pub preflight: Preflight,
    pub free_space: Arc<dyn FreeSpaceProbe + Send + Sync>,
}

#[derive(Default)]
struct PressureState {
    backlog: AtomicUsize,
    busy: AtomicBool,
}

/// Actual observations from the sole dequeue owner; no new queue or numeric pressure threshold.
#[derive(Clone, Default)]
pub(crate) struct P0Pressure(Arc<PressureState>);

impl P0Pressure {
    pub fn observe_backlog(&self, receiver_len: usize) {
        self.0.backlog.store(receiver_len, Ordering::Release);
    }

    /// Scope this guard around the native synchronous step, including every error return.
    pub fn enter_step(&self) -> P0StepGuard {
        let previous = self.0.busy.swap(true, Ordering::AcqRel);
        P0StepGuard {
            pressure: self.clone(),
            previous,
        }
    }

    fn is_busy(&self) -> bool {
        self.0.busy.load(Ordering::Acquire) || self.0.backlog.load(Ordering::Acquire) != 0
    }
}

/// Nested guards must stay scoped to the same single dequeue owner, in ordinary stack order.
pub(crate) struct P0StepGuard {
    pressure: P0Pressure,
    previous: bool,
}

impl Drop for P0StepGuard {
    fn drop(&mut self) {
        self.pressure.0.busy.store(self.previous, Ordering::Release);
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub(crate) enum SealDebt {
    Canceled = 1,
    StopRequested,
    Watermark,
    ObservationLost,
    P0Pressure,
    WorkerFailure,
    WorkerPanicked,
    WorkerCanceled,
    CompletionLost,
    AlreadyInFlight,
}

impl SealDebt {
    fn from_code(code: u8) -> Option<Self> {
        match code {
            1 => Some(Self::Canceled),
            2 => Some(Self::StopRequested),
            3 => Some(Self::Watermark),
            4 => Some(Self::ObservationLost),
            5 => Some(Self::P0Pressure),
            _ => None,
        }
    }

    fn error(self) -> TapeError {
        TapeError::Policy(format!("P3 Tape seal refused: {self:?}"))
    }
}

#[derive(Clone)]
struct Admission {
    watermark: watch::Receiver<Watermark>,
    stop: watch::Receiver<bool>,
    pressure: P0Pressure,
    p0_yield: Duration,
}

impl Admission {
    fn refusal(&self, canceled: bool) -> Option<SealDebt> {
        if canceled {
            return Some(SealDebt::Canceled);
        }
        // Copy each watch value immediately; no watch borrow survives this observation.
        let stop = *self.stop.borrow();
        let watermark = *self.watermark.borrow();
        if stop {
            Some(SealDebt::StopRequested)
        } else if watermark.is_ledger_p0_p1_only() {
            Some(SealDebt::Watermark)
        } else if self.stop.has_changed().is_err() || self.watermark.has_changed().is_err() {
            Some(SealDebt::ObservationLost)
        } else if self.pressure.is_busy() {
            Some(SealDebt::P0Pressure)
        } else {
            None
        }
    }
}

struct WorkerControl {
    admission: Admission,
    canceled: Arc<AtomicBool>,
    reason: Arc<AtomicU8>,
    extra: Arc<dyn TapeSealControl + Send + Sync>,
}

impl WorkerControl {
    fn check_admission(&self) -> Result<(), TapeError> {
        if let Some(reason) = self
            .admission
            .refusal(self.canceled.load(Ordering::Acquire))
        {
            let _ =
                self.reason
                    .compare_exchange(0, reason as u8, Ordering::AcqRel, Ordering::Acquire);
            return Err(reason.error());
        }
        Ok(())
    }
}

impl WorkerControl {
    /// P0 keeps priority: while it is busy this worker waits (stop/watermark/cancel still end it at once)
    /// and refuses only when P0 stays busy for the whole yield limit.
    fn yield_to_p0(&self) -> Result<(), TapeError> {
        let started = Instant::now();
        loop {
            let refusal = self
                .admission
                .refusal(self.canceled.load(Ordering::Acquire));
            if refusal != Some(SealDebt::P0Pressure) || started.elapsed() >= self.admission.p0_yield
            {
                return self.check_admission();
            }
            std::thread::sleep(P0_YIELD_POLL);
        }
    }
}

impl TapeSealControl for WorkerControl {
    fn checkpoint(&self, stage: TapeSealStage) -> Result<(), TapeError> {
        self.yield_to_p0()?;
        self.extra.checkpoint(stage)?;
        self.yield_to_p0()
    }
}

struct InFlight {
    handle: JoinHandle<()>,
    completion: oneshot::Receiver<TapeSealCompletion>,
    canceled: Arc<AtomicBool>,
    reason: Arc<AtomicU8>,
}

/// A native completion must still be accepted by the exact original TapeWriter. A lost/panicked
/// worker has no fabricated completion; the owner may reap only its native terminal Failed token.
pub(crate) enum SealWorkerEvent {
    // One allocation at hourly completion keeps terminal failure events small. The original
    // opaque completion is moved unchanged and must still be accepted by its original writer.
    Completion(Box<TapeSealCompletion>),
    Terminated(SealDebt),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum SealWorkerOutcome {
    DispatchRefused(SealDebt),
    Published,
    Failed(SealDebt),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct SealSupervisorStatus {
    pub in_flight: bool,
    pub completion_ready: bool,
    pub cancel_requested: bool,
    pub dispatches: u64,
    pub worker_terminations: u64,
    pub worker_failures: u64,
    pub last_outcome: Option<SealWorkerOutcome>,
    pub last_failure: Option<SealDebt>,
}

/// No scheduler, retry loop, writer reference, or economic outcome is owned here.
pub(crate) struct SealSupervisor {
    admission: Admission,
    task: Option<InFlight>,
    dispatches: u64,
    worker_terminations: u64,
    worker_failures: u64,
    last_outcome: Option<SealWorkerOutcome>,
    last_failure: Option<SealDebt>,
}

impl SealSupervisor {
    pub fn new(
        watermark: watch::Receiver<Watermark>,
        stop: watch::Receiver<bool>,
        pressure: P0Pressure,
    ) -> Self {
        Self {
            admission: Admission {
                watermark,
                stop,
                pressure,
                p0_yield: P0_YIELD_LIMIT,
            },
            task: None,
            dispatches: 0,
            worker_terminations: 0,
            worker_failures: 0,
            last_outcome: None,
            last_failure: None,
        }
    }

    /// Shorter yield limit for a fixture that holds P0 busy on purpose.
    // Unused by the library and its unit tests; tests/live_tape_seal.rs includes this file.
    #[allow(
        dead_code,
        reason = "tests/live_tape_seal.rs includes this file and holds P0 busy"
    )]
    pub fn with_p0_yield_limit(mut self, limit: Duration) -> Self {
        self.admission.p0_yield = limit;
        self
    }

    /// Observe before planning to avoid making a token while P3 admission is refused.
    pub fn can_dispatch(&self) -> bool {
        self.task.is_none() && self.admission.refusal(false).is_none()
    }

    /// `extra` can add restrictions or a bounded fixture barrier; it cannot bypass admission.
    /// On refusal the unstarted job drops into native Failed debt; the owner must explicitly reap.
    pub fn dispatch(
        &mut self,
        job: TapeSealJob,
        budget: OwnedSealBudget,
        extra: Arc<dyn TapeSealControl + Send + Sync>,
    ) -> Result<(), TapeError> {
        let refusal = if self.task.is_some() {
            Some(SealDebt::AlreadyInFlight)
        } else {
            self.admission.refusal(false)
        };
        if let Some(reason) = refusal {
            self.last_outcome = Some(SealWorkerOutcome::DispatchRefused(reason));
            self.last_failure = Some(reason);
            return Err(reason.error());
        }
        let canceled = Arc::new(AtomicBool::new(false));
        let reason = Arc::new(AtomicU8::new(0));
        let control = WorkerControl {
            admission: self.admission.clone(),
            canceled: Arc::clone(&canceled),
            reason: Arc::clone(&reason),
            extra,
        };
        let (tx, completion) = oneshot::channel();
        let handle = tokio::task::spawn_blocking(move || {
            let borrowed_budget = TapeSealBudget {
                zone: &budget.zone,
                preflight: &budget.preflight,
                free_space: budget.free_space.as_ref(),
            };
            let completion = job.execute(&borrowed_budget, &control);
            let _ = tx.send(completion);
        });
        self.task = Some(InFlight {
            handle,
            completion,
            canceled,
            reason,
        });
        self.dispatches = self.dispatches.saturating_add(1);
        Ok(())
    }

    /// Native IO is terminal before this nonblocking dequeue-side completion is returned.
    pub fn try_take_completion(&mut self) -> Option<SealWorkerEvent> {
        if self
            .task
            .as_ref()
            .is_none_or(|task| !task.handle.is_finished())
        {
            return None;
        }
        self.task
            .take()
            .map(|task| self.record_terminal(task, None))
    }

    /// Keep the handle in this holder while awaiting. Canceling this future loses no worker.
    /// Call even when the ordinary decision result is Err, before sink/driver teardown.
    pub async fn drain(&mut self) -> Option<SealWorkerEvent> {
        let task = self.task.as_mut()?;
        let failure = match (&mut task.handle).await {
            Ok(()) => None,
            Err(error) if error.is_panic() => Some(SealDebt::WorkerPanicked),
            Err(_) => Some(SealDebt::WorkerCanceled),
        };
        self.task
            .take()
            .map(|task| self.record_terminal(task, failure))
    }

    /// Cooperative cancellation only; aborting a spawn_blocking handle cannot stop native IO.
    pub fn cancel(&self) -> bool {
        if let Some(task) = &self.task {
            task.canceled.store(true, Ordering::Release);
            true
        } else {
            false
        }
    }

    pub fn status(&self) -> SealSupervisorStatus {
        SealSupervisorStatus {
            in_flight: self.task.is_some(),
            completion_ready: self
                .task
                .as_ref()
                .is_some_and(|task| task.handle.is_finished()),
            cancel_requested: self
                .task
                .as_ref()
                .is_some_and(|task| task.canceled.load(Ordering::Acquire)),
            dispatches: self.dispatches,
            worker_terminations: self.worker_terminations,
            worker_failures: self.worker_failures,
            last_outcome: self.last_outcome,
            last_failure: self.last_failure,
        }
    }

    fn record_terminal(
        &mut self,
        mut task: InFlight,
        joined_failure: Option<SealDebt>,
    ) -> SealWorkerEvent {
        self.worker_terminations = self.worker_terminations.saturating_add(1);
        let refusal = SealDebt::from_code(task.reason.load(Ordering::Acquire));
        let (event, failure) = match task.completion.try_recv() {
            Ok(completion) => {
                let failure = if completion.certificate().is_err() {
                    refusal.or(joined_failure).or(Some(SealDebt::WorkerFailure))
                } else {
                    joined_failure
                };
                (SealWorkerEvent::Completion(Box::new(completion)), failure)
            }
            Err(_) => {
                let failure = joined_failure.unwrap_or(SealDebt::CompletionLost);
                (SealWorkerEvent::Terminated(failure), Some(failure))
            }
        };
        self.last_outcome = Some(match failure {
            Some(reason) => {
                self.worker_failures = self.worker_failures.saturating_add(1);
                self.last_failure = Some(reason);
                SealWorkerOutcome::Failed(reason)
            }
            None => SealWorkerOutcome::Published,
        });
        event
    }
}

impl Drop for SealSupervisor {
    fn drop(&mut self) {
        // Last resort only. This is not a claim that the caller performed its required drain.
        self.cancel();
    }
}
