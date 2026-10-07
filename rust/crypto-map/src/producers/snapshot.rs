//! Lossless producer-state sections. Enclosing checkpoints authenticate original source/history.
pub(super) mod artifact;
pub(super) mod lineage;

use super::ProducerError;

pub(super) fn require(ok: bool, rule: &'static str) -> Result<(), ProducerError> {
    if ok {
        Ok(())
    } else {
        Err(ProducerError::Replay { rule })
    }
}

/// Only private producer state uses this codec. Normal LevelZone stat-e8 wire is unchanged.
pub(super) mod exact_float {
    use serde::{Deserializer, Serializer};
    pub fn serialize<S: Serializer>(value: &f64, serializer: S) -> Result<S::Ok, S::Error> {
        crypto_domain::snapshot::float_bits::serialize(&value.to_bits(), serializer)
    }
    pub fn deserialize<'de, D: Deserializer<'de>>(deserializer: D) -> Result<f64, D::Error> {
        crypto_domain::snapshot::float_bits::deserialize(deserializer).map(f64::from_bits)
    }
}
