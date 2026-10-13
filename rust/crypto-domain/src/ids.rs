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
use crate::num::Ts;
use crate::time::Tf;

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

/// A `u64` id on the wire: exactly 16 lowercase hex digits (lead decision 2026-09-27).
/// Canonical JSON holds integers within i64 only (ARCHITECTURE.md §5-6) and digest-derived ids
/// use the full `u64` range, so every `u64_id!` type — counters too, one rule for all — is a fixed
/// width hex string in canonical JSON and in every serde form (`42` = `"000000000000002a"`).
pub fn encode_u64_id(id: u64) -> String {
    format!("{id:016x}")
}

/// Inverse of [`encode_u64_id`]: exactly 16 lowercase hex digits.
pub fn parse_u64_id(text: &str) -> Result<u64, ContractError> {
    let malformed = || ContractError::Malformed {
        text: text.to_string(),
        expected: "16 lowercase hex digits (u64 id)",
    };
    let bytes = text.as_bytes();
    if bytes.len() != 16 || !bytes.iter().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
        return Err(malformed());
    }
    u64::from_str_radix(text, 16).map_err(|_| malformed())
}

macro_rules! u64_id {
    ($(#[$meta:meta])* $name:ident) => {
        $(#[$meta])*
        #[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
        pub struct $name(pub u64);

        impl Serialize for $name {
            fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
                serializer.serialize_str(&encode_u64_id(self.0))
            }
        }

        impl<'de> Deserialize<'de> for $name {
            fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
                let text = String::deserialize(deserializer)?;
                parse_u64_id(&text).map($name).map_err(D::Error::custom)
            }
        }

        /// The wire form: 16 lowercase hex digits.
        impl fmt::Display for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                write!(f, "{:016x}", self.0)
            }
        }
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
    /// Touch identity. LSM touch (OBS-05 L02 `touch_id`, the card consume key after a TTL, T60):
    /// [`compute_lsm_touch_id`], set by every TOUCH row. Map touch records of the
    /// first-layer zone use their own tag (`crypto_map` producers).
    TouchId
);
u64_id!(
    /// LSM track identity (lead decision 2026-09-26): one level state machine life, stable while
    /// the book re-keys it to a successor view id ([`compute_level_track_id`]).
    LevelTrackId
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

impl ViewId {
    /// `sub_index` of an indicator overlay view (STRATEGY D-70); a structure view never takes it
    /// (`crypto_map::views` maps a digest that lands on it to `u32::MAX − 1`).
    pub const OVERLAY_SUB_INDEX: u32 = u32::MAX;

    /// The view is an indicator overlay view (D-70).
    pub const fn is_overlay(&self) -> bool {
        self.sub_index == Self::OVERLAY_SUB_INDEX
    }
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

const LEVEL_TRACK_ID_TAG: &str = "crypto.v3.lsm.LevelTrackId.v1";
const LSM_TOUCH_ID_TAG: &str = "crypto.v3.lsm.TouchId.v1";

fn compute_u64_digest<T: Serialize>(tag: &str, key: &T) -> Result<u64, ContractError> {
    let digest = canonical_digest(tag, key)?;
    let [b0, b1, b2, b3, b4, b5, b6, b7, ..] = digest.0;
    Ok(u64::from_be_bytes([b0, b1, b2, b3, b4, b5, b6, b7]))
}

/// `LevelTrackId` = first 8 bytes (big-endian) of `canonical_digest("crypto.v3.lsm.LevelTrackId.v1",
/// {view_id at creation, stf, created_at close})` (lead decision 2026-09-26; ids in their 16-hex
/// wire form).
pub fn compute_level_track_id(
    view_id: ViewId,
    stf: Tf,
    created_at: Ts,
) -> Result<LevelTrackId, ContractError> {
    #[derive(Serialize)]
    struct TrackKey {
        view_id: ViewId,
        stf: Tf,
        created_at: Ts,
    }
    let key = TrackKey {
        view_id,
        stf,
        created_at,
    };
    compute_u64_digest(LEVEL_TRACK_ID_TAG, &key).map(LevelTrackId)
}

/// LSM `TouchId` = first 8 bytes of `canonical_digest("crypto.v3.lsm.TouchId.v1", {track_id, stf,
/// episode_id, touching bar close time})` (OBS-05 L02 `touch_id`, T60; lead decision 2026-09-26).
pub fn compute_lsm_touch_id(
    track_id: LevelTrackId,
    stf: Tf,
    episode_id: EpisodeId,
    touched_at: Ts,
) -> Result<TouchId, ContractError> {
    #[derive(Serialize)]
    struct TouchKey {
        track_id: LevelTrackId,
        stf: Tf,
        episode_id: EpisodeId,
        touched_at: Ts,
    }
    let key = TouchKey {
        track_id,
        stf,
        episode_id,
        touched_at,
    };
    compute_u64_digest(LSM_TOUCH_ID_TAG, &key).map(TouchId)
}
