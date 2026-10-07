//! Receive tasks of the public ingest: a WebSocket lane per route and REST pollers. They
//! only receive and forward; every decision about the data (census, sequencing, rollups) happens
//! in the single dequeue loop that owns the [`IngestInput`] receiver (ARCHITECTURE §4-1 "tokio는
//! live IO에만").
//!
//! - The WS lane reads its next subscription from a `watch` channel the dequeue loop updates
//!   (`sources::plan_ws_subscriptions`), reconnects with [`ReconnectBackoff`] and resets the backoff
//!   after a connection that delivered frames.
//! - A REST poller visits the core symbols in `symbol_rank` order at its cadence
//!   ([`next_poll_at`]); aggTrades keep a per-symbol `fromId` cursor from the last decoded id and
//!   fetch further pages while pages come back full (bounded by `agg_trades_max_pages`). HTTP 429 /
//!   418 pauses the poller for `Retry-After` or the fallback wait.
use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;

use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use crypto_domain::time::Tf;
use tokio::sync::{mpsc, watch};

use super::clock::WallClock;
use super::depth_fetch::SnapshotRequest;
use super::endpoint::{
    PublicRestRequest, PublicWsSubscription, RestEndpoint, WsRoute, WsStreamKind,
};
use super::error::LiveError;
use super::hyperliquid::{HlInfoClient, HlInfoType, decode_asset_ctxs};
use super::normalize::DecodedFrame;
use super::normalize::rest::decode_rest_body;
use super::policy::LivePolicy;
use super::transport::rest::{RestClient, RestReply};
use super::transport::ws::{WsConnector, WsDelivery, WsLaneEnd, read_ws_frames};
use super::transport::{ReconnectBackoff, to_std_duration};
mod closed_minutes;
mod trade_poll;
pub use closed_minutes::{
    ClosedMinutePlan, ClosedMinutePollCommand, MinuteAdmissionReceipt, MinuteBackfillProof,
};
mod minute_poll;
pub use crate::decision_tape::WorkerTermination;
pub use minute_poll::run_minute_rest_poller;
pub use trade_poll::{AggTradePageReceipt, AggTradePollReceipt};

struct PolledFrames {
    frames: Vec<DecodedFrame>,
    trade_poll: Option<AggTradePollReceipt>,
}

/// The thirteen receive tasks already owned by the recorder loop; no native cursor or authority.
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, serde::Serialize, serde::Deserialize,
)]
pub enum TransportWorker {
    Ws(WsRoute),
    Rest(RestEndpoint),
    Depth,
    Hyperliquid,
}

impl TransportWorker {
    pub const COUNT: usize = WsRoute::ALL.len() + RestEndpoint::PERIODIC.len() + 2;

    pub fn all() -> Vec<Self> {
        let mut workers = Vec::with_capacity(Self::COUNT);
        workers.extend(WsRoute::ALL.map(Self::Ws));
        workers.extend(RestEndpoint::PERIODIC.map(Self::Rest));
        workers.extend([Self::Depth, Self::Hyperliquid]);
        workers.sort_unstable();
        workers
    }

    pub fn is_valid(self) -> bool {
        match self {
            Self::Rest(endpoint) => RestEndpoint::PERIODIC.contains(&endpoint),
            _ => true,
        }
    }
}

/// Everything the receive tasks hand to the dequeue loop.
#[derive(Debug)]
pub enum IngestInput {
    /// JoinSet ownership authenticated by the existing loop, before its next decision cut.
    WorkerTerminated {
        worker: TransportWorker,
        cause: WorkerTermination,
        at: Ts,
    },
    WsConnecting {
        route: WsRoute,
        epoch: u64,
        at: Ts,
    },
    WsConnected {
        route: WsRoute,
        epoch: u64,
        pairs: BTreeSet<(Symbol, WsStreamKind)>,
        at: Ts,
    },
    WsFrame {
        route: WsRoute,
        epoch: u64,
        delivery: WsDelivery,
    },
    WsEnded {
        route: WsRoute,
        epoch: u64,
        end: WsLaneEnd,
        delivered: u64,
        at: Ts,
    },
    WsConnectFailed {
        route: WsRoute,
        epoch: u64,
        detail: String,
        at: Ts,
    },
    DepthSnapshot {
        request: SnapshotRequest,
        frame: DecodedFrame,
    },
    DepthSnapshotFailed {
        request: SnapshotRequest,
        detail: String,
        at: Ts,
        retry_at: Ts,
    },
    /// One successful poll: decoded frames (possibly none, e.g. no new trade).
    RestPolled {
        endpoint: RestEndpoint,
        symbol: Symbol,
        frames: Vec<DecodedFrame>,
        trade_poll: Option<AggTradePollReceipt>,
        at: Ts,
    },
    RestFailed {
        endpoint: RestEndpoint,
        symbol: Symbol,
        detail: String,
        at: Ts,
    },
    /// One Hyperliquid info poll (frames of every listed core coin).
    HlPolled {
        kind: HlInfoType,
        frames: Vec<DecodedFrame>,
        at: Ts,
    },
    HlFailed {
        kind: HlInfoType,
        detail: String,
        at: Ts,
    },
}

