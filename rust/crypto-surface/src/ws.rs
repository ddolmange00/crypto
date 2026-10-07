//! Bounded subscriptions. A missing base always asks for a fresh snapshot.
use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;
use std::time::Duration;

use axum::extract::State;
use axum::extract::ws::{Message, WebSocket, WebSocketUpgrade};
use axum::response::Response;
use serde::Deserialize;
use serde_json::{Value, json};

use crate::readmodel_reader::{AXES, ReadmodelSnapshot};
use crate::routes::SurfaceState;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Subscription {
    sub: Vec<String>,
    #[serde(default)]
    generations: BTreeMap<String, u64>,
}

pub async fn subscribe(ws: WebSocketUpgrade, State(state): State<SurfaceState>) -> Response {
    ws.max_message_size(4096)
        .max_frame_size(4096)
        .on_upgrade(move |socket| stream(socket, state))
}

async fn stream(mut socket: WebSocket, state: SurfaceState) {
    let mut axes = BTreeSet::new();
    let mut snapshots: BTreeMap<String, Arc<ReadmodelSnapshot>> = BTreeMap::new();
    let mut generations = BTreeMap::new();
    let mut unavailable = BTreeSet::new();
    // Plan §6 transport budgets; unverified initial pending the operating acceptance window.
    let mut refresh = tokio::time::interval(Duration::from_millis(250));
    refresh.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
    let mut heartbeat = tokio::time::interval(Duration::from_secs(15));
    loop {
        tokio::select! {
            received = socket.recv() => match received {
                Some(Ok(Message::Text(text))) => {
                    let Ok(subscription) = serde_json::from_str::<Subscription>(&text) else {
                        if !send(&mut socket, json!({"type": "error", "reason_codes": ["SUBSCRIPTION_INVALID"]})).await { break; }
                        continue;
                    };
                    if subscription.sub.len() > AXES.len() || subscription.sub.iter().any(|axis| !AXES.contains(&axis.as_str())) {
                        if !send(&mut socket, json!({"type": "error", "reason_codes": ["AXIS_UNSUPPORTED"]})).await { break; }
                        continue;
                    }
                    axes = subscription.sub.into_iter().collect();
                    generations = subscription.generations;
                    snapshots.clear();
                    unavailable.clear();
                }
                Some(Ok(Message::Ping(bytes))) => { if !matches!(tokio::time::timeout(Duration::from_secs(5), socket.send(Message::Pong(bytes))).await, Ok(Ok(()))) { break; } }
                Some(Ok(Message::Pong(_))) => {}
                Some(Ok(Message::Close(_))) | None | Some(Err(_)) => break,
                _ => { if !send(&mut socket, json!({"type": "error", "reason_codes": ["MESSAGE_REFUSED"]})).await { break; } }
            },
            _ = heartbeat.tick() => { if !send(&mut socket, json!({"type": "heartbeat"})).await { break; } },
            _ = refresh.tick(), if !axes.is_empty() => {
                let reader = state.reader.clone();
                let selected = axes.clone();
                let Ok(current) = tokio::task::spawn_blocking(move || selected.into_iter().map(|axis| {
                    let result = reader.load(&axis); (axis, result)
                }).collect::<Vec<_>>()).await else { break; };
                for (axis, result) in current {
                    let next = match result {
                        Ok(next) => { unavailable.remove(&axis); next },
                        Err(error) => { if unavailable.insert(axis.clone()) && !send(&mut socket, json!({"axis": axis, "type": "unavailable", "reason_codes": [error.code]})).await { return; } continue; },
                    };
                    let base = generations.get(&axis).copied();
                    if base == Some(next.generation) {
                        snapshots.insert(axis, next);
                        continue;
                    }
                    let message = match snapshots.get(&axis) {
                        Some(previous) if Some(previous.generation) == base && next.generation > previous.generation => build_delta(previous, &next),
                        _ => json!({"axis": axis, "gen": next.generation, "replace": true, "as_of": next.as_of}),
                    };
                    if !send(&mut socket, message).await { return; }
                    generations.insert(axis.clone(), next.generation);
                    snapshots.insert(axis, next);
                }
            }
        }
    }
}

async fn send(socket: &mut WebSocket, message: Value) -> bool {
    match tokio::time::timeout(
        Duration::from_secs(5),
        socket.send(Message::Text(message.to_string().into())),
    )
    .await
    {
        Ok(result) => result.is_ok(),
        Err(_) => false,
    }
}

pub fn build_delta(previous: &ReadmodelSnapshot, next: &ReadmodelSnapshot) -> Value {
    let index = |snapshot: &ReadmodelSnapshot| {
        snapshot
            .rows
            .iter()
            .filter_map(|row| {
                row.get("key")
                    .and_then(Value::as_str)
                    .map(|key| (key.to_owned(), row.clone()))
            })
            .collect::<BTreeMap<_, _>>()
    };
    let old = index(previous);
    let new = index(next);
    let mut ops = Vec::new();
    for (key, value) in &new {
        if old.get(key) != Some(value) {
            ops.push(json!({"op": "upsert", "key": key, "value": value}));
        }
    }
    for key in old.keys() {
        if !new.contains_key(key) {
            ops.push(json!({"op": "remove", "key": key}));
        }
    }
    if ops.len() > 1000 || previous.schema != next.schema {
        return json!({"axis": next.axis, "gen": next.generation, "replace": true, "as_of": next.as_of});
    }
    json!({"axis": next.axis, "schema": next.schema, "gen": next.generation, "base_gen": previous.generation,
        "as_of": next.as_of, "state": next.state, "reason_codes": next.reason_codes,
        "policy_fingerprint": next.policy_fingerprint, "ledger_ref": next.ledger_ref,
        "readmodel_path": next.readmodel_path, "ops": ops})
}
