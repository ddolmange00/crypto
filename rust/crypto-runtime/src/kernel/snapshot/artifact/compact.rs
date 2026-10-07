//! Artifact v2 borrows native owners. Canonical KernelStateSections serde remains v1.
//! Both original writers put schema first, followed by steps/cut/sections[/companion].
//! This streaming reader checks that version before selecting the typed section decoder.
use super::*;
use crate::dump::book::artifact::{
    Artifact, Budget, Format, Plain, ReadSeed, ReadVec, Slice, Value, Values, body, fields,
    required_seed,
};
use crypto_domain::snapshot::SnapshotLimits;
use serde::de::{DeserializeSeed, Error as _, MapAccess, SeqAccess, Visitor};
use serde::{Deserializer, Serializer};
use std::fmt;
use std::marker::PhantomData;

#[derive(Serialize)]
struct SectionsView<'a>(
    &'a str,
    &'a str,
    RunKey,
    Ts,
    &'a KernelStateBinding,
    &'a DecisionStateSnapshot,
    &'a LedgerTaskSnapshot,
    &'a KernelBooksSnapshot,
    &'a KernelInputSnapshot,
    &'a KernelAuxSnapshot,
    Slice<'a, DriverHistorySnapshot>,
);
#[derive(Deserialize)]
struct SectionsWire(
    String,
    String,
    RunKey,
    Ts,
    KernelStateBinding,
    DecisionStateSnapshot,
    LedgerTaskSnapshot,
    KernelBooksSnapshot,
    KernelInputSnapshot,
    KernelAuxSnapshot,
    Values<DriverHistorySnapshot>,
);
impl Artifact for KernelStateSections {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        SectionsView(
            &self.schema,
            &self.engine,
            self.run_key,
            self.captured_at,
            &self.binding,
            &self.decision,
            &self.ledger,
            &self.books,
            &self.inputs,
            &self.auxiliary,
            Slice(&self.history),
        )
        .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let SectionsWire(
            schema,
            engine,
            run_key,
            captured_at,
            binding,
            decision,
            ledger,
            books,
            inputs,
            auxiliary,
            Values(history),
        ) = SectionsWire::deserialize(deserializer)?;
        Ok(Self {
            schema,
            engine,
            run_key,
            captured_at,
            binding,
            decision,
            ledger,
            books,
            inputs,
            auxiliary,
            history,
        })
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        body!(d, budget, format, KernelStateSections, 11, {
            schema: String => Plain(PhantomData); Plain(PhantomData),
            engine: String => Plain(PhantomData); Plain(PhantomData),
            run_key: RunKey => Plain(PhantomData); Plain(PhantomData),
            captured_at: Ts => Plain(PhantomData); Plain(PhantomData),
            binding: KernelStateBinding => Plain(PhantomData); Plain(PhantomData),
            decision: DecisionStateSnapshot => Plain(PhantomData); Plain(PhantomData),
            ledger: LedgerTaskSnapshot => Plain(PhantomData); Plain(PhantomData),
            books: KernelBooksSnapshot => Plain(PhantomData); Plain(PhantomData),
            inputs: KernelInputSnapshot => Plain(PhantomData); Plain(PhantomData),
            auxiliary: KernelAuxSnapshot => Plain(PhantomData); Plain(PhantomData),
            history: Vec<DriverHistorySnapshot> => ReadVec::new(budget, format); ReadVec::new(budget, format)
        })
    }
}

pub(super) struct DecodedFile<C> {
    pub completed_steps: u64,
    pub last_cut: Option<DecisionTapePosition>,
    pub sections: KernelStateSections,
    pub companion: Option<C>,
}
fn next<'de, A: MapAccess<'de>, T: Deserialize<'de>>(
    map: &mut A,
    name: &'static str,
) -> Result<T, A::Error> {
    if map.next_key::<String>()?.as_deref() != Some(name) {
        return Err(A::Error::custom(format!(
            "authenticated artifact field/order differs: {name}"
        )));
    }
    map.next_value()
}
pub(super) fn read_file<'de, D: Deserializer<'de>, C: Deserialize<'de>>(
    deserializer: D,
    with_companion: bool,
) -> Result<DecodedFile<C>, D::Error> {
    read_file_impl(deserializer, with_companion, None)
}
pub(super) struct FileSeed<C> {
    pub with_companion: bool,
    pub owner_limits: SnapshotLimits,
    pub marker: PhantomData<C>,
}
impl<'de, C: Deserialize<'de>> DeserializeSeed<'de> for FileSeed<C> {
    type Value = DecodedFile<C>;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        read_file_impl(d, self.with_companion, Some(self.owner_limits))
    }
}
fn read_file_impl<'de, D: Deserializer<'de>, C: Deserialize<'de>>(
    deserializer: D,
    with_companion: bool,
    owner_limits: Option<SnapshotLimits>,
) -> Result<DecodedFile<C>, D::Error> {
    struct File<C> {
        with_companion: bool,
        owner_limits: Option<SnapshotLimits>,
        marker: PhantomData<C>,
    }
    impl<'de, C: Deserialize<'de>> Visitor<'de> for File<C> {
        type Value = DecodedFile<C>;
        fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
            f.write_str("authenticated kernel artifact v1 or v2")
        }
        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
            let schema: String = next(&mut map, "schema")?;
            let (legacy, compact) = if self.with_companion {
                (
                    companion::LEGACY_COMPANION_SCHEMA,
                    companion::COMPANION_SCHEMA,
                )
            } else {
                (LEGACY_FILE_SCHEMA, FILE_SCHEMA)
            };
            if schema != legacy && schema != compact {
                return Err(A::Error::custom("authenticated artifact version differs"));
            }
            let completed_steps = next(&mut map, "completed_steps")?;
            let last_cut = next(&mut map, "last_cut")?;
            let sections = if let Some(limits) = self.owner_limits {
                if map.next_key::<String>()?.as_deref() != Some("sections") {
                    return Err(A::Error::custom(
                        "authenticated artifact field/order differs: sections",
                    ));
                }
                map.next_value_seed(ReadSeed::<KernelStateSections>::new(
                    &mut Budget::new(limits),
                    if schema == legacy {
                        Format::Native
                    } else {
                        Format::Artifact
                    },
                ))?
            } else if schema == legacy {
                next(&mut map, "sections")?
            } else {
                next::<_, Value<KernelStateSections>>(&mut map, "sections")?.0
            };
            let companion = if self.with_companion {
                Some(next(&mut map, "companion")?)
            } else {
                None
            };
            if map.next_key::<String>()?.is_some() {
                return Err(A::Error::custom("extra authenticated artifact field"));
            }
            Ok(DecodedFile {
                completed_steps,
                last_cut,
                sections,
                companion,
            })
        }
    }
    deserializer.deserialize_map(File {
        with_companion,
        owner_limits,
        marker: PhantomData,
    })
}
