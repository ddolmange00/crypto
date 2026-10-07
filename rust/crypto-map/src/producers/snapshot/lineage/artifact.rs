//! Fixed positional artifact slots retain every native revision and the original prefix deltas.
use super::*;
use crate::producers::snapshot::artifact::{Code, Compact, Enum, Ref, Slice, Value, Values};
use crypto_domain::ids::TouchId;
use serde::de::{DeserializeSeed, Error as _, SeqAccess, Visitor};
use serde::ser::SerializeSeq;
use serde::{Deserializer, Serializer};
use std::fmt;
mod bounded;

impl Compact for TouchRecord {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (self.touch_id.0, self.at.0).serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (id, at) = <(u64, i64)>::deserialize(deserializer)?;
        Ok(Self {
            touch_id: TouchId(id),
            at: Ts(at),
        })
    }
}
impl Compact for ReactionSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (self.at.0, self.magnitude.to_bits(), self.held).serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (at, bits, held) = <(i64, u64, bool)>::deserialize(deserializer)?;
        Ok(Self {
            at: Ts(at),
            magnitude: f64::from_bits(bits),
            held,
        })
    }
}
impl Compact for HeldFacts {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (Enum(self.direction), self.held_at.0, self.intact).serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (Enum(direction), at, intact) =
            <(Enum<crate::producers::HeldDirection>, i64, bool)>::deserialize(deserializer)?;
        Ok(Self {
            direction,
            held_at: Ts(at),
            intact,
        })
    }
}
impl Compact for MemberReactionSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (
            Enum(self.tf),
            Enum(self.kind),
            self.anchor.0,
            self.formed_at.0,
            Ref(&self.reaction),
        )
            .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (Enum(tf), Enum(kind), anchor, formed, Value(reaction)) =
            <(
                Enum<Tf>,
                Enum<crate::member::AnchorKind>,
                i64,
                i64,
                Value<ReactionSnapshot>,
            )>::deserialize(deserializer)?;
        Ok(Self {
            tf,
            kind,
            anchor: Px(anchor),
            formed_at: Ts(formed),
            reaction,
        })
    }
}
impl<T: Compact> Compact for PrefixDelta<T> {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (self.prefix, Slice(&self.tail)).serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (prefix, Values(tail)) = <(usize, Values<T>)>::deserialize(deserializer)?;
        Ok(Self { prefix, tail })
    }
}

#[derive(Serialize)]
struct RevisionView<'a>(
    u64,
    u64,
    Enum<Symbol>,
    Enum<LevelProducer>,
    Enum<Tf>,
    i64,
    i64,
    i64,
    i64,
    i64,
    i64,
    Ref<'a, PrefixDelta<TouchRecord>>,
    Ref<'a, PrefixDelta<ReactionSnapshot>>,
    Enum<StructuralRole>,
    u64,
    u32,
    i64,
    bool,
    Enum<Grade>,
    Ref<'a, PrefixDelta<MemberReactionSnapshot>>,
    Option<Ref<'a, HeldFacts>>,
    bool,
);
#[derive(Deserialize)]
struct RevisionWire(
    u64,
    u64,
    Enum<Symbol>,
    Enum<LevelProducer>,
    Enum<Tf>,
    i64,
    i64,
    i64,
    i64,
    i64,
    i64,
    Value<PrefixDelta<TouchRecord>>,
    Value<PrefixDelta<ReactionSnapshot>>,
    Enum<StructuralRole>,
    u64,
    u32,
    i64,
    bool,
    Enum<Grade>,
    Value<PrefixDelta<MemberReactionSnapshot>>,
    Option<Value<HeldFacts>>,
    bool,
);
impl Compact for RevisionSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        RevisionView(
            self.level_id.0,
            self.revision.0,
            Enum(self.symbol),
            Enum(self.producer),
            Enum(self.tf),
            self.lo.0,
            self.hi.0,
            self.mid.0,
            self.formed_at.0,
            self.confirmed_at.0,
            self.available_at.0,
            Ref(&self.touches),
            Ref(&self.reactions),
            Enum(self.role),
            self.reaction_x_hold.to_bits(),
            self.touch_fatigue,
            self.recency.0,
            self.blocking,
            Enum(self.grade),
            Ref(&self.member_reactions),
            self.held.as_ref().map(Ref),
            self.dissolved,
        )
        .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let RevisionWire(
            level,
            revision,
            Enum(symbol),
            Enum(producer),
            Enum(tf),
            lo,
            hi,
            mid,
            formed,
            confirmed,
            available,
            Value(touches),
            Value(reactions),
            Enum(role),
            strength,
            touch_fatigue,
            recency,
            blocking,
            Enum(grade),
            Value(member_reactions),
            held,
            dissolved,
        ) = RevisionWire::deserialize(deserializer)?;
        Ok(Self {
            level_id: LevelId(level),
            revision: Revision(revision),
            symbol,
            producer,
            tf,
            lo: Px(lo),
            hi: Px(hi),
            mid: Px(mid),
            formed_at: Ts(formed),
            confirmed_at: Ts(confirmed),
            available_at: Ts(available),
            touches,
            reactions,
            role,
            reaction_x_hold: f64::from_bits(strength),
            touch_fatigue,
            recency: Ts(recency),
            blocking,
            grade,
            member_reactions,
            held: held.map(|value| value.0),
            dissolved,
        })
    }
}
// Artifact-only scalar carry. Each encoded revision still produces exactly one native DTO.
// No vector tail is referenced or cloned; native expanded-prefix guards run unchanged.
const LINEAGE_ARTIFACT_SCHEMA: &str = "crypto.v3.LineageArtifact.v2";
const SCALAR_SLOTS: usize = 21;
const HELD_SLOT: usize = SCALAR_SLOTS;
const TOUCH_TAIL_SLOT: usize = HELD_SLOT + 1;
const REACTION_TAIL_SLOT: usize = TOUCH_TAIL_SLOT + 1;
const MEMBER_TAIL_SLOT: usize = REACTION_TAIL_SLOT + 1;
const FULL_SCALAR_MASK: u64 = (1 << TOUCH_TAIL_SLOT) - 1;
const KNOWN_MASK: u64 = (1 << (MEMBER_TAIL_SLOT + 1)) - 1;

