//! The recorder process loop: spawns one WS lane per public/market route, REST pollers and the read-only
//! Hyperliquid info poller (PLAN I38-b), owns the
//! [`IngestInput`] receiver and a [`RecorderCore`], and evaluates the census every
//! `census.evaluate_every`. The caller is [`super::start::execute_record_run`]
//! (`crypto-runtime record --run`, whose start needs 대표님 approval, OWN-L); it passes the sink
//! (production: [`super::sink::StoreRollupSink`] behind the watermark gate, closed with
//! `StoreRollupSink::close` after this returns).
//! It must run on a multi-thread tokio runtime (each WS lane holds one blocking thread).
use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;

use crypto_domain::capability::CapabilityState;
use tokio::sync::{mpsc, watch};

use crate::live::census::CensusKey;
use crate::live::clock::WallClock;
use crate::live::endpoint::{RestEndpoint, WsRoute, WsStreamKind};
use crate::live::error::LiveError;
use crate::live::hyperliquid::HlInfoClient;
use crate::live::ingest::{ClosedMinutePollCommand, run_minute_rest_poller};
use crate::live::ingest::{IngestInput, run_hl_poller, run_rest_poller, run_ws_lane};
use crate::live::policy::LivePolicy;
use crate::live::transport::rest::RestClient;
use crate::live::transport::to_std_duration;
use crate::live::transport::ws::WsConnector;

use super::RecorderPolicy;
use super::core::{RecorderCore, RecorderCounters, RollupSink};
use super::decision_sink::DecisionCutSink;
use super::session::{DecisionSession, RecorderConsumer};
mod catchup;
pub(in crate::live::recorder) mod driver;
mod maintenance;
pub(in crate::live::recorder) mod seal;
mod workers;
use driver::{BorrowedDriver, RecorderLoopDriver};

/// O-1 (2026-10-14 pre-shadow review): a dequeue-owner call that held P0 at least this long is
/// logged with its wall instant, so a minute barrier that closed late — the live `OHLCV_1M`
/// MISSING at :01 of every hour, a median 57 s — can be matched to what held the owner. Observation
/// only, no decision input. `# unverified initial` 2 s.
const SLOW_OWNER_CALL: std::time::Duration = std::time::Duration::from_secs(2);

fn log_slow_owner_call(
    label: &'static str,
    started: std::time::Instant,
    now: crypto_domain::num::Ts,
    backlog: usize,
) {
    let elapsed = started.elapsed();
    if elapsed >= SLOW_OWNER_CALL {
        eprintln!(
            "recorder slow owner call={label} elapsed_ms={} at_us={} backlog={backlog}",
            elapsed.as_millis(),
            now.0
        );
    }
    record_owner_minute(label, elapsed, now, backlog);
}

/// O-1 follow-up (2026-10-19, v59 live tape): at :01 of every hour the loop slowed to ~1.4 s per
/// pass for tens of seconds with no single call ≥ 2 s, so REST klines waited 13–19 s (p90/max) in
/// the queue and missed the +12 s barrier. The owner's time per call label is summed per wall
/// minute and logged when the minute was busy, to name the call. Observation only.
const BUSY_OWNER_MINUTE: std::time::Duration = std::time::Duration::from_secs(15);

/// Owner time of one call label in a minute: (total, calls, longest).
type OwnerCallTime = (std::time::Duration, u32, std::time::Duration);

struct OwnerMinute {
    minute: i64,
    backlog_max: usize,
    calls: std::collections::BTreeMap<&'static str, OwnerCallTime>,
}

static OWNER_MINUTE: std::sync::Mutex<Option<OwnerMinute>> = std::sync::Mutex::new(None);

fn record_owner_minute(
    label: &'static str,
    elapsed: std::time::Duration,
    now: crypto_domain::num::Ts,
    backlog: usize,
) {
    let minute = now.0.div_euclid(60_000_000);
    let Ok(mut slot) = OWNER_MINUTE.lock() else {
        return;
    };
    if slot.as_ref().is_some_and(|m| m.minute != minute)
        && let Some(done) = slot.take()
    {
        log_busy_owner_minute(&done);
    }
    let current = slot.get_or_insert_with(|| OwnerMinute {
        minute,
        backlog_max: 0,
        calls: std::collections::BTreeMap::new(),
    });
    current.backlog_max = current.backlog_max.max(backlog);
    let entry = current
        .calls
        .entry(label)
        .or_insert((std::time::Duration::ZERO, 0, std::time::Duration::ZERO));
    entry.0 += elapsed;
    entry.1 += 1;
    entry.2 = entry.2.max(elapsed);
}

