//! Complete owned book, stream, pending bars and one-way seed-tail evidence are retained.
use super::*;
use crate::dump::book::artifact::{
    Artifact, Budget, Format, OwnerSeed, Plain, ReadVec, Ref, Slice, Value, Values, body, fields,
    required_seed,
};
use serde::de::{MapAccess, SeqAccess, Visitor};
use serde::{Deserializer, Serializer};
use std::marker::PhantomData;

impl Artifact for MapStreamSnapshot {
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
    Digest32,
    &'a str,
    Ts,
    Symbol,
    Digest32,
    Ts,
    Ref<'a, BarBookSnapshot>,
    Ref<'a, MapStreamSnapshot>,
    Slice<'a, Bar>,
    Ts,
    Option<Ts>,
    bool,
    StreamLimits,
    Option<Ts>,
);
#[derive(Deserialize)]
struct Wire(
    Digest32,
    String,
    Ts,
    Symbol,
    Digest32,
    Ts,
    Value<BarBookSnapshot>,
    Value<MapStreamSnapshot>,
    Values<Bar>,
    Ts,
    Option<Ts>,
    bool,
    StreamLimits,
    Option<Ts>,
);
impl Artifact for OwnedHistorySnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        View(
            self.source_binding,
            &self.schema,
            self.captured_at,
            self.symbol,
            self.config_hash,
            self.history_start,
            Ref(&self.book),
            Ref(&self.stream),
            Slice(&self.pending),
            self.seed_at,
            self.seed_native_tail,
            self.seed_tail_consumed,
            self.limits,
            self.held_at,
        )
        .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let Wire(
            source_binding,
            schema,
            captured_at,
            symbol,
            config_hash,
            history_start,
            Value(book),
            Value(stream),
            Values(pending),
            seed_at,
            seed_native_tail,
            seed_tail_consumed,
            limits,
            held_at,
        ) = Wire::deserialize(deserializer)?;
        Ok(Self {
            source_binding,
            schema,
            captured_at,
            symbol,
            config_hash,
            history_start,
            book,
            stream,
            pending,
            seed_at,
            seed_native_tail,
            seed_tail_consumed,
            limits,
            held_at,
        })
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        // Book, stream and pending each have an independent owner import budget.
        struct Pending(crypto_domain::snapshot::SnapshotLimits, Format);
        impl<'de> serde::de::DeserializeSeed<'de> for Pending {
            type Value = Vec<Bar>;
            fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
                serde::de::DeserializeSeed::deserialize(
                    ReadVec::new(&mut Budget::new(self.0), self.1),
                    d,
                )
            }
        }
        body!(d, budget, format, OwnedHistorySnapshot, 14, {
            source_binding: Digest32 => Plain(PhantomData); Plain(PhantomData),
            schema: String => Plain(PhantomData); Plain(PhantomData),
            captured_at: Ts => Plain(PhantomData); Plain(PhantomData),
            symbol: Symbol => Plain(PhantomData); Plain(PhantomData),
            config_hash: Digest32 => Plain(PhantomData); Plain(PhantomData),
            history_start: Ts => Plain(PhantomData); Plain(PhantomData),
            book: BarBookSnapshot => OwnerSeed::new(budget.limits(), format); OwnerSeed::new(budget.limits(), format),
            stream: MapStreamSnapshot => OwnerSeed::new(budget.limits(), format); OwnerSeed::new(budget.limits(), format),
            pending: Vec<Bar> => Pending(budget.limits(), format); Pending(budget.limits(), format),
            seed_at: Ts => Plain(PhantomData); Plain(PhantomData),
            seed_native_tail: Option<Ts> => Plain(PhantomData); Plain(PhantomData),
            seed_tail_consumed: bool => Plain(PhantomData); Plain(PhantomData),
            limits: StreamLimits => Plain(PhantomData); Plain(PhantomData),
            held_at: Option<Ts> => Plain(PhantomData); Plain(PhantomData)
        })
    }
}