/// Next poll instant of `endpoint` after `now`: 1m endpoints poll at the next 1m boundary plus
/// the offset (the just-closed bar), the others at `now + cadence`.
pub fn next_poll_at(policy: &LivePolicy, endpoint: RestEndpoint, now: Ts) -> Result<Ts, LiveError> {
    match endpoint {
        RestEndpoint::Klines1m | RestEndpoint::MarkPriceKlines1m => {
            let boundary = Tf::M1.bar_open(now)?.checked_add(Dur::MINUTE)?;
            Ok(boundary.checked_add(policy.rest_poll.one_minute_offset)?)
        }
        other if other.is_five_minute() || other == RestEndpoint::FundingRate => {
            let offset = policy.rest_poll.five_minute_offset;
            let boundary = Tf::M5.bar_open(now.checked_sub(offset)?)?;
            Ok(boundary
                .checked_add(Dur(5 * Dur::MINUTE.0))?
                .checked_add(offset)?)
        }
        other => {
            let cadence = policy.poll_every(other).ok_or_else(|| LiveError::Policy {
                detail: "depth snapshot is demand-only, not a polling endpoint".to_string(),
            })?;
            Ok(now.checked_add(cadence)?)
        }
    }
}

async fn sleep_until(clock: &dyn WallClock, at: Ts, stop: &mut watch::Receiver<bool>) -> bool {
    let wait = Dur(at.0.saturating_sub(clock.read_now().0).max(0));
    tokio::select! {
        () = tokio::time::sleep(to_std_duration(wait)) => true,
        _ = stop.changed() => false,
    }
}

/// WebSocket lane: connect, read until the lane ends, back off, repeat — until `stop` flips.
pub async fn run_ws_lane(
    connector: WsConnector,
    policy: LivePolicy,
    mut subscription: watch::Receiver<Option<PublicWsSubscription>>,
    sender: mpsc::Sender<IngestInput>,
    clock: Arc<dyn WallClock>,
    mut stop: watch::Receiver<bool>,
    initial_epoch: u64,
) {
    let mut backoff = ReconnectBackoff::new(&policy.transport);
    let mut epoch = initial_epoch;
    while !*stop.borrow() {
        let current = subscription.borrow_and_update().clone();
        let Some(plan) = current else {
            tokio::select! {
                changed = subscription.changed() => {
                    if changed.is_err() {
                        return;
                    }
                    continue;
                }
                _ = stop.changed() => return,
            }
        };
        let Some(next_epoch) = epoch.checked_add(1) else {
            return;
        };
        epoch = next_epoch;
        let route = plan.route();
        // The outer select cancels handshake, frame reads AND a saturated dequeue send.
        // Dropping the reader cancels its blocking bridge (transport::ws), closing this route.
        let connection = async {
            sender
                .send(IngestInput::WsConnecting {
                    route,
                    epoch,
                    at: clock.read_now(),
                })
                .await
                .ok()?;
            match connector.connect(&plan).await {
                Ok(io) => {
                    sender
                        .send(IngestInput::WsConnected {
                            route,
                            epoch,
                            pairs: plan.pairs().clone(),
                            at: clock.read_now(),
                        })
                        .await
                        .ok()?;
                    let (end, delivered) =
                        forward_connection(io, &policy, &sender, &clock, route, epoch).await?;
                    Some(IngestInput::WsEnded {
                        route,
                        epoch,
                        end,
                        delivered,
                        at: clock.read_now(),
                    })
                }
                Err(error) => Some(IngestInput::WsConnectFailed {
                    route,
                    epoch,
                    detail: error.to_string(),
                    at: clock.read_now(),
                }),
            }
        };
        let input = tokio::select! {
            biased;
            _ = stop.changed() => return,
            changed = subscription.changed() => {
                if !send_subscription_ended(&sender, route, epoch, &clock, &mut stop).await
                    || changed.is_err() { return; }
                continue;
            }
            input = connection => match input {
                Some(input) => input,
                None => return,
            },
        };
        if matches!(&input, IngestInput::WsEnded { delivered, .. } if *delivered > 0) {
            backoff.reset();
        }
        tokio::select! {
            biased;
            _ = stop.changed() => return,
            changed = subscription.changed() => {
                if !send_subscription_ended(&sender, route, epoch, &clock, &mut stop).await
                    || changed.is_err() { return; }
                continue;
            }
            sent = sender.send(input) => if sent.is_err() { return; },
        }
        let resume = clock.read_now().0.saturating_add(backoff.next_delay().0);
        tokio::select! {
            changed = subscription.changed() => {
                if !send_subscription_ended(&sender, route, epoch, &clock, &mut stop).await
                    || changed.is_err() { return; }
            },
            resumed = sleep_until(clock.as_ref(), Ts(resume), &mut stop) => {
                if !resumed { return; }
            }
        }
    }
}

