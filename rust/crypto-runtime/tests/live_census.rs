//! Feature `live`: public endpoint allowlist, frame normalization, capability census against the
//! host reality this repository measured, capability oscillation (T118), capture-only rollups,
//! WebSocket reader, recorder dry-run, the recorder's store sink (Tape write-ahead + live capture
//! staging), the start mode's policy wiring and stop conditions (PLAN I34-a C80-10 · C80-11).
//!
//! No test opens a network connection: frames are synthetic JSON in the Binance shapes, the
//! WebSocket reader runs over an in-memory `tokio::io::duplex`, the dry-run binary only reads
//! `config/v3/storage_policy.toml`, the store sink writes into a temporary directory, and the
//! `record --run` tests stop at clap usage errors or drive the stop conditions with a fake census.
#![cfg(feature = "live")]

#[path = "live_census/route_lifecycle.rs"]
mod route_lifecycle;

#[path = "live_census/publication.rs"]
mod publication;

#[path = "live_census/publication_replay.rs"]
mod publication_replay;

#[path = "live_census/publication_context.rs"]
mod publication_context;

use std::collections::BTreeSet;
use std::error::Error;
use std::path::Path;
use std::process::Command;
use std::sync::Arc;
use std::time::Duration;

use crypto_domain::capability::{Capability, CapabilityState, MaskState};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Px, Qty, Ts, Vol};
use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue, symbol_rank};
use crypto_runtime::live::census::{CapabilityCensus, CensusKey, CensusSource};
use crypto_runtime::live::clock::WallClock;
use crypto_runtime::live::endpoint::{
    PUBLIC_REST_BASE, PUBLIC_WS_BASE, PublicRestRequest, PublicWsSubscription, RestEndpoint,
    WsRoute, WsStreamKind, parse_stream_name,
};
use crypto_runtime::live::error::LiveError;
use crypto_runtime::live::hyperliquid::{HlInfoType, decode_asset_ctxs};
use crypto_runtime::live::ingest::{IngestInput, compute_rate_limit_pause};
use crypto_runtime::live::normalize::rest::decode_rest_body;
use crypto_runtime::live::normalize::ws::decode_ws_text;
use crypto_runtime::live::normalize::{AggTrade, IngestSequencer, MarkKline};
use crypto_runtime::live::policy::LivePolicy;
use crypto_runtime::live::recorder::RecorderPolicy;
use crypto_runtime::live::recorder::core::{RecorderCore, RollupSink};
use crypto_runtime::live::recorder::sink::{StoreRollupSink, StoreSinkConfig};
use crypto_runtime::live::recorder::start::{
    CensusFn, StopConditions, StopReason, WatermarkSample, build_store_sink_config,
    watch_stop_conditions,
};
use crypto_runtime::live::rollup::{
    MarkMinuteBuilder, MarkRowSelector, TradeMinute, TradeMinuteBuilder,
};
use crypto_runtime::live::sources::{
    build_capability_masks, mark_source_tag, resolve_capability_source,
};
use crypto_runtime::live::transport::ReconnectBackoff;
use crypto_runtime::live::transport::rest::RestClient;
use crypto_runtime::live::transport::ws::{WsConnector, WsLaneEnd, read_ws_frames};
use crypto_store::lake::{
    AvailableAtRule, BarRow, IngestRequest, LakeStream, MarkRow, OpenInterestRow, PremiumRow,
    ZoneCap, execute_lake_ingest, load_staging_job,
};
use crypto_store::ledger::{LockOwner, Watermark};
use crypto_store::retention::{
    ByteSize, DecimalMilli, FreeSpaceProbe, Preflight, load_storage_policy,
};
use crypto_store::tape::{TapeOptions, TapePolicy, TapeReader, TapeRecord};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::sync::mpsc;

type TestResult = Result<(), Box<dyn Error>>;

/// 2026-09-25T00:00:00Z in ms (a 1m boundary).
const T0_MS: i64 = 1_790_380_800_000;

fn at_ms(offset_ms: i64) -> Ts {
    Ts((T0_MS + offset_ms) * 1000)
}

fn code(symbol: Symbol) -> &'static str {
    symbol.binance_um_code()
}

fn lower(symbol: Symbol) -> String {
    code(symbol).to_ascii_lowercase()
}

fn book_ticker_text(symbol: Symbol, update_id: u64, event_ms: i64) -> String {
    format!(
        r#"{{"stream":"{}@bookTicker","data":{{"e":"bookTicker","u":{update_id},"E":{event_ms},"T":{event_ms},"s":"{}","b":"100.10","B":"1.5","a":"100.20","A":"2.0"}}}}"#,
        lower(symbol),
        code(symbol)
    )
}

fn depth_text(symbol: Symbol, update_id: u64, event_ms: i64) -> String {
    format!(
        r#"{{"stream":"{}@depth@100ms","data":{{"e":"depthUpdate","E":{event_ms},"T":{event_ms},"s":"{}","U":{update_id},"u":{update_id},"pu":{},"b":[["100.1","1"]],"a":[["100.2","1"]]}}}}"#,
        lower(symbol),
        code(symbol),
        update_id - 1
    )
}

fn premium_index_body(symbol: Symbol, time_ms: i64) -> String {
    format!(
        r#"{{"symbol":"{}","markPrice":"100.15","indexPrice":"100.10","estimatedSettlePrice":"100.00","lastFundingRate":"0.00010000","interestRate":"0.00010000","nextFundingTime":{},"time":{time_ms}}}"#,
        code(symbol),
        T0_MS + 8 * 3_600_000
    )
}

fn kline_row(open_ms: i64) -> String {
    format!(
        r#"[{open_ms},"100.0","101.0","99.0","100.5","10.0",{},"1000.0",5,"4.0","400.0","0"]"#,
        open_ms + 59_999
    )
}

fn agg_trades_body(first_id: u64, count: u64, time_ms: i64) -> String {
    let rows: Vec<String> = (0..count)
        .map(|i| {
            let id = first_id + i;
            format!(
                r#"{{"a":{id},"p":"100.1","q":"0.5","f":{id},"l":{id},"T":{time_ms},"m":false}}"#
            )
        })
        .collect();
    format!("[{}]", rows.join(","))
}

