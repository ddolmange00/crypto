//! Demand-only public depth snapshots. A single worker shares venue cooldown across symbols;
//! the dequeue owner decides retries and refuses completions from obsolete connection epochs.
use std::sync::Arc;

use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use tokio::sync::{mpsc, watch};

use super::clock::WallClock;
use super::endpoint::{DEPTH_SNAPSHOT_MAX_LIMIT, PublicRestRequest};
use super::error::LiveError;
use super::ingest::{IngestInput, compute_rate_limit_pause};
use super::normalize::DecodedFrame;
use super::normalize::rest::decode_rest_body;
use super::policy::LivePolicy;
use super::transport::rest::RestClient;
use super::transport::to_std_duration;

/// One synchronization attempt, tied to a symbol's current WebSocket epoch and request identity.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SnapshotRequest {
    pub symbol: Symbol,
    pub epoch: u64,
    pub request_id: u64,
}

/// Receives from the bounded request channel. Shutdown cancels request wait, HTTP fetch,
/// cooldown and a saturated result send; the worker never schedules its own retries.
pub async fn run_depth_snapshots(
    client: RestClient,
    policy: LivePolicy,
    mut requests: mpsc::Receiver<SnapshotRequest>,
    sender: mpsc::Sender<IngestInput>,
    clock: Arc<dyn WallClock>,
    mut stop: watch::Receiver<bool>,
) {
    let mut cooldown_until = None;
    while !*stop.borrow() {
        let request = tokio::select! {
            biased;
            _ = stop.changed() => return,
            request = requests.recv() => match request {
                Some(request) => request,
                None => return,
            },
        };
        if let Some(at) = cooldown_until.take()
            && !wait_for_cooldown(clock.as_ref(), at, &mut stop).await
        {
            return;
        }
        if *stop.borrow() {
            return;
        }
        let outcome = tokio::select! {
            biased;
            _ = stop.changed() => return,
            outcome = fetch_snapshot(&client, request.symbol, clock.as_ref()) => outcome,
        };
        let input = match outcome {
            Ok(frame) => IngestInput::DepthSnapshot { request, frame },
            Err(error) => {
                let pause = compute_rate_limit_pause(&error, &policy);
                let wait = pause.unwrap_or(policy.transport.rest_timeout);
                let at = clock.read_now();
                let retry_at = Ts(at.0.saturating_add(wait.0));
                if pause.is_some() {
                    cooldown_until = Some(retry_at);
                }
                IngestInput::DepthSnapshotFailed {
                    request,
                    detail: error.to_string(),
                    at,
                    retry_at,
                }
            }
        };
        tokio::select! {
            biased;
            _ = stop.changed() => return,
            sent = sender.send(input) => if sent.is_err() { return; },
        }
    }
}

async fn fetch_snapshot(
    client: &RestClient,
    symbol: Symbol,
    clock: &dyn WallClock,
) -> Result<DecodedFrame, LiveError> {
    let request = PublicRestRequest::depth_snapshot(symbol, DEPTH_SNAPSHOT_MAX_LIMIT)?;
    let reply = client.fetch(&request, clock).await?;
    let mut frames = decode_rest_body(&request, &reply.body, reply.received_at)?;
    if frames.len() != 1 {
        return Err(LiveError::frame(
            "depth snapshot must decode into exactly one frame",
        ));
    }
    frames
        .pop()
        .ok_or_else(|| LiveError::frame("depth snapshot decoded no frame"))
}

async fn wait_for_cooldown(
    clock: &dyn WallClock,
    until: Ts,
    stop: &mut watch::Receiver<bool>,
) -> bool {
    if *stop.borrow() {
        return false;
    }
    let wait = crypto_domain::num::Dur(until.0.saturating_sub(clock.read_now().0).max(0));
    tokio::select! {
        biased;
        _ = stop.changed() => false,
        () = tokio::time::sleep(to_std_duration(wait)) => true,
    }
}
