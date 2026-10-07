//! Only lineage wire is compacted. Mutable zones and index order retain their native values.
use super::*;
use crate::producers::snapshot::artifact::{
    Budget, Compact, Format, Plain, PlainVec, ReadVec, Slice, Values, fields, required_seed,
};
use crate::producers::swing::{HeldState, Touch};
use crypto_domain::level::StructuralRole;
use crypto_domain::num::Px;
use serde::de::{Error as _, MapAccess, SeqAccess, Visitor};
use serde::{Deserializer, Serializer};
use std::{fmt, marker::PhantomData};

impl Compact for ZoneBookSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (&self.zones, Slice(&self.lineages), &self.member_zone).serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (zones, Values(lineages), member_zone) = <(
            Vec<ZoneState>,
            Values<LineageSnapshot>,
            Vec<(MemberKey, usize)>,
        )>::deserialize(deserializer)?;
        Ok(Self {
            zones,
            lineages,
            member_zone,
        })
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        struct Book<'a>(&'a mut Budget, Format);
        impl<'de> Visitor<'de> for Book<'_> {
            type Value = ZoneBookSnapshot;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("bounded zone book")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let zones = required_seed(
                    &mut seq,
                    ReadVec::<ZoneState> {
                        budget: &mut *self.0,
                        format: Format::Native,
                        weight: 1,
                        marker: PhantomData,
                    },
                )?;
                let lineages = required_seed(
                    &mut seq,
                    ReadVec::<LineageSnapshot> {
                        budget: &mut *self.0,
                        format: self.1,
                        weight: 0,
                        marker: PhantomData,
                    },
                )?;
                let member_zone = required_seed(
                    &mut seq,
                    PlainVec::<(MemberKey, usize)> {
                        budget: self.0,
                        marker: PhantomData,
                    },
                )?;
                if seq.next_element::<serde::de::IgnoredAny>()?.is_some() {
                    return Err(A::Error::custom("extra zone book slot"));
                }
                Ok(ZoneBookSnapshot {
                    zones,
                    lineages,
                    member_zone,
                })
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
                let (zones, lineages, member_zone) = fields!(map, {
                    zones: Vec<ZoneState> => ReadVec::<ZoneState> { budget: &mut *self.0, format: Format::Native, weight: 1, marker: PhantomData },
                    lineages: Vec<LineageSnapshot> => ReadVec::<LineageSnapshot> { budget: &mut *self.0, format: Format::Native, weight: 0, marker: PhantomData },
                    member_zone: Vec<(MemberKey, usize)> => PlainVec::<(MemberKey, usize)> { budget: &mut *self.0, marker: PhantomData }
                });
                Ok(ZoneBookSnapshot {
                    zones,
                    lineages,
                    member_zone,
                })
            }
        }
        match format {
            Format::Native => d.deserialize_map(Book(budget, format)),
            Format::Artifact => d.deserialize_tuple(3, Book(budget, format)),
        }
    }
}
impl Compact for ZoneState {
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
        struct Zone<'a>(&'a mut Budget);
        impl<'de> Visitor<'de> for Zone<'_> {
            type Value = ZoneState;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("bounded native zone")
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
                let (
                    level_id,
                    producer,
                    confirmed_at,
                    formed_at,
                    role,
                    members,
                    touches,
                    held,
                    band,
                    rep_tf,
                    dissolved,
                    changed,
                ) = fields!(map, {
                    level_id: LevelId => Plain(PhantomData), producer: LevelProducer => Plain(PhantomData),
                    confirmed_at: Ts => Plain(PhantomData), formed_at: Ts => Plain(PhantomData), role: StructuralRole => Plain(PhantomData),
                    members: Vec<ZoneMember> => PlainVec::<ZoneMember> { budget: &mut *self.0, marker: PhantomData },
                    touches: Vec<Touch> => PlainVec::<Touch> { budget: &mut *self.0, marker: PhantomData },
                    held: Option<HeldState> => Plain(PhantomData), band: (Px, Px) => Plain(PhantomData), rep_tf: Tf => Plain(PhantomData),
                    dissolved: bool => Plain(PhantomData), changed: bool => Plain(PhantomData)
                });
                Ok(ZoneState {
                    level_id,
                    producer,
                    confirmed_at,
                    formed_at,
                    role,
                    members,
                    touches,
                    held,
                    band,
                    rep_tf,
                    dissolved,
                    changed,
                })
            }
        }
        d.deserialize_map(Zone(budget))
    }
}
