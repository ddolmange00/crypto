//! Artifact view borrows the original memo and map owner without changing canonical serde.
use super::*;
use crate::dump::book::artifact::{
    Artifact, Budget, Format, Maybe, Plain, ReadSeed, Ref, Text, Value, body, fields, required_seed,
};
use serde::de::{MapAccess, SeqAccess, Visitor};
use serde::{Deserializer, Serializer};
use std::marker::PhantomData;

impl Artifact for MapReplaySnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        self.serialize_artifact(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Self::deserialize_artifact(deserializer)
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        match format {
            Format::Native => Self::deserialize_snapshot_with_limits(d, budget.limits()),
            Format::Artifact => Self::deserialize_artifact_with_limits(d, budget.limits()),
        }
    }
}
#[derive(Serialize)]
struct View<'a>(
    &'a str,
    Ts,
    Digest32,
    Option<Ref<'a, MapReplaySnapshot>>,
    Option<Ts>,
    Option<u64>,
    usize,
);
#[derive(Deserialize)]
struct Wire(
    String,
    Ts,
    Digest32,
    Option<Value<MapReplaySnapshot>>,
    Option<Ts>,
    Option<u64>,
    usize,
);
impl Artifact for FactsMemoSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        View(
            &self.schema,
            self.captured_at,
            self.history_binding,
            self.replay.as_ref().map(Ref),
            self.held_at,
            self.pending_load_us,
            self.peak_live_members,
        )
        .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let Wire(
            schema,
            captured_at,
            history_binding,
            replay,
            held_at,
            pending_load_us,
            peak_live_members,
        ) = Wire::deserialize(deserializer)?;
        Ok(Self {
            schema,
            captured_at,
            history_binding,
            replay: replay.map(|value| value.0),
            held_at,
            pending_load_us,
            peak_live_members,
        })
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        body!(d, budget, format, FactsMemoSnapshot, 7, {
            schema: String => Text(budget); Text(budget),
            captured_at: Ts => Plain(PhantomData); Plain(PhantomData),
            history_binding: Digest32 => Plain(PhantomData); Plain(PhantomData),
            replay: Option<MapReplaySnapshot> => Maybe(ReadSeed::new(budget, format)); Maybe(ReadSeed::new(budget, format)),
            held_at: Option<Ts> => Plain(PhantomData); Plain(PhantomData),
            pending_load_us: Option<u64> => Plain(PhantomData); Plain(PhantomData),
            peak_live_members: usize => Plain(PhantomData); Plain(PhantomData)
        })
    }
}
