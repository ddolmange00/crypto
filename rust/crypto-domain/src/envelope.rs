//! Event envelope and Tape total order (ARCHITECTURE.md §2 `EventEnvelope` · §3-3 · §5-5;
//! STRATEGY §3 OBS-01). No IO.
use std::fmt;

use serde::de::Error as _;
use serde::{Deserialize, Deserializer, Serialize, Serializer};

use crate::capability::{Capability, CapabilityState};
use crate::ids::{Digest32, EventId};
use crate::num::Ts;
use crate::stream_registry::find_stream;
use crate::symbol::{Symbol, Venue, symbol_rank, venue_rank};
use crate::time::{Tf, tf_rank};

/// Version of the Tape total order (§5-5 key and ranks) for `SemanticFingerprint`.
pub const ORDERING_CONTRACT_VERSION: &str = "crypto.v3.ordering.v1";

/// Source grade (STRATEGY §3 OBS-01): observed / reconstructed / modelled / estimated. Grades are
/// recorded, never mixed.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum Provenance {
    #[serde(rename = "A_DIRECT")]
    ADirect,
    #[serde(rename = "B_RECONSTRUCTED")]
    BReconstructed,
    #[serde(rename = "C_MODELLED")]
    CModelled,
    #[serde(rename = "D_ESTIMATED")]
    DEstimated,
}

/// Registered kernel input stream `R1`…`R11` (§3-3). A stream outside the registry has no value
/// of this type, so an envelope naming one does not deserialize.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct StreamId(&'static str);

impl StreamId {
    /// Registry row id (`"R1"`), or `None` for an unregistered stream.
    pub fn from_registry(id: &str) -> Option<StreamId> {
        find_stream(id).map(|spec| StreamId(spec.id))
    }

    pub fn as_str(self) -> &'static str {
        self.0
    }
}

impl fmt::Debug for StreamId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "StreamId({})", self.0)
    }
}

impl Serialize for StreamId {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(self.0)
    }
}

impl<'de> Deserialize<'de> for StreamId {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let id = String::deserialize(deserializer)?;
        StreamId::from_registry(&id).ok_or_else(|| {
            D::Error::custom(format!(
                "stream `{id}` is not in the kernel input registry R1~R12"
            ))
        })
    }
}

/// Every external input becomes an envelope first (OBS-01). The four time axes are kept apart:
/// `source_event_time` (source), `received_at` (receipt), `available_at` (usable for decisions;
/// live = `received_at`, history = `open + interval + publish_lag`, time.rs) and the step's
/// `decision_at`. `venue_seq`/`ingest_seq` are null where the source has none (§5-5).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EventEnvelope {
    pub event_id: EventId,
    pub venue: Venue,
    /// `None` for events without an instrument (authority, clock, macro calendar).
    pub symbol: Option<Symbol>,
    pub stream: StreamId,
    pub source_event_time: Option<Ts>,
    pub received_at: Ts,
    pub available_at: Ts,
    pub venue_seq: Option<u64>,
    pub ingest_seq: Option<u64>,
    pub schema_version: u32,
    pub source_revision: u32,
    pub payload_hash: Digest32,
    pub provenance: Provenance,
    pub quality: CapabilityState,
    pub capability_id: Option<Capability>,
}

/// Tape event class, in `class_rank` order (§5-5).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum EventClass {
    AuthorityChanged,
    Capability,
    Bar,
    Mark,
    Book,
    Deriv,
    Text,
    ClockTick,
}

/// `AuthorityChanged < Capability < Bar < Mark < Book < Deriv < Text < ClockTick` (§5-5).
pub const fn class_rank(class: EventClass) -> u8 {
    match class {
        EventClass::AuthorityChanged => 0,
        EventClass::Capability => 1,
        EventClass::Bar => 2,
        EventClass::Mark => 3,
        EventClass::Book => 4,
        EventClass::Deriv => 5,
        EventClass::Text => 6,
        EventClass::ClockTick => 7,
    }
}

/// Tape total-order key `(available_at_us, class_rank, tf_rank, symbol_rank, venue_rank,
/// venue_seq, ingest_seq)` (§5-5). The derived `Ord` compares fields in that order; an absent
/// component (`None`) sorts first and uniqueness must then come from the earlier components
/// (otherwise the load is refused).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TapeOrderKey {
    pub available_at: Ts,
    pub class_rank: u8,
    pub tf_rank: Option<u8>,
    pub symbol_rank: Option<u8>,
    pub venue_rank: Option<u8>,
    pub venue_seq: Option<u64>,
    pub ingest_seq: Option<u64>,
}

impl TapeOrderKey {
    /// Key of an event of `class`; `tf` is the bar timeframe (Bar class only).
    pub fn new(
        available_at: Ts,
        class: EventClass,
        tf: Option<Tf>,
        symbol: Option<Symbol>,
        venue: Option<Venue>,
        venue_seq: Option<u64>,
        ingest_seq: Option<u64>,
    ) -> TapeOrderKey {
        TapeOrderKey {
            available_at,
            class_rank: class_rank(class),
            tf_rank: tf.map(tf_rank),
            symbol_rank: symbol.map(symbol_rank),
            venue_rank: venue.map(venue_rank),
            venue_seq,
            ingest_seq,
        }
    }
}
