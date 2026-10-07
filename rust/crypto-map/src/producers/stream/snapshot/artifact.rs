//! Owned stream uses the same lossless private book wire as borrowed replay.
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
    Symbol,
    Px,
    Digest32,
    StreamLimits,
    Ref<'a, OwnedSeriesSetSnapshot>,
    Ref<'a, ZoneBookSnapshot>,
    &'a TimelineSnapshot,
    Option<Ts>,
    u32,
);
#[derive(Deserialize)]
struct Wire(
    String,
    Ts,
    Symbol,
    Px,
    Digest32,
    StreamLimits,
    Value<OwnedSeriesSetSnapshot>,
    Value<ZoneBookSnapshot>,
    TimelineSnapshot,
    Option<Ts>,
    u32,
);
impl MapStreamSnapshot {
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
                self.symbol,
                self.tick,
                self.policy,
                self.limits,
                Ref(&self.series),
                Ref(&self.book),
                &self.timeline,
                self.at,
                self.unscaled,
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
            symbol,
            tick,
            policy,
            limits,
            Value(series),
            Value(book),
            timeline,
            at,
            unscaled,
        ) = read_versioned(deserializer)?;
        Ok(Self {
            schema,
            captured_at,
            symbol,
            tick,
            policy,
            limits,
            series,
            book,
            timeline,
            at,
            unscaled,
        })
    }
}
struct Stream<'a>(&'a mut Budget, Format);
impl<'de> DeserializeSeed<'de> for Stream<'_> {
    type Value = MapStreamSnapshot;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        match self.1 {
            Format::Native => d.deserialize_map(self),
            Format::Artifact => d.deserialize_tuple(11, self),
        }
    }
}
impl<'de> Visitor<'de> for Stream<'_> {
    type Value = MapStreamSnapshot;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("bounded original map stream")
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
        let schema = required_seed(&mut seq, Text(&mut *self.0))?;
        let captured_at = required_seed(&mut seq, Plain(PhantomData))?;
        let symbol = required_seed(&mut seq, Plain(PhantomData))?;
        let tick = required_seed(&mut seq, Plain(PhantomData))?;
        let policy = required_seed(&mut seq, Plain(PhantomData))?;
        let limits = required_seed(&mut seq, Plain(PhantomData))?;
        let series = required_seed(
            &mut seq,
            ReadSeed::<OwnedSeriesSetSnapshot>::new(&mut *self.0, Format::Artifact),
        )?;
        let book = required_seed(
            &mut seq,
            ReadSeed::<ZoneBookSnapshot>::new(&mut *self.0, Format::Artifact),
        )?;
        let timeline = required_seed(
            &mut seq,
            ReadSeed::<TimelineSnapshot>::new(self.0, Format::Native),
        )?;
        let at = required_seed(&mut seq, Plain(PhantomData))?;
        let unscaled = required_seed(&mut seq, Plain(PhantomData))?;
        if seq.next_element::<serde::de::IgnoredAny>()?.is_some() {
            return Err(A::Error::custom("extra map stream slot"));
        }
        Ok(MapStreamSnapshot {
            schema,
            captured_at,
            symbol,
            tick,
            policy,
            limits,
            series,
            book,
            timeline,
            at,
            unscaled,
        })
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
        let (
            schema,
            captured_at,
            symbol,
            tick,
            policy,
            limits,
            series,
            book,
            timeline,
            at,
            unscaled,
        ) = fields!(map, {
            schema: String => Text(&mut *self.0), captured_at: Ts => Plain(PhantomData), symbol: Symbol => Plain(PhantomData), tick: Px => Plain(PhantomData), policy: Digest32 => Plain(PhantomData), limits: StreamLimits => Plain(PhantomData),
            series: OwnedSeriesSetSnapshot => ReadSeed::<OwnedSeriesSetSnapshot>::new(&mut *self.0, Format::Native), book: ZoneBookSnapshot => ReadSeed::<ZoneBookSnapshot>::new(&mut *self.0, Format::Native), timeline: TimelineSnapshot => ReadSeed::<TimelineSnapshot>::new(&mut *self.0, Format::Native), at: Option<Ts> => Plain(PhantomData), unscaled: u32 => Plain(PhantomData)
        });
        Ok(MapStreamSnapshot {
            schema,
            captured_at,
            symbol,
            tick,
            policy,
            limits,
            series,
            book,
            timeline,
            at,
            unscaled,
        })
    }
}
impl Compact for MapStreamSnapshot {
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
            Format::Native => Stream(budget, format).deserialize(d),
            Format::Artifact => versioned(d, Stream(budget, format)),
        }
    }
}
