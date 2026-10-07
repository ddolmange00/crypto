//! Versioned wire view; native MapReplaySnapshot serde and source binding are unchanged.
use super::*;
use crate::producers::snapshot::artifact::{
    Budget, Compact, Format, Plain, ReadSeed, Text, fields, required_seed, versioned,
};
use crate::producers::snapshot::artifact::{Ref, Value, read_versioned};
use serde::de::{DeserializeSeed, Error as _, MapAccess, SeqAccess, Visitor};
use serde::{Deserializer, Serializer};
use std::{fmt, marker::PhantomData};

#[derive(Serialize)]
struct View<'a>(
    &'a str,
    Ts,
    Digest32,
    usize,
    Option<Ts>,
    u32,
    Ref<'a, ZoneBookSnapshot>,
);
#[derive(Deserialize)]
struct Wire(
    String,
    Ts,
    Digest32,
    usize,
    Option<Ts>,
    u32,
    Value<ZoneBookSnapshot>,
);
impl MapReplaySnapshot {
    /// Same private wire, with the original caller's full native allocation budget.
    pub fn deserialize_artifact_with_limits<'de, D: Deserializer<'de>>(
        d: D,
        limits: SnapshotLimits,
    ) -> Result<Self, D::Error> {
        Self::read_bounded(d, &mut Budget::new(limits), Format::Artifact)
    }
    pub fn deserialize_snapshot_with_limits<'de, D: Deserializer<'de>>(
        d: D,
        limits: SnapshotLimits,
    ) -> Result<Self, D::Error> {
        Self::read_bounded(d, &mut Budget::new(limits), Format::Native)
    }
    pub fn serialize_artifact<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (
            1u32,
            View(
                &self.schema,
                self.captured_at,
                self.input_binding,
                self.consumed_batches,
                self.last_applied,
                self.unscaled,
                Ref(&self.book),
            ),
        )
            .serialize(serializer)
    }
    pub fn deserialize_artifact<'de, D: Deserializer<'de>>(
        deserializer: D,
    ) -> Result<Self, D::Error> {
        let Wire(
            schema,
            captured_at,
            input_binding,
            consumed_batches,
            last_applied,
            unscaled,
            Value(book),
        ) = read_versioned(deserializer)?;
        Ok(Self {
            schema,
            captured_at,
            input_binding,
            consumed_batches,
            last_applied,
            unscaled,
            book,
        })
    }
}
struct Replay<'a>(&'a mut Budget, Format);
impl<'de> DeserializeSeed<'de> for Replay<'_> {
    type Value = MapReplaySnapshot;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        match self.1 {
            Format::Native => d.deserialize_map(self),
            Format::Artifact => d.deserialize_tuple(7, self),
        }
    }
}
impl<'de> Visitor<'de> for Replay<'_> {
    type Value = MapReplaySnapshot;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("bounded native replay")
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
        let schema = required_seed(&mut seq, Text(&mut *self.0))?;
        let captured_at = required_seed(&mut seq, Plain(PhantomData))?;
        let input_binding = required_seed(&mut seq, Plain(PhantomData))?;
        let consumed_batches = required_seed(&mut seq, Plain(PhantomData))?;
        let last_applied = required_seed(&mut seq, Plain(PhantomData))?;
        let unscaled = required_seed(&mut seq, Plain(PhantomData))?;
        let book = required_seed(
            &mut seq,
            ReadSeed::<ZoneBookSnapshot>::new(self.0, Format::Artifact),
        )?;
        if seq.next_element::<serde::de::IgnoredAny>()?.is_some() {
            return Err(A::Error::custom("extra replay slot"));
        }
        Ok(MapReplaySnapshot {
            schema,
            captured_at,
            input_binding,
            consumed_batches,
            last_applied,
            unscaled,
            book,
        })
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
        let (schema, captured_at, input_binding, consumed_batches, last_applied, unscaled, book) = fields!(map, {
            schema: String => Text(&mut *self.0), captured_at: Ts => Plain(PhantomData), input_binding: Digest32 => Plain(PhantomData), consumed_batches: usize => Plain(PhantomData), last_applied: Option<Ts> => Plain(PhantomData), unscaled: u32 => Plain(PhantomData), book: ZoneBookSnapshot => ReadSeed::<ZoneBookSnapshot>::new(&mut *self.0, Format::Native)
        });
        Ok(MapReplaySnapshot {
            schema,
            captured_at,
            input_binding,
            consumed_batches,
            last_applied,
            unscaled,
            book,
        })
    }
}
impl Compact for MapReplaySnapshot {
    fn write<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        self.serialize_artifact(s)
    }
    fn read<'de, D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        Self::deserialize_artifact(d)
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        match format {
            Format::Native => Replay(budget, format).deserialize(d),
            Format::Artifact => versioned(d, Replay(budget, format)),
        }
    }
}
