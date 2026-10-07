//! Public REST response bodies → [`DecodedFrame`]s (one per row). Row shapes: Binance USDⓈ-M REST
//! docs ("Kline/Candlestick Data", "Mark Price Kline/Candlestick Data", "Mark Price",
//! "Compressed/Aggregate Trades List", "Open Interest", "Open Interest Statistics", "Long/Short
//! Ratio", "Top Trader Long/Short Ratio (Positions)", "Get Funding Rate History").
//!
//! - `/futures/data` 5m snapshots: `timestamp` arrives as a number or a numeric string (the docs
//!   show both); a row later than `received_at` is dropped (no forming snapshot).
//! - fundingRate: rows in time order; each row's interval = the gap to the previous row of the same
//!   response rounded to whole hours (1..=24) when it lies within one minute of them — `fundingTime`
//!   carries millisecond jitter (`1790438400001` then `1790467200000`, measured 2026-09-27) — and
//!   `None` for the oldest row (the recorder emits only rows with an interval, so the archive's
//!   `funding_interval_hours` column is matched).
//!
//! - klines / markPriceKlines: a row whose bar has not closed at `received_at`
//!   (`open + 1m > received_at`) is dropped — only confirmed bars leave this module (LOOKAHEAD 0).
//! - aggTrades: ids must be contiguous inside one page (`a == previous + 1`, Arm A
//!   `binance_rest.py` `parse_aggregate_trades`); a hole is refused, because a 1m rollup over a
//!   holed page would claim trades that were never seen. Cursor continuity across pages is the
//!   poller's check (`rollup::TradeMinuteBuilder`).
use crypto_domain::envelope::EventClass;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::time::{EpochUnit, MARKET_DATA_EPOCH_WINDOW, parse_epoch};
use serde_json::Value;

use super::fields::{
    read_array, read_bool, read_field, read_index, read_levels, read_ms_time, read_object, read_px,
    read_qty, read_rate, read_str, read_u64, read_vol,
};
use super::{
    AggTrade, DecodedFrame, DepthSnapshot, KlineBar, MarkKline, MarkSample, MarketPayload,
    compute_payload_hash,
};
use crate::live::census::CensusSource;
use crate::live::endpoint::{
    DEPTH_SNAPSHOT_MAX_LIMIT, PublicRestRequest, RestEndpoint, registry_stream,
};
use crate::live::error::LiveError;

/// Decodes the body of `request` received at `received_at`.
pub fn decode_rest_body(
    request: &PublicRestRequest,
    body: &[u8],
    received_at: Ts,
) -> Result<Vec<DecodedFrame>, LiveError> {
    let root: Value =
        serde_json::from_slice(body).map_err(|error| LiveError::frame(error.to_string()))?;
    let symbol = request.symbol();
    match request.endpoint() {
        RestEndpoint::Klines1m => decode_klines(symbol, &root, received_at),
        RestEndpoint::MarkPriceKlines1m => decode_mark_klines(symbol, &root, received_at),
        RestEndpoint::PremiumIndex => decode_premium_index(symbol, &root, received_at),
        RestEndpoint::AggTrades => decode_agg_trades(symbol, &root, received_at),
        RestEndpoint::OpenInterest => decode_open_interest(symbol, &root, received_at),
        RestEndpoint::OpenInterestHist5m
        | RestEndpoint::GlobalLongShortAccountRatio5m
        | RestEndpoint::TopLongShortPositionRatio5m => {
            decode_futures_data(request.endpoint(), symbol, &root, received_at)
        }
        RestEndpoint::FundingRate => decode_funding_rate(symbol, &root, received_at),
        RestEndpoint::DepthSnapshot => decode_depth_snapshot(symbol, &root, received_at),
    }
}

struct FrameMeta {
    symbol: Symbol,
    endpoint: RestEndpoint,
    stream: &'static str,
    class: EventClass,
    tf: Option<Tf>,
    received_at: Ts,
}

fn build_frame(
    meta: &FrameMeta,
    row: &Value,
    event_time: Option<Ts>,
    venue_seq: Option<u64>,
    payload: MarketPayload,
) -> Result<DecodedFrame, LiveError> {
    Ok(DecodedFrame {
        symbol: meta.symbol,
        source: CensusSource::Rest(meta.endpoint),
        stream: registry_stream(meta.stream)?,
        class: meta.class,
        tf: meta.tf,
        source_event_time: event_time,
        venue_seq,
        received_at: meta.received_at,
        payload_hash: compute_payload_hash(row)?,
        payload,
    })
}

