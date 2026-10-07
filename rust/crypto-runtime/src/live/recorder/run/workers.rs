//! Join ownership and bounded restart state for the existing thirteen receive workers.
//! Runtime task IDs and queue fences never become native authority or durable cursors.
#[cfg(test)]
mod tests;
use super::*;
use crate::live::depth_fetch::SnapshotRequest;
use crate::live::endpoint::PublicWsSubscription;
use crate::live::ingest::{TransportWorker, WorkerTermination};
use crate::live::recorder::core::{RecorderTick, WorkerHealthState};
use crate::live::transport::ReconnectBackoff;
use crypto_domain::num::Ts;
use std::future::Future;
use tokio::task::{Id, JoinError, JoinSet};

struct Restart {
    backoff: ReconnectBackoff,
    retry_at: Option<Ts>,
}

struct Completion {
    worker: TransportWorker,
    cause: WorkerTermination,
    at: Ts,
    remaining: usize,
}

/// One original JoinSet; no extra task, timer, connection or scheduling loop.
pub(super) struct WorkerTasks {
    tasks: JoinSet<()>,
    owners: BTreeMap<Id, TransportWorker>,
    restarts: BTreeMap<TransportWorker, Restart>,
    pending: Vec<Completion>,
    channel_capacity: usize,
}

impl WorkerTasks {
    pub(super) fn new(policy: &LivePolicy) -> Self {
        Self {
            tasks: JoinSet::new(),
            owners: BTreeMap::new(),
            restarts: TransportWorker::all()
                .into_iter()
                .map(|worker| {
                    (
                        worker,
                        Restart {
                            backoff: ReconnectBackoff::new(&policy.transport),
                            retry_at: None,
                        },
                    )
                })
                .collect(),
            pending: Vec::with_capacity(TransportWorker::COUNT),
            channel_capacity: policy.transport.channel_capacity,
        }
    }

    pub(super) fn spawn<F>(&mut self, worker: TransportWorker, future: F) -> Result<(), LiveError>
    where
        F: Future<Output = ()> + Send + 'static,
    {
        if !worker.is_valid()
            || self.owners.values().any(|w| *w == worker)
            || !self.restarts.contains_key(&worker)
        {
            return Err(LiveError::frame(
                "duplicate or unknown receive worker owner",
            ));
        }
        let id = self.tasks.spawn(future).id();
        self.owners.insert(id, worker);
        if let Some(state) = self.restarts.get_mut(&worker) {
            state.retry_at = None;
        }
        Ok(())
    }

    pub(super) fn is_empty(&self) -> bool {
        self.tasks.is_empty()
    }

    pub(super) async fn join_next(&mut self) -> Option<Result<(Id, ()), JoinError>> {
        self.tasks.join_next_with_id().await
    }

    pub(super) fn try_join_next(&mut self) -> Option<Result<(Id, ()), JoinError>> {
        self.tasks.try_join_next_with_id()
    }

    pub(super) fn record_join(
        &mut self,
        result: Result<(Id, ()), JoinError>,
        at: Ts,
        queued: usize,
    ) -> Result<(), LiveError> {
        let (id, cause) = match result {
            Ok((id, ())) => (id, WorkerTermination::UnexpectedReturn),
            Err(error) => {
                let cause = if error.is_panic() {
                    WorkerTermination::Panicked
                } else {
                    WorkerTermination::UnexpectedCanceled
                };
                (error.id(), cause)
            }
        };
        let worker = self
            .owners
            .remove(&id)
            .ok_or_else(|| LiveError::frame("unowned worker completion"))?;
        if queued > self.channel_capacity
            || self.pending.iter().any(|c| c.worker == worker)
            || self.pending.len() >= TransportWorker::COUNT
        {
            return Err(LiveError::frame(
                "worker completion queue fence exceeds original bound",
            ));
        }
        let restart = self
            .restarts
            .get_mut(&worker)
            .ok_or_else(|| LiveError::frame("worker restart owner absent"))?;
        restart.retry_at = Some(at.checked_add(restart.backoff.next_delay())?);
        self.pending.push(Completion {
            worker,
            cause,
            at,
            remaining: queued,
        });
        Ok(())
    }

