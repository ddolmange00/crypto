//! Owned, lossless checkpoint contracts. Normal decision/Tape wire contracts stay unchanged.
//! Float bits use fixed-width hex so the full u64 range also fits canonical JSON. The enclosing
//! checkpoint owns schema/integrity binding; these objects do not authenticate their identity.
use serde::{Deserialize, Serialize};

use crate::error::ContractError;
use crate::level::{EpisodeGeom, EpisodeGeomFields};
use crate::num::Px;

mod card;
mod trend;
pub use card::{ScenarioCardSnapshot, SnapshotLimits};
pub use trend::{RoomSnapshot, TrendContextSnapshot};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EpisodeGeomSnapshot {
    pub lo: Px,
    pub hi: Px,
    pub mid: Px,
    pub eps: Px,
    #[serde(with = "float_bits")]
    pub a_bits: u64,
}

impl EpisodeGeomSnapshot {
    pub fn capture(geom: &EpisodeGeom) -> Self {
        Self {
            lo: geom.lo,
            hi: geom.hi,
            mid: geom.mid,
            eps: geom.eps,
            a_bits: geom.a_f64.to_bits(),
        }
    }

    pub fn restore_checked(self) -> Result<EpisodeGeom, ContractError> {
        EpisodeGeom::try_from(EpisodeGeomFields {
            lo: self.lo,
            hi: self.hi,
            mid: self.mid,
            eps: self.eps,
            a_f64: f64::from_bits(self.a_bits),
        })
    }
}

/// Exact bit-pattern encoding shared by owned checkpoint DTOs; no statistical rounding.
pub mod float_bits {
    use serde::{Deserialize, Deserializer, Serializer};

    pub fn serialize<S: Serializer>(bits: &u64, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(&crate::ids::encode_u64_id(*bits))
    }

    pub fn deserialize<'de, D: Deserializer<'de>>(deserializer: D) -> Result<u64, D::Error> {
        use serde::de::Error as _;
        let text = String::deserialize(deserializer)?;
        crate::ids::parse_u64_id(&text).map_err(D::Error::custom)
    }
}
