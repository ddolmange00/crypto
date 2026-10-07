//! Separate policy clocks for cheap volume observations and the existing zone census.
use std::path::{Path, PathBuf};
use std::sync::Arc;

use crypto_domain::num::{Dur, Ts};
use crypto_store::ledger::Watermark;
use crypto_store::retention::{FreeSpaceProbe, StoragePolicy, SystemFreeSpaceProbe};
use tokio::task::JoinHandle;
use tokio::time::{Interval, MissedTickBehavior};

use super::{CENSUS_FAILED_STEP, CensusFn, WatermarkSample, build_census_failure, policy_error};
use crate::live::clock::WallClock;
use crate::live::error::LiveError;
use crate::live::transport::to_std_duration;
pub(crate) use crate::maintain::StorageObservation;
use crate::maintain::once::evaluate_watermark;

/// A single volume probe combined with the last actual zone sample; no directory walk.
pub type FreeSpaceFn = Arc<dyn Fn(&WatermarkSample, Ts) -> WatermarkSample + Send + Sync>;

/// Both observers feed one existing supervisor and watermark channel. The zone cadence remains
/// `StopConditions::census_every`; the free cadence comes from the same storage policy.
pub struct StorageWatch {
    pub census: CensusFn,
    pub free_space: FreeSpaceFn,
    pub free_space_every: Dur,
}

impl StorageObservation {
    pub(crate) fn from_startup(sample: WatermarkSample, zone_every: Dur, free_every: Dur) -> Self {
        let zone_as_of = (sample.budget_total > 0).then_some(sample.at);
        let free_observed_at = sample.free_bytes.map(|_| sample.at);
        Self {
            sample,
            zone_as_of,
            free_observed_at,
            zone_every_us: zone_every.0,
            free_every_us: free_every.0,
        }
    }
}

pub fn build_storage_watch(
    policy: StoragePolicy,
    arch_path: PathBuf,
    repo_root: PathBuf,
) -> Result<StorageWatch, LiveError> {
    let free_space_every =
        Dur(policy.census.free_space_interval.0).checked_mul(Dur::MILLISECOND.0)?;
    if free_space_every.0 <= 0 {
        return Err(policy_error(
            "free-space observation interval must be positive",
        ));
    }
    let free_policy = policy.clone();
    let free_root = repo_root.clone();
    Ok(StorageWatch {
        census: super::build_census_fn(policy, arch_path, repo_root),
        free_space: Arc::new(move |zone, at| {
            read_free_space_sample(&free_policy, &free_root, &SystemFreeSpaceProbe, zone, at)
        }),
        free_space_every,
    })
}

/// Reuse the native policy evaluator with the actual cached zone totals and exactly one volume
/// call. Its timestamp is the free observation; a reason retains the zone's original timestamp.
pub fn read_free_space_sample(
    policy: &StoragePolicy,
    repo_root: &Path,
    probe: &dyn FreeSpaceProbe,
    zone: &WatermarkSample,
    at: Ts,
) -> WatermarkSample {
    let (free_bytes, error) = match probe.read_available_bytes(repo_root) {
        Ok(bytes) => (Some(bytes), None),
        Err(error) => (None, Some(format!("free_space_failed: {error}"))),
    };
    let Some(level) = evaluate_watermark(
        &policy.watermarks,
        zone.budget_used,
        zone.budget_total,
        free_bytes,
    ) else {
        return free_failure(zone, at, "the policy declares no watermark".into());
    };
    let Some(mut watermark) = Watermark::from_id(&level.id) else {
        return free_failure(zone, at, format!("unknown watermark id {}", level.id));
    };
    let mut reasons = level.reasons;
    if zone.budget_total == 0 || zone.reasons.iter().any(|r| r.starts_with("census_failed")) {
        watermark = watermark.max(CENSUS_FAILED_STEP);
        reasons.push("zone_census_unavailable".into());
    }
    if let Some(error) = error {
        // Do not downgrade a previously known severe observation on an unreadable volume.
        watermark = watermark.max(zone.watermark).max(CENSUS_FAILED_STEP);
        reasons.push(error);
    }
    reasons.push(format!("zone_bytes_as_of_us={}", zone.at.0));
    WatermarkSample {
        at,
        watermark,
        reasons,
        free_bytes,
        budget_used: zone.budget_used,
        budget_total: zone.budget_total,
    }
}