    pub(super) fn received_original_input(&mut self) {
        for completion in &mut self.pending {
            completion.remaining = completion.remaining.saturating_sub(1);
        }
    }

    pub(super) fn take_completed_inputs(&mut self) -> Vec<IngestInput> {
        let mut inputs = Vec::with_capacity(self.pending.len());
        self.pending.retain(|completion| {
            if completion.remaining != 0 {
                return true;
            }
            inputs.push(IngestInput::WorkerTerminated {
                worker: completion.worker,
                cause: completion.cause,
                at: completion.at,
            });
            false
        });
        inputs
    }

    pub(super) fn is_draining_original_inputs(&self) -> bool {
        !self.pending.is_empty()
    }

    pub(super) fn read_due(&mut self, core: &RecorderCore, now: Ts) -> Vec<TransportWorker> {
        // The same actual source recovery proves that subsequent exception backoff may reset.
        if let Some(book) = core.read_worker_health() {
            for row in &book.rows {
                if row.state == WorkerHealthState::Ready
                    && let Some(state) = self.restarts.get_mut(&row.worker)
                {
                    state.backoff.reset();
                }
            }
        }
        self.restarts
            .iter()
            .filter_map(|(&worker, state)| {
                (state.retry_at.is_some_and(|at| at <= now)
                    && !self.pending.iter().any(|c| c.worker == worker)
                    && !self.owners.values().any(|w| *w == worker))
                .then_some(worker)
            })
            .collect()
    }

    pub(super) async fn shutdown(&mut self) {
        self.tasks.shutdown().await;
    }
}

/// Original clients/watches only. Restart allocates the same worker, never a second owner.
pub(super) struct WorkerTransports {
    rest: RestClient,
    hyperliquid: HlInfoClient,
    connector: WsConnector,
    live: LivePolicy,
    sender: mpsc::Sender<IngestInput>,
    clock: Arc<dyn WallClock>,
    stop: watch::Receiver<bool>,
    minute_plans: watch::Receiver<ClosedMinutePollCommand>,
    pub(super) subscriptions: BTreeMap<WsRoute, watch::Sender<Option<PublicWsSubscription>>>,
    snapshots: Option<mpsc::Sender<SnapshotRequest>>,
}

impl WorkerTransports {
    #[allow(clippy::too_many_arguments)] // Explicit existing IO owners, no hidden configuration.
    pub(super) fn new(
        rest: RestClient,
        hyperliquid: HlInfoClient,
        connector: WsConnector,
        live: LivePolicy,
        sender: mpsc::Sender<IngestInput>,
        clock: Arc<dyn WallClock>,
        stop: watch::Receiver<bool>,
        minute_plans: watch::Receiver<ClosedMinutePollCommand>,
        first: &RecorderTick,
    ) -> Self {
        let subscriptions = WsRoute::ALL
            .into_iter()
            .map(|route| {
                let initial = first
                    .subscriptions
                    .iter()
                    .find(|s| s.route() == route)
                    .cloned();
                let (sender, _) = watch::channel(initial);
                (route, sender)
            })
            .collect();
        Self {
            rest,
            hyperliquid,
            connector,
            live,
            sender,
            clock,
            stop,
            minute_plans,
            subscriptions,
            snapshots: None,
        }
    }