fn log_busy_owner_minute(done: &OwnerMinute) {
    let busy: std::time::Duration = done.calls.values().map(|c| c.0).sum();
    if busy < BUSY_OWNER_MINUTE {
        return;
    }
    let calls = done
        .calls
        .iter()
        .map(|(label, (total, n, longest))| {
            format!(
                "{label}:{}ms/{n}/max{}ms",
                total.as_millis(),
                longest.as_millis()
            )
        })
        .collect::<Vec<_>>()
        .join(",");
    eprintln!(
        "recorder busy owner minute_us={} busy_ms={} backlog_max={} calls={calls}",
        done.minute * 60_000_000,
        busy.as_millis(),
        done.backlog_max
    );
}

/// What the loop leaves behind for the run report.
#[derive(Debug, Clone)]
pub struct RecorderRunEnd {
    pub counters: RecorderCounters,
    /// Final census state of every entry, in key order.
    pub census_states: Vec<(CensusKey, CapabilityState)>,
    /// WS kinds dropped from the subscription (silent on every symbol).
    pub dropped_ws: BTreeSet<WsStreamKind>,
}

/// Runs until `stop` flips to `true`; returns the final counters, census states and dropped kinds.
pub async fn execute_recorder<S: RollupSink>(
    live: LivePolicy,
    policy: RecorderPolicy,
    sink: &mut S,
    clock: Arc<dyn WallClock>,
    stop: watch::Receiver<bool>,
) -> Result<RecorderRunEnd, LiveError> {
    let mut core = RecorderCore::new(live.clone(), policy.clone(), clock.read_now());
    execute_recorder_loop(
        live,
        policy,
        clock,
        stop,
        &mut BorrowedDriver {
            core: &mut core,
            sink,
            consumer: &mut (),
        },
    )
    .await
}

/// The existing receiver/transport loop with a bootstrapped shared Kernel decision owner.
/// Starting this function has the same explicit runtime-start permission requirement.
pub async fn execute_decision_recorder<S: RollupSink + DecisionCutSink>(
    live: LivePolicy,
    policy: RecorderPolicy,
    sink: &mut S,
    clock: Arc<dyn WallClock>,
    stop: watch::Receiver<bool>,
    session: &mut DecisionSession<'_, '_>,
) -> Result<RecorderRunEnd, LiveError> {
    let mut core = RecorderCore::new(live.clone(), policy.clone(), clock.read_now());
    execute_decision_recorder_from_core(live, policy, sink, clock, stop, session, &mut core).await
}

/// Resume the existing transport loop with the caller's authenticated and reconciled owners.
/// This validates owner binding but does not authenticate artifacts or attach a ledger writer.
/// Starting it requires the same explicit runtime-start permission as the fresh entrypoint.
pub async fn execute_decision_recorder_from_core<S: RollupSink + DecisionCutSink>(
    live: LivePolicy,
    policy: RecorderPolicy,
    sink: &mut S,
    clock: Arc<dyn WallClock>,
    stop: watch::Receiver<bool>,
    session: &mut DecisionSession<'_, '_>,
    core: &mut RecorderCore,
) -> Result<RecorderRunEnd, LiveError> {
    core.validate_run_policy(&live, &policy)?;
    session.validate_recorder_binding(core)?;
    execute_recorder_loop(
        live,
        policy,
        clock,
        stop,
        &mut BorrowedDriver {
            core,
            sink,
            consumer: session,
        },
    )
    .await
}

/// Continues the single transport loop with a checked recovery phase owner.
/// Starting this function requires explicit runtime-start permission.
pub async fn execute_recovery_decision_recorder(
    live: LivePolicy,
    policy: RecorderPolicy,
    clock: Arc<dyn WallClock>,
    stop: watch::Receiver<bool>,
    driver: &mut super::checkpoint::recovery::RecoveryDecisionRun<'_>,
) -> Result<RecorderRunEnd, LiveError> {
    execute_recorder_loop(live, policy, clock, stop, driver).await
}