fn free_failure(zone: &WatermarkSample, at: Ts, detail: String) -> WatermarkSample {
    WatermarkSample {
        at,
        watermark: zone.watermark.max(CENSUS_FAILED_STEP),
        reasons: vec![
            format!("free_space_failed: {detail}"),
            format!("zone_bytes_as_of_us={}", zone.at.0),
        ],
        free_bytes: None,
        budget_used: zone.budget_used,
        budget_total: zone.budget_total,
    }
}

pub(super) struct FreeSpaceWatch {
    probe: FreeSpaceFn,
    tick: Interval,
    zone: WatermarkSample,
    last_watermark: Watermark,
}

impl FreeSpaceWatch {
    pub(super) fn zone_as_of(&self) -> Option<Ts> {
        (self.zone.budget_total > 0).then_some(self.zone.at)
    }

    pub(super) fn new(probe: FreeSpaceFn, every: Dur, zone: WatermarkSample) -> Self {
        let mut tick = tokio::time::interval(to_std_duration(every));
        tick.set_missed_tick_behavior(MissedTickBehavior::Skip);
        Self {
            probe,
            tick,
            last_watermark: zone.watermark,
            zone,
        }
    }

    pub(super) fn observe_zone(&mut self, sample: WatermarkSample) {
        if sample.budget_total == 0
            && sample
                .reasons
                .iter()
                .any(|r| r.starts_with("census_failed"))
        {
            // A failed walk never replaces the last actual usage with invented zero bytes.
            self.zone.watermark = self.zone.watermark.max(sample.watermark);
            self.zone.reasons = sample.reasons;
        } else {
            self.zone = sample;
        }
    }

    pub(super) async fn read(&mut self, clock: &Arc<dyn WallClock>) -> WatermarkSample {
        let probe = Arc::clone(&self.probe);
        let zone = self.zone.clone();
        let at = clock.read_now();
        let mut sample = match tokio::task::spawn_blocking(move || probe(&zone, at)).await {
            Ok(sample) => sample,
            Err(error) => free_failure(&self.zone, at, format!("free-space task: {error}")),
        };
        if sample.free_bytes.is_none() {
            sample.watermark = sample.watermark.max(self.last_watermark);
        }
        self.last_watermark = sample.watermark;
        sample
    }
}

pub(super) async fn tick_free_space(watch: &mut Option<FreeSpaceWatch>) {
    if let Some(watch) = watch {
        watch.tick.tick().await;
    }
}

pub(super) struct CensusTask {
    at: Ts,
    task: JoinHandle<WatermarkSample>,
}

pub(super) fn spawn_census(census: &CensusFn, clock: &Arc<dyn WallClock>) -> CensusTask {
    let census = Arc::clone(census);
    let at = clock.read_now();
    CensusTask {
        at,
        task: tokio::task::spawn_blocking(move || census(at)),
    }
}

