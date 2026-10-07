//! Streaming owned/borrowed discriminator; no untagged whole-state buffer.
use super::*;
use crate::dump::book::artifact::{Artifact, Budget, Format, OwnerSeed, Ref, Value, required_seed};
use serde::de::{Error as _, MapAccess, SeqAccess, Visitor};
use serde::ser::SerializeTuple;
use serde::{Deserializer, Serializer};
use std::fmt;

impl Artifact for DriverHistorySnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut tuple = serializer.serialize_tuple(2)?;
        match self {
            Self::Owned(state) => {
                tuple.serialize_element(&0u8)?;
                tuple.serialize_element(&Ref(state.as_ref()))?;
            }
            Self::Borrowed(state) => {
                tuple.serialize_element(&1u8)?;
                tuple.serialize_element(&Ref(state.as_ref()))?;
            }
        }
        tuple.end()
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct History;
        impl<'de> Visitor<'de> for History {
            type Value = DriverHistorySnapshot;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("compact owned/borrowed native history")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let value = match seq.next_element::<u8>()? {
                    Some(0) => DriverHistorySnapshot::Owned(Box::new(
                        seq.next_element::<Value<OwnedHistorySnapshot>>()?
                            .ok_or_else(|| A::Error::invalid_length(1, &self))?
                            .0,
                    )),
                    Some(1) => DriverHistorySnapshot::Borrowed(Box::new(
                        seq.next_element::<Value<BorrowedHistorySnapshot>>()?
                            .ok_or_else(|| A::Error::invalid_length(1, &self))?
                            .0,
                    )),
                    _ => return Err(A::Error::custom("unknown compact history mode")),
                };
                if seq.next_element::<serde::de::IgnoredAny>()?.is_some() {
                    return Err(A::Error::invalid_length(3, &self));
                }
                Ok(value)
            }
        }
        deserializer.deserialize_tuple(2, History)
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        struct History(crypto_domain::snapshot::SnapshotLimits, Format);
        impl<'de> Visitor<'de> for History {
            type Value = DriverHistorySnapshot;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("caller-bounded owned/borrowed history")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let value = match seq.next_element::<u8>()? {
                    Some(0) => DriverHistorySnapshot::Owned(Box::new(required_seed(
                        &mut seq,
                        OwnerSeed::new(self.0, self.1),
                    )?)),
                    Some(1) => DriverHistorySnapshot::Borrowed(Box::new(required_seed(
                        &mut seq,
                        OwnerSeed::new(self.0, self.1),
                    )?)),
                    _ => return Err(A::Error::custom("unknown compact history mode")),
                };
                if seq.next_element::<serde::de::IgnoredAny>()?.is_some() {
                    return Err(A::Error::custom("extra compact history slot"));
                }
                Ok(value)
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
                if map.next_key::<String>()?.as_deref() != Some("mode") {
                    return Err(A::Error::custom("native history mode/order differs"));
                }
                let mode = map.next_value::<String>()?;
                if map.next_key::<String>()?.as_deref() != Some("state") {
                    return Err(A::Error::custom("native history state/order differs"));
                }
                let value = match mode.as_str() {
                    "Owned" => DriverHistorySnapshot::Owned(Box::new(
                        map.next_value_seed(OwnerSeed::new(self.0, self.1))?,
                    )),
                    "Borrowed" => DriverHistorySnapshot::Borrowed(Box::new(
                        map.next_value_seed(OwnerSeed::new(self.0, self.1))?,
                    )),
                    _ => return Err(A::Error::custom("unknown native history mode")),
                };
                if map.next_key::<String>()?.is_some() {
                    return Err(A::Error::custom("extra native history field"));
                }
                Ok(value)
            }
        }
        match format {
            Format::Native => d.deserialize_map(History(budget.limits(), format)),
            Format::Artifact => d.deserialize_tuple(2, History(budget.limits(), format)),
        }
    }
}
