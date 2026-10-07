//! Isolated real Tape/Parquet worker boundaries; no transport, operational stores or kernel run.
#![cfg(feature = "live")]

// Root registers the production module separately; this imports the exact helper source.
#[path = "live_tape_seal/archive.rs"]
mod archive;
#[path = "live_tape_seal/parts.rs"]
mod parts;
#[path = "../src/live/recorder/run/seal.rs"]
mod seal;

use std::error::Error;
use std::future::Future;
use std::path::{Path, PathBuf};
use std::sync::{
    Arc, Mutex,
    atomic::{AtomicBool, Ordering},
    mpsc,
};
use std::task::Poll;
use std::time::{Duration, Instant};

use crypto_domain::num::{Dur, Ts};
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::{LockOwner, Watermark};
use crypto_store::retention::{ByteSize, DecimalMilli, FreeSpaceProbe, Preflight};
use crypto_store::tape::{
    SealedTapeLimits, TAPE_CATALOG_FILE, TAPE_SEAL_GRACE, TapeError, TapeOptions, TapePolicy,
    TapeReader, TapeSealBudget, TapeSealControl, TapeSealJob, TapeSealPhase, TapeSealStage,
    TapeWriter, UninterruptedTapeSeal,
};
use seal::{
    OwnedSealBudget, P0Pressure, SealDebt, SealSupervisor, SealWorkerEvent, SealWorkerOutcome,
};
use tempfile::TempDir;
use tokio::sync::watch;

type TestResult = Result<(), Box<dyn Error>>;
const GIB: u64 = 1 << 30;
const H13: i64 = 1_790_341_200_000_000;
const H12: i64 = H13 - Dur::HOUR.0;

struct Free;
impl FreeSpaceProbe for Free {
    fn read_available_bytes(&self, _: &Path) -> std::io::Result<u64> {
        Ok(100 * GIB)
    }
}

fn owned_budget() -> OwnedSealBudget {
    OwnedSealBudget {
        zone: ZoneCap {
            zone: "Z2".into(),
            cap_bytes: 9 * GIB,
        },
        preflight: Preflight {
            min_free: ByteSize(10),
            write_multiplier: DecimalMilli(1500),
        },
        free_space: Arc::new(Free),
    }
}

fn options() -> TapeOptions {
    TapeOptions {
        owner: LockOwner::current("native-p3-seal-fixture"),
        policy: TapePolicy::default(),
        zone: owned_budget().zone,
        sealed_through: 0,
    }
}

struct Fixture {
    _directory: TempDir,
    active: PathBuf,
    sealed: PathBuf,
    limits: SealedTapeLimits,
    writer: TapeWriter,
}

impl Fixture {
    fn new() -> Result<Self, Box<dyn Error>> {
        let directory = TempDir::new()?;
        let active = directory.path().join("active");
        let sealed = directory.path().join("sealed");
        // Same bounded admission shape as the existing store Tape fixture.
        let limits = SealedTapeLimits {
            max_catalog_bytes: 64 * 1024,
            max_catalog_hours: 24,
            max_sources_per_hour: 16,
            max_rows_per_hour: 128,
            max_source_bytes_per_hour: 1 << 20,
            max_parquet_bytes_per_hour: 1 << 20,
            max_record_bytes: 64 * 1024,
            read_batch_rows: 2,
        };
        let mut writer = TapeWriter::open_with_sealed(&active, &sealed, options(), limits.clone())?;
        writer.allocate_ingest_sequence(0, Ts(H12))?;
        writer
            .allocate_ingest_sequence(TapePolicy::default().ingest_sequence_block_size, Ts(H13))?;
        Ok(Self {
            _directory: directory,
            active,
            sealed,
            limits,
            writer,
        })
    }

    fn plan(&mut self) -> Result<TapeSealJob, TapeError> {
        let owned = owned_budget();
        let budget = TapeSealBudget {
            zone: &owned.zone,
            preflight: &owned.preflight,
            free_space: owned.free_space.as_ref(),
        };
        self.writer
            .plan_next_closed_hour_seal(
                &self.sealed,
                Ts(H13 + TAPE_SEAL_GRACE.0),
                &self.limits,
                &budget,
            )?
            .ok_or_else(|| TapeError::Policy("fixture has no original closed hour".into()))
    }
}

struct CopyGate {
    first: AtomicBool,
    entered: AtomicBool,
    resume: Mutex<mpsc::Receiver<()>>,
}

