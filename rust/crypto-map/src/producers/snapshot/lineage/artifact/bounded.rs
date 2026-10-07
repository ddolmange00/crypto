//! Full logical prefix accounting before each original record/tail is decoded or allocated.
use super::*;
use crate::producers::snapshot::artifact::{Budget, Format, Plain, ReadVec, fields, required_seed};
use serde::de::MapAccess;
use std::marker::PhantomData;

#[derive(Clone, Copy)]
enum RecordFormat {
    Native,
    Legacy,
    Carry,
}
struct Prefix<'a, T> {
    budget: &'a mut Budget,
    previous: usize,
    format: Format,
    marker: PhantomData<T>,
}
impl<'de, T: Compact + Deserialize<'de>> DeserializeSeed<'de> for Prefix<'_, T> {
    type Value = PrefixDelta<T>;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        match self.format {
            Format::Native => d.deserialize_map(self),
            Format::Artifact => d.deserialize_tuple(2, self),
        }
    }
}
impl<'de, T: Compact + Deserialize<'de>> Visitor<'de> for Prefix<'_, T> {
    type Value = PrefixDelta<T>;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("original bounded prefix then tail")
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
        let prefix: usize = required(&mut seq)?;
        if prefix > self.previous {
            return Err(A::Error::custom(
                "snapshot prefix exceeds previous revision",
            ));
        }
        self.budget.charge(prefix)?;
        let tail = required_seed(
            &mut seq,
            ReadVec::<T> {
                budget: self.budget,
                format: self.format,
                weight: 1,
                marker: PhantomData,
            },
        )?;
        end(&mut seq)?;
        Ok(PrefixDelta { prefix, tail })
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
        // The original native writer always emits prefix before tail.
        if map.next_key::<String>()?.as_deref() != Some("prefix") {
            return Err(A::Error::custom("native prefix field/order differs"));
        }
        let prefix: usize = map.next_value()?;
        if prefix > self.previous {
            return Err(A::Error::custom(
                "snapshot prefix exceeds previous revision",
            ));
        }
        self.budget.charge(prefix)?;
        if map.next_key::<String>()?.as_deref() != Some("tail") {
            return Err(A::Error::custom("native tail field/order differs"));
        }
        let tail = map.next_value_seed(ReadVec::<T> {
            budget: self.budget,
            format: Format::Native,
            weight: 1,
            marker: PhantomData,
        })?;
        if map.next_key::<String>()?.is_some() {
            return Err(A::Error::custom("extra native prefix field"));
        }
        Ok(PrefixDelta { prefix, tail })
    }
}
#[derive(Deserialize)]
struct ExactFloat(#[serde(with = "crate::producers::snapshot::exact_float")] f64);
struct Revision<'a> {
    budget: &'a mut Budget,
    previous: Option<Scalars>,
    lengths: [usize; 3],
    format: RecordFormat,
}
impl<'de> DeserializeSeed<'de> for Revision<'_> {
    type Value = RevisionSnapshot;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        self.budget.charge::<D::Error>(1)?;
        match self.format {
            RecordFormat::Native => d.deserialize_map(self),
            RecordFormat::Legacy => d.deserialize_tuple(22, self),
            RecordFormat::Carry => d.deserialize_seq(self),
        }
    }
}
impl<'de> Visitor<'de> for Revision<'_> {
    type Value = RevisionSnapshot;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("caller-bounded original revision")
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
        if matches!(self.format, RecordFormat::Carry) {
            let mask: u64 = required(&mut seq)?;
            if mask & !KNOWN_MASK != 0
                || (self.previous.is_none() && mask & FULL_SCALAR_MASK != FULL_SCALAR_MASK)
            {
                return Err(A::Error::custom(
                    "unknown scalar mask or incomplete first revision",
                ));
            }
            let mut scalars = self.previous.unwrap_or(Scalars {
                slots: [0; SCALAR_SLOTS],
                held: None,
            });
            for (index, value) in scalars.slots.iter_mut().enumerate() {
                if mask & (1 << index) != 0 {
                    *value = required(&mut seq)?;
                }
            }
            if mask & (1 << HELD_SLOT) != 0 {
                scalars.held = required::<_, Option<Value<HeldFacts>>>(&mut seq)?.map(|v| v.0);
            }
            let prefixes =
                [scalars.slots[11], scalars.slots[12], scalars.slots[19]].map(usize::try_from);
            let prefixes = [
                prefixes[0].as_ref().copied().map_err(A::Error::custom)?,
                prefixes[1].as_ref().copied().map_err(A::Error::custom)?,
                prefixes[2].as_ref().copied().map_err(A::Error::custom)?,
            ];
            for (prefix, previous) in prefixes.into_iter().zip(self.lengths) {
                if prefix > previous {
                    return Err(A::Error::custom(
                        "snapshot prefix exceeds previous revision",
                    ));
                }
                self.budget.charge(prefix)?;
            }
            let touches =
                tail::<A, TouchRecord>(&mut seq, mask, TOUCH_TAIL_SLOT, &mut *self.budget)?;
            let reactions =
                tail::<A, ReactionSnapshot>(&mut seq, mask, REACTION_TAIL_SLOT, &mut *self.budget)?;
            let members =
                tail::<A, MemberReactionSnapshot>(&mut seq, mask, MEMBER_TAIL_SLOT, self.budget)?;
            end(&mut seq)?;
            return scalars.into_revision(touches, reactions, members);
        }
        let level_id = LevelId(required(&mut seq)?);
        let revision = crypto_domain::ids::Revision(required(&mut seq)?);
        let Enum(symbol) = required(&mut seq)?;
        let Enum(producer) = required(&mut seq)?;
        let Enum(tf) = required(&mut seq)?;
        let lo = Px(required(&mut seq)?);
        let hi = Px(required(&mut seq)?);
        let mid = Px(required(&mut seq)?);
        let formed_at = Ts(required(&mut seq)?);
        let confirmed_at = Ts(required(&mut seq)?);
        let available_at = Ts(required(&mut seq)?);
        let touches = required_seed(
            &mut seq,
            Prefix::<TouchRecord> {
                budget: &mut *self.budget,
                previous: self.lengths[0],
                format: Format::Artifact,
                marker: PhantomData,
            },
        )?;
        let reactions = required_seed(
            &mut seq,
            Prefix::<ReactionSnapshot> {
                budget: &mut *self.budget,
                previous: self.lengths[1],
                format: Format::Artifact,
                marker: PhantomData,
            },
        )?;
        let Enum(role) = required(&mut seq)?;
        let reaction_x_hold = f64::from_bits(required(&mut seq)?);
        let touch_fatigue = required(&mut seq)?;
        let recency = Ts(required(&mut seq)?);
        let blocking = required(&mut seq)?;
        let Enum(grade) = required(&mut seq)?;
        let member_reactions = required_seed(
            &mut seq,
            Prefix::<MemberReactionSnapshot> {
                budget: self.budget,
                previous: self.lengths[2],
                format: Format::Artifact,
                marker: PhantomData,
            },
        )?;
        let held = required::<_, Option<Value<HeldFacts>>>(&mut seq)?.map(|v| v.0);
        let dissolved = required(&mut seq)?;
        end(&mut seq)?;
        Ok(RevisionSnapshot {
            level_id,
            revision,
            symbol,
            producer,
            tf,
            lo,
            hi,
            mid,
            formed_at,
            confirmed_at,
            available_at,
            touches,
            reactions,
            role,
            reaction_x_hold,
            touch_fatigue,
            recency,
            blocking,
            grade,
            member_reactions,
            held,
            dissolved,
        })
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
        let (
            level_id,
            revision,
            symbol,
            producer,
            tf,
            lo,
            hi,
            mid,
            formed_at,
            confirmed_at,
            available_at,
            touches,
            reactions,
            role,
            strength,
            touch_fatigue,
            recency,
            blocking,
            grade,
            member_reactions,
            held,
            dissolved,
        ) = fields!(map, {
            level_id: LevelId => Plain(PhantomData), revision: crypto_domain::ids::Revision => Plain(PhantomData), symbol: Symbol => Plain(PhantomData), producer: LevelProducer => Plain(PhantomData), tf: Tf => Plain(PhantomData),
            lo: Px => Plain(PhantomData), hi: Px => Plain(PhantomData), mid: Px => Plain(PhantomData), formed_at: Ts => Plain(PhantomData), confirmed_at: Ts => Plain(PhantomData), available_at: Ts => Plain(PhantomData),
            touches: PrefixDelta<TouchRecord> => Prefix::<TouchRecord> { budget: &mut *self.budget, previous: self.lengths[0], format: Format::Native, marker: PhantomData },
            reactions: PrefixDelta<ReactionSnapshot> => Prefix::<ReactionSnapshot> { budget: &mut *self.budget, previous: self.lengths[1], format: Format::Native, marker: PhantomData },
            role: StructuralRole => Plain(PhantomData), reaction_x_hold: ExactFloat => Plain(PhantomData), touch_fatigue: u32 => Plain(PhantomData), recency: Ts => Plain(PhantomData), blocking: bool => Plain(PhantomData), grade: Grade => Plain(PhantomData),
            member_reactions: PrefixDelta<MemberReactionSnapshot> => Prefix::<MemberReactionSnapshot> { budget: &mut *self.budget, previous: self.lengths[2], format: Format::Native, marker: PhantomData },
            held: Option<HeldFacts> => Plain(PhantomData), dissolved: bool => Plain(PhantomData)
        });
        Ok(RevisionSnapshot {
            level_id,
            revision,
            symbol,
            producer,
            tf,
            lo,
            hi,
            mid,
            formed_at,
            confirmed_at,
            available_at,
            touches,
            reactions,
            role,
            reaction_x_hold: strength.0,
            touch_fatigue,
            recency,
            blocking,
            grade,
            member_reactions,
            held,
            dissolved,
        })
    }
}
fn tail<'de, A: SeqAccess<'de>, T: Compact + Deserialize<'de>>(
    seq: &mut A,
    mask: u64,
    bit: usize,
    budget: &mut Budget,
) -> Result<Vec<T>, A::Error> {
    if mask & (1 << bit) == 0 {
        return Ok(Vec::new());
    }
    let rows = required_seed(
        seq,
        ReadVec::<T> {
            budget,
            format: Format::Artifact,
            weight: 1,
            marker: PhantomData,
        },
    )?;
    if rows.is_empty() {
        return Err(A::Error::custom("empty tail must not carry a presence bit"));
    }
    Ok(rows)
}
struct Records<'a>(&'a mut Budget, RecordFormat);
impl<'de> DeserializeSeed<'de> for Records<'_> {
    type Value = Vec<RevisionSnapshot>;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        d.deserialize_seq(self)
    }
}
impl<'de> Visitor<'de> for Records<'_> {
    type Value = Vec<RevisionSnapshot>;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("bounded original revisions")
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
        self.0.check_hint(seq.size_hint())?;
        let mut rows = Vec::new();
        let mut previous = None;
        let mut lengths = [0; 3];
        while let Some(row) = seq.next_element_seed(Revision {
            budget: &mut *self.0,
            previous,
            lengths,
            format: self.1,
        })? {
            let next = [
                row.touches.prefix.checked_add(row.touches.tail.len()),
                row.reactions.prefix.checked_add(row.reactions.tail.len()),
                row.member_reactions
                    .prefix
                    .checked_add(row.member_reactions.tail.len()),
            ]
            .map(|n| n.ok_or_else(|| A::Error::custom("native prefix length overflow")));
            let next = [
                next[0].as_ref().copied().map_err(A::Error::custom)?,
                next[1].as_ref().copied().map_err(A::Error::custom)?,
                next[2].as_ref().copied().map_err(A::Error::custom)?,
            ];
            previous = Some(Scalars::capture(&row));
            self.0.reserve(&mut rows)?;
            rows.push(row);
            lengths = next;
        }
        Ok(rows)
    }
}
pub(super) fn read<'de, D: Deserializer<'de>>(
    d: D,
    budget: &mut Budget,
    format: Format,
) -> Result<LineageSnapshot, D::Error> {
    struct Lineage<'a>(&'a mut Budget);
    impl<'de> Visitor<'de> for Lineage<'_> {
        type Value = LineageSnapshot;
        fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
            f.write_str("bounded original lineage")
        }
        fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
            let header: LineageHeader = required(&mut seq)?;
            let encoding = match header {
                LineageHeader::Legacy(v) => v,
                LineageHeader::Carry => required(&mut seq)?,
            };
            let level_id = LevelId(required(&mut seq)?);
            let Enum(producer) = required(&mut seq)?;
            let revisions = required_seed(
                &mut seq,
                Records(
                    self.0,
                    match header {
                        LineageHeader::Legacy(_) => RecordFormat::Legacy,
                        LineageHeader::Carry => RecordFormat::Carry,
                    },
                ),
            )?;
            end(&mut seq)?;
            Ok(LineageSnapshot {
                encoding,
                level_id,
                producer,
                revisions,
            })
        }
        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
            let (encoding, level_id, producer, revisions) = fields!(map, {
                encoding: u32 => Plain(PhantomData), level_id: LevelId => Plain(PhantomData), producer: LevelProducer => Plain(PhantomData), revisions: Vec<RevisionSnapshot> => Records(self.0, RecordFormat::Native)
            });
            Ok(LineageSnapshot {
                encoding,
                level_id,
                producer,
                revisions,
            })
        }
    }
    match format {
        Format::Native => d.deserialize_map(Lineage(budget)),
        Format::Artifact => d.deserialize_seq(Lineage(budget)),
    }
}
