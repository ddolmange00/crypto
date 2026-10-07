//! Raw recurrence bits and every retained bar are positional only in the artifact view.
use super::*;
use crate::producers::snapshot::artifact::{
    Budget, Format, Plain, ReadSeed, ReadVec, Text, fields, required_seed,
};
use crate::producers::snapshot::artifact::{Compact, Enum, Ref, Slice, Value, Values};
use serde::de::{DeserializeSeed, Error as _, MapAccess, SeqAccess, Visitor};
use serde::{Deserializer, Serializer};
use std::{fmt, marker::PhantomData};

impl Compact for RawFloatSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_u64(self.0)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        u64::deserialize(deserializer).map(Self)
    }
}
impl Compact for WilderStateSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (
            &self.schema,
            self.period,
            Slice(&self.seed),
            self.atr.as_ref().map(Ref),
        )
            .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (schema, period, Values(seed), atr) = <(
            String,
            u32,
            Values<RawFloatSnapshot>,
            Option<Value<RawFloatSnapshot>>,
        )>::deserialize(deserializer)?;
        Ok(Self {
            schema,
            period,
            seed,
            atr: atr.map(|value| value.0),
        })
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        struct Wilder<'a>(&'a mut Budget, Format);
        impl<'de> Visitor<'de> for Wilder<'_> {
            type Value = WilderStateSnapshot;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("bounded original Wilder state")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let schema = required_seed(&mut seq, Text(&mut *self.0))?;
                let period = required_seed(&mut seq, Plain(PhantomData))?;
                let seed =
                    required_seed(&mut seq, ReadVec::<RawFloatSnapshot>::new(self.0, self.1))?;
                let atr: Option<Value<RawFloatSnapshot>> = seq
                    .next_element()?
                    .ok_or_else(|| A::Error::custom("missing Wilder atr"))?;
                if seq.next_element::<serde::de::IgnoredAny>()?.is_some() {
                    return Err(A::Error::custom("extra Wilder slot"));
                }
                Ok(WilderStateSnapshot {
                    schema,
                    period,
                    seed,
                    atr: atr.map(|v| v.0),
                })
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
                let (schema, period, seed, atr) = fields!(map, {
                    schema: String => Text(&mut *self.0), period: u32 => Plain(PhantomData), seed: Vec<RawFloatSnapshot> => ReadVec::<RawFloatSnapshot>::new(&mut *self.0, Format::Native), atr: Option<RawFloatSnapshot> => Plain(PhantomData)
                });
                Ok(WilderStateSnapshot {
                    schema,
                    period,
                    seed,
                    atr,
                })
            }
        }
        match format {
            Format::Native => d.deserialize_map(Wilder(budget, format)),
            Format::Artifact => d.deserialize_tuple(4, Wilder(budget, format)),
        }
    }
}
impl Compact for OwnedSeriesSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (
            Enum(self.tf),
            Slice(&self.bars),
            Slice(&self.atr),
            Ref(&self.wilder),
        )
            .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (Enum(tf), Values(bars), Values(atr), Value(wilder)) =
            <(
                Enum<Tf>,
                Values<Bar>,
                Values<Option<RawFloatSnapshot>>,
                Value<WilderStateSnapshot>,
            )>::deserialize(deserializer)?;
        Ok(Self {
            tf,
            bars,
            atr,
            wilder,
        })
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        struct Series<'a>(&'a mut Budget, Format);
        impl<'de> Visitor<'de> for Series<'_> {
            type Value = OwnedSeriesSnapshot;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("bounded original series")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let Enum(tf) = seq
                    .next_element()?
                    .ok_or_else(|| A::Error::custom("missing series tf"))?;
                let bars = required_seed(&mut seq, ReadVec::<Bar>::new(&mut *self.0, self.1))?;
                let atr = required_seed(
                    &mut seq,
                    ReadVec::<Option<RawFloatSnapshot>>::new(&mut *self.0, self.1),
                )?;
                let wilder = required_seed(
                    &mut seq,
                    ReadSeed::<WilderStateSnapshot>::new(self.0, self.1),
                )?;
                if seq.next_element::<serde::de::IgnoredAny>()?.is_some() {
                    return Err(A::Error::custom("extra series slot"));
                }
                Ok(OwnedSeriesSnapshot {
                    tf,
                    bars,
                    atr,
                    wilder,
                })
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
                let (tf, bars, atr, wilder) = fields!(map, {
                    tf: Tf => Plain(PhantomData), bars: Vec<Bar> => ReadVec::<Bar>::new(&mut *self.0, Format::Native), atr: Vec<Option<RawFloatSnapshot>> => ReadVec::<Option<RawFloatSnapshot>>::new(&mut *self.0, Format::Native), wilder: WilderStateSnapshot => ReadSeed::<WilderStateSnapshot>::new(&mut *self.0, Format::Native)
                });
                Ok(OwnedSeriesSnapshot {
                    tf,
                    bars,
                    atr,
                    wilder,
                })
            }
        }
        match format {
            Format::Native => d.deserialize_map(Series(budget, format)),
            Format::Artifact => d.deserialize_tuple(4, Series(budget, format)),
        }
    }
}
impl Compact for OwnedSeriesSetSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        Slice(&self.series).serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Values::deserialize(deserializer).map(|Values(series)| Self { series })
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        if matches!(format, Format::Artifact) {
            return ReadVec::<OwnedSeriesSnapshot>::new(budget, format)
                .deserialize(d)
                .map(|series| Self { series });
        }
        struct Set<'a>(&'a mut Budget);
        impl<'de> Visitor<'de> for Set<'_> {
            type Value = OwnedSeriesSetSnapshot;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("bounded native series set")
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
                let (series,) = fields!(map, { series: Vec<OwnedSeriesSnapshot> => ReadVec::<OwnedSeriesSnapshot>::new(self.0, Format::Native) });
                Ok(OwnedSeriesSetSnapshot { series })
            }
        }
        d.deserialize_map(Set(budget))
    }
}