/// The same native loop with a read-only publisher after committed cuts.
#[allow(clippy::too_many_arguments)] // Keep the explicit existing owner/transport API.
pub async fn execute_projected_decision_recorder<S: RollupSink + DecisionCutSink>(
    live: LivePolicy,
    policy: RecorderPolicy,
    sink: &mut S,
    clock: Arc<dyn WallClock>,
    stop: watch::Receiver<bool>,
    session: &mut DecisionSession<'_, '_>,
    core: &mut RecorderCore,
    publisher: &mut crate::projection::ProjectionPublisher,
) -> Result<RecorderRunEnd, LiveError> {
    core.validate_run_policy(&live, &policy)?;
    session.validate_recorder_binding(core)?;
    let mut consumer = super::projection::ProjectedSession { session, publisher };
    execute_recorder_loop(
        live,
        policy,
        clock,
        stop,
        &mut BorrowedDriver {
            core,
            sink,
            consumer: &mut consumer,
        },
    )
    .await
}

/// Recovery uses the identical phase owner and receiver; publishing cannot grant authority.
pub async fn execute_projected_recovery_recorder(
    live: LivePolicy,
    policy: RecorderPolicy,
    clock: Arc<dyn WallClock>,
    stop: watch::Receiver<bool>,
    recovery: &mut super::checkpoint::recovery::RecoveryDecisionRun<'_>,
    publisher: &mut crate::projection::ProjectionPublisher,
) -> Result<RecorderRunEnd, LiveError> {
    let mut driver = super::projection::ProjectedRecovery {
        recovery,
        publisher,
    };
    execute_recorder_loop(live, policy, clock, stop, &mut driver).await
}

