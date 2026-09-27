//! The recorder process loop: spawns the WS lane, one REST poller per endpoint and the read-only
//! Hyperliquid info poller (PLAN I38-b), owns the
//! [`IngestInput`] receiver and a [`RecorderCore`], and evaluates the census every
//! `census.evaluate_every`. The caller is [`super::start::execute_record_run`]
//! (`crypto-runtime record --run`, whose start needs 대표님 approval, OWN-L); it passes the sink
//! (production: [`super::sink::StoreRollupSink`] behind the watermark gate, closed with
//! `StoreRollupSink::close` after this returns).
//! It must run on a multi-thread tokio runtime (the WS lane holds one blocking thread).
use std::collections::BTreeSet;
use std::sync::Arc;

use crypto_domain::capability::CapabilityState;
use tokio::sync::{mpsc, watch};

use crate::live::census::CensusKey;
use crate::live::clock::WallClock;
use crate::live::endpoint::{RestEndpoint, WsStreamKind};
use crate::live::error::LiveError;
use crate::live::hyperliquid::HlInfoClient;
use crate::live::ingest::{IngestInput, run_hl_poller, run_rest_poller, run_ws_lane};
use crate::live::policy::LivePolicy;
use crate::live::transport::rest::RestClient;
use crate::live::transport::to_std_duration;
use crate::live::transport::ws::WsConnector;

use super::RecorderPolicy;
use super::core::{RecorderCore, RecorderCounters, RollupSink};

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
pub async fn execute_recorder(
    live: LivePolicy,
    policy: RecorderPolicy,
    sink: &mut dyn RollupSink,
    clock: Arc<dyn WallClock>,
    mut stop: watch::Receiver<bool>,
) -> Result<RecorderRunEnd, LiveError> {
    live.validate()?;
    let rest = RestClient::build(&live.transport)?;
    let hyperliquid = HlInfoClient::build(&live.transport)?;
    let connector = WsConnector::build(&live.transport)?;
    let mut core = RecorderCore::new(live.clone(), policy, clock.read_now());
    let first = core.evaluate(clock.read_now(), sink)?;
    let (subscription_tx, subscription_rx) = watch::channel(first.subscription);
    let (sender, mut receiver) = mpsc::channel::<IngestInput>(live.transport.channel_capacity);
    let mut tasks = tokio::task::JoinSet::new();
    tasks.spawn(run_ws_lane(
        connector,
        live.clone(),
        subscription_rx,
        sender.clone(),
        Arc::clone(&clock),
        stop.clone(),
    ));
    for endpoint in RestEndpoint::ALL {
        tasks.spawn(run_rest_poller(
            rest.clone(),
            endpoint,
            live.clone(),
            sender.clone(),
            Arc::clone(&clock),
            stop.clone(),
        ));
    }
    tasks.spawn(run_hl_poller(
        hyperliquid,
        live.clone(),
        sender.clone(),
        Arc::clone(&clock),
        stop.clone(),
    ));
    drop(sender);
    let mut tick = tokio::time::interval(to_std_duration(live.census.evaluate_every));
    loop {
        tokio::select! {
            input = receiver.recv() => match input {
                Some(input) => { core.apply_input(input, sink)?; }
                None => break,
            },
            _ = tick.tick() => {
                let result = core.evaluate(clock.read_now(), sink)?;
                subscription_tx.send_if_modified(|current| {
                    let changed = *current != result.subscription;
                    if changed {
                        current.clone_from(&result.subscription);
                    }
                    changed
                });
            }
            _ = stop.changed() => break,
        }
    }
    tasks.shutdown().await;
    Ok(RecorderRunEnd {
        counters: core.counters().clone(),
        census_states: core.census().states(),
        dropped_ws: core.dropped_ws_kinds().clone(),
    })
}