fn decode_depth_snapshot(
    symbol: Symbol,
    root: &Value,
    received_at: Ts,
) -> Result<Vec<DecodedFrame>, LiveError> {
    let object = read_object(root, "depth snapshot")?;
    for side in ["bids", "asks"] {
        if read_array(read_field(object, side)?, side)?.len()
            > usize::from(DEPTH_SNAPSHOT_MAX_LIMIT)
        {
            return Err(LiveError::frame(format!(
                "depth snapshot {side} exceeds venue maximum"
            )));
        }
    }
    let snapshot = DepthSnapshot {
        last_update_id: read_u64(read_field(object, "lastUpdateId")?, "lastUpdateId")?,
        transaction_time: read_ms_time(read_field(object, "T")?, "T")?,
        bids: read_levels(read_field(object, "bids")?, "bids")?,
        asks: read_levels(read_field(object, "asks")?, "asks")?,
    };
    let event_time = read_ms_time(read_field(object, "E")?, "E")?;
    if snapshot.transaction_time > event_time {
        return Err(LiveError::frame(
            "depth transaction time T is after output time E",
        ));
    }
    let meta = FrameMeta {
        symbol,
        endpoint: RestEndpoint::DepthSnapshot,
        stream: "R10",
        class: EventClass::Book,
        tf: None,
        received_at,
    };
    Ok(vec![build_frame(
        &meta,
        root,
        Some(event_time),
        Some(snapshot.last_update_id),
        MarketPayload::DepthSnapshot(snapshot),
    )?])
}

/// Settle margin after a 1m close before a REST row counts as final. Measured 2026-10-07 on
/// `fapi/v1/klines` (BTC·XRP, 10 boundaries, samples at +0.3…45 s): the just-closed row's
/// close/volume/trade count still changed up to +6 s and never from +7 s; +4 s covers local
/// clock skew and transport. A row taken earlier was admitted as closed and its later final
/// value tripped "confirmed bar correction requires reconstruction" (resident 2026-10-07 12:45).
const REST_CLOSE_SETTLE: Dur = Dur(10 * 1_000_000);

/// True when the 1m bar opened at `open_time` has closed and settled by `received_at`.
fn is_closed(open_time: Ts, received_at: Ts) -> Result<bool, LiveError> {
    Ok(open_time
        .checked_add(Dur::MINUTE)?
        .checked_add(REST_CLOSE_SETTLE)?
        <= received_at)
}

fn decode_klines(
    symbol: Symbol,
    root: &Value,
    received_at: Ts,
) -> Result<Vec<DecodedFrame>, LiveError> {
    let meta = FrameMeta {
        symbol,
        endpoint: RestEndpoint::Klines1m,
        stream: "R1",
        class: EventClass::Bar,
        tf: Some(Tf::M1),
        received_at,
    };
    let mut out = Vec::new();
    for row_value in read_array(root, "klines")? {
        let row = read_array(row_value, "kline row")?;
        let open_time = read_ms_time(read_index(row, 0)?, "openTime")?;
        if !is_closed(open_time, received_at)? {
            continue;
        }
        let bar = KlineBar {
            open_time,
            open: read_px(read_index(row, 1)?, "open")?,
            high: read_px(read_index(row, 2)?, "high")?,
            low: read_px(read_index(row, 3)?, "low")?,
            close: read_px(read_index(row, 4)?, "close")?,
            volume: read_vol(read_index(row, 5)?, "volume")?,
            quote_volume: read_vol(read_index(row, 7)?, "quoteVolume")?,
            trade_count: read_index(row, 8)?
                .as_i64()
                .ok_or_else(|| LiveError::frame("kline trade count is not an integer"))?,
            taker_buy_volume: read_vol(read_index(row, 9)?, "takerBuyVolume")?,
            taker_buy_quote_volume: read_vol(read_index(row, 10)?, "takerBuyQuoteVolume")?,
            closed: true,
        };
        out.push(build_frame(
            &meta,
            row_value,
            Some(open_time),
            None,
            MarketPayload::Kline(bar),
        )?);
    }
    Ok(out)
}

