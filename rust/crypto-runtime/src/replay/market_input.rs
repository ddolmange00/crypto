//! Bounded PIT book/individual-print input. No transport, archive, or execution adapter.
mod reading;
mod state;
pub use reading::{MarketEvidence, MarketReading, TradeWindow};
pub use state::{MarketCursorSnapshot, MarketInputSnapshot, MarketInputState, MarketSnapshotError};

use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::envelope::EventEnvelope;
use crypto_domain::num::{Dur, Px, Qty, Ts};
use crypto_shadow::arms::BookSnapshot;
use serde::{Deserialize, Serialize};

/// Source identity is independent of WS versus public REST delivery.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
pub enum BookSource {
    TopOnly,
    L2,
}

impl BookSource {
    pub fn capability(self) -> Capability {
        match self {
            Self::TopOnly => Capability::BookTicker,
            Self::L2 => Capability::OrderbookL2,
        }
    }
}

/// L2 inputs are already reconstructed coherent revisions, never raw deltas. TopOnly has
/// exactly one level per side. `previous_update_id` links L2 revisions; top IDs need not be +1.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BookFact {
    pub source: BookSource,
    pub update_id: u64,
    pub previous_update_id: Option<u64>,
    pub baseline: bool,
    pub sync: CapabilityState,
    pub source_event_time: Ts,
    pub received_at: Ts,
    pub book: BookSnapshot,
}

/// A baseline explicitly attests a fresh contiguous source cursor after synchronization.
/// A rollup, a book size decrease, or a missing interval is never a TradeFact.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TradeFact {
    pub agg_trade_id: u64,
    pub price: Px,
    pub qty: Qty,
    pub buyer_is_maker: bool,
    pub trade_time: Ts,
    pub source_event_time: Ts,
    pub received_at: Ts,
    pub baseline: bool,
    pub sync: CapabilityState,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum MarketFact {
    Book(BookFact),
    Trade(TradeFact),
}

impl MarketFact {
    pub fn capability(&self) -> Capability {
        match self {
            Self::Book(b) => b.source.capability(),
            Self::Trade(_) => Capability::Trade,
        }
    }
    pub fn source_time(&self) -> Ts {
        match self {
            Self::Book(b) => b.source_event_time,
            Self::Trade(t) => t.source_event_time,
        }
    }
    pub fn economic_time(&self) -> Ts {
        match self {
            Self::Book(b) => b.source_event_time,
            Self::Trade(t) => t.trade_time,
        }
    }
    pub fn received_at(&self) -> Ts {
        match self {
            Self::Book(b) => b.received_at,
            Self::Trade(t) => t.received_at,
        }
    }
    pub fn id(&self) -> u64 {
        match self {
            Self::Book(b) => b.update_id,
            Self::Trade(t) => t.agg_trade_id,
        }
    }
    pub fn baseline(&self) -> bool {
        match self {
            Self::Book(b) => b.baseline,
            Self::Trade(t) => t.baseline,
        }
    }
    pub fn sync(&self) -> CapabilityState {
        match self {
            Self::Book(b) => b.sync,
            Self::Trade(t) => t.sync,
        }
    }
    /// Receipt metadata changes on retransmission; source content identity does not.
    pub fn source_digest(
        &self,
    ) -> Result<crypto_domain::ids::Digest32, crypto_domain::error::ContractError> {
        let mut source = self.clone();
        match &mut source {
            Self::Book(b) => b.received_at = Ts(0),
            Self::Trade(t) => t.received_at = Ts(0),
        }
        crypto_domain::ids::canonical_digest("crypto.v3.MarketSource.v1", &source)
    }
    pub fn validate_point_in_time(&self, envelope: &EventEnvelope, at: Ts) -> bool {
        let receipt = self.received_at();
        receipt <= at
            && envelope.available_at == receipt
            && envelope.received_at == receipt
            && envelope.source_event_time == Some(self.source_time())
            && envelope.venue_seq == Some(self.id())
            && envelope.ingest_seq.is_some()
            && self.source_time() <= receipt
            && match self {
                Self::Trade(t) => t.trade_time <= t.source_event_time,
                _ => true,
            }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct MarketEvent {
    pub envelope: EventEnvelope,
    pub fact: MarketFact,
    pub valid: bool,
}

/// Hot retention only. Existing Tape/ledger writer policies own durable storage and CAS caps.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarketInputPolicy {
    pub max_levels_per_side: usize,
    pub max_book_bytes: usize,
    pub max_window_trades: usize,
    pub max_window_bytes: usize,
    pub max_cursor_items: usize,
    pub max_cursor_bytes: usize,
    pub window: Dur,
    pub book_max_age: Dur,
    pub top_max_age: Dur,
    pub trade_max_age: Dur,
    pub max_spreads: usize,
    pub min_spreads: usize,
}
impl MarketInputPolicy {
    /// unverified initial: conservative BTree node allowance per fixed-size cursor item.
    pub const CURSOR_ITEM_BYTES: usize = 128;
    // unverified initial: R7 top-20, two closed minute windows, bounded print/cursor memory.
    // Freshness: two publication intervals; trade = existing LivePolicy REST poll (10s).
    pub const INITIAL: Self = Self {
        max_levels_per_side: 20,
        max_book_bytes: 4096,
        max_window_trades: 8192,
        max_window_bytes: 4 * 1024 * 1024,
        max_cursor_items: 8192,
        max_cursor_bytes: 1024 * 1024,
        window: Dur(2 * Dur::MINUTE.0),
        book_max_age: Dur(2 * Dur::SECOND.0),
        top_max_age: Dur(2 * Dur::MINUTE.0),
        trade_max_age: Dur(20 * Dur::SECOND.0),
        max_spreads: 256,
        min_spreads: 2,
    };
}