#[derive(Clone, Copy)]
struct Scalars {
    // Signed integers use their exact two's-complement bits; floats retain to_bits().
    slots: [u64; SCALAR_SLOTS],
    held: Option<HeldFacts>,
}
impl Scalars {
    fn capture(r: &RevisionSnapshot) -> Self {
        Self {
            slots: [
                r.level_id.0,
                r.revision.0,
                u64::from(Code::code(r.symbol)),
                u64::from(Code::code(r.producer)),
                u64::from(Code::code(r.tf)),
                r.lo.0 as u64,
                r.hi.0 as u64,
                r.mid.0 as u64,
                r.formed_at.0 as u64,
                r.confirmed_at.0 as u64,
                r.available_at.0 as u64,
                r.touches.prefix as u64,
                r.reactions.prefix as u64,
                u64::from(Code::code(r.role)),
                r.reaction_x_hold.to_bits(),
                u64::from(r.touch_fatigue),
                r.recency.0 as u64,
                u64::from(r.blocking),
                u64::from(Code::code(r.grade)),
                r.member_reactions.prefix as u64,
                u64::from(r.dissolved),
            ],
            held: r.held,
        }
    }
    fn into_revision<E: serde::de::Error>(
        self,
        touches: Vec<TouchRecord>,
        reactions: Vec<ReactionSnapshot>,
        members: Vec<MemberReactionSnapshot>,
    ) -> Result<RevisionSnapshot, E> {
        let s = self.slots;
        Ok(RevisionSnapshot {
            level_id: LevelId(s[0]),
            revision: Revision(s[1]),
            symbol: read_code(s[2])?,
            producer: read_code(s[3])?,
            tf: read_code(s[4])?,
            lo: Px(s[5] as i64),
            hi: Px(s[6] as i64),
            mid: Px(s[7] as i64),
            formed_at: Ts(s[8] as i64),
            confirmed_at: Ts(s[9] as i64),
            available_at: Ts(s[10] as i64),
            touches: PrefixDelta {
                prefix: usize::try_from(s[11]).map_err(E::custom)?,
                tail: touches,
            },
            reactions: PrefixDelta {
                prefix: usize::try_from(s[12]).map_err(E::custom)?,
                tail: reactions,
            },
            role: read_code(s[13])?,
            reaction_x_hold: f64::from_bits(s[14]),
            touch_fatigue: u32::try_from(s[15]).map_err(E::custom)?,
            recency: Ts(s[16] as i64),
            blocking: read_bool(s[17])?,
            grade: read_code(s[18])?,
            member_reactions: PrefixDelta {
                prefix: usize::try_from(s[19]).map_err(E::custom)?,
                tail: members,
            },
            held: self.held,
            dissolved: read_bool(s[20])?,
        })
    }
}
fn read_code<T: Code, E: serde::de::Error>(value: u64) -> Result<T, E> {
    T::from_code(u8::try_from(value).map_err(E::custom)?)
        .ok_or_else(|| E::custom("unknown scalar carry enum code"))
}
fn read_bool<E: serde::de::Error>(value: u64) -> Result<bool, E> {
    match value {
        0 => Ok(false),
        1 => Ok(true),
        _ => Err(E::custom("invalid scalar carry bool bits")),
    }
}