fn decode_mark_klines(
    symbol: Symbol,
    root: &Value,
    received_at: Ts,
) -> Result<Vec<DecodedFrame>, LiveError> {
    let meta = FrameMeta {
        symbol,
        endpoint: RestEndpoint::MarkPriceKlines1m,
        stream: "R3",
        class: EventClass::Mark,
        tf: None,
        received_at,
    };
    let mut out = Vec::new();
    for row_value in read_array(root, "markPriceKlines")? {
        let row = read_array(row_value, "markPriceKlines row")?;
        let open_time = read_ms_time(read_index(row, 0)?, "openTime")?;
        if !is_closed(open_time, received_at)? {
            continue;
        }
        let bar = MarkKline {
            open_time,
            open: read_px(read_index(row, 1)?, "open")?,
            high: read_px(read_index(row, 2)?, "high")?,
            low: read_px(read_index(row, 3)?, "low")?,
            close: read_px(read_index(row, 4)?, "close")?,
        };
        let payload = MarketPayload::MarkKline(bar);
        out.push(build_frame(
            &meta,
            row_value,
            Some(open_time),
            None,
            payload,
        )?);
    }
    Ok(out)
}

fn check_symbol(object: &serde_json::Map<String, Value>, symbol: Symbol) -> Result<(), LiveError> {
    let named = read_str(read_field(object, "symbol")?, "symbol")?;
    if named == symbol.binance_um_code() {
        Ok(())
    } else {
        Err(LiveError::frame(format!(
            "response symbol `{named}` differs from request {symbol}"
        )))
    }
}

fn decode_premium_index(
    symbol: Symbol,
    root: &Value,
    received_at: Ts,
) -> Result<Vec<DecodedFrame>, LiveError> {
    let object = read_object(root, "premiumIndex")?;
    check_symbol(object, symbol)?;
    let meta = FrameMeta {
        symbol,
        endpoint: RestEndpoint::PremiumIndex,
        stream: "R6",
        class: EventClass::Mark,
        tf: None,
        received_at,
    };
    let sample = MarkSample {
        mark: read_px(read_field(object, "markPrice")?, "markPrice")?,
        index: read_px(read_field(object, "indexPrice")?, "indexPrice")?,
        funding_rate: read_rate(read_field(object, "lastFundingRate")?, "lastFundingRate")?,
        next_funding_time: read_ms_time(read_field(object, "nextFundingTime")?, "nextFundingTime")?,
    };
    let event_time = read_ms_time(read_field(object, "time")?, "time")?;
    let frame = build_frame(
        &meta,
        root,
        Some(event_time),
        None,
        MarketPayload::MarkSample(sample),
    )?;
    Ok(vec![frame])
}

fn decode_agg_trades(
    symbol: Symbol,
    root: &Value,
    received_at: Ts,
) -> Result<Vec<DecodedFrame>, LiveError> {
    let meta = FrameMeta {
        symbol,
        endpoint: RestEndpoint::AggTrades,
        stream: "R9",
        class: EventClass::Book,
        tf: None,
        received_at,
    };
    let mut out = Vec::new();
    let mut previous: Option<u64> = None;
    for row_value in read_array(root, "aggTrades")? {
        let row = read_object(row_value, "aggTrades row")?;
        let trade = AggTrade {
            id: read_u64(read_field(row, "a")?, "a")?,
            px: read_px(read_field(row, "p")?, "p")?,
            qty: read_qty(read_field(row, "q")?, "q")?,
            trade_time: read_ms_time(read_field(row, "T")?, "T")?,
            buyer_is_maker: read_bool(read_field(row, "m")?, "m")?,
        };
        if let Some(prev) = previous
            && trade.id != prev.saturating_add(1)
        {
            return Err(LiveError::TradeIdGap {
                symbol: symbol.code(),
                expected: prev.saturating_add(1),
                got: trade.id,
            });
        }
        previous = Some(trade.id);
        let trade_time = trade.trade_time;
        let seq = trade.id;
        let payload = MarketPayload::AggTrade(trade);
        out.push(build_frame(
            &meta,
            row_value,
            Some(trade_time),
            Some(seq),
            payload,
        )?);
    }
    Ok(out)
}