/// Invalidate the removed/replaced route before waiting for its next subscription or backoff.
/// Repeated watch updates cannot cancel this bounded send; shutdown still can.
async fn send_subscription_ended(
    sender: &mpsc::Sender<IngestInput>,
    route: WsRoute,
    epoch: u64,
    clock: &Arc<dyn WallClock>,
    stop: &mut watch::Receiver<bool>,
) -> bool {
    if *stop.borrow() {
        return false;
    }
    let input = IngestInput::WsEnded {
        route,
        epoch,
        end: WsLaneEnd::ReceiverGone,
        delivered: 0,
        at: clock.read_now(),
    };
    tokio::select! {
        biased;
        _ = stop.changed() => false,
        sent = sender.send(input) => sent.is_ok(),
    }
}

/// Forwards one connection's frames until it ends; the caller's select owns stop/resubscription.
/// `None` means the dequeue side is gone. Dropping this future closes its frame receiver.
async fn forward_connection(
    io: reqwest::Upgraded,
    policy: &LivePolicy,
    sender: &mpsc::Sender<IngestInput>,
    clock: &Arc<dyn WallClock>,
    route: WsRoute,
    epoch: u64,
) -> Option<(WsLaneEnd, u64)> {
    let idle = to_std_duration(policy.transport.ws_idle_timeout);
    let (frames_tx, mut frames_rx) = mpsc::channel(policy.transport.channel_capacity);
    let reader = read_ws_frames(io, idle, frames_tx, Arc::clone(clock));
    tokio::pin!(reader);
    let result = loop {
        tokio::select! {
            result = &mut reader => break result,
            Some(delivery) = frames_rx.recv() => {
                sender.send(IngestInput::WsFrame { route, epoch, delivery }).await.ok()?;
            }
        }
    };
    while let Ok(delivery) = frames_rx.try_recv() {
        sender
            .send(IngestInput::WsFrame {
                route,
                epoch,
                delivery,
            })
            .await
            .ok()?;
    }
    Some(result)
}

/// REST poller of one endpoint over the core symbols — until `stop` flips.
pub async fn run_rest_poller(
    client: RestClient,
    endpoint: RestEndpoint,
    policy: LivePolicy,
    sender: mpsc::Sender<IngestInput>,
    clock: Arc<dyn WallClock>,
    mut stop: watch::Receiver<bool>,
    initial_cursors: BTreeMap<Symbol, u64>,
) {
    let mut cursors = initial_cursors;
    while !*stop.borrow() {
        let mut pause: Option<Dur> = None;
        for symbol in CORE_SYMBOLS {
            let outcome = poll_symbol(
                &client,
                endpoint,
                symbol,
                &policy,
                &mut cursors,
                clock.as_ref(),
            )
            .await;
            let at = clock.read_now();
            let input = match outcome {
                Ok(polled) => IngestInput::RestPolled {
                    endpoint,
                    symbol,
                    frames: polled.frames,
                    trade_poll: polled.trade_poll,
                    at,
                },
                Err(error) => {
                    pause = compute_rate_limit_pause(&error, &policy);
                    IngestInput::RestFailed {
                        endpoint,
                        symbol,
                        detail: error.to_string(),
                        at,
                    }
                }
            };
            if sender.send(input).await.is_err() {
                return;
            }
            if pause.is_some() {
                break;
            }
        }
        let now = clock.read_now();
        let next = match pause {
            Some(wait) => Ok(Ts(now.0.saturating_add(wait.0))),
            None => next_poll_at(&policy, endpoint, now),
        };
        let Ok(next) = next else { return };
        if !sleep_until(clock.as_ref(), next, &mut stop).await {
            return;
        }
    }
}