impl CopyGate {
    fn new() -> (Arc<Self>, mpsc::SyncSender<()>) {
        let (resume, receiver) = mpsc::sync_channel(1);
        (
            Arc::new(Self {
                first: AtomicBool::new(false),
                entered: AtomicBool::new(false),
                resume: Mutex::new(receiver),
            }),
            resume,
        )
    }

    async fn wait(&self) -> Result<(), Box<dyn Error>> {
        // Existing fixture's 30s deadlock guard; not a trading or latency acceptance threshold.
        tokio::time::timeout(Duration::from_secs(30), async {
            while !self.entered.load(Ordering::Acquire) {
                tokio::task::yield_now().await;
            }
        })
        .await?;
        Ok(())
    }
}

impl TapeSealControl for CopyGate {
    fn checkpoint(&self, stage: TapeSealStage) -> Result<(), TapeError> {
        if stage == TapeSealStage::CopyBatch && !self.first.swap(true, Ordering::AcqRel) {
            self.entered.store(true, Ordering::Release);
            self.resume
                .lock()
                .map_err(|_| TapeError::Policy("fixture gate poisoned".into()))?
                .recv_timeout(Duration::from_secs(30))
                .map_err(|error| TapeError::Policy(error.to_string()))?;
        }
        Ok(())
    }
}

async fn take_ready(supervisor: &mut SealSupervisor) -> Result<SealWorkerEvent, Box<dyn Error>> {
    Ok(tokio::time::timeout(Duration::from_secs(30), async {
        loop {
            if let Some(event) = supervisor.try_take_completion() {
                return event;
            }
            tokio::task::yield_now().await;
        }
    })
    .await?)
}

#[tokio::test]
async fn native_append_finishes_before_paused_copy_and_canceled_drain_loses_no_worker() -> TestResult
{
    let mut fixture = Fixture::new()?;
    let (watermark, watermark_rx) = watch::channel(Watermark::W0);
    let (stop, stop_rx) = watch::channel(false);
    let pressure = P0Pressure::default();
    let mut supervisor = SealSupervisor::new(watermark_rx, stop_rx, pressure.clone());
    assert!(supervisor.can_dispatch());
    let (gate, resume) = CopyGate::new();
    supervisor.dispatch(fixture.plan()?, owned_budget(), gate.clone())?;
    gate.wait().await?;
    assert!(!supervisor.can_dispatch());
    assert!(!supervisor.status().completion_ready);
    assert!(!supervisor.status().cancel_requested);
    let started = Instant::now();
    let step = pressure.enter_step();
    assert_eq!(
        fixture.writer.allocate_ingest_sequence(
            2 * TapePolicy::default().ingest_sequence_block_size,
            Ts(H13 + 10_000),
        )?,
        2 * TapePolicy::default().ingest_sequence_block_size
    );
    drop(step);
    let appended_prefix = fixture.writer.prefix()?;
    assert_eq!(
        fixture.writer.next_seq(),
        4,
        "native append completed while worker remains paused"
    );
    assert_eq!(
        fixture
            .writer
            .hour_seal_status()?
            .ok_or("native token")?
            .phase,
        TapeSealPhase::Working
    );
    eprintln!(
        "isolated native append while copy paused: {}us",
        started.elapsed().as_micros()
    );

    let mut draining = Box::pin(supervisor.drain());
    let waited =
        std::future::poll_fn(|cx| Poll::Ready(draining.as_mut().poll(cx).is_pending())).await;
    assert!(waited);
    drop(draining);
    assert!(
        supervisor.status().in_flight,
        "canceling await preserves the original worker handle"
    );
    // Assembly must retain its ordinary error independently; helper drain returns only seal work.
    let ordinary_decision: Result<(), &str> = Err("fixture decision outcome");
    resume.send(())?;
    match supervisor.drain().await.ok_or("terminal worker")? {
        SealWorkerEvent::Completion(completion) => {
            assert_eq!(fixture.writer.complete_hour_seal(*completion)?.last_seq, 1);
        }
        SealWorkerEvent::Terminated(reason) => {
            return Err(format!("unexpected worker loss: {reason:?}").into());
        }
    }
    assert!(ordinary_decision.is_err());
    assert_eq!(fixture.writer.prefix()?, appended_prefix);
    assert!(!supervisor.status().in_flight);
    assert_eq!(
        supervisor.status().last_outcome,
        Some(SealWorkerOutcome::Published)
    );
    assert!(supervisor.try_take_completion().is_none());
    assert!(supervisor.drain().await.is_none());
    fixture.writer.close()?;
    let rows = TapeReader::open_with_sealed(&fixture.active, &fixture.sealed, &fixture.limits)?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        rows.len(),
        3,
        "sealed original plus both concurrent native R11 records"
    );
    let cold =
        TapeWriter::open_with_sealed(&fixture.active, &fixture.sealed, options(), fixture.limits)?;
    assert_eq!(cold.prefix()?, appended_prefix);
    assert_eq!(
        cold.reserved_ingest_end()?,
        Some(3 * TapePolicy::default().ingest_sequence_block_size)
    );
    drop((watermark, stop));
    Ok(())
}