/// Sink that keeps everything in memory.
#[derive(Default)]
struct MemorySink {
    tape: Vec<TapeRecord>,
    bars: Vec<(Symbol, BarRow)>,
    marks: Vec<(Symbol, MarkRow)>,
    trades: Vec<(Symbol, TradeMinute)>,
    open_interest: Vec<(Symbol, OpenInterestRow)>,
    premium: Vec<(Symbol, PremiumRow)>,
}

// Synthetic test authority: the recorder owns ordering; this fixture grants no durable lease.
impl crypto_runtime::live::recorder::decision_sink::IngestSequenceSink for MemorySink {
    fn allocate_ingest_sequence(&mut self, minimum: u64, _: Ts) -> Result<u64, LiveError> {
        Ok(minimum)
    }
}
impl RollupSink for MemorySink {
    fn write_ahead(&mut self, record: &TapeRecord) -> Result<(), LiveError> {
        self.tape.push(record.clone());
        Ok(())
    }
    fn record_open_interest(
        &mut self,
        symbol: Symbol,
        row: OpenInterestRow,
    ) -> Result<(), LiveError> {
        self.open_interest.push((symbol, row));
        Ok(())
    }
    fn record_premium(&mut self, symbol: Symbol, row: PremiumRow) -> Result<(), LiveError> {
        self.premium.push((symbol, row));
        Ok(())
    }
    fn release_due(&mut self, _now: Ts) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_context(
        &mut self,
        _row: crypto_runtime::live::recorder::context::ContextRow,
    ) -> Result<(), LiveError> {
        Ok(())
    }
    fn record_bar(&mut self, symbol: Symbol, row: BarRow) -> Result<(), LiveError> {
        self.bars.push((symbol, row));
        Ok(())
    }
    fn record_mark(&mut self, symbol: Symbol, row: MarkRow) -> Result<(), LiveError> {
        self.marks.push((symbol, row));
        Ok(())
    }
    fn record_trade_minute(
        &mut self,
        symbol: Symbol,
        minute: TradeMinute,
    ) -> Result<(), LiveError> {
        self.trades.push((symbol, minute));
        Ok(())
    }
}

fn rest_polled(request: &PublicRestRequest, body: &str, at: Ts) -> Result<IngestInput, LiveError> {
    let frames = decode_rest_body(request, body.as_bytes(), at)?;
    let trade_poll = (request.endpoint() == RestEndpoint::AggTrades).then(|| {
        crypto_runtime::live::ingest::AggTradePollReceipt {
            limit: LivePolicy::initial().rest_poll.agg_trades_limit,
            pages: vec![crypto_runtime::live::ingest::AggTradePageReceipt {
                from_id: request
                    .url()
                    .split('&')
                    .find_map(|part| part.strip_prefix("fromId="))
                    .and_then(|value| value.parse().ok()),
                first_id: frames.first().and_then(|frame| frame.venue_seq),
                last_id: frames.last().and_then(|frame| frame.venue_seq),
                row_count: frames.len(),
                requested_at: at,
                received_at: at,
            }],
        }
    });
    Ok(IngestInput::RestPolled {
        endpoint: request.endpoint(),
        symbol: request.symbol(),
        frames,
        trade_poll,
        at,
    })
}

#[test]
fn every_url_is_a_public_market_data_get_or_stream_of_a_core_symbol() -> TestResult {
    let requests = [
        PublicRestRequest::klines_1m(Symbol::BTC, 2)?,
        PublicRestRequest::mark_price_klines_1m(Symbol::ETH, 2)?,
        PublicRestRequest::premium_index(Symbol::SOL),
        PublicRestRequest::open_interest(Symbol::XRP),
        PublicRestRequest::agg_trades(Symbol::BNB, Some(42), 1000)?,
    ];
    let allowed_keys = ["symbol", "interval", "limit", "fromId"];
    for request in &requests {
        let (path, query) = request.url().split_once('?').ok_or("no query")?;
        assert!(
            path.starts_with(&format!("{PUBLIC_REST_BASE}/fapi/v1/")),
            "{path}"
        );
        assert_eq!(
            path,
            format!("{PUBLIC_REST_BASE}{}", request.endpoint().path())
        );
        for pair in query.split('&') {
            let key = pair.split_once('=').ok_or("no =")?.0;
            assert!(allowed_keys.contains(&key), "query key {key}");
        }
    }
    assert!(matches!(
        PublicRestRequest::agg_trades(Symbol::BTC, None, 1001),
        Err(LiveError::LimitOutOfRange { .. })
    ));
    assert!(PublicRestRequest::klines_1m(Symbol::BTC, 0).is_err());
    let pairs: BTreeSet<_> = [(Symbol::BTC, WsStreamKind::BookTicker)]
        .into_iter()
        .collect();
    let subscription = PublicWsSubscription::combined(pairs)?;
    assert_eq!(
        subscription.url(),
        format!("{PUBLIC_WS_BASE}/public/stream?streams=btcusdt@bookTicker")
    );
    assert!(
        subscription
            .handshake_url()
            .starts_with("https://fstream.binance.com/public/stream?")
    );
    assert!(PublicWsSubscription::combined(BTreeSet::new()).is_err());
    assert!(
        parse_stream_name("dogeusdt@bookTicker").is_none(),
        "non-core symbol"
    );
    assert!(
        parse_stream_name("btcusdt@forceOrder").is_none(),
        "kind outside the allowlist"
    );
    Ok(())
}