/// Wait after a rate-limit answer: `Retry-After` seconds capped at `rate_limit_max_wait`, else the
/// fallback wait; `None` for any other error.
pub fn compute_rate_limit_pause(error: &LiveError, policy: &LivePolicy) -> Option<Dur> {
    let LiveError::RateLimited { retry_after_s, .. } = error else {
        return None;
    };
    let t = &policy.transport;
    Some(retry_after_s.map_or(t.rate_limit_fallback_wait, |seconds| {
        let seconds = i64::try_from(seconds).unwrap_or(i64::MAX);
        Dur(seconds.saturating_mul(Dur::SECOND.0)).min(t.rate_limit_max_wait)
    }))
}

async fn poll_symbol(
    client: &RestClient,
    endpoint: RestEndpoint,
    symbol: Symbol,
    policy: &LivePolicy,
    cursors: &mut BTreeMap<Symbol, u64>,
    clock: &dyn WallClock,
) -> Result<PolledFrames, LiveError> {
    poll_symbol_with_fetch(endpoint, symbol, policy, cursors, |request| async move {
        client.fetch(&request, clock).await
    })
    .await
}

/// Only publish a cursor for the complete returned frame batch. A later page error or
/// cancellation discards that batch, so its tentative cursor must be discarded too.
async fn poll_symbol_with_fetch<F, Fut>(
    endpoint: RestEndpoint,
    symbol: Symbol,
    policy: &LivePolicy,
    cursors: &mut BTreeMap<Symbol, u64>,
    mut fetch: F,
) -> Result<PolledFrames, LiveError>
where
    F: FnMut(PublicRestRequest) -> Fut,
    Fut: std::future::Future<Output = Result<RestReply, LiveError>>,
{
    let r = &policy.rest_poll;
    let pages = if endpoint == RestEndpoint::AggTrades {
        r.agg_trades_max_pages
    } else {
        1
    };
    let mut frames = Vec::new();
    let mut receipts = Vec::new();
    let mut pending_cursor = cursors.get(&symbol).copied();
    for _ in 0..pages {
        let request = match endpoint {
            RestEndpoint::Klines1m => PublicRestRequest::klines_1m(symbol, r.one_minute_limit)?,
            RestEndpoint::MarkPriceKlines1m => {
                PublicRestRequest::mark_price_klines_1m(symbol, r.one_minute_limit)?
            }
            RestEndpoint::PremiumIndex => PublicRestRequest::premium_index(symbol),
            RestEndpoint::OpenInterest => PublicRestRequest::open_interest(symbol),
            RestEndpoint::OpenInterestHist5m
            | RestEndpoint::GlobalLongShortAccountRatio5m
            | RestEndpoint::TopLongShortPositionRatio5m => {
                PublicRestRequest::futures_data_5m(endpoint, symbol, r.five_minute_limit)?
            }
            RestEndpoint::FundingRate => {
                PublicRestRequest::funding_rate(symbol, r.funding_rate_limit)?
            }
            RestEndpoint::AggTrades => {
                let from_id = pending_cursor
                    .map(|id| {
                        id.checked_add(1)
                            .ok_or_else(|| LiveError::frame("aggregate trade cursor exhausted"))
                    })
                    .transpose()?;
                PublicRestRequest::agg_trades(symbol, from_id, r.agg_trades_limit)?
            }
            RestEndpoint::DepthSnapshot => {
                return Err(LiveError::Policy {
                    detail: "depth snapshot requires a synchronization request".to_string(),
                });
            }
        };
        let reply = fetch(request.clone()).await?;
        let page = decode_rest_body(&request, &reply.body, reply.received_at)?;
        if endpoint == RestEndpoint::AggTrades {
            let from_id = pending_cursor
                .map(|id| {
                    id.checked_add(1)
                        .ok_or_else(|| LiveError::frame("aggregate trade cursor exhausted"))
                })
                .transpose()?;
            if page.len() > usize::from(r.agg_trades_limit)
                || (!page.is_empty()
                    && from_id.is_some()
                    && page.first().and_then(|f| f.venue_seq) != from_id)
                || reply.requested_at > reply.received_at
                || receipts
                    .last()
                    .is_some_and(|previous: &AggTradePageReceipt| {
                        reply.requested_at < previous.received_at
                    })
                || page.last().and_then(|f| f.venue_seq) == Some(u64::MAX)
            {
                return Err(LiveError::frame("invalid aggregate trade page receipt"));
            }
            receipts.push(AggTradePageReceipt {
                from_id,
                first_id: page.first().and_then(|f| f.venue_seq),
                last_id: page.last().and_then(|f| f.venue_seq),
                row_count: page.len(),
                requested_at: reply.requested_at,
                received_at: reply.received_at,
            });
        } else if reply.requested_at > reply.received_at {
            return Err(LiveError::frame("REST reply clock moved backwards"));
        }
        let full = page.len() >= usize::from(r.agg_trades_limit);
        if let Some(last) = page.last().and_then(|frame| frame.venue_seq) {
            pending_cursor = Some(last);
        }
        frames.extend(page);
        if endpoint != RestEndpoint::AggTrades || !full {
            break;
        }
    }
    let trade_poll = if endpoint == RestEndpoint::AggTrades {
        let receipt = AggTradePollReceipt {
            limit: r.agg_trades_limit,
            pages: receipts,
        };
        let at = receipt
            .pages
            .last()
            .ok_or_else(|| LiveError::frame("empty trade poll"))?
            .received_at;
        receipt.validate(&frames, symbol, at, policy)?;
        Some(receipt)
    } else {
        None
    };
    if let Some(last) = pending_cursor {
        cursors.insert(symbol, last);
    }
    Ok(PolledFrames { frames, trade_poll })
}

