//! Offline depth transport contracts; no network, runtime or operational store access.
#![cfg(feature = "live")]

use std::error::Error;

use crypto_domain::capability::Capability;
use crypto_domain::envelope::EventClass;
use crypto_domain::num::{Px, Qty, Ts};
use crypto_domain::symbol::CORE_SYMBOLS;
use crypto_domain::symbol::Symbol;
use crypto_runtime::live::census::CensusSource;
use crypto_runtime::live::endpoint::{PublicRestRequest, RestEndpoint};
use crypto_runtime::live::normalize::MarketPayload;
use crypto_runtime::live::normalize::rest::decode_rest_body;
use crypto_runtime::live::normalize::ws::decode_ws_text;
use crypto_runtime::live::policy::LivePolicy;
use serde_json::{Value, json};

type TestResult = Result<(), Box<dyn Error>>;
const OUTPUT_MS: i64 = 1_790_380_800_010;
const TRANSACTION_MS: i64 = 1_790_380_800_005;
const RECEIPT: Ts = Ts(1_790_380_800_020_000);

fn snapshot_body() -> Value {
    json!({
        "lastUpdateId": 42,
        "E": OUTPUT_MS,
        "T": TRANSACTION_MS,
        "bids": [["100.00000001", "1.23456789"], ["99.5", "2"]],
        "asks": [["100.2", "3"]]
    })
}

fn diff_body() -> Value {
    json!({
        "stream": "btcusdt@depth@100ms",
        "data": {
            "e": "depthUpdate", "s": "BTCUSDT", "E": OUTPUT_MS, "T": TRANSACTION_MS,
            "U": 41, "u": 43, "pu": 40,
            "b": [["100.00000001", "0"], ["99.5", "2"]],
            "a": [["100.2", "3"]]
        }
    })
}

#[test]
fn rest_allowlist_is_exact_and_snapshot_has_no_periodic_cadence() {
    let paths: Vec<_> = RestEndpoint::ALL
        .into_iter()
        .map(RestEndpoint::path)
        .collect();
    assert_eq!(
        paths,
        [
            "/fapi/v1/klines",
            "/fapi/v1/premiumIndex",
            "/fapi/v1/markPriceKlines",
            "/fapi/v1/aggTrades",
            "/fapi/v1/openInterest",
            "/futures/data/openInterestHist",
            "/futures/data/globalLongShortAccountRatio",
            "/futures/data/topLongShortPositionRatio",
            "/fapi/v1/fundingRate",
            "/fapi/v1/depth"
        ]
    );
    let policy = LivePolicy::initial();
    assert_eq!(policy.poll_every(RestEndpoint::DepthSnapshot), None);
    assert_eq!(RestEndpoint::DepthSnapshot.weight(), 20);
    assert_eq!(
        RestEndpoint::DepthSnapshot.capability(),
        Some(Capability::OrderbookL2)
    );
    assert_eq!(RestEndpoint::PERIODIC.len(), RestEndpoint::ALL.len() - 1);
    assert!(!RestEndpoint::PERIODIC.contains(&RestEndpoint::DepthSnapshot));
    assert!(
        RestEndpoint::PERIODIC
            .into_iter()
            .all(|endpoint| policy.poll_every(endpoint).is_some())
    );
}

#[test]
fn snapshot_builders_accept_only_the_seven_documented_limits_and_core_symbols() -> TestResult {
    let sizes_and_weights = [
        (5, 2),
        (10, 2),
        (20, 2),
        (50, 2),
        (100, 5),
        (500, 10),
        (1000, 20),
    ];
    for symbol in CORE_SYMBOLS {
        for (size, weight) in sizes_and_weights {
            let request = PublicRestRequest::depth_snapshot(symbol, size)?;
            assert_eq!(request.endpoint(), RestEndpoint::DepthSnapshot);
            assert_eq!(request.symbol(), symbol);
            assert_eq!(request.weight(), weight);
            assert_eq!(
                request.url(),
                format!(
                    "https://fapi.binance.com/fapi/v1/depth?symbol={}&limit={size}",
                    symbol.binance_um_code()
                )
            );
        }
    }
    for size in 0..=u16::MAX {
        if !sizes_and_weights
            .iter()
            .any(|(allowed, _)| *allowed == size)
        {
            assert!(
                PublicRestRequest::depth_snapshot(Symbol::BTC, size).is_err(),
                "limit={size}"
            );
        }
    }
    Ok(())
}

