//! Identifiers and content digests of contract objects (ARCHITECTURE.md §2 · §5-6 · §5-7). No IO.
//!
//! Numeric entity ids are `u64` newtypes issued by their single writer (map, scenario reducer,
//! campaign); content identities are [`Digest32`] (`SHA-256(tag ‖ 0x00 ‖ canonical bytes)`,
//! [`canonical_digest`]). The canon names the ids but not their representation: the `u64`/digest
//! split here is this crate's choice.
use std::fmt;

use serde::de::Error as _;
use serde::{Deserialize, Deserializer, Serialize, Serializer};

use crate::canonical::{encode_canonical, encode_hex, tagged_hash};
use crate::error::ContractError;

/// SHA-256 value; serialized as 64 lowercase hex digits.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Digest32(pub [u8; 32]);

impl Digest32 {
    pub fn to_hex(&self) -> String {
        encode_hex(&self.0)
    }

    /// Exactly 64 lowercase hex digits.
    pub fn from_hex(text: &str) -> Result<Digest32, ContractError> {
        let malformed = || ContractError::Malformed {
            text: text.to_string(),
            expected: "64 lowercase hex digits",
        };
        let bytes = text.as_bytes();
        if bytes.len() != 64 {
            return Err(malformed());
        }
        let mut out = [0u8; 32];
        for (slot, pair) in out.iter_mut().zip(bytes.chunks_exact(2)) {
            let high = hex_value(pair[0]).ok_or_else(malformed)?;
            let low = hex_value(pair[1]).ok_or_else(malformed)?;
            *slot = (high << 4) | low;
        }
        Ok(Digest32(out))
    }
}

fn hex_value(byte: u8) -> Option<u8> {
    match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        _ => None,
    }
}

impl fmt::Debug for Digest32 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Digest32({})", self.to_hex())
    }
}

impl Serialize for Digest32 {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(&self.to_hex())
    }
}

impl<'de> Deserialize<'de> for Digest32 {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let text = String::deserialize(deserializer)?;
        Digest32::from_hex(&text).map_err(D::Error::custom)
    }
}

/// `SHA-256(tag ‖ 0x00 ‖ canonical JSON of value)` (§5-6). Fails on a value outside the canonical
/// subset (float, integer beyond i64) or a statistic that cannot be encoded.
pub fn canonical_digest<T: Serialize>(tag: &str, value: &T) -> Result<Digest32, ContractError> {
    let json = serde_json::to_value(value).map_err(|error| ContractError::Serialize {
        detail: error.to_string(),
    })?;
    let bytes = encode_canonical(&json)?;
    Ok(Digest32(tagged_hash(tag, &bytes)))
}

macro_rules! u64_id {
    ($(#[$meta:meta])* $name:ident) => {
        $(#[$meta])*
        #[derive(
            Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize,
        )]
        #[serde(transparent)]
        pub struct $name(pub u64);
    };
}

u64_id!(
    /// 1-layer map zone identity; independent of price (STRATEGY §3 OBS-04).
    LevelId
);
u64_id!(
    /// LSM episode per `(level_id#sub, sTF)`: TOUCH → outcome transition (OBS-05).
    EpisodeId
);
u64_id!(
    /// Break counter per episode (OBS-05 L05 `break_id++`).
    BreakId
);
u64_id!(
    /// Touch issued at L02 TOUCH; the card consume key after a TTL (OBS-05, T60).
    TouchId
);
u64_id!(
    /// Scenario card identity (STRATEGY §5 SC-CORE).
    CardId
);
u64_id!(
    /// Campaign identity (STRATEGY §6).
    CampaignId
);
u64_id!(
    /// Layer (stage or pyramid fill group) within a campaign.
    LayerId
);
u64_id!(
    /// Capital reservation (STRATEGY §8 RISK-00, RISK-06).
    ReservationId
);
u64_id!(
    /// One-shot risk approval (RISK-06).
    ApprovalId
);
u64_id!(
    /// Revision counter of a revisioned object (map, level, card, scenario).
    Revision
);

/// 2-layer sTF view identity: `(parent level_id, sub_index)` (OBS-04 view step 7).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ViewId {
    pub level_id: LevelId,
    pub sub_index: u32,
}

/// Event identity in the Tape: a content digest (same event live and in replay).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(transparent)]
pub struct EventId(pub Digest32);

/// Recipe package id (`strategies/packages/<ID>/`).
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(transparent)]
pub struct RecipeId(pub String);

/// Pinned recipe package version (`strategies/packages/<ID>/<VER>/`).
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecipeVersion {
    pub recipe_id: RecipeId,
    pub version: String,
}

/// Model artifact id (ARCHITECTURE.md §2 `ModelArtifact.artifact_id`).
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(transparent)]
pub struct ArtifactId(pub String);