#[cfg(test)]
#[path = "ingest/pagination_tests.rs"]
mod pagination_tests;

/// Wait after a Hyperliquid rate-limit answer (the Binance rule of [`compute_rate_limit_pause`]).
fn compute_hl_pause(error: &LiveError, policy: &LivePolicy) -> Option<Dur> {
    let LiveError::VenueRateLimited { retry_after_s, .. } = error else {
        return None;
    };
    let t = &policy.transport;
    Some(retry_after_s.map_or(t.rate_limit_fallback_wait, |seconds| {
        let seconds = i64::try_from(seconds).unwrap_or(i64::MAX);
        Dur(seconds.saturating_mul(Dur::SECOND.0)).min(t.rate_limit_max_wait)
    }))
}

/// Hyperliquid info poller (read-only `metaAndAssetCtxs`, `super::hyperliquid`) — until `stop`
/// flips. HTTP 429 pauses it for `Retry-After` or the fallback wait.
pub async fn run_hl_poller(
    client: HlInfoClient,
    policy: LivePolicy,
    sender: mpsc::Sender<IngestInput>,
    clock: Arc<dyn WallClock>,
    mut stop: watch::Receiver<bool>,
) {
    let kind = HlInfoType::MetaAndAssetCtxs;
    while !*stop.borrow() {
        let outcome = match client.fetch(kind, clock.as_ref()).await {
            Ok(reply) => decode_asset_ctxs(&reply.body, reply.received_at),
            Err(error) => Err(error),
        };
        let at = clock.read_now();
        let (input, pause) = match outcome {
            Ok(frames) => (IngestInput::HlPolled { kind, frames, at }, None),
            Err(error) => {
                let pause = compute_hl_pause(&error, &policy);
                let detail = error.to_string();
                (IngestInput::HlFailed { kind, detail, at }, pause)
            }
        };
        if sender.send(input).await.is_err() {
            return;
        }
        let wait = pause.unwrap_or(policy.rest_poll.hyperliquid_every);
        let next = Ts(clock.read_now().0.saturating_add(wait.0));
        if !sleep_until(clock.as_ref(), next, &mut stop).await {
            return;
        }
    }
}