#[test]
fn snapshot_decodes_exact_levels_sequence_and_three_distinct_times() -> TestResult {
    let request = PublicRestRequest::depth_snapshot(Symbol::ETH, 1000)?;
    let frames = decode_rest_body(&request, &serde_json::to_vec(&snapshot_body())?, RECEIPT)?;
    assert_eq!(frames.len(), 1);
    let frame = &frames[0];
    assert_eq!(frame.symbol, Symbol::ETH);
    assert_eq!(
        frame.source,
        CensusSource::Rest(RestEndpoint::DepthSnapshot)
    );
    assert_eq!(frame.stream.as_str(), "R10");
    assert_eq!(frame.class, EventClass::Book);
    assert_eq!(frame.tf, None);
    assert_eq!(frame.source_event_time, Some(Ts(OUTPUT_MS * 1000)));
    assert_eq!(frame.received_at, RECEIPT);
    assert_eq!(frame.venue_seq, Some(42));
    let MarketPayload::DepthSnapshot(snapshot) = &frame.payload else {
        return Err("expected depth snapshot payload".into());
    };
    assert_eq!(snapshot.last_update_id, 42);
    assert_eq!(snapshot.transaction_time, Ts(TRANSACTION_MS * 1000));
    assert_eq!(
        snapshot.bids,
        [
            (Px(10_000_000_001), Qty(123_456_789)),
            (Px(9_950_000_000), Qty(200_000_000))
        ]
    );
    assert_eq!(snapshot.asks, [(Px(10_020_000_000), Qty(300_000_000))]);
    Ok(())
}

#[test]
fn diff_preserves_ids_zero_deletions_and_transaction_time() -> TestResult {
    let frame = decode_ws_text(&diff_body().to_string(), RECEIPT)?;
    assert_eq!(frame.source_event_time, Some(Ts(OUTPUT_MS * 1000)));
    assert_eq!(frame.received_at, RECEIPT);
    assert_eq!(frame.venue_seq, Some(43));
    let MarketPayload::DepthDiff(diff) = frame.payload else {
        return Err("expected depth diff payload".into());
    };
    assert_eq!(
        (
            diff.first_update_id,
            diff.final_update_id,
            diff.prev_final_update_id
        ),
        (41, 43, 40)
    );
    assert_eq!(diff.transaction_time, Ts(TRANSACTION_MS * 1000));
    assert_eq!(diff.bids[0], (Px(10_000_000_001), Qty(0)));
    assert_eq!(diff.asks[0], (Px(10_020_000_000), Qty(300_000_000)));
    Ok(())
}

#[test]
fn snapshot_and_diff_refuse_missing_or_invalid_time_axes() -> TestResult {
    let request = PublicRestRequest::depth_snapshot(Symbol::BTC, 1000)?;
    for key in ["E", "T"] {
        for invalid in [
            json!(1_790_380_800),
            json!(-1),
            json!("1790380800010"),
            Value::Null,
        ] {
            let mut body = snapshot_body();
            body[key] = invalid.clone();
            assert!(
                decode_rest_body(&request, &serde_json::to_vec(&body)?, RECEIPT).is_err(),
                "{key}={invalid}"
            );
            let mut diff = diff_body();
            diff["data"][key] = invalid;
            assert!(decode_ws_text(&diff.to_string(), RECEIPT).is_err());
        }
        let mut body = snapshot_body();
        body.as_object_mut().ok_or("snapshot object")?.remove(key);
        assert!(decode_rest_body(&request, &serde_json::to_vec(&body)?, RECEIPT).is_err());
        let mut diff = diff_body();
        diff["data"]
            .as_object_mut()
            .ok_or("diff object")?
            .remove(key);
        assert!(decode_ws_text(&diff.to_string(), RECEIPT).is_err());
    }
    Ok(())
}

#[test]
fn snapshot_refuses_invalid_update_id_level_shape_and_decimal_strings() -> TestResult {
    let request = PublicRestRequest::depth_snapshot(Symbol::BTC, 1000)?;
    for (key, invalid) in [
        ("lastUpdateId", json!(-1)),
        ("lastUpdateId", json!("42")),
        ("bids", json!([["100"]])),
        ("asks", json!([[100, "1"]])),
        ("bids", json!([["NaN", "1"]])),
        ("asks", json!([["100", "1.000000001"]])),
    ] {
        let mut body = snapshot_body();
        body[key] = invalid;
        assert!(
            decode_rest_body(&request, &serde_json::to_vec(&body)?, RECEIPT).is_err(),
            "{key}"
        );
    }
    Ok(())
}

#[test]
fn depth_refuses_reversed_venue_times_and_oversized_snapshots() -> TestResult {
    let request = PublicRestRequest::depth_snapshot(Symbol::BTC, 1000)?;
    let mut snapshot = snapshot_body();
    snapshot["T"] = json!(OUTPUT_MS + 1);
    assert!(decode_rest_body(&request, &serde_json::to_vec(&snapshot)?, RECEIPT).is_err());
    let mut diff = diff_body();
    diff["data"]["T"] = json!(OUTPUT_MS + 1);
    assert!(decode_ws_text(&diff.to_string(), RECEIPT).is_err());
    for side in ["bids", "asks"] {
        let mut snapshot = snapshot_body();
        snapshot[side] = json!(vec![vec!["100", "1"]; 1001]);
        assert!(decode_rest_body(&request, &serde_json::to_vec(&snapshot)?, RECEIPT).is_err());
    }
    Ok(())
}
