//! Tape records of the recorder's consumed frames (ARCHITECTURE.md §5-5 "커널 스레드가 dequeue
//! 순서로 ingest_seq를 붙이고 적용 전에 Tape에 기록" · §3-2 row h · §3-4 N7).
//!
//! Written: the frames a kernel consumes — confirmed REST klines (R1), mark samples S1 / S2 (R6),
//! official mark klines S3 (R3) and open interest (R5). Not written: bookTicker (R8, never
//! persisted), depth diffs (R10 raw never stored), aggregate trades (R9 raw only as event slices
//! around active orders) and WS kline frames (census only; REST is the R1 source).
//!
//! Payload (decision, canon silent): a canonical object `{"kind": …, <typed fields>}` with prices,
//! rates and quantities as e8 integers, `Vol` as `{"i128": "<decimal>"}` (§5-6) and times as µs.
use crypto_domain::envelope::TapeOrderKey;
use crypto_domain::num::Vol;
use crypto_store::tape::TapeRecord;
use serde_json::{Value, json};

use crate::live::census::CensusSource;
use crate::live::endpoint::RestEndpoint;
use crate::live::normalize::{MarketPayload, SequencedFrame};

fn encode_vol(value: Vol) -> Value {
    json!({ "i128": value.0.to_string() })
}

/// The Tape record of `frame`, or `None` for a frame the Tape does not hold (module docs).
pub fn build_tape_record(frame: &SequencedFrame) -> Option<TapeRecord> {
    let payload = match (&frame.payload, frame.source) {
        (MarketPayload::Kline(bar), CensusSource::Rest(RestEndpoint::Klines1m)) => json!({
            "kind": "KLINE_1M",
            "open_time": bar.open_time.0,
            "open_e8": bar.open.0,
            "high_e8": bar.high.0,
            "low_e8": bar.low.0,
            "close_e8": bar.close.0,
            "volume_e8": encode_vol(bar.volume),
            "quote_volume_e8": encode_vol(bar.quote_volume),
            "trade_count": bar.trade_count,
            "taker_buy_volume_e8": encode_vol(bar.taker_buy_volume),
            "taker_buy_quote_volume_e8": encode_vol(bar.taker_buy_quote_volume),
            "closed": bar.closed,
        }),
        (MarketPayload::MarkSample(sample), _) => json!({
            "kind": "MARK_SAMPLE",
            "mark_e8": sample.mark.0,
            "index_e8": sample.index.0,
            "funding_rate_e8": sample.funding_rate.0,
            "next_funding_time": sample.next_funding_time.0,
        }),
        (MarketPayload::MarkKline(bar), _) => json!({
            "kind": "MARK_KLINE_1M",
            "open_time": bar.open_time.0,
            "open_e8": bar.open.0,
            "high_e8": bar.high.0,
            "low_e8": bar.low.0,
            "close_e8": bar.close.0,
        }),
        (MarketPayload::OpenInterest { open_interest }, _) => json!({
            "kind": "OPEN_INTEREST",
            "open_interest_e8": open_interest.0,
        }),
        _ => return None,
    };
    let envelope = frame.event.envelope.clone();
    let key = TapeOrderKey::new(
        envelope.available_at,
        frame.event.class,
        frame.event.tf,
        envelope.symbol,
        Some(envelope.venue),
        envelope.venue_seq,
        envelope.ingest_seq,
    );
    Some(TapeRecord {
        key,
        envelope,
        payload,
    })
}