#[tokio::test]
async fn actual_backlog_and_scoped_busy_refuse_worker_then_same_native_hour_retries() -> TestResult
{
    for busy in [false, true] {
        let mut fixture = Fixture::new()?;
        let prefix = fixture.writer.prefix()?;
        let (watermark, watermark_rx) = watch::channel(Watermark::W0);
        let (stop, stop_rx) = watch::channel(false);
        let pressure = P0Pressure::default();
        // P0 stays busy for longer than the yield limit, so the worker still refuses.
        let mut supervisor = SealSupervisor::new(watermark_rx, stop_rx, pressure.clone())
            .with_p0_yield_limit(Duration::from_millis(50));
        let (gate, resume) = CopyGate::new();
        supervisor.dispatch(fixture.plan()?, owned_budget(), gate.clone())?;
        gate.wait().await?;
        let (sender, mut receiver) = tokio::sync::mpsc::channel(1);
        let step = if busy {
            Some(pressure.enter_step())
        } else {
            sender.send(()).await?;
            pressure.observe_backlog(receiver.len());
            None
        };
        assert!(!supervisor.can_dispatch());
        resume.send(())?;
        match take_ready(&mut supervisor).await? {
            SealWorkerEvent::Completion(completion) => {
                assert!(completion.certificate().is_err());
                assert!(fixture.writer.complete_hour_seal(*completion).is_err());
            }
            SealWorkerEvent::Terminated(reason) => {
                return Err(format!("lost pressure completion: {reason:?}").into());
            }
        }
        assert_eq!(
            supervisor.status().last_outcome,
            Some(SealWorkerOutcome::Failed(SealDebt::P0Pressure))
        );
        assert_eq!(fixture.writer.prefix()?, prefix);
        assert!(!fixture.sealed.join(TAPE_CATALOG_FILE).exists());
        drop(step);
        if !busy {
            assert_eq!(receiver.recv().await, Some(()));
        }
        pressure.observe_backlog(receiver.len());
        assert!(supervisor.can_dispatch());
        supervisor.dispatch(
            fixture.plan()?,
            owned_budget(),
            Arc::new(UninterruptedTapeSeal),
        )?;
        match supervisor.drain().await.ok_or("retry worker")? {
            SealWorkerEvent::Completion(completion) => {
                fixture.writer.complete_hour_seal(*completion)?;
            }
            SealWorkerEvent::Terminated(reason) => {
                return Err(format!("lost retry completion: {reason:?}").into());
            }
        }
        assert_eq!(fixture.writer.prefix()?, prefix);
        assert_eq!(supervisor.status().dispatches, 2);
        assert_eq!(supervisor.status().worker_terminations, 2);
        assert_eq!(supervisor.status().worker_failures, 1);
        assert_eq!(supervisor.status().last_failure, Some(SealDebt::P0Pressure));
        drop((watermark, stop));
    }
    Ok(())
}