#[test]
fn ws_frame_becomes_an_envelope_with_receipt_time_and_dequeue_order_sequence() -> TestResult {
    let text = book_ticker_text(Symbol::ETH, 77, T0_MS);
    let first = decode_ws_text(&text, at_ms(5))?;
    let again = decode_ws_text(&text, at_ms(900))?;
    let mut sequencer = IngestSequencer::new();
    let a = sequencer.assign(first, CapabilityState::Ready);
    let b = sequencer.assign(again, CapabilityState::Recovering);
    let (ea, eb) = (&a.event.envelope, &b.event.envelope);
    assert_eq!(ea.ingest_seq, Some(0));
    assert_eq!(eb.ingest_seq, Some(1));
    assert_eq!(ea.received_at, at_ms(5));
    assert_eq!(
        ea.available_at, ea.received_at,
        "live available_at = received_at (§5-3)"
    );
    assert_eq!(ea.source_event_time, Some(at_ms(0)));
    assert_eq!(ea.venue_seq, Some(77));
    assert_eq!(ea.stream.as_str(), "R8");
    assert_eq!(ea.provenance, Provenance::ADirect);
    assert_eq!(ea.capability_id, Some(Capability::BookTicker));
    assert_eq!(
        (ea.quality, eb.quality),
        (CapabilityState::Ready, CapabilityState::Recovering)
    );
    assert_eq!(
        ea.event_id, eb.event_id,
        "same venue event = same id, whenever received"
    );
    let wrong_symbol = text.replace(r#""s":"ETHUSDT""#, r#""s":"BTCUSDT""#);
    assert!(decode_ws_text(&wrong_symbol, at_ms(5)).is_err());
    let seconds_clock = text.replace(&format!(r#""E":{T0_MS}"#), r#""E":1790380800"#);
    assert!(
        decode_ws_text(&seconds_clock, at_ms(5)).is_err(),
        "T01: seconds read as ms"
    );
    Ok(())
}

#[test]
fn rest_decode_admits_only_confirmed_bars_and_contiguous_trades() -> TestResult {
    let request = PublicRestRequest::klines_1m(Symbol::BTC, 2)?;
    let body = format!("[{},{}]", kline_row(T0_MS - 60_000), kline_row(T0_MS));
    let frames = decode_rest_body(&request, body.as_bytes(), at_ms(1_000))?;
    assert_eq!(
        frames.len(),
        1,
        "the forming bar never leaves the decoder (LOOKAHEAD 0)"
    );
    assert_eq!(frames[0].source_event_time, Some(at_ms(-60_000)));
    let trades = PublicRestRequest::agg_trades(Symbol::BTC, None, 1000)?;
    let holed = r#"[{"a":10,"p":"1","q":"1","f":1,"l":1,"T":1790380800000,"m":true},{"a":12,"p":"1","q":"1","f":2,"l":2,"T":1790380800000,"m":true}]"#;
    assert!(matches!(
        decode_rest_body(&trades, holed.as_bytes(), at_ms(1_000)),
        Err(LiveError::TradeIdGap {
            expected: 11,
            got: 12,
            ..
        })
    ));
    Ok(())
}

/// Drives a recorder core through 10 minutes of this host's measured reality: bookTicker and
/// depth deliver, markPrice@1s / kline_1m / aggTrade connect and deliver nothing, every REST
/// poll succeeds.
/// `metaAndAssetCtxs` body listing the five core coins (and one other coin first).
fn hl_asset_ctxs_body() -> String {
    let names = ["HYPE", "BTC", "ETH", "SOL", "XRP", "BNB"];
    let universe: Vec<String> = names
        .iter()
        .map(|name| format!(r#"{{"name":"{name}","szDecimals":2,"maxLeverage":20}}"#))
        .collect();
    let ctxs: Vec<String> = names
        .iter()
        .map(|_| r#"{"funding":"0.0000125","openInterest":"1234.5","markPx":"100.1","oraclePx":"100.0","premium":"0.0001"}"#.to_string())
        .collect();
    format!(
        r#"[{{"universe":[{}]}},[{}]]"#,
        universe.join(","),
        ctxs.join(",")
    )
}

/// The context endpoints of PLAN I38-b at the poll instant `ms` (5m boundary + 30 s): OI and the two
/// ratios for the last two snapshots, the last three funding settlements.
fn feed_context(
    core: &mut RecorderCore,
    sink: &mut dyn RollupSink,
    symbol: Symbol,
    ms: i64,
) -> Result<(), Box<dyn Error>> {
    let snapshot = T0_MS + ms - 30_000;
    for endpoint in [
        RestEndpoint::OpenInterestHist5m,
        RestEndpoint::GlobalLongShortAccountRatio5m,
        RestEndpoint::TopLongShortPositionRatio5m,
    ] {
        let rows: Vec<String> = [snapshot - 300_000, snapshot]
            .iter()
            .map(|t| {
                format!(
                    r#"{{"symbol":"{}","sumOpenInterest":"1000.5","longShortRatio":"1.2500","timestamp":"{t}"}}"#,
                    code(symbol)
                )
            })
            .collect();
        let request = PublicRestRequest::futures_data_5m(endpoint, symbol, 3)?;
        let body = format!("[{}]", rows.join(","));
        core.apply_input(rest_polled(&request, &body, at_ms(ms + 70))?, sink)?;
    }
    let settlements: Vec<String> = [-16, -8, 0]
        .iter()
        .map(|h| {
            format!(
                r#"{{"symbol":"{}","fundingTime":{},"fundingRate":"0.00010000","markPrice":"100.0"}}"#,
                code(symbol),
                T0_MS + h * 3_600_000
            )
        })
        .collect();
    let request = PublicRestRequest::funding_rate(symbol, 3)?;
    let body = format!("[{}]", settlements.join(","));
    core.apply_input(rest_polled(&request, &body, at_ms(ms + 80))?, sink)?;
    Ok(())
}

fn simulate_host(core: &mut RecorderCore, sink: &mut dyn RollupSink) -> Result<(), Box<dyn Error>> {
    for route in WsRoute::ALL {
        let pairs: BTreeSet<_> = CORE_SYMBOLS
            .iter()
            .flat_map(|s| {
                WsStreamKind::ALL
                    .into_iter()
                    .filter(move |kind| kind.route() == route)
                    .map(move |kind| (*s, kind))
            })
            .collect();
        core.apply_input(
            IngestInput::WsConnected {
                route,
                epoch: 1,
                pairs,
                at: at_ms(0),
            },
            sink,
        )?;
    }
    let mut update_ids = [1_000u64; 5];
    let mut trade_ids = [1u64; 5];
    for step in 0..1200i64 {
        let ms = step * 500;
        for symbol in CORE_SYMBOLS {
            let update_id = &mut update_ids[usize::from(symbol_rank(symbol))];
            *update_id += 1;
            let update_id = *update_id;
            let text = depth_text(symbol, update_id, T0_MS + ms);
            core.apply_input(ws_input(text, at_ms(ms + 3)), sink)?;
            if ms % 1_000 == 0 {
                let text = book_ticker_text(symbol, update_id, T0_MS + ms);
                core.apply_input(ws_input(text, at_ms(ms + 4)), sink)?;
            }
            if ms % 5_000 == 0 {
                let request = PublicRestRequest::premium_index(symbol);
                let body = premium_index_body(symbol, T0_MS + ms);
                core.apply_input(rest_polled(&request, &body, at_ms(ms + 20))?, sink)?;
            }
            if ms % 10_000 == 0 {
                let request = PublicRestRequest::agg_trades(symbol, None, 1000)?;
                let next_id = &mut trade_ids[usize::from(symbol_rank(symbol))];
                let body = agg_trades_body(*next_id, 3, T0_MS + ms);
                *next_id += 3;
                core.apply_input(rest_polled(&request, &body, at_ms(ms + 30))?, sink)?;
            }
            if ms % 60_000 == 1_000 {
                let open = T0_MS + ms - 1_000 - 60_000;
                let klines = format!("[{},{}]", kline_row(open), kline_row(open + 60_000));
                let request = PublicRestRequest::klines_1m(symbol, 2)?;
                core.apply_input(rest_polled(&request, &klines, at_ms(ms + 40))?, sink)?;
                let request = PublicRestRequest::mark_price_klines_1m(symbol, 2)?;
                core.apply_input(rest_polled(&request, &klines, at_ms(ms + 50))?, sink)?;
                let request = PublicRestRequest::open_interest(symbol);
                let body = format!(
                    r#"{{"openInterest":"1000.5","symbol":"{}","time":{}}}"#,
                    code(symbol),
                    T0_MS + ms
                );
                core.apply_input(rest_polled(&request, &body, at_ms(ms + 60))?, sink)?;
            }
            if ms % 300_000 == 30_000 {
                feed_context(core, sink, symbol, ms)?;
            }
        }
        if ms % 60_000 == 2_000 {
            let frames = decode_asset_ctxs(hl_asset_ctxs_body().as_bytes(), at_ms(ms + 90))?;
            core.apply_input(
                IngestInput::HlPolled {
                    kind: HlInfoType::MetaAndAssetCtxs,
                    frames,
                    at: at_ms(ms + 90),
                },
                sink,
            )?;
        }
        if ms % 1_000 == 0 {
            core.evaluate(at_ms(ms + 100), sink)?;
        }
    }
    Ok(())
}

fn ws_input(text: String, received_at: Ts) -> IngestInput {
    let route = if text.contains("@bookTicker") || text.contains("@depth@100ms") {
        WsRoute::Public
    } else {
        WsRoute::Market
    };
    IngestInput::WsFrame {
        route,
        epoch: 1,
        delivery: crypto_runtime::live::transport::ws::WsDelivery { text, received_at },
    }
}

#[test]
fn census_preserves_measured_silence_without_discarding_healthy_routed_feeds() -> TestResult {
    let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at_ms(0));
    let mut sink = MemorySink::default();
    simulate_host(&mut core, &mut sink)?;
    let tick = core.evaluate(at_ms(600_000), &mut sink)?;
    let census = core.census();
    for symbol in CORE_SYMBOLS {
        let ws = |kind| {
            census.state(CensusKey {
                symbol,
                source: CensusSource::Ws(kind),
            })
        };
        assert_eq!(
            ws(WsStreamKind::BookTicker),
            CapabilityState::Ready,
            "{symbol}"
        );
        assert_eq!(
            ws(WsStreamKind::Depth100ms),
            CapabilityState::Ready,
            "{symbol}"
        );
        assert_eq!(
            ws(WsStreamKind::MarkPrice1s),
            CapabilityState::Missing,
            "{symbol}"
        );
        assert_eq!(
            ws(WsStreamKind::Kline1m),
            CapabilityState::Missing,
            "{symbol}"
        );
        assert_eq!(
            ws(WsStreamKind::AggTrade),
            CapabilityState::Missing,
            "{symbol}"
        );
        let serving = |capability| resolve_capability_source(census, symbol, capability);
        let mark = serving(Capability::Mark).ok_or("MARK unserved")?;
        assert_eq!(mark, CensusSource::Rest(RestEndpoint::PremiumIndex));
        assert_eq!(mark_source_tag(mark), Some(MarkSource::MarkSampled));
        assert_eq!(
            serving(Capability::Ohlcv1m),
            Some(CensusSource::Rest(RestEndpoint::Klines1m))
        );
        assert_eq!(
            serving(Capability::Trade),
            Some(CensusSource::Rest(RestEndpoint::AggTrades))
        );
    }
    let masks = build_capability_masks(census);
    let btc = masks.get(&Symbol::BTC).ok_or("no BTC mask")?;
    for capability in [
        Capability::Mark,
        Capability::Ohlcv1m,
        Capability::Trade,
        Capability::BookTicker,
        Capability::OrderbookL2,
    ] {
        assert_eq!(btc.state(capability), MaskState::Ready, "{capability:?}");
    }
    let dropped: BTreeSet<_> = core.dropped_ws_kinds().iter().copied().collect();
    let silent: BTreeSet<_> = [
        WsStreamKind::MarkPrice1s,
        WsStreamKind::Kline1m,
        WsStreamKind::AggTrade,
    ]
    .into_iter()
    .collect();
    assert_eq!(dropped, silent);
    assert_eq!(tick.subscriptions.len(), 1);
    let next = tick.subscriptions.first().ok_or("no subscription")?;
    assert!(
        next.pairs()
            .iter()
            .all(|(_, kind)| matches!(kind, WsStreamKind::BookTicker | WsStreamKind::Depth100ms))
    );
    assert_eq!(next.pairs().len(), 10);
    Ok(())
}

fn mark_key() -> CensusKey {
    CensusKey {
        symbol: Symbol::BTC,
        source: CensusSource::Ws(WsStreamKind::MarkPrice1s),
    }
}

#[test]
fn t118_markprice_reconnect_100_times_keeps_durable_events_within_smoothed_transitions() {
    let policy = LivePolicy::initial();
    let hold_s = policy.census.recover_hold.0 / Dur::SECOND.0;
    let mut census = CapabilityCensus::new(policy);
    let key = mark_key();
    census.record_watch_started(key, at_ms(0));
    let mut durable = Vec::new();
    let mut raw_gaps = 0;
    // 90 s warm-up, then 100 reconnects every 20 s (5 s without frames each), then 90 s stable.
    let flap_start = 90;
    let flap_end = flap_start + 100 * 20;
    for second in 0..(flap_end + 90) {
        let in_flap = (flap_start..flap_end).contains(&second);
        let gap = in_flap && (second - flap_start) % 20 < 5;
        if in_flap && (second - flap_start) % 20 == 0 {
            raw_gaps += 1;
            census.record_watch_started(key, at_ms(second * 1000));
        }
        if !gap {
            durable.extend(census.record_frame(key, at_ms(second * 1000)));
        }
        durable.extend(census.evaluate(at_ms(second * 1000 + 500)));
    }
    durable.retain(|t| t.is_durable());
    assert_eq!(raw_gaps, 100);
    let states: Vec<_> = durable.iter().map(|t| (t.from_mask, t.to_mask)).collect();
    assert_eq!(
        states,
        [
            (MaskState::Missing, MaskState::Ready),
            (MaskState::Ready, MaskState::Degraded),
            (MaskState::Degraded, MaskState::Ready),
        ],
        "warm-up READY, one degrade for 100 flaps, one recovery (a flip per gap would be 200)"
    );
    let recovered_at = durable[2].at.0 / 1_000_000 - T0_MS / 1000;
    let last_resume = flap_end - 20 + 5;
    assert!(
        recovered_at >= last_resume + hold_s,
        "READY only after {hold_s} s continuous"
    );
    assert_eq!(census.state(key), CapabilityState::Ready);
}

#[test]
fn t118_missing_markprice_with_stray_frames_never_turns_ready_or_durable() {
    let mut census = CapabilityCensus::new(LivePolicy::initial());
    let key = mark_key();
    census.record_watch_started(key, at_ms(0));
    let mut transitions = Vec::new();
    for second in 0..600i64 {
        if second % 30 == 29 {
            transitions.extend(census.record_frame(key, at_ms(second * 1000)));
        }
        transitions.extend(census.evaluate(at_ms(second * 1000 + 500)));
    }
    assert!(
        !transitions.is_empty(),
        "stray frames do move MISSING ↔ RECOVERING"
    );
    assert!(transitions.iter().all(|t| !t.is_durable()));
    assert_eq!(census.mask_state(key), MaskState::Missing);
}

#[test]
fn mark_minute_rows_prefer_official_within_window_else_sampled_first_minute_skipped() -> TestResult
{
    let mut builder = MarkMinuteBuilder::new(MarkSource::MarkSampled);
    let px = |text: &str| Px::from_decimal_str(text);
    assert_eq!(
        builder.record_sample(at_ms(30_000), px("100")?, at_ms(30_010))?,
        None
    );
    let m1 = [
        (65_000, "101"),
        (70_000, "104"),
        (80_000, "99"),
        (115_000, "102"),
    ];
    let mut rows = Vec::new();
    for (ms, text) in m1 {
        rows.extend(builder.record_sample(at_ms(ms), px(text)?, at_ms(ms + 10))?);
    }
    assert!(rows.is_empty(), "the partial first minute is never emitted");
    assert_eq!(builder.dropped_partial(), 1);
    let m1_row = builder
        .record_sample(at_ms(125_000), px("103")?, at_ms(125_010))?
        .ok_or("m1")?;
    assert_eq!(
        (m1_row.open_time_us, m1_row.available_at_us),
        (at_ms(60_000).0, at_ms(125_010).0)
    );
    assert_eq!(
        (
            m1_row.open_e8,
            m1_row.high_e8,
            m1_row.low_e8,
            m1_row.close_e8
        ),
        (px("101")?.0, px("104")?.0, px("99")?.0, px("102")?.0)
    );
    let mut selector = MarkRowSelector::new(Dur::MINUTE);
    selector.record_sampled(m1_row);
    let official = MarkKline {
        open_time: at_ms(60_000),
        open: px("101")?,
        high: px("104.5")?,
        low: px("98.5")?,
        close: px("102")?,
    };
    let rows = selector.record_official(&official, at_ms(150_000))?;
    let row = rows.last().ok_or("official")?;
    assert_eq!(rows.len(), 1);
    assert_eq!(row.mark_source, MarkSource::MarkOfficial);
    assert_eq!(row.high_e8, px("104.5")?.0);
    let m2_row = builder
        .close_due(at_ms(240_000), Dur::MINUTE)?
        .ok_or("m2")?;
    selector.record_sampled(m2_row);
    assert!(
        selector.release_due(at_ms(239_999))?.is_empty(),
        "S3 window still open"
    );
    let released = selector.release_due(at_ms(240_000))?;
    assert_eq!(
        released.len(),
        1,
        "m1 was already official; m2 falls back to sampled"
    );
    assert_eq!(
        (released[0].open_time_us, released[0].mark_source),
        (at_ms(120_000).0, MarkSource::MarkSampled)
    );
    Ok(())
}

#[test]
fn trade_minute_rolls_taker_volumes_and_cvd_and_refuses_an_id_gap() -> TestResult {
    let qty = |text: &str| Qty::from_decimal_str(text);
    let trade = |id: u64, ms: i64, q: Qty, sold: bool| AggTrade {
        id,
        px: Px(100 * 100_000_000),
        qty: q,
        trade_time: at_ms(ms),
        buyer_is_maker: sold,
    };
    let mut builder = TradeMinuteBuilder::new(Symbol::BTC);
    builder.record_trade(&trade(1, 50_000, qty("9")?, false), at_ms(50_100))?;
    let minute1 = [
        (2, 61_000, "1.0", false),
        (3, 62_000, "0.4", true),
        (3, 62_000, "0.4", true),
        (4, 90_000, "0.1", false),
    ];
    for (id, ms, q, sold) in minute1 {
        assert_eq!(
            builder.record_trade(&trade(id, ms, qty(q)?, sold), at_ms(ms + 100))?,
            None,
            "first minute is partial"
        );
    }
    let done = builder
        .record_trade(&trade(5, 121_000, qty("2")?, true), at_ms(121_100))?
        .ok_or("minute 1")?;
    assert_eq!(done.open_time, at_ms(60_000));
    assert_eq!(done.taker_buy_volume, Vol(110_000_000));
    assert_eq!(done.taker_sell_volume, Vol(40_000_000));
    assert_eq!(done.cvd, Vol(70_000_000));
    assert_eq!(
        (done.agg_trade_count, done.first_id, done.last_id),
        (3, 2, 4),
        "duplicate id 3 counted once"
    );
    assert_eq!(builder.next_from_id(), Some(6));
    assert!(matches!(
        builder.record_trade(&trade(9, 122_000, qty("1")?, false), at_ms(122_100)),
        Err(LiveError::TradeIdGap {
            expected: 6,
            got: 9,
            ..
        })
    ));
    Ok(())
}

struct FixedClock(Ts);

impl WallClock for FixedClock {
    fn read_now(&self) -> Ts {
        self.0
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn ws_reader_delivers_text_answers_ping_and_ends_on_idle_deadline() -> TestResult {
    let (client, mut server) = tokio::io::duplex(1024);
    let (sender, mut receiver) = mpsc::channel(8);
    let clock: Arc<dyn WallClock> = Arc::new(FixedClock(at_ms(7)));
    let reader = tokio::spawn(read_ws_frames(
        client,
        Duration::from_millis(300),
        sender,
        clock,
    ));
    server.write_all(&[0x81, 0x02, b'h', b'i']).await?;
    let delivery = tokio::time::timeout(Duration::from_secs(5), receiver.recv())
        .await?
        .ok_or("no frame")?;
    assert_eq!(
        (delivery.text.as_str(), delivery.received_at),
        ("hi", at_ms(7))
    );
    server.write_all(&[0x89, 0x01, b'p']).await?;
    let mut head = [0u8; 2];
    tokio::time::timeout(Duration::from_secs(5), server.read_exact(&mut head)).await??;
    assert_eq!(
        head,
        [0x8A, 0x81],
        "masked pong with the 1-byte ping payload"
    );
    let (end, delivered) = tokio::time::timeout(Duration::from_secs(5), reader).await??;
    assert_eq!((end, delivered), (WsLaneEnd::IdleTimeout, 1));
    Ok(())
}

#[test]
fn reconnect_backoff_doubles_to_its_cap_and_clients_build_offline() -> TestResult {
    let policy = LivePolicy::initial();
    let mut backoff = ReconnectBackoff::new(&policy.transport);
    let delays: Vec<i64> = (0..8)
        .map(|_| backoff.next_delay().0 / Dur::SECOND.0)
        .collect();
    assert_eq!(delays, [1, 2, 4, 8, 16, 32, 60, 60]);
    backoff.reset();
    assert_eq!(backoff.next_delay(), Dur::SECOND);
    RestClient::build(&policy.transport)?;
    WsConnector::build(&policy.transport)?;
    Ok(())
}

#[test]
fn record_dry_run_prints_the_plan_and_the_modes_are_exclusive() -> TestResult {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..");
    let run = |args: &[&str]| {
        Command::new(env!("CARGO_BIN_EXE_crypto-runtime"))
            .args(args)
            .current_dir(&root)
            .output()
    };
    let dry = run(&["record", "--dry-run"])?;
    assert!(
        dry.status.success(),
        "{}",
        String::from_utf8_lossy(&dry.stderr)
    );
    let text = String::from_utf8(dry.stdout)?;
    for needle in [
        "no connection is opened",
        "wss://fstream.binance.com/public/stream?streams=btcusdt@bookTicker",
        "wss://fstream.binance.com/market/stream?streams=btcusdt@markPrice@1s",
        "/fapi/v1/premiumIndex",
        "storage row f",
        "storage row g",
        "watermark",
        "approval",
    ] {
        assert!(text.contains(needle), "missing `{needle}` in:\n{text}");
    }
    // Usage errors only (clap exits 2 before anything runs): none of these starts the recorder.
    for args in [
        &["record"][..],
        &[
            "record",
            "--dry-run",
            "--run",
            "--for",
            "1m",
            "--report",
            "r.json",
        ],
        &["record", "--run", "--report", "r.json"],
        &["record", "--run", "--for", "1m"],
        &["record", "--dry-run", "--for", "1m", "--report", "r.json"],
        &["record", "--run", "--for", "0m", "--report", "r.json"],
    ] {
        let refused = run(args)?;
        assert_eq!(refused.status.code(), Some(2), "{args:?}");
    }
    Ok(())
}

#[test]
fn record_run_sink_config_comes_from_the_storage_policy() -> TestResult {
    let root = std::path::absolute(Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join(".."))?;
    let policy = load_storage_policy(&root.join("config/v3/storage_policy.toml"))?;
    let config = build_store_sink_config(&policy, &root, "rec-test")?;
    assert_eq!(config.lake_root, root.join("data").join("lake"));
    assert_eq!(
        config.tape_root,
        root.join("data").join("runtime_v3").join("tape")
    );
    assert_eq!(
        (
            config.staging_zone.zone.as_str(),
            config.staging_zone.cap_bytes
        ),
        ("Z7", 5 << 30)
    );
    assert_eq!(
        (config.tape.zone.zone.as_str(), config.tape.zone.cap_bytes),
        ("Z2", 9 << 30)
    );
    assert_eq!(config.preflight, policy.preflight);
    assert_eq!(
        (config.window, config.capture_id.as_str()),
        (Dur::HOUR, "rec-test")
    );
    assert_eq!(config.tape.owner.boot_id, "rec-test");
    Ok(())
}

fn fixed_census(step: Watermark) -> CensusFn {
    Arc::new(move |at| WatermarkSample {
        at,
        watermark: step,
        reasons: Vec::new(),
        free_bytes: Some(500 << 30),
        budget_used: 0,
        budget_total: 1,
    })
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn record_run_stops_on_the_stop_file_and_on_a_w4_census() -> TestResult {
    let dir = tempfile::TempDir::new()?;
    let stop_file = dir.path().join("report.json.stop");
    let conditions = StopConditions {
        duration: Dur::MINUTE,
        stop_file: stop_file.clone(),
        census_every: Dur(50 * Dur::MILLISECOND.0),
        stop_file_poll: Dur(20 * Dur::MILLISECOND.0),
    };
    let clock: Arc<dyn WallClock> = Arc::new(FixedClock(at_ms(0)));
    let (tx, rx) = tokio::sync::watch::channel(Watermark::W0);
    let writer = tokio::spawn(async move {
        tokio::time::sleep(Duration::from_millis(200)).await;
        std::fs::write(&stop_file, b"")
    });
    let mut history = Vec::new();
    let watched = watch_stop_conditions(
        &conditions,
        fixed_census(Watermark::W0),
        Arc::clone(&clock),
        &tx,
        &mut history,
    );
    let reason = tokio::time::timeout(Duration::from_secs(10), watched).await?;
    writer.await??;
    assert_eq!(reason, StopReason::StopFile);
    assert!(!history.is_empty(), "the census ran while waiting");

    std::fs::remove_file(&conditions.stop_file)?;
    let mut history = Vec::new();
    let watched = watch_stop_conditions(
        &conditions,
        fixed_census(Watermark::W4),
        clock,
        &tx,
        &mut history,
    );
    let reason = tokio::time::timeout(Duration::from_secs(10), watched).await?;
    assert_eq!(reason, StopReason::Watermark(Watermark::W4));
    assert_eq!(*rx.borrow(), Watermark::W4, "the sink gate sees the step");
    Ok(())
}

struct PlentyOfSpace;

impl FreeSpaceProbe for PlentyOfSpace {
    fn read_available_bytes(&self, _path: &Path) -> std::io::Result<u64> {
        Ok(500 << 30)
    }
}

fn store_sink_config(root: &Path) -> StoreSinkConfig {
    StoreSinkConfig {
        lake_root: root.join("data").join("lake"),
        tape_root: root.join("data").join("runtime_v3").join("tape"),
        producer: "crypto-runtime record test".to_string(),
        capture_id: "boot-test".to_string(),
        preflight: Preflight {
            min_free: ByteSize(10 << 30),
            write_multiplier: DecimalMilli(1500),
        },
        staging_zone: ZoneCap {
            zone: "Z7".to_string(),
            cap_bytes: 5 << 30,
        },
        tape: TapeOptions {
            owner: LockOwner::current("boot-test"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".to_string(),
                cap_bytes: 9 << 30,
            },
            sealed_through: 0,
        },
        window: Dur::HOUR,
    }
}

#[test]
fn store_sink_writes_consumed_frames_ahead_and_stages_every_rollup_stream() -> TestResult {
    let dir = tempfile::TempDir::new()?;
    let config = store_sink_config(dir.path());
    let (lake_root, tape_root) = (config.lake_root.clone(), config.tape_root.clone());
    let policy = RecorderPolicy::initial();
    let mut sink = StoreRollupSink::open(config, &policy, Box::new(PlentyOfSpace))?;
    let mut core = RecorderCore::new(LivePolicy::initial(), policy, at_ms(0));
    simulate_host(&mut core, &mut sink)?;
    core.evaluate(at_ms(600_000), &mut sink)?;
    let counters = sink.close(at_ms(600_000))?;
    assert_eq!(core.counters().tape_failures, 0);

    // Typed leases have no market sequence. Every other row keeps the original capture kinds
    // and ingest order; an unknown row is never silently accepted as lease metadata.
    let mut kinds = BTreeSet::new();
    let mut last_ingest = None;
    let mut lease_rows = 0u64;
    let mut market_rows = 0u64;
    for stored in TapeReader::open(&tape_root)?.records() {
        let record = stored?.record;
        if crypto_store::tape::decode_ingest_lease(&record)?.is_some() {
            lease_rows += 1;
            continue;
        }
        market_rows += 1;
        kinds.insert(record.payload["kind"].as_str().unwrap_or("?").to_string());
        assert!(record.envelope.ingest_seq > last_ingest);
        last_ingest = record.envelope.ingest_seq;
    }
    let expected: BTreeSet<String> = ["KLINE_1M", "MARK_KLINE_1M", "MARK_SAMPLE", "OPEN_INTEREST"]
        .into_iter()
        .map(String::from)
        .collect();
    assert_eq!(kinds, expected);
    assert!(
        lease_rows > 0,
        "the actual Store owner must persist sequence leases"
    );
    assert_eq!(market_rows, core.counters().tape_records);
    assert_eq!(counters.tape_records, market_rows + lease_rows);

    // Staging: one live capture job per (symbol, stream), every one accepted by lake ingest.
    let staging = lake_root.join("_staging");
    let mut staged = BTreeSet::new();
    let mut job_dirs = Vec::new();
    for entry in std::fs::read_dir(&staging)? {
        let job = load_staging_job(&entry?.path())?;
        assert_eq!(job.job.available_at_rule, AvailableAtRule::ReceivedAt);
        staged.insert((job.job.symbol, job.stream));
        job_dirs.push(job.dir.clone());
    }
    assert_eq!(staged.len(), 5 * LakeStream::ALL.len());
    // Extra window jobs of the previous hours: bars and marks (the 23:59 minute), the OI and
    // positioning snapshot of 23:55, and the funding settlements labelled 15:59 and 23:59 (the
    // 00:00 settlement's bar closes at 00:00, PLAN I38-b labelling) — no row of 00:xx.
    assert_eq!(counters.jobs_staged, job_dirs.len() as u64);
    assert_eq!(job_dirs.len(), 5 * (LakeStream::ALL.len() + 2 + 2 + 1));
    let venues: BTreeSet<Venue> = job_dirs
        .iter()
        .map(|dir| load_staging_job(dir).map(|job| job.job.venue))
        .collect::<Result<_, _>>()?;
    assert_eq!(
        venues,
        [Venue::BinanceUm, Venue::Hyperliquid].into_iter().collect(),
        "R13 rows stage under the hyperliquid venue"
    );
    for job_dir in job_dirs {
        let outcome = execute_lake_ingest(
            &IngestRequest {
                lake_root: lake_root.clone(),
                job_dir,
                preflight: store_sink_config(dir.path()).preflight,
                zone_cap: ZoneCap {
                    zone: "Z1".to_string(),
                    cap_bytes: 10 << 30,
                },
            },
            &PlentyOfSpace,
            at_ms(700_000).0,
        )?;
        assert!(outcome.rows_added > 0, "{outcome:?}");
    }
    Ok(())
}

#[test]
fn open_interest_and_premium_minutes_keep_the_last_sample_of_each_minute() -> TestResult {
    let mut core = RecorderCore::new(LivePolicy::initial(), RecorderPolicy::initial(), at_ms(0));
    let mut sink = MemorySink::default();
    for (sample_ms, value) in [
        (10_000, "1000.0"),
        (50_000, "1001.5"),
        (30_000, "999.0"),
        (70_000, "1002.0"),
    ] {
        let request = PublicRestRequest::open_interest(Symbol::BTC);
        let body = format!(
            r#"{{"openInterest":"{value}","symbol":"BTCUSDT","time":{}}}"#,
            T0_MS + sample_ms
        );
        core.apply_input(
            rest_polled(&request, &body, at_ms(sample_ms + 200))?,
            &mut sink,
        )?;
        let request = PublicRestRequest::premium_index(Symbol::BTC);
        let body = premium_index_body(Symbol::BTC, T0_MS + sample_ms);
        core.apply_input(
            rest_polled(&request, &body, at_ms(sample_ms + 300))?,
            &mut sink,
        )?;
    }
    // Minute 0 closed by the 70 s samples: the 50 s sample is kept, the earlier-timed 30 s one
    // (received later) does not replace it.
    let (_, oi) = sink.open_interest.first().ok_or("no OI row")?;
    assert_eq!(sink.open_interest.len(), 1);
    assert_eq!(
        (oi.open_time_us, oi.sample_time_us),
        (at_ms(0).0, at_ms(50_000).0)
    );
    assert_eq!(oi.open_interest_e8, 100_150_000_000);
    assert_eq!(oi.available_at_us, at_ms(70_200).0);
    let (_, premium) = sink.premium.first().ok_or("no premium row")?;
    assert_eq!(premium.basis_e8, premium.mark_e8 - premium.index_e8);
    assert_eq!(premium.sample_source, MarkSource::MarkSampled);
    // Minute 1 is released at close + grace by the evaluation.
    core.evaluate(at_ms(180_000), &mut sink)?;
    assert_eq!(sink.open_interest.len(), 2);
    assert_eq!(sink.premium.len(), 2);
    Ok(())
}

fn mark_row(open_ms: i64, source: MarkSource) -> MarkRow {
    let px = 100 * 100_000_000;
    MarkRow {
        open_time_us: at_ms(open_ms).0,
        revision: 0,
        available_at_us: at_ms(open_ms + 60_000).0,
        open_e8: px,
        high_e8: px,
        low_e8: px,
        close_e8: px,
        mark_source: source,
    }
}

fn mark_kline(open_ms: i64) -> MarkKline {
    let px = Px(101 * 100_000_000);
    MarkKline {
        open_time: at_ms(open_ms),
        open: px,
        high: px,
        low: px,
        close: px,
    }
}

#[test]
fn official_mark_after_its_window_is_ignored_and_the_sampled_row_stands() -> TestResult {
    let mut selector = MarkRowSelector::new(Dur::MINUTE);
    selector.record_sampled(mark_row(0, MarkSource::MarkSampled));
    let late = selector.record_official(&mark_kline(0), at_ms(60_000 + 3_600_000))?;
    assert!(
        late.is_empty(),
        "an official row 1 h after close must not emit MARK_OFFICIAL"
    );
    let released = selector.release_due(at_ms(60_000 + 3_600_000))?;
    assert_eq!(released.len(), 1);
    assert_eq!(released[0].mark_source, MarkSource::MarkSampled);
    Ok(())
}

#[test]
fn official_mark_emits_older_pending_sampled_minutes_first_in_order() -> TestResult {
    let mut selector = MarkRowSelector::new(Dur::MINUTE);
    selector.record_sampled(mark_row(0, MarkSource::MarkSampled));
    selector.record_sampled(mark_row(60_000, MarkSource::MarkSampled));
    let rows = selector.record_official(&mark_kline(60_000), at_ms(121_000))?;
    let got: Vec<_> = rows
        .iter()
        .map(|r| (r.open_time_us, r.mark_source))
        .collect();
    assert_eq!(
        got,
        [
            (at_ms(0).0, MarkSource::MarkSampled),
            (at_ms(60_000).0, MarkSource::MarkOfficial)
        ]
    );
    Ok(())
}

#[test]
fn trade_gap_keeps_completed_minutes_and_counts_the_unprovable_open_minute() -> TestResult {
    let trade = |id: u64, ms: i64| AggTrade {
        id,
        px: Px(100 * 100_000_000),
        qty: Qty(100_000_000),
        trade_time: at_ms(ms),
        buyer_is_maker: false,
    };
    let mut builder = TradeMinuteBuilder::new(Symbol::BTC);
    let mut emitted = Vec::new();
    for (id, ms) in [(1, 30_000), (2, 70_000), (3, 110_000), (4, 130_000)] {
        emitted.extend(builder.record_trade(&trade(id, ms), at_ms(ms + 100))?);
    }
    assert_eq!(
        emitted.len(),
        1,
        "minute [60 s, 120 s) is complete: ids 2..=3 then 4 opens the next"
    );
    assert_eq!((emitted[0].first_id, emitted[0].last_id), (2, 3));
    assert!(
        builder
            .record_trade(&trade(9, 190_000), at_ms(190_100))
            .is_err()
    );
    let partial_before = builder.dropped_partial();
    builder.reset_after_gap();
    assert_eq!(
        builder.dropped_partial(),
        partial_before + 1,
        "minute with id 4 may miss ids 5..=8"
    );
    Ok(())
}

#[test]
fn policy_refuses_rest_limits_outside_the_endpoint_bounds() {
    let mut policy = LivePolicy::initial();
    policy.rest_poll.one_minute_limit = 1501;
    assert!(policy.validate().is_err(), "klines max 1500");
    let mut policy = LivePolicy::initial();
    policy.rest_poll.agg_trades_limit = 1001;
    assert!(policy.validate().is_err(), "aggTrades max 1000");
    assert!(LivePolicy::initial().validate().is_ok());
}

#[test]
fn retry_after_is_capped_at_the_policy_ceiling() {
    let policy = LivePolicy::initial();
    let limited = |retry_after_s| LiveError::RateLimited {
        endpoint: RestEndpoint::AggTrades,
        status: 429,
        retry_after_s,
    };
    let t = &policy.transport;
    assert_eq!(
        compute_rate_limit_pause(&limited(Some(u64::MAX)), &policy),
        Some(t.rate_limit_max_wait)
    );
    assert_eq!(
        compute_rate_limit_pause(&limited(Some(120)), &policy),
        Some(Dur(120 * Dur::SECOND.0))
    );
    assert_eq!(
        compute_rate_limit_pause(&limited(None), &policy),
        Some(t.rate_limit_fallback_wait)
    );
}

#[test]
fn frame_after_an_unevaluated_long_silence_recovers_from_missing() {
    let mut census = CapabilityCensus::new(LivePolicy::initial());
    let key = mark_key();
    census.record_watch_started(key, at_ms(0));
    for second in 0..=61 {
        census.record_frame(key, at_ms(second * 1000));
    }
    assert_eq!(census.state(key), CapabilityState::Ready);
    let transitions = census.record_frame(key, at_ms(61_000 + 400_000));
    assert_eq!(census.state(key), CapabilityState::Recovering);
    assert_eq!(
        census.mask_state(key),
        MaskState::Missing,
        "400 s of silence > 300 s window"
    );
    let masks: Vec<_> = transitions
        .iter()
        .filter(|t| t.is_durable())
        .map(|t| t.to_mask)
        .collect();
    assert_eq!(masks, [MaskState::Degraded, MaskState::Missing]);
}