pub(in crate::live::recorder) async fn execute_recorder_loop<D: RecorderLoopDriver>(
    live: LivePolicy,
    policy: RecorderPolicy,
    clock: Arc<dyn WallClock>,
    mut stop: watch::Receiver<bool>,
    driver: &mut D,
) -> Result<RecorderRunEnd, LiveError> {
    live.validate()?;
    driver.read_core()?.validate_run_policy(&live, &policy)?;
    if *stop.borrow() || driver.read_stop_requested()? {
        return Ok(RecorderRunEnd {
            counters: driver.read_core()?.counters().clone(),
            census_states: driver.read_core()?.census().states(),
            dropped_ws: driver.read_core()?.dropped_ws_kinds().clone(),
        });
    }
    let restart_epochs = driver.prepare_transport(clock.read_now())?;
    let initial_minutes = driver.prepare_closed_minute_poll(clock.read_now())?;
    tokio::task::yield_now().await;
    if *stop.borrow() || driver.read_stop_requested()? {
        return Ok(RecorderRunEnd {
            counters: driver.read_core()?.counters().clone(),
            census_states: driver.read_core()?.census().states(),
            dropped_ws: driver.read_core()?.dropped_ws_kinds().clone(),
        });
    }
    let (minute_plans_tx, minute_plans_rx) = watch::channel(initial_minutes);
    let rest = RestClient::build(&live.transport)?;
    let hyperliquid = HlInfoClient::build(&live.transport)?;
    let connector = WsConnector::build(&live.transport)?;
    driver
        .read_core_mut()?
        .arm_worker_supervision(clock.read_now())?;
    let first = driver.evaluate(clock.read_now())?;
    let (sender, mut receiver) = mpsc::channel::<IngestInput>(live.transport.channel_capacity);
    let mut tasks = workers::WorkerTasks::new(&live);
    let mut transports = workers::WorkerTransports::new(
        rest,
        hyperliquid,
        connector,
        live.clone(),
        sender,
        Arc::clone(&clock),
        stop.clone(),
        minute_plans_rx,
        &first,
    );
    for worker in crate::live::ingest::TransportWorker::all() {
        transports.spawn(
            worker,
            &mut tasks,
            driver.read_core()?,
            Some(&restart_epochs),
        )?;
    }
    let mut tick = tokio::time::interval(to_std_duration(live.census.evaluate_every));
    let mut maintenance = maintenance::LoopTapeMaintenance::new(driver, stop.clone());
    let outcome: Result<(), LiveError> = async { loop {
        // Ready FIFO drains and synchronous checkpoints must also poll the sibling watcher.
        tokio::task::yield_now().await;
        if *stop.borrow() || driver.read_stop_requested()? { break; }
        maintenance.pressure.observe_backlog(receiver.len());
        tokio::select! {
            biased;
            _ = stop.changed() => break,
            joined = tasks.join_next(), if !tasks.is_empty() => {
                if let Some(joined) = joined {
                    tasks.record_join(joined, clock.read_now(), receiver.len())?;
                }
            },
            input = receiver.recv() => match input {
                Some(input) => {
                    maintenance.pressure.observe_backlog(receiver.len());
                    let _native_step = maintenance.pressure.enter_step();
                    let started = std::time::Instant::now();
                    driver.apply_input(input)?;
                    log_slow_owner_call("apply_input", started, clock.read_now(), receiver.len());
                    tasks.received_original_input();
                }
                None => return Err(LiveError::frame("original ingest receiver closed unexpectedly")),
            },
            _ = tick.tick() => {
                if !tasks.is_draining_original_inputs() {
                    let _native_step = maintenance.pressure.enter_step();
                    let started = std::time::Instant::now();
                    let result = driver.evaluate(clock.read_now())?;
                    log_slow_owner_call("evaluate", started, clock.read_now(), receiver.len());
                    transports.update_subscriptions(&result);
                }
            }
        }
        if *stop.borrow() || driver.read_stop_requested()? { break; }
        {
            let _native_step = maintenance.pressure.enter_step();
            let started = std::time::Instant::now();
            workers::reap_ready(&mut tasks, driver, clock.as_ref(), receiver.len())?;
            log_slow_owner_call("reap_ready", started, clock.read_now(), receiver.len());
        }
        // All sends committed by the terminal worker are in this fixed bounded FIFO prefix.
        // Consume them before reconstructing its R9 cursor/epochs; no cut races that drain.
        if tasks.is_draining_original_inputs() {
            maintenance.poll(driver, clock.read_now());
            continue;
        }
        let now = clock.read_now();
        for worker in tasks.read_due(driver.read_core()?, now) {
            transports.spawn(worker, &mut tasks, driver.read_core()?, None)?;
        }
        // Each cut is atomic, but the sibling stop/storage supervisor must get a poll
        // between cuts even when all input, timers and catchup work are immediately ready.
        catchup::advance_closed_minutes(live.rest_poll.one_minute_catchup_limit, &stop, || {
                let _native_step = maintenance.pressure.enter_step();
                let started = std::time::Instant::now();
                workers::reap_ready(&mut tasks, driver, clock.as_ref(), receiver.len())?;
                log_slow_owner_call("catchup_reap_ready", started, clock.read_now(), receiver.len());
                if tasks.is_draining_original_inputs() { return Ok(false); }
                let before = driver.read_closed_minute_confirmed_through()?;
                // The kernel decision (ledger write) and the readmodel publish of a closed minute
                // run here (2026-10-19 pre-build review: the on-the-hour delay suspects were
                // outside the timed calls).
                let started = std::time::Instant::now();
                let prepared = catchup::advance_and_prepare(driver, clock.as_ref())?;
                log_slow_owner_call("advance", started, clock.read_now(), receiver.len());
                let Some(command) = prepared else {
                    return Ok(false);
                };
                minute_plans_tx.send_if_modified(|current| {
                    let changed = *current != command;
                    if changed { *current = command; }
                    changed
                });
                Ok(matches!(command, ClosedMinutePollCommand::Range(_))
                    && before != driver.read_closed_minute_confirmed_through()?)
        }).await?;
        if *stop.borrow() || driver.read_stop_requested()? { break; }
        {
            let _native_step = maintenance.pressure.enter_step();
            if !tasks.is_draining_original_inputs() {
                let started = std::time::Instant::now();
                transports.submit_snapshots(driver.read_core_mut()?, now);
                log_slow_owner_call("submit_snapshots", started, clock.read_now(), receiver.len());
            }
        }
        maintenance.pressure.observe_backlog(receiver.len());
        let started = std::time::Instant::now();
        maintenance.poll(driver, clock.read_now());
        log_slow_owner_call("maintenance_poll", started, clock.read_now(), receiver.len());
    }
    Ok(()) }.await;
    maintenance.drain(driver).await;
    tasks.shutdown().await;
    outcome?;
    Ok(RecorderRunEnd {
        counters: driver.read_core()?.counters().clone(),
        census_states: driver.read_core()?.census().states(),
        dropped_ws: driver.read_core()?.dropped_ws_kinds().clone(),
    })
}
