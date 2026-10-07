//! OriginalSeed.v1 book slot: explicit private codec tag, with the original named DTO reader.
//! Both routes restore the same native owner; neither buffers a generic serde Value tree.
use super::*;
use crate::dump::book::artifact::{Artifact, Budget, Format, ReadSeed, Ref, required_seed};
use serde::de::{
    DeserializeSeed, Error as _, MapAccess, SeqAccess, Visitor, value::MapAccessDeserializer,
};
use std::fmt;

const POSITIONAL_V1: u32 = 1;

pub(super) fn serialize<S: Serializer>(
    book: &BarBookSnapshot,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    (POSITIONAL_V1, Ref(book)).serialize(serializer)
}

pub(super) struct Seed<'a>(pub &'a mut Budget);
impl<'de> DeserializeSeed<'de> for Seed<'_> {
    type Value = BarBookSnapshot;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        struct Book<'a>(&'a mut Budget);
        impl<'de> Visitor<'de> for Book<'_> {
            type Value = BarBookSnapshot;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("original named book or tagged positional book v1")
            }
            fn visit_map<A: MapAccess<'de>>(self, map: A) -> Result<Self::Value, A::Error> {
                BarBookSnapshot::read_bounded(
                    MapAccessDeserializer::new(map),
                    self.0,
                    Format::Native,
                )
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                if seq.next_element::<u32>()? != Some(POSITIONAL_V1) {
                    return Err(A::Error::custom("unsupported original seed book codec"));
                }
                let book = required_seed(
                    &mut seq,
                    ReadSeed::<BarBookSnapshot>::new(self.0, Format::Artifact),
                )?;
                if seq.next_element::<serde::de::IgnoredAny>()?.is_some() {
                    return Err(A::Error::custom("extra original seed book codec slot"));
                }
                Ok(book)
            }
        }
        d.deserialize_any(Book(self.0))
    }
}
