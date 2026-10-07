//! Caller-bounded reader for the unchanged native timeline fields.
use super::*;
use crate::producers::snapshot::artifact::{
    Budget, Compact, Format, Plain, PlainVec, ReadVec, fields, required_seed,
};
use serde::de::{Error as _, MapAccess, SeqAccess, Visitor};
use serde::{Deserializer, Serializer};
use std::{fmt, marker::PhantomData};
impl Compact for (Ts, Vec<MemberKey>) {
    fn write<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        self.serialize(s)
    }
    fn read<'de, D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        Self::deserialize(d)
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        _: Format,
    ) -> Result<Self, D::Error> {
        struct Scheduled<'a>(&'a mut Budget);
        impl<'de> Visitor<'de> for Scheduled<'_> {
            type Value = (Ts, Vec<MemberKey>);
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("bounded scheduled retirement")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let at = required_seed(&mut seq, Plain(PhantomData))?;
                let keys = required_seed(&mut seq, PlainVec::<MemberKey>::new(self.0))?;
                if seq.next_element::<serde::de::IgnoredAny>()?.is_some() {
                    return Err(A::Error::custom("extra scheduled retirement slot"));
                }
                Ok((at, keys))
            }
        }
        d.deserialize_tuple(2, Scheduled(budget))
    }
}
impl Compact for TimelineSnapshot {
    fn write<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        self.serialize(s)
    }
    fn read<'de, D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        Self::deserialize(d)
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        _: Format,
    ) -> Result<Self, D::Error> {
        struct Timeline<'a>(&'a mut Budget);
        impl<'de> Visitor<'de> for Timeline<'_> {
            type Value = TimelineSnapshot;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("bounded original timeline")
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
                let (scheduled, naked) = fields!(map, {
                    scheduled: Vec<(Ts, Vec<MemberKey>)> => ReadVec::<(Ts, Vec<MemberKey>)>::new(&mut *self.0, Format::Native), naked: Vec<NakedWatch> => PlainVec::<NakedWatch>::new(self.0)
                });
                Ok(TimelineSnapshot { scheduled, naked })
            }
        }
        d.deserialize_map(Timeline(budget))
    }
}