fn decode_open_interest(
    symbol: Symbol,
    root: &Value,
    received_at: Ts,
) -> Result<Vec<DecodedFrame>, LiveError> {
    let object = read_object(root, "openInterest")?;
    check_symbol(object, symbol)?;
    let meta = FrameMeta {
        symbol,
        endpoint: RestEndpoint::OpenInterest,
        stream: "R5",
        class: EventClass::Deriv,
        tf: None,
        received_at,
    };
    let open_interest = read_qty(read_field(object, "openInterest")?, "openInterest")?;
    let event_time = read_ms_time(read_field(object, "time")?, "time")?;
    let payload = MarketPayload::OpenInterest { open_interest };
    Ok(vec![build_frame(
        &meta,
        root,
        Some(event_time),
        None,
        payload,
    )?])
}

/// A ms epoch given as a JSON number or a numeric string.
fn read_ms_time_loose(value: &Value, what: &str) -> Result<Ts, LiveError> {
    let raw = match value.as_str() {
        Some(text) => text
            .parse::<i64>()
            .map_err(|_| LiveError::frame(format!("`{what}` is not a ms epoch")))?,
        None => value
            .as_i64()
            .ok_or_else(|| LiveError::frame(format!("`{what}` is not a ms epoch")))?,
    };
    Ok(parse_epoch(
        raw,
        EpochUnit::Millis,
        MARKET_DATA_EPOCH_WINDOW,
    )?)
}

fn decode_futures_data(
    endpoint: RestEndpoint,
    symbol: Symbol,
    root: &Value,
    received_at: Ts,
) -> Result<Vec<DecodedFrame>, LiveError> {
    let meta = FrameMeta {
        symbol,
        endpoint,
        stream: "R12",
        class: EventClass::Deriv,
        tf: None,
        received_at,
    };
    let mut out = Vec::new();
    for row_value in read_array(root, endpoint.path())? {
        let row = read_object(row_value, "statistics row")?;
        check_symbol(row, symbol)?;
        let at = read_ms_time_loose(read_field(row, "timestamp")?, "timestamp")?;
        if at > received_at {
            continue;
        }
        let payload = if endpoint == RestEndpoint::OpenInterestHist5m {
            MarketPayload::OpenInterestHist {
                at,
                open_interest: read_vol(read_field(row, "sumOpenInterest")?, "sumOpenInterest")?,
            }
        } else {
            MarketPayload::LongShortRatio {
                at,
                ratio: read_rate(read_field(row, "longShortRatio")?, "longShortRatio")?,
            }
        };
        out.push(build_frame(&meta, row_value, Some(at), None, payload)?);
    }
    Ok(out)
}

fn decode_funding_rate(
    symbol: Symbol,
    root: &Value,
    received_at: Ts,
) -> Result<Vec<DecodedFrame>, LiveError> {
    let meta = FrameMeta {
        symbol,
        endpoint: RestEndpoint::FundingRate,
        stream: "R4",
        class: EventClass::Deriv,
        tf: None,
        received_at,
    };
    let mut out = Vec::new();
    let mut previous: Option<Ts> = None;
    for row_value in read_array(root, "fundingRate")? {
        let row = read_object(row_value, "fundingRate row")?;
        check_symbol(row, symbol)?;
        let funding_time = read_ms_time(read_field(row, "fundingTime")?, "fundingTime")?;
        if previous.is_some_and(|p| funding_time <= p) {
            return Err(LiveError::frame("fundingRate rows are not in time order"));
        }
        let interval_hours = previous.and_then(|p| compute_interval_hours(funding_time.0 - p.0));
        previous = Some(funding_time);
        let payload = MarketPayload::FundingSettlement {
            funding_time,
            rate: read_rate(read_field(row, "fundingRate")?, "fundingRate")?,
            interval_hours,
        };
        out.push(build_frame(
            &meta,
            row_value,
            Some(funding_time),
            None,
            payload,
        )?);
    }
    Ok(out)
}

/// Whole hours (1..=24) of a settlement gap within one minute of them, `None` otherwise.
fn compute_interval_hours(gap_us: i64) -> Option<i32> {
    let hour = Dur::HOUR.0;
    let hours = (gap_us + hour / 2).div_euclid(hour);
    let off = (gap_us - hours * hour).abs();
    (off <= Dur::MINUTE.0 && (1..=24).contains(&hours)).then(|| i32::try_from(hours).unwrap_or(0))
}