    pub(super) fn spawn(
        &mut self,
        worker: TransportWorker,
        tasks: &mut WorkerTasks,
        core: &RecorderCore,
        initial_epochs: Option<&BTreeMap<WsRoute, u64>>,
    ) -> Result<(), LiveError> {
        match worker {
            TransportWorker::Ws(route) => {
                let subscription = self
                    .subscriptions
                    .get(&route)
                    .ok_or_else(|| LiveError::frame("worker subscription owner absent"))?
                    .subscribe();
                let mut epoch = match initial_epochs {
                    Some(epochs) => *epochs
                        .get(&route)
                        .ok_or_else(|| LiveError::frame("initial route epoch absent"))?,
                    None => core.ws_epoch(route).unwrap_or(0),
                };
                if initial_epochs.is_none() && route == WsRoute::Public {
                    epoch = epoch.max(core.books().read_connection_floor());
                }
                epoch
                    .checked_add(1)
                    .ok_or_else(|| LiveError::frame("connection epoch exhausted"))?;
                tasks.spawn(
                    worker,
                    run_ws_lane(
                        self.connector.clone(),
                        self.live.clone(),
                        subscription,
                        self.sender.clone(),
                        Arc::clone(&self.clock),
                        self.stop.clone(),
                        epoch,
                    ),
                )
            }
            TransportWorker::Rest(endpoint) => {
                if matches!(
                    endpoint,
                    RestEndpoint::Klines1m | RestEndpoint::MarkPriceKlines1m
                ) {
                    tasks.spawn(
                        worker,
                        run_minute_rest_poller(
                            self.rest.clone(),
                            endpoint,
                            self.live.clone(),
                            self.sender.clone(),
                            Arc::clone(&self.clock),
                            self.stop.clone(),
                            self.minute_plans.clone(),
                        ),
                    )
                } else {
                    let cursors = if endpoint == RestEndpoint::AggTrades {
                        core.read_trade_cursors()
                    } else {
                        BTreeMap::new()
                    };
                    tasks.spawn(
                        worker,
                        run_rest_poller(
                            self.rest.clone(),
                            endpoint,
                            self.live.clone(),
                            self.sender.clone(),
                            Arc::clone(&self.clock),
                            self.stop.clone(),
                            cursors,
                        ),
                    )
                }
            }
            TransportWorker::Hyperliquid => tasks.spawn(
                worker,
                run_hl_poller(
                    self.hyperliquid.clone(),
                    self.live.clone(),
                    self.sender.clone(),
                    Arc::clone(&self.clock),
                    self.stop.clone(),
                ),
            ),
            TransportWorker::Depth => {
                let (sender, receiver) = mpsc::channel(crypto_domain::symbol::CORE_SYMBOLS.len());
                tasks.spawn(
                    worker,
                    crate::live::depth_fetch::run_depth_snapshots(
                        self.rest.clone(),
                        self.live.clone(),
                        receiver,
                        self.sender.clone(),
                        Arc::clone(&self.clock),
                        self.stop.clone(),
                    ),
                )?;
                self.snapshots = Some(sender);
                Ok(())
            }
        }
    }

    pub(super) fn update_subscriptions(&self, tick: &RecorderTick) {
        for (&route, sender) in &self.subscriptions {
            let next = tick
                .subscriptions
                .iter()
                .find(|s| s.route() == route)
                .cloned();
            sender.send_if_modified(|current| {
                let changed = *current != next;
                if changed {
                    current.clone_from(&next);
                }
                changed
            });
        }
    }

    pub(super) fn submit_snapshots(&self, core: &mut RecorderCore, now: Ts) {
        for request in core.pending_snapshots(now) {
            if self
                .snapshots
                .as_ref()
                .is_none_or(|sender| sender.try_send(request).is_err())
            {
                core.cancel_snapshot(request);
            }
        }
    }
}

pub(super) fn reap_ready<D: RecorderLoopDriver>(
    tasks: &mut WorkerTasks,
    driver: &mut D,
    clock: &dyn WallClock,
    queued: usize,
) -> Result<(), LiveError> {
    // Each of the thirteen original task handles can be reaped once; no unbounded drain.
    for _ in 0..TransportWorker::COUNT {
        let Some(result) = tasks.try_join_next() else {
            break;
        };
        tasks.record_join(result, clock.read_now(), queued)?;
    }
    for input in tasks.take_completed_inputs() {
        driver.apply_input(input)?;
    }
    Ok(())
}
