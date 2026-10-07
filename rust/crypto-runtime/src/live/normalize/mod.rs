//! Frame → [`EventEnvelope`] (ARCHITECTURE §2 `EventEnvelope` · §5-3 · §5-5; STRATEGY §3 OBS-01).
//!
//! Decoding ([`ws::decode_ws_text`], [`rest::decode_rest_body`]) turns one received frame or
//! response into [`DecodedFrame`]s: typed payload, registry stream, source event time, venue
//! sequence, `received_at`, payload hash. The single dequeue loop then calls
//! [`IngestSequencer::assign`], which gives the frame its `ingest_seq` in dequeue order and its
//! census `quality`, and only then builds the envelope (§5-5 "커널 스레드가 dequeue 순서로
//! ingest_seq를 붙이고 적용 전에 Tape에 기록").
//!
//! - Live `available_at = received_at` (§5-3). The four time axes stay apart.
//! - Provenance is `A_DIRECT` for every observed frame.
//! - `payload_hash = SHA-256(tag ‖ 0x00 ‖ key-sorted JSON of the frame data)`; `event_id` digests
//!   (venue, symbol, stream, payload_hash), so the same venue event received twice (a reconnect
//!   replaying a frame) has the same id.
//!
//! Registry rows: bookTicker R8, depth R10, markPrice WS / premiumIndex R6, markPriceKlines R3,
//! klines / WS kline R1, aggTrade R9, openInterest R5, `/futures/data` 5m snapshots R12, settled
//! fundingRate R4, Hyperliquid asset contexts R13 (venue `hyperliquid`). Classes (§5-5): Bar (kline,
//! tf 1m), Mark (mark samples and klines), Book (bookTicker, depth, aggTrade — see
//! `endpoint::ws_event_class`), Deriv (open interest, positioning, settlements, asset contexts).
mod snapshot;
pub use snapshot::IngestSequencerSnapshot;
pub(crate) mod fields;
pub mod rest;
pub mod ws;

use crypto_data::barrier::ClassifiedEvent;
use crypto_domain::canonical::{TaggedHasher, tagged_hash};
use crypto_domain::capability::CapabilityState;
use crypto_domain::envelope::{EventClass, EventEnvelope, Provenance, StreamId};
use crypto_domain::ids::{Digest32, EventId};
use crypto_domain::num::{Px, Qty, Rate, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use serde_json::Value;

use super::census::{CensusKey, CensusSource};
use super::error::LiveError;
use super::hyperliquid::HlAssetCtx;

/// Envelope `schema_version` of live frames.
pub const LIVE_ENVELOPE_SCHEMA_VERSION: u32 = 1;
const PAYLOAD_HASH_TAG: &str = "crypto.v3.live.payload.v1";
const EVENT_ID_TAG: &str = "crypto.v3.live.EventId.v1";

/// Best bid/ask (bookTicker).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BookTop {
    pub update_id: u64,
    pub bid_px: Px,
    pub bid_qty: Qty,
    pub ask_px: Px,
    pub ask_qty: Qty,
}

/// One depth diff (`U` first, `u` final, `pu` previous final update id).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DepthDiff {
    pub first_update_id: u64,
    pub final_update_id: u64,
    pub prev_final_update_id: u64,
    /// Venue transaction time `T`, distinct from output time `E` and local receipt.
    pub transaction_time: Ts,
    pub bids: Vec<(Px, Qty)>,
    pub asks: Vec<(Px, Qty)>,
}

/// Public REST L2 snapshot used to bridge the buffered diff stream.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DepthSnapshot {
    pub last_update_id: u64,
    /// Venue transaction time `T`; the frame's source event time remains output time `E`.
    pub transaction_time: Ts,
    pub bids: Vec<(Px, Qty)>,
    pub asks: Vec<(Px, Qty)>,
}

/// Mark · index · funding sample (WS markPrice or REST premiumIndex).
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarkSample {
    pub mark: Px,
    pub index: Px,
    pub funding_rate: Rate,
    pub next_funding_time: Ts,
}

/// One 1m kline (REST row or WS `k`). `closed` = the venue's closed flag (REST: open + 1m ≤
/// received_at).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct KlineBar {
    pub open_time: Ts,
    pub open: Px,
    pub high: Px,
    pub low: Px,
    pub close: Px,
    pub volume: Vol,
    pub quote_volume: Vol,
    pub trade_count: i64,
    pub taker_buy_volume: Vol,
    pub taker_buy_quote_volume: Vol,
    pub closed: bool,
}

/// One official mark 1m OHLC row (markPriceKlines).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MarkKline {
    pub open_time: Ts,
    pub open: Px,
    pub high: Px,
    pub low: Px,
    pub close: Px,
}

/// One aggregate trade. `buyer_is_maker` = the taker sold.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AggTrade {
    pub id: u64,
    pub px: Px,
    pub qty: Qty,
    /// Venue trade time `T`.
    pub trade_time: Ts,
    pub buyer_is_maker: bool,
}

