//! Combined-stream WebSocket frames `{"stream":"<symbol>@<kind>","data":{…}}` (Binance
//! "Websocket Market Streams") → [`DecodedFrame`]. The `stream` label must name a core symbol and
//! an allowlisted kind, and `data.s` must name the same symbol; anything else is refused, never
//! guessed. A forming kline (`k.x = false`) decodes with `closed = false` (it proves the lane is
//! alive) and never becomes a bar downstream (LOOKAHEAD 0).
use crypto_domain::num::Ts;
use crypto_domain::time::Tf;
use serde_json::{Map, Value};

use super::fields::{
    read_bool, read_field, read_levels, read_ms_time, read_object, read_px, read_qty, read_rate,
    read_str, read_u64, read_vol,
};
use super::{
    AggTrade, BookTop, DecodedFrame, DepthDiff, KlineBar, MarkSample, MarketPayload,
    compute_payload_hash,
};
use crate::live::census::CensusSource;
use crate::live::endpoint::{WsStreamKind, parse_stream_name, registry_stream, ws_event_class};
use crate::live::error::LiveError;

/// Decodes one text frame received at `received_at`.
pub fn decode_ws_text(text: &str, received_at: Ts) -> Result<DecodedFrame, LiveError> {
    let root: Value =
        serde_json::from_str(text).map_err(|error| LiveError::frame(error.to_string()))?;
    let root = read_object(&root, "frame")?;
    let label = read_str(read_field(root, "stream")?, "stream")?;
    let (symbol, kind) = parse_stream_name(label).ok_or_else(|| LiveError::UnknownStream {
        label: label.to_string(),
    })?;
    let data_value = read_field(root, "data")?;
    let data = read_object(data_value, "data")?;
    let named = read_str(read_field(data, "s")?, "s")?;
    if named != symbol.binance_um_code() {
        return Err(LiveError::frame(format!(
            "data.s `{named}` differs from stream `{label}`"
        )));
    }
    let (payload, event_time, venue_seq) = decode_ws_payload(kind, data)?;
    let (stream_id, tf) = match kind {
        WsStreamKind::BookTicker => ("R8", None),
        WsStreamKind::Depth100ms => ("R10", None),
        WsStreamKind::MarkPrice1s => ("R6", None),
        WsStreamKind::Kline1m => ("R1", Some(Tf::M1)),
        WsStreamKind::AggTrade => ("R9", None),
    };
    Ok(DecodedFrame {
        symbol,
        source: CensusSource::Ws(kind),
        stream: registry_stream(stream_id)?,
        class: ws_event_class(kind),
        tf,
        source_event_time: Some(event_time),
        venue_seq,
        received_at,
        payload_hash: compute_payload_hash(data_value)?,
        payload,
    })
}

type WsPayload = (MarketPayload, Ts, Option<u64>);

fn decode_ws_payload(
    kind: WsStreamKind,
    data: &Map<String, Value>,
) -> Result<WsPayload, LiveError> {
    let event_time = read_ms_time(read_field(data, "E")?, "E")?;
    let (payload, seq) = match kind {
        WsStreamKind::BookTicker => {
            let top = BookTop {
                update_id: read_u64(read_field(data, "u")?, "u")?,
                bid_px: read_px(read_field(data, "b")?, "b")?,
                bid_qty: read_qty(read_field(data, "B")?, "B")?,
                ask_px: read_px(read_field(data, "a")?, "a")?,
                ask_qty: read_qty(read_field(data, "A")?, "A")?,
            };
            let seq = top.update_id;
            (MarketPayload::BookTicker(top), Some(seq))
        }
        WsStreamKind::Depth100ms => {
            let diff = DepthDiff {
                first_update_id: read_u64(read_field(data, "U")?, "U")?,
                final_update_id: read_u64(read_field(data, "u")?, "u")?,
                prev_final_update_id: read_u64(read_field(data, "pu")?, "pu")?,
                transaction_time: read_ms_time(read_field(data, "T")?, "T")?,
                bids: read_levels(read_field(data, "b")?, "b")?,
                asks: read_levels(read_field(data, "a")?, "a")?,
            };
            if diff.transaction_time > event_time {
                return Err(LiveError::frame(
                    "depth transaction time T is after output time E",
                ));
            }
            let seq = diff.final_update_id;
            (MarketPayload::DepthDiff(diff), Some(seq))
        }
        WsStreamKind::MarkPrice1s => (
            MarketPayload::MarkSample(MarkSample {
                mark: read_px(read_field(data, "p")?, "p")?,
                index: read_px(read_field(data, "i")?, "i")?,
                funding_rate: read_rate(read_field(data, "r")?, "r")?,
                next_funding_time: read_ms_time(read_field(data, "T")?, "T")?,
            }),
            None,
        ),
        WsStreamKind::Kline1m => (
            MarketPayload::Kline(decode_ws_kline(read_field(data, "k")?)?),
            None,
        ),
        WsStreamKind::AggTrade => {
            let trade = AggTrade {
                id: read_u64(read_field(data, "a")?, "a")?,
                px: read_px(read_field(data, "p")?, "p")?,
                qty: read_qty(read_field(data, "q")?, "q")?,
                trade_time: read_ms_time(read_field(data, "T")?, "T")?,
                buyer_is_maker: read_bool(read_field(data, "m")?, "m")?,
            };
            let seq = trade.id;
            (MarketPayload::AggTrade(trade), Some(seq))
        }
    };
    Ok((payload, event_time, seq))
}

fn decode_ws_kline(value: &Value) -> Result<KlineBar, LiveError> {
    let k = read_object(value, "k")?;
    let interval = read_str(read_field(k, "i")?, "i")?;
    if interval != "1m" {
        return Err(LiveError::frame(format!(
            "kline interval `{interval}` is not 1m"
        )));
    }
    Ok(KlineBar {
        open_time: read_ms_time(read_field(k, "t")?, "t")?,
        open: read_px(read_field(k, "o")?, "o")?,
        high: read_px(read_field(k, "h")?, "h")?,
        low: read_px(read_field(k, "l")?, "l")?,
        close: read_px(read_field(k, "c")?, "c")?,
        volume: read_vol(read_field(k, "v")?, "v")?,
        quote_volume: read_vol(read_field(k, "q")?, "q")?,
        trade_count: read_field(k, "n")?
            .as_i64()
            .ok_or_else(|| LiveError::frame("`n` is not an integer"))?,
        taker_buy_volume: read_vol(read_field(k, "V")?, "V")?,
        taker_buy_quote_volume: read_vol(read_field(k, "Q")?, "Q")?,
        closed: read_bool(read_field(k, "x")?, "x")?,
    })
}
