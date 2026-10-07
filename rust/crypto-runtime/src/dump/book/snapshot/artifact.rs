//! Streaming artifact adapters. Canonical DTO serde, retention, and restore guards are unchanged.
use std::fmt;
use std::marker::PhantomData;

use super::*;
use crypto_data::bars::{
    BarIntervalKey, BarStatus, Coverage, DerivedIntervalSnapshot, EmptyIntervalSemantics,
    SealedDayRange,
};
use crypto_map::producers::{deserialize_bar_fields_artifact, serialize_bar_fields_artifact};
use serde::de::{MapAccess, SeqAccess, Visitor};
use serde::ser::SerializeSeq;
use serde::{Deserializer, Serializer};
mod budget;
pub(crate) use budget::{
    Budget, Format, Maybe, OwnerSeed, Plain, PlainOwnerVec, PlainVec, ReadSeed, ReadVec, Text,
    body, fields, required_seed,
};

pub(crate) trait Artifact: Sized {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error>;
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error>;
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        _: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error>
    where
        Self: Deserialize<'de>,
    {
        match format {
            Format::Native => Self::deserialize(d),
            Format::Artifact => Self::read(d),
        }
    }
}
pub(crate) struct Ref<'a, T>(pub &'a T);
impl<T: Artifact> Serialize for Ref<'_, T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        self.0.write(serializer)
    }
}
pub(crate) struct Value<T>(pub T);
impl<'de, T: Artifact> Deserialize<'de> for Value<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        T::read(deserializer).map(Self)
    }
}
pub(crate) struct Slice<'a, T>(pub &'a [T]);
impl<T: Artifact> Serialize for Slice<'_, T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut seq = serializer.serialize_seq(Some(self.0.len()))?;
        for value in self.0 {
            seq.serialize_element(&Ref(value))?;
        }
        seq.end()
    }
}
pub(crate) struct Values<T>(pub Vec<T>);
impl<'de, T: Artifact> Deserialize<'de> for Values<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct Items<T>(PhantomData<T>);
        impl<'de, T: Artifact> Visitor<'de> for Items<T> {
            type Value = Values<T>;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("compact native artifact records")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let mut values = Vec::new();
                while let Some(Value(value)) = seq.next_element()? {
                    values.push(value);
                }
                Ok(Values(values))
            }
        }
        deserializer.deserialize_seq(Items(PhantomData))
    }
}
impl Artifact for BarFields {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serialize_bar_fields_artifact(self, serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserialize_bar_fields_artifact(deserializer)
    }
}
impl Artifact for Bar {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serialize_bar_fields_artifact(self, serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        use serde::de::Error as _;
        Self::try_from(deserialize_bar_fields_artifact(deserializer)?).map_err(D::Error::custom)
    }
}
impl Artifact for BarBookTfSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (self.tf, Slice(&self.bars)).serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (tf, Values(bars)) = <(Tf, Values<BarFields>)>::deserialize(deserializer)?;
        Ok(Self { tf, bars })
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        body!(d, budget, format, BarBookTfSnapshot, 2, {
            tf: Tf => Plain(PhantomData); Plain(PhantomData),
            bars: Vec<BarFields> => ReadVec::new(budget, format); ReadVec::new(budget, format)
        })
    }
}
#[derive(Serialize)]
struct IntervalView<'a>(
    SeriesId,
    Tf,
    Ts,
    bool,
    bool,
    Coverage,
    BarStatus,
    Option<Ref<'a, BarFields>>,
);
#[derive(Deserialize)]
struct IntervalWire(
    SeriesId,
    Tf,
    Ts,
    bool,
    bool,
    Coverage,
    BarStatus,
    Option<Value<BarFields>>,
);
impl Artifact for DerivedIntervalSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        IntervalView(
            self.series_id,
            self.tf,
            self.open_time,
            self.late,
            self.revises,
            self.coverage,
            self.status,
            self.bar.as_ref().map(Ref),
        )
        .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let IntervalWire(series_id, tf, open_time, late, revises, coverage, status, bar) =
            IntervalWire::deserialize(deserializer)?;
        Ok(Self {
            series_id,
            tf,
            open_time,
            late,
            revises,
            coverage,
            status,
            bar: bar.map(|value| value.0),
        })
    }
}
#[derive(Serialize)]
struct AggregatorView<'a>(
    u32,
    SeriesId,
    Tf,
    SeriesId,
    EmptyIntervalSemantics,
    &'a [Tf],
    Slice<'a, BarFields>,
    Option<Ts>,
    &'a [BarIntervalKey],
    Slice<'a, DerivedIntervalSnapshot>,
    &'a [SealedDayRange],
    Option<Ts>,
);
#[derive(Deserialize)]
struct AggregatorWire(
    u32,
    SeriesId,
    Tf,
    SeriesId,
    EmptyIntervalSemantics,
    Vec<Tf>,
    Values<BarFields>,
    Option<Ts>,
    Vec<BarIntervalKey>,
    Values<DerivedIntervalSnapshot>,
    Vec<SealedDayRange>,
    Option<Ts>,
);
impl Artifact for BarAggregatorSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        AggregatorView(
            self.schema_version,
            self.source,
            self.source_tf,
            self.derived_series,
            self.semantics,
            &self.derived_tfs,
            Slice(&self.minutes),
            self.first_minute,
            &self.pending,
            Slice(&self.materialized),
            &self.sealed,
            self.boundary,
        )
        .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let AggregatorWire(
            schema_version,
            source,
            source_tf,
            derived_series,
            semantics,
            derived_tfs,
            Values(minutes),
            first_minute,
            pending,
            Values(materialized),
            sealed,
            boundary,
        ) = AggregatorWire::deserialize(deserializer)?;
        Ok(Self {
            schema_version,
            source,
            source_tf,
            derived_series,
            semantics,
            derived_tfs,
            minutes,
            first_minute,
            pending,
            materialized,
            sealed,
            boundary,
        })
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        body!(d, budget, format, BarAggregatorSnapshot, 12, {
            schema_version: u32 => Plain(PhantomData); Plain(PhantomData),
            source: SeriesId => Plain(PhantomData); Plain(PhantomData),
            source_tf: Tf => Plain(PhantomData); Plain(PhantomData),
            derived_series: SeriesId => Plain(PhantomData); Plain(PhantomData),
            semantics: EmptyIntervalSemantics => Plain(PhantomData); Plain(PhantomData),
            derived_tfs: Vec<Tf> => PlainVec::new(budget); PlainVec::new(budget),
            minutes: Vec<BarFields> => ReadVec::new(budget, format); ReadVec::new(budget, format),
            first_minute: Option<Ts> => Plain(PhantomData); Plain(PhantomData),
            pending: Vec<BarIntervalKey> => PlainVec::new(budget); PlainVec::new(budget),
            materialized: Vec<DerivedIntervalSnapshot> => ReadVec::new(budget, format); ReadVec::new(budget, format),
            sealed: Vec<SealedDayRange> => PlainVec::new(budget); PlainVec::new(budget),
            boundary: Option<Ts> => Plain(PhantomData); Plain(PhantomData)
        })
    }
}
#[derive(Serialize)]
struct BookView<'a>(
    &'a str,
    SeriesId,
    Ts,
    Ref<'a, BarAggregatorSnapshot>,
    Slice<'a, BarBookTfSnapshot>,
    &'a [UnreadSpanSnapshot],
    Option<Ts>,
);
#[derive(Deserialize)]
struct BookWire(
    String,
    SeriesId,
    Ts,
    Value<BarAggregatorSnapshot>,
    Values<BarBookTfSnapshot>,
    Vec<UnreadSpanSnapshot>,
    Option<Ts>,
);
impl Artifact for BarBookSnapshot {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        BookView(
            &self.schema,
            self.source,
            self.captured_at,
            Ref(&self.aggregator),
            Slice(&self.series),
            &self.unread,
            self.latest_minute_close,
        )
        .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let BookWire(
            schema,
            source,
            captured_at,
            Value(aggregator),
            Values(series),
            unread,
            latest_minute_close,
        ) = BookWire::deserialize(deserializer)?;
        Ok(Self {
            schema,
            source,
            captured_at,
            aggregator,
            series,
            unread,
            latest_minute_close,
        })
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        body!(d, budget, format, BarBookSnapshot, 7, {
            schema: String => Text(budget); Text(budget),
            source: SeriesId => Plain(PhantomData); Plain(PhantomData),
            captured_at: Ts => Plain(PhantomData); Plain(PhantomData),
            aggregator: BarAggregatorSnapshot => ReadSeed::new(budget, format); ReadSeed::new(budget, format),
            series: Vec<BarBookTfSnapshot> => ReadVec::new(budget, format); ReadVec::new(budget, format),
            unread: Vec<UnreadSpanSnapshot> => ReadVec::new(budget, Format::Native); ReadVec::new(budget, Format::Native),
            latest_minute_close: Option<Ts> => Plain(PhantomData); Plain(PhantomData)
        })
    }
}

impl Artifact for UnreadSpanSnapshot {
    fn write<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        self.serialize(s)
    }
    fn read<'de, D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        Self::deserialize(d)
    }
    fn read_bounded<'de, D: Deserializer<'de>>(
        d: D,
        budget: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error> {
        body!(d, budget, format, UnreadSpanSnapshot, 4, {
            t0_us: i64 => Plain(PhantomData); Plain(PhantomData),
            t1_us: i64 => Plain(PhantomData); Plain(PhantomData),
            kind: UnreadKindSnapshot => Plain(PhantomData); Plain(PhantomData),
            reason: String => Text(budget); Text(budget)
        })
    }
}