/// Typed content of one frame.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MarketPayload {
    BookTicker(BookTop),
    DepthDiff(DepthDiff),
    DepthSnapshot(DepthSnapshot),
    MarkSample(MarkSample),
    Kline(KlineBar),
    MarkKline(MarkKline),
    AggTrade(AggTrade),
    OpenInterest {
        open_interest: Qty,
    },
    /// One 5m OI snapshot (`openInterestHist.sumOpenInterest`, base units × 1e8).
    OpenInterestHist {
        at: Ts,
        open_interest: Vol,
    },
    /// One 5m long/short ratio snapshot (global account or top-trader position, by source).
    LongShortRatio {
        at: Ts,
        ratio: Rate,
    },
    /// One settled funding rate; `interval_hours` from the previous settlement of the same
    /// response (`None` for the oldest row of a response).
    FundingSettlement {
        funding_time: Ts,
        rate: Rate,
        interval_hours: Option<i32>,
    },
    /// One Hyperliquid coin's asset context (R13).
    HlAssetCtx(HlAssetCtx),
}

/// One decoded frame before sequencing.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DecodedFrame {
    pub symbol: Symbol,
    pub source: CensusSource,
    pub stream: StreamId,
    pub class: EventClass,
    pub tf: Option<Tf>,
    pub source_event_time: Option<Ts>,
    pub venue_seq: Option<u64>,
    pub received_at: Ts,
    pub payload_hash: Digest32,
    pub payload: MarketPayload,
}

impl DecodedFrame {
    pub fn census_key(&self) -> CensusKey {
        CensusKey {
            symbol: self.symbol,
            source: self.source,
        }
    }
}

/// Hash of one frame's data value (key-sorted JSON: the workspace serde_json has no
/// `preserve_order`, so `Map` is a BTreeMap).
pub(crate) fn compute_payload_hash(value: &Value) -> Result<Digest32, LiveError> {
    let bytes = serde_json::to_vec(value).map_err(|error| LiveError::frame(error.to_string()))?;
    Ok(Digest32(tagged_hash(PAYLOAD_HASH_TAG, &bytes)))
}

/// Venue of a frame's source: Hyperliquid for its info requests, Binance USDⓈ-M otherwise.
pub fn venue_of(source: CensusSource) -> Venue {
    match source {
        CensusSource::Hyperliquid(_) => Venue::Hyperliquid,
        CensusSource::Ws(_) | CensusSource::Rest(_) => Venue::BinanceUm,
    }
}

fn compute_event_id(
    venue: Venue,
    symbol: Symbol,
    stream: StreamId,
    payload_hash: Digest32,
) -> EventId {
    let mut hasher = TaggedHasher::new(EVENT_ID_TAG);
    let venue = crypto_store::lake::venue_name(venue);
    for part in [venue, symbol.code(), stream.as_str()] {
        hasher.update(part.as_bytes());
        hasher.update(&[0]);
    }
    hasher.update(&payload_hash.0);
    EventId(Digest32(hasher.finalize()))
}

/// A frame with its `ingest_seq` and complete envelope.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SequencedFrame {
    pub event: ClassifiedEvent,
    pub source: CensusSource,
    pub payload: MarketPayload,
}

/// Dequeue-order `ingest_seq` issuer (one per process; §5-5).
#[derive(Debug, Clone, Default)]
pub struct IngestSequencer {
    next: u64,
}

impl IngestSequencer {
    pub fn new() -> IngestSequencer {
        IngestSequencer { next: 0 }
    }

    /// Next sequence number that [`IngestSequencer::assign`] will give.
    pub fn peek_next(&self) -> u64 {
        self.next
    }
    /// Reserve an input identity for a derived decision snapshot in the same dequeue order.
    pub(crate) fn allocate_sequence(&mut self, minimum: u64) -> Result<u64, LiveError> {
        let sequence = self.next.max(minimum);
        self.next = sequence
            .checked_add(1)
            .ok_or_else(|| LiveError::frame("ingest sequence exhausted"))?;
        Ok(sequence)
    }

    /// Gives `frame` the next `ingest_seq` and the census `quality` of its source at dequeue, and
    /// builds its envelope.
    pub fn assign(&mut self, frame: DecodedFrame, quality: CapabilityState) -> SequencedFrame {
        let ingest_seq = self.next;
        self.next = self.next.saturating_add(1);
        self.assign_reserved(frame, quality, ingest_seq)
    }

    pub(crate) fn assign_reserved(
        &self,
        frame: DecodedFrame,
        quality: CapabilityState,
        ingest_seq: u64,
    ) -> SequencedFrame {
        let venue = venue_of(frame.source);
        let envelope = EventEnvelope {
            event_id: compute_event_id(venue, frame.symbol, frame.stream, frame.payload_hash),
            venue,
            symbol: Some(frame.symbol),
            stream: frame.stream,
            source_event_time: frame.source_event_time,
            received_at: frame.received_at,
            available_at: frame.received_at,
            venue_seq: frame.venue_seq,
            ingest_seq: Some(ingest_seq),
            schema_version: LIVE_ENVELOPE_SCHEMA_VERSION,
            source_revision: 0,
            payload_hash: frame.payload_hash,
            provenance: Provenance::ADirect,
            quality,
            capability_id: capability_of(frame.source),
        };
        SequencedFrame {
            event: ClassifiedEvent {
                envelope,
                class: frame.class,
                tf: frame.tf,
            },
            source: frame.source,
            payload: frame.payload,
        }
    }
}

fn capability_of(source: CensusSource) -> Option<crypto_domain::capability::Capability> {
    match source {
        CensusSource::Ws(kind) => Some(kind.capability()),
        CensusSource::Rest(endpoint) => endpoint.capability(),
        CensusSource::Hyperliquid(kind) => Some(kind.capability()),
    }
}