/// Keep the one readonly walk in its holder while `select!` cancels this wait. Stop and fast
/// free observations can progress while it runs. Dropping the supervisor does not claim that
/// an already running blocking walk was canceled; it may finish its one readonly census.
pub(super) async fn take_census(pending: &mut Option<CensusTask>) -> WatermarkSample {
    let Some(task) = pending.as_mut() else {
        return std::future::pending().await;
    };
    let result = (&mut task.task).await;
    let at = task.at;
    *pending = None;
    match result {
        Ok(sample) => sample,
        Err(error) => build_census_failure(at, format!("census task: {error}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicBool, AtomicI64, AtomicUsize, Ordering};
    use std::sync::{Mutex, mpsc};
    use std::time::Duration;

    use crypto_store::retention::parse_storage_policy;

    fn policy() -> Result<StoragePolicy, Box<dyn std::error::Error>> {
        Ok(parse_storage_policy(include_str!(
            "../../../../../../config/v3/storage_policy.toml"
        ))?)
    }

    fn zone(watermark: Watermark, used: u64, total: u64) -> WatermarkSample {
        WatermarkSample {
            at: Ts(17),
            watermark,
            reasons: Vec::new(),
            free_bytes: Some(500 << 30),
            budget_used: used,
            budget_total: total,
        }
    }

    struct Probe {
        bytes: Option<u64>,
        calls: AtomicUsize,
    }

    impl FreeSpaceProbe for Probe {
        fn read_available_bytes(&self, _path: &Path) -> std::io::Result<u64> {
            self.calls.fetch_add(1, Ordering::SeqCst);
            self.bytes
                .ok_or_else(|| std::io::Error::other("fixture volume unreadable"))
        }
    }

    #[test]
    fn cheap_probe_preserves_actual_zone_usage_and_failure_never_fakes_free_space()
    -> Result<(), Box<dyn std::error::Error>> {
        let policy = policy()?;
        let held_zone = zone(Watermark::W3, 91, 100);
        let mut probe = Probe {
            bytes: Some(500 << 30),
            calls: AtomicUsize::new(0),
        };
        let fresh = read_free_space_sample(
            &policy,
            Path::new("fixture-only"),
            &probe,
            &held_zone,
            Ts(23),
        );
        assert_eq!(fresh.watermark, Watermark::W3);
        assert_eq!((fresh.budget_used, fresh.budget_total), (91, 100));
        assert_eq!(fresh.at, Ts(23));
        assert!(fresh.reasons.iter().any(|r| r == "zone_bytes_as_of_us=17"));
        probe.bytes = None;
        let failed = read_free_space_sample(
            &policy,
            Path::new("fixture-only"),
            &probe,
            &held_zone,
            Ts(24),
        );
        assert_eq!(failed.watermark, Watermark::W3);
        assert!(failed.free_bytes.is_none());
        assert_eq!(probe.calls.load(Ordering::SeqCst), 2);
        let ready = zone(Watermark::W0, 0, 100);
        let failed =
            read_free_space_sample(&policy, Path::new("fixture-only"), &probe, &ready, Ts(25));
        assert_eq!(failed.watermark, Watermark::W1);
        let watch = build_storage_watch(
            policy.clone(),
            PathBuf::from("ARCHITECTURE.md"),
            PathBuf::from("fixture-only"),
        )?;
        assert_eq!(watch.free_space_every, Dur(30 * Dur::SECOND.0));
        assert_eq!(policy.census.zone_bytes_interval.0, 5 * 60 * 1000);
        Ok(())
    }

    struct Clock(AtomicI64);
    impl WallClock for Clock {
        fn read_now(&self) -> Ts {
            Ts(self.0.fetch_add(1, Ordering::SeqCst))
        }
    }

    #[tokio::test]
    async fn unreadable_free_and_failed_walk_cannot_erase_known_pressure_or_usage()
    -> Result<(), Box<dyn std::error::Error>> {
        let policy = policy()?;
        let free = Arc::new(AtomicI64::new(9 << 30));
        let probe: FreeSpaceFn = {
            let free = Arc::clone(&free);
            Arc::new(move |zone, at| {
                let bytes = u64::try_from(free.load(Ordering::SeqCst)).ok();
                read_free_space_sample(
                    &policy,
                    Path::new("fixture-only"),
                    &Probe {
                        bytes,
                        calls: AtomicUsize::new(0),
                    },
                    zone,
                    at,
                )
            })
        };
        let clock: Arc<dyn WallClock> = Arc::new(Clock(AtomicI64::new(100)));
        let mut watch = FreeSpaceWatch::new(probe, Dur::SECOND, zone(Watermark::W3, 91, 100));
        assert_eq!(watch.read(&clock).await.watermark, Watermark::W4);
        free.store(-1, Ordering::SeqCst);
        let unreadable = watch.read(&clock).await;
        assert_eq!(unreadable.watermark, Watermark::W4);
        assert!(unreadable.free_bytes.is_none());
        free.store(500 << 30, Ordering::SeqCst);
        assert_eq!(watch.read(&clock).await.watermark, Watermark::W3);
        watch.observe_zone(build_census_failure(Ts(103), "fixture walk failed".into()));
        let failed_walk = watch.read(&clock).await;
        assert_eq!(
            (failed_walk.budget_used, failed_walk.budget_total),
            (91, 100)
        );
        assert_eq!(failed_walk.watermark, Watermark::W3);
        assert!(
            failed_walk
                .reasons
                .iter()
                .any(|r| r == "zone_bytes_as_of_us=17")
        );
        watch.observe_zone(WatermarkSample {
            at: Ts(104),
            ..zone(Watermark::W0, 0, 100)
        });
        let actual_refresh = watch.read(&clock).await;
        assert_eq!(actual_refresh.watermark, Watermark::W0);
        assert_eq!(
            (actual_refresh.budget_used, actual_refresh.budget_total),
            (0, 100)
        );
        Ok(())
    }

    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn paused_zone_census_does_not_delay_free_failure_or_w4_stop()
    -> Result<(), Box<dyn std::error::Error>> {
        let dir = tempfile::tempdir()?;
        let policy = policy()?;
        let started = Arc::new(AtomicBool::new(false));
        let free_low = Arc::new(AtomicBool::new(false));
        let census_count = Arc::new(AtomicUsize::new(0));
        let free_count = Arc::new(AtomicUsize::new(0));
        let (release_tx, release_rx) = mpsc::sync_channel(1);
        let release_rx = Arc::new(Mutex::new(release_rx));
        let (finished_tx, finished_rx) = tokio::sync::oneshot::channel();
        let finished_tx = Arc::new(Mutex::new(Some(finished_tx)));
        let census: CensusFn = {
            let started = Arc::clone(&started);
            let count = Arc::clone(&census_count);
            Arc::new(move |at| {
                count.fetch_add(1, Ordering::SeqCst);
                started.store(true, Ordering::SeqCst);
                release_rx
                    .lock()
                    .expect("fixture gate")
                    .recv_timeout(Duration::from_secs(5))
                    .expect("fixture release");
                if let Some(tx) = finished_tx.lock().expect("fixture completion").take() {
                    let _ = tx.send(());
                }
                WatermarkSample {
                    at,
                    ..zone(Watermark::W0, 0, 100)
                }
            })
        };
        let free_space: FreeSpaceFn = {
            let started = Arc::clone(&started);
            let low = Arc::clone(&free_low);
            let count = Arc::clone(&free_count);
            Arc::new(move |zone, at| {
                count.fetch_add(1, Ordering::SeqCst);
                let bytes = if low.load(Ordering::SeqCst) {
                    Some(9 << 30)
                } else if started.load(Ordering::SeqCst) {
                    None
                } else {
                    Some(500 << 30)
                };
                read_free_space_sample(
                    &policy,
                    Path::new("fixture-only"),
                    &Probe {
                        bytes,
                        calls: AtomicUsize::new(0),
                    },
                    zone,
                    at,
                )
            })
        };
        // Short clocks exercise the existing supervisor; production cadence still comes from policy.
        let conditions = super::super::StopConditions {
            duration: Dur(5 * Dur::SECOND.0),
            stop_file: dir.path().join("never-created.stop"),
            census_every: Dur(20 * Dur::MILLISECOND.0),
            stop_file_poll: Dur(10 * Dur::MILLISECOND.0),
        };
        let storage = StorageWatch {
            census,
            free_space,
            free_space_every: Dur(10 * Dur::MILLISECOND.0),
        };
        let clock: Arc<dyn WallClock> = Arc::new(Clock(AtomicI64::new(100)));
        let (tx, mut rx) = tokio::sync::watch::channel(Watermark::W0);
        let watcher = tokio::spawn(async move {
            let mut latest = zone(Watermark::W0, 0, 100);
            let stopped = super::super::watch_stop_latest_with_storage(
                &conditions,
                storage,
                clock,
                &tx,
                &mut latest,
            )
            .await;
            (stopped, latest)
        });
        tokio::time::timeout(Duration::from_secs(2), async {
            while *rx.borrow_and_update() != Watermark::W1 {
                rx.changed().await?;
            }
            Ok::<_, tokio::sync::watch::error::RecvError>(())
        })
        .await??;
        assert!(started.load(Ordering::SeqCst));
        assert_eq!(census_count.load(Ordering::SeqCst), 1);
        free_low.store(true, Ordering::SeqCst);
        let (reason, latest) = tokio::time::timeout(Duration::from_secs(2), watcher).await??;
        assert_eq!(reason, super::super::StopReason::Watermark(Watermark::W4));
        assert_eq!(*rx.borrow(), Watermark::W4);
        assert_eq!(latest.free_bytes, Some(9 << 30));
        assert_eq!((latest.budget_used, latest.budget_total), (0, 100));
        assert_eq!(census_count.load(Ordering::SeqCst), 1);
        assert!(free_count.load(Ordering::SeqCst) >= 2);
        release_tx.send(())?;
        tokio::time::timeout(Duration::from_secs(2), finished_rx).await??;
        Ok(())
    }
}