#[tokio::test]
async fn worker_yields_to_a_short_p0_step_then_publishes_the_same_hour() -> TestResult {
    // A P0 step in progress at a worker checkpoint is waited out, not turned into a failed seal
    // (before this, every resident seal ended Failed(P0Pressure)).
    let mut fixture = Fixture::new()?;
    let (watermark, watermark_rx) = watch::channel(Watermark::W0);
    let (stop, stop_rx) = watch::channel(false);
    let pressure = P0Pressure::default();
    let mut supervisor = SealSupervisor::new(watermark_rx, stop_rx, pressure.clone());
    let (gate, resume) = CopyGate::new();
    supervisor.dispatch(fixture.plan()?, owned_budget(), gate.clone())?;
    gate.wait().await?;
    let step = pressure.enter_step();
    resume.send(())?;
    tokio::time::sleep(Duration::from_millis(100)).await;
    assert!(!supervisor.status().completion_ready, "worker waits while P0 is busy");
    drop(step);
    match take_ready(&mut supervisor).await? {
        SealWorkerEvent::Completion(completion) => {
            fixture.writer.complete_hour_seal(*completion)?;
        }
        SealWorkerEvent::Terminated(reason) => {
            return Err(format!("lost yielded completion: {reason:?}").into());
        }
    }
    assert_eq!(supervisor.status().worker_failures, 0);
    assert_eq!(supervisor.status().last_outcome, Some(SealWorkerOutcome::Published));
    assert!(fixture.sealed.join(TAPE_CATALOG_FILE).exists());
    drop((watermark, stop));
    Ok(())
}

#[tokio::test]
async fn stop_watermark_and_explicit_cancel_drain_without_publication_or_checkpoint_change()
-> TestResult {
    for expected in [
        SealDebt::StopRequested,
        SealDebt::Watermark,
        SealDebt::Canceled,
    ] {
        let mut fixture = Fixture::new()?;
        let checkpoint = (fixture.writer.prefix()?, fixture.writer.next_seq());
        let (watermark, watermark_rx) = watch::channel(Watermark::W0);
        let (stop, stop_rx) = watch::channel(false);
        let mut supervisor = SealSupervisor::new(watermark_rx, stop_rx, P0Pressure::default());
        let (gate, resume) = CopyGate::new();
        supervisor.dispatch(fixture.plan()?, owned_budget(), gate.clone())?;
        gate.wait().await?;
        match expected {
            SealDebt::StopRequested => {
                stop.send_replace(true);
            }
            SealDebt::Watermark => {
                watermark.send_replace(Watermark::W4);
            }
            _ => {
                assert!(supervisor.cancel());
                assert!(supervisor.status().cancel_requested);
            }
        }
        resume.send(())?;
        match supervisor.drain().await.ok_or("stopped worker")? {
            SealWorkerEvent::Completion(completion) => {
                assert!(completion.certificate().is_err());
                assert!(fixture.writer.complete_hour_seal(*completion).is_err());
            }
            SealWorkerEvent::Terminated(reason) => {
                return Err(format!("lost stopped completion: {reason:?}").into());
            }
        }
        assert_eq!(
            supervisor.status().last_outcome,
            Some(SealWorkerOutcome::Failed(expected))
        );
        assert!(!supervisor.status().in_flight);
        assert_eq!(
            (fixture.writer.prefix()?, fixture.writer.next_seq()),
            checkpoint
        );
        assert!(!fixture.sealed.join(TAPE_CATALOG_FILE).exists());
        assert_eq!(crypto_store::tape::list_segments(&fixture.active)?.len(), 2);
    }
    Ok(())
}

struct PanicCopy;
impl TapeSealControl for PanicCopy {
    fn checkpoint(&self, stage: TapeSealStage) -> Result<(), TapeError> {
        assert_ne!(
            stage,
            TapeSealStage::CopyBatch,
            "isolated worker failure fixture"
        );
        Ok(())
    }
}

#[tokio::test]
async fn panicked_native_worker_returns_no_fabricated_completion_and_only_terminal_token_reaps()
-> TestResult {
    let mut fixture = Fixture::new()?;
    let prefix = fixture.writer.prefix()?;
    let (watermark, watermark_rx) = watch::channel(Watermark::W0);
    let (stop, stop_rx) = watch::channel(false);
    let mut supervisor = SealSupervisor::new(watermark_rx, stop_rx, P0Pressure::default());
    supervisor.dispatch(fixture.plan()?, owned_budget(), Arc::new(PanicCopy))?;
    assert!(matches!(
        supervisor.drain().await,
        Some(SealWorkerEvent::Terminated(SealDebt::WorkerPanicked))
    ));
    assert_eq!(
        fixture
            .writer
            .hour_seal_status()?
            .ok_or("failed native token")?
            .phase,
        TapeSealPhase::Failed
    );
    fixture.writer.reap_failed_hour_seal()?;
    assert_eq!(fixture.writer.prefix()?, prefix);
    assert!(!fixture.sealed.join(TAPE_CATALOG_FILE).exists());
    assert_eq!(supervisor.status().worker_failures, 1);
    assert!(supervisor.try_take_completion().is_none());
    drop((watermark, stop));
    Ok(())
}