struct RevisionCarry<'a> {
    current: &'a RevisionSnapshot,
    scalars: Scalars,
    previous: Option<Scalars>,
}
impl Serialize for RevisionCarry<'_> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let current = self.scalars;
        let mut mask = if self.previous.is_none() {
            FULL_SCALAR_MASK
        } else {
            0
        };
        if let Some(previous) = self.previous {
            for (index, (now, before)) in current.slots.iter().zip(previous.slots).enumerate() {
                if *now != before {
                    mask |= 1 << index;
                }
            }
            if current.held != previous.held {
                mask |= 1 << HELD_SLOT;
            }
        }
        for (slot, nonempty) in [
            (TOUCH_TAIL_SLOT, !self.current.touches.tail.is_empty()),
            (REACTION_TAIL_SLOT, !self.current.reactions.tail.is_empty()),
            (
                MEMBER_TAIL_SLOT,
                !self.current.member_reactions.tail.is_empty(),
            ),
        ] {
            if nonempty {
                mask |= 1 << slot;
            }
        }
        let mut seq = serializer.serialize_seq(Some(1 + mask.count_ones() as usize))?;
        seq.serialize_element(&mask)?;
        for (index, value) in current.slots.iter().enumerate() {
            if mask & (1 << index) != 0 {
                seq.serialize_element(value)?;
            }
        }
        if mask & (1 << HELD_SLOT) != 0 {
            seq.serialize_element(&current.held.as_ref().map(Ref))?;
        }
        if mask & (1 << TOUCH_TAIL_SLOT) != 0 {
            seq.serialize_element(&Slice(&self.current.touches.tail))?;
        }
        if mask & (1 << REACTION_TAIL_SLOT) != 0 {
            seq.serialize_element(&Slice(&self.current.reactions.tail))?;
        }
        if mask & (1 << MEMBER_TAIL_SLOT) != 0 {
            seq.serialize_element(&Slice(&self.current.member_reactions.tail))?;
        }
        seq.end()
    }
}
struct RevisionsCarry<'a>(&'a [RevisionSnapshot]);
impl Serialize for RevisionsCarry<'_> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut seq = serializer.serialize_seq(Some(self.0.len()))?;
        let mut previous = None;
        for current in self.0 {
            let scalars = Scalars::capture(current);
            seq.serialize_element(&RevisionCarry {
                current,
                scalars,
                previous,
            })?;
            previous = Some(scalars);
        }
        seq.end()
    }
}

