//! Breakout lane state survives the checkpoint form (session_20261026 §40 B단계 · 2026-10-28 배포 전 확인).
//!
//! The resident checkpoints `DecisionState` hourly as canonical JSON (ARCHITECTURE.md §5-6: i64 only,
//! floats refused). The lane's pure state (`SymbolBreakout`, `BtcT1`) stores prices as `Fx` (f64 bits
//! in an i64). This test runs the rule over a deterministic 1m path that arms, fills, adds and closes,
//! and every 997 minutes replaces the whole state with its canonical-JSON round trip: the events and
//! the final state must equal an uninterrupted run, and round trips must have happened with a
//! position open (the case that carries adds and the protective-line path).
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::collections::BTreeMap;

use crypto_campaign::breakout::{Bar1m, BreakoutEvent, BreakoutPolicy, BtcT1, Phase, SymbolBreakout};
use crypto_domain::canonical::encode_canonical;
use serde::Serialize;
use serde::de::DeserializeOwned;

const SYMS: [(&str, f64); 4] = [("BTC", 60_000.0), ("ETH", 3_000.0), ("SOL", 150.0), ("XRP", 0.6)];
const MIN: i64 = 60_000_000;
const DAY: i64 = 86_400_000_000;
/// 2026-01-01T00:00:00Z
const START: i64 = 1_767_225_600_000_000;
const DAYS: i64 = 200;

/// Deterministic 1m bars: regime drift switching every 3 days (up · flat · down · up), LCG noise.
fn path(seed: u64, p0: f64) -> Vec<Bar1m> {
    let mut s = seed;
    let mut u = move || {
        s = s.wrapping_mul(6_364_136_223_846_793_005).wrapping_add(1_442_695_040_888_963_407);
        ((s >> 11) as f64) / ((1_u64 << 53) as f64) - 0.5
    };
    let mut c = p0;
    let mut out = Vec::new();
    for i in 0..(DAYS * DAY / MIN) {
        let t = START + i * MIN;
        let drift = [4e-5, 0.0, -3e-5, 6e-5][((i * MIN / (3 * DAY)) % 4) as usize];
        let o = c;
        c = o * (1.0 + drift + 1.2e-3 * u());
        let h = o.max(c) * (1.0 + 4e-4 * u().abs());
        let l = o.min(c) * (1.0 - 4e-4 * u().abs());
        out.push(Bar1m { t, o, h, l, c });
    }
    out
}

fn roundtrip<T: Serialize + DeserializeOwned>(v: &T) -> T {
    let value = serde_json::to_value(v).unwrap();
    let bytes = encode_canonical(&value).expect("lane state must be canonical JSON (no floats)");
    serde_json::from_slice(&bytes).unwrap()
}

struct Run {
    events: Vec<BreakoutEvent>,
    lanes: BTreeMap<&'static str, SymbolBreakout>,
    btc: BtcT1,
    trips: usize,
    trips_open: usize,
}

fn run(rows: &BTreeMap<&'static str, Vec<Bar1m>>, policy: &BreakoutPolicy, every: Option<usize>) -> Run {
    let mut btc = BtcT1::default();
    let mut lanes: BTreeMap<&'static str, SymbolBreakout> =
        SYMS.iter().map(|(s, _)| (*s, SymbolBreakout::new(s, policy))).collect();
    let mut events = Vec::new();
    let (mut trips, mut trips_open) = (0, 0);
    let n = rows["BTC"].len();
    for i in 0..n {
        // BTC first within a minute (the lane's regime reads BTC's bar of that minute)
        for (s, _) in SYMS {
            let b = rows[s][i];
            if s == "BTC" {
                btc.push(&b);
            }
            lanes.get_mut(s).unwrap().on_minute(&b, &btc, true, policy, &mut events);
        }
        if every.is_some_and(|k| i % k == k - 1) {
            trips += 1;
            trips_open += usize::from(lanes.values().any(|l| matches!(l.phase, Phase::Open(_))));
            btc = roundtrip(&btc);
            lanes = lanes.iter().map(|(s, l)| (*s, roundtrip(l))).collect();
        }
    }
    Run { events, lanes, btc, trips, trips_open }
}

#[test]
fn lane_state_round_trips_through_canonical_json_mid_run() {
    let mut policy = BreakoutPolicy::INITIAL;
    policy.anchor_us = START + 60 * DAY;
    let rows: BTreeMap<&'static str, Vec<Bar1m>> =
        SYMS.iter().enumerate().map(|(i, (s, p0))| (*s, path(17 + i as u64, *p0))).collect();

    let plain = run(&rows, &policy, None);
    let tripped = run(&rows, &policy, Some(997));

    // the path exercises the lane: fills, adds and closes happen (otherwise the round trip proves nothing)
    let count = |f: fn(&BreakoutEvent) -> bool| plain.events.iter().filter(|e| f(e)).count();
    let fills = count(|e| matches!(e, BreakoutEvent::Filled { .. }));
    let adds = count(|e| matches!(e, BreakoutEvent::Added { .. }));
    let closes = count(|e| matches!(e, BreakoutEvent::Closed(_)));
    assert!(fills >= 5 && closes >= 5 && adds >= 1, "fills {fills} adds {adds} closes {closes}");
    assert!(tripped.trips_open > 0, "no round trip happened with a position open ({} trips)", tripped.trips);

    assert_eq!(plain.events, tripped.events, "events diverged after checkpoint round trips");
    assert_eq!(plain.lanes, tripped.lanes);
    assert_eq!(plain.btc, tripped.btc);
}