struct RevisionSeed(Option<Scalars>);
impl<'de> DeserializeSeed<'de> for RevisionSeed {
    type Value = RevisionSnapshot;
    fn deserialize<D: Deserializer<'de>>(self, deserializer: D) -> Result<Self::Value, D::Error> {
        deserializer.deserialize_seq(self)
    }
}
impl<'de> Visitor<'de> for RevisionSeed {
    type Value = RevisionSnapshot;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("explicit scalar carry revision")
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
        let mask: u64 = required(&mut seq)?;
        if mask & !KNOWN_MASK != 0
            || (self.0.is_none() && mask & FULL_SCALAR_MASK != FULL_SCALAR_MASK)
        {
            return Err(A::Error::custom(
                "unknown scalar mask or incomplete first revision",
            ));
        }
        // The initial full-mask check guarantees every initial slot is overwritten.
        let mut scalars = self.0.unwrap_or(Scalars {
            slots: [0; SCALAR_SLOTS],
            held: None,
        });
        for (index, value) in scalars.slots.iter_mut().enumerate() {
            if mask & (1 << index) != 0 {
                *value = required(&mut seq)?;
            }
        }
        if mask & (1 << HELD_SLOT) != 0 {
            scalars.held = required::<_, Option<Value<HeldFacts>>>(&mut seq)?.map(|value| value.0);
        }
        let touches = read_tail(&mut seq, mask, TOUCH_TAIL_SLOT)?;
        let reactions = read_tail(&mut seq, mask, REACTION_TAIL_SLOT)?;
        let members = read_tail(&mut seq, mask, MEMBER_TAIL_SLOT)?;
        end(&mut seq)?;
        scalars.into_revision(touches, reactions, members)
    }
}
fn required<'de, A: SeqAccess<'de>, T: Deserialize<'de>>(seq: &mut A) -> Result<T, A::Error> {
    seq.next_element()?
        .ok_or_else(|| A::Error::custom("missing compact lineage slot"))
}
fn end<'de, A: SeqAccess<'de>>(seq: &mut A) -> Result<(), A::Error> {
    if seq.next_element::<serde::de::IgnoredAny>()?.is_some() {
        return Err(A::Error::custom("extra compact lineage slot"));
    }
    Ok(())
}
fn read_tail<'de, A: SeqAccess<'de>, T: Compact>(
    seq: &mut A,
    mask: u64,
    slot: usize,
) -> Result<Vec<T>, A::Error> {
    if mask & (1 << slot) == 0 {
        return Ok(Vec::new());
    }
    let Values(tail) = required(seq)?;
    if tail.is_empty() {
        return Err(A::Error::custom("empty tail must not carry a presence bit"));
    }
    Ok(tail)
}
struct Revisions(Vec<RevisionSnapshot>);
impl<'de> Deserialize<'de> for Revisions {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct Records;
        impl<'de> Visitor<'de> for Records {
            type Value = Revisions;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("one scalar carry record per revision")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                // No untrusted size_hint reservation and no variable-tail carry or expansion.
                let mut rows = Vec::new();
                let mut previous = None;
                while let Some(row) = seq.next_element_seed(RevisionSeed(previous))? {
                    previous = Some(Scalars::capture(&row));
                    rows.push(row);
                }
                Ok(Revisions(rows))
            }
        }
        deserializer.deserialize_seq(Records)
    }
}

#[derive(Clone, Copy)]
enum LineageHeader {
    Legacy(u32),
    Carry,
}
impl<'de> Deserialize<'de> for LineageHeader {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct Header;
        impl<'de> Visitor<'de> for Header {
            type Value = LineageHeader;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("legacy lineage encoding or explicit artifact v2 schema")
            }
            fn visit_u64<E: serde::de::Error>(self, value: u64) -> Result<Self::Value, E> {
                Ok(LineageHeader::Legacy(
                    u32::try_from(value).map_err(E::custom)?,
                ))
            }
            fn visit_i64<E: serde::de::Error>(self, value: i64) -> Result<Self::Value, E> {
                self.visit_u64(u64::try_from(value).map_err(E::custom)?)
            }
            fn visit_str<E: serde::de::Error>(self, value: &str) -> Result<Self::Value, E> {
                if value != LINEAGE_ARTIFACT_SCHEMA {
                    return Err(E::custom("unknown lineage artifact schema"));
                }
                Ok(LineageHeader::Carry)
            }
        }
        deserializer.deserialize_any(Header)
    }
}
impl Compact for LineageSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (
            LINEAGE_ARTIFACT_SCHEMA,
            self.encoding,
            self.level_id.0,
            Enum(self.producer),
            RevisionsCarry(&self.revisions),
        )
            .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct Lineage;
        impl<'de> Visitor<'de> for Lineage {
            type Value = LineageSnapshot;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("legacy or scalar carry lineage artifact")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let header: LineageHeader = required(&mut seq)?;
                let encoding = match header {
                    LineageHeader::Legacy(encoding) => encoding,
                    LineageHeader::Carry => required(&mut seq)?,
                };
                let level = required(&mut seq)?;
                let Enum(producer) = required(&mut seq)?;
                let revisions = match header {
                    LineageHeader::Legacy(_) => {
                        required::<_, Values<RevisionSnapshot>>(&mut seq)?.0
                    }
                    LineageHeader::Carry => required::<_, Revisions>(&mut seq)?.0,
                };
                end(&mut seq)?;
                Ok(LineageSnapshot {
                    encoding,
                    level_id: LevelId(level),
                    producer,
                    revisions,
                })
            }
        }
        deserializer.deserialize_seq(Lineage)
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut crate::producers::snapshot::artifact::Budget,
        format: crate::producers::snapshot::artifact::Format,
    ) -> Result<Self, D::Error> {
        bounded::read(d, budget, format)
    }
}
