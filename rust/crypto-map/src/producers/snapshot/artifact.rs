//! Artifact-only positional encoding. Native/canonical serde implementations are unchanged.
use std::fmt;
use std::marker::PhantomData;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::level::{Grade, LevelProducer, StructuralRole};
use crypto_domain::num::{Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use serde::de::{Error as _, SeqAccess, Visitor};
use serde::ser::SerializeSeq;
use serde::{Deserialize, Deserializer, Serialize, Serializer};

use crate::member::AnchorKind;
use crate::producers::HeldDirection;
mod budget;
pub(crate) use budget::{
    Budget, Format, Plain, PlainVec, ReadSeed, ReadVec, Text, fields, required_seed, versioned,
};

pub(crate) trait Compact: Sized {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error>;
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error>;
    fn read_bounded<'de, D: Deserializer<'de>>(
        deserializer: D,
        _: &mut Budget,
        format: Format,
    ) -> Result<Self, D::Error>
    where
        Self: Deserialize<'de>,
    {
        match format {
            Format::Native => Self::deserialize(deserializer),
            Format::Artifact => Self::read(deserializer),
        }
    }
}
pub(crate) struct Ref<'a, T>(pub &'a T);
impl<T: Compact> Serialize for Ref<'_, T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        self.0.write(serializer)
    }
}
pub(crate) struct Value<T>(pub T);
impl<'de, T: Compact> Deserialize<'de> for Value<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        T::read(deserializer).map(Self)
    }
}
pub(crate) struct Slice<'a, T>(pub &'a [T]);
impl<T: Compact> Serialize for Slice<'_, T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut seq = serializer.serialize_seq(Some(self.0.len()))?;
        for value in self.0 {
            seq.serialize_element(&Ref(value))?;
        }
        seq.end()
    }
}
pub(crate) struct Values<T>(pub Vec<T>);
impl<'de, T: Compact> Deserialize<'de> for Values<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct Items<T>(PhantomData<T>);
        impl<'de, T: Compact> Visitor<'de> for Items<T> {
            type Value = Values<T>;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("compact artifact records")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                // Never trust the unvalidated encoded length for an allocation.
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

/// A version is checked before the body is decoded; no untagged buffering or retry pass.
pub(crate) fn read_versioned<'de, D: Deserializer<'de>, T: Deserialize<'de>>(
    deserializer: D,
) -> Result<T, D::Error> {
    struct Version<T>(PhantomData<T>);
    impl<'de, T: Deserialize<'de>> Visitor<'de> for Version<T> {
        type Value = T;
        fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
            f.write_str("compact producer artifact version 1 and body")
        }
        fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<T, A::Error> {
            if seq.next_element::<u32>()? != Some(1) {
                return Err(A::Error::custom(
                    "unsupported compact producer artifact version",
                ));
            }
            let body = seq
                .next_element()?
                .ok_or_else(|| A::Error::invalid_length(1, &self))?;
            if seq.next_element::<serde::de::IgnoredAny>()?.is_some() {
                return Err(A::Error::invalid_length(3, &self));
            }
            Ok(body)
        }
    }
    deserializer.deserialize_tuple(2, Version(PhantomData))
}

/// Codes belong only to this versioned artifact, never to canonical enums or order APIs.
pub(crate) trait Code: Copy {
    fn code(self) -> u8;
    fn from_code(code: u8) -> Option<Self>;
}
pub(crate) struct Enum<T>(pub T);
impl<T: Code> Serialize for Enum<T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_u8(self.0.code())
    }
}
impl<'de, T: Code> Deserialize<'de> for Enum<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let code = u8::deserialize(deserializer)?;
        T::from_code(code)
            .map(Self)
            .ok_or_else(|| D::Error::custom("unknown compact enum code"))
    }
}
macro_rules! codes {
    ($ty:ty, $($variant:ident = $code:literal),+ $(,)?) => {
        impl Code for $ty {
            fn code(self) -> u8 { match self { $(Self::$variant => $code),+ } }
            fn from_code(code: u8) -> Option<Self> {
                match code { $($code => Some(Self::$variant)),+, _ => None }
            }
        }
    };
}
codes!(Symbol, BTC = 0, ETH = 1, SOL = 2, XRP = 3, BNB = 4);
codes!(
    Tf,
    M1 = 0,
    M5 = 1,
    M15 = 2,
    H1 = 3,
    H4 = 4,
    D1 = 5,
    W1 = 6,
    MO1 = 7
);
codes!(
    LevelProducer,
    SwingPivot = 0,
    VolumeProfile = 1,
    PeriodLevel = 2,
    NakedPoc = 3,
    IndicatorLine = 4
);
codes!(StructuralRole, Support = 0, Resistance = 1);
codes!(Grade, Major = 0, Minor = 1);
codes!(AnchorKind, High = 0, Low = 1, Center = 2);
codes!(HeldDirection, Up = 0, Down = 1);
codes!(Venue, BinanceUm = 0, Kraken = 1, Hyperliquid = 2);
codes!(SeriesOrigin, Native = 0, Derived = 1);

impl Compact for SeriesId {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (Enum(self.venue), Enum(self.symbol), Enum(self.origin)).serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (Enum(venue), Enum(symbol), Enum(origin)) =
            <(Enum<Venue>, Enum<Symbol>, Enum<SeriesOrigin>)>::deserialize(deserializer)?;
        Ok(Self {
            venue,
            symbol,
            origin,
        })
    }
}
impl Compact for BarFields {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        (
            Ref(&self.series_id),
            Enum(self.tf),
            self.open_time.0,
            self.open.0,
            self.high.0,
            self.low.0,
            self.close.0,
            self.volume.0,
            self.finalized,
            self.bar_source_revision,
            self.late,
        )
            .serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (
            Value(series_id),
            Enum(tf),
            open_time,
            open,
            high,
            low,
            close,
            volume,
            finalized,
            bar_source_revision,
            late,
        ) = <(
            Value<SeriesId>,
            Enum<Tf>,
            i64,
            i64,
            i64,
            i64,
            i64,
            i128,
            bool,
            u32,
            bool,
        )>::deserialize(deserializer)?;
        Ok(Self {
            series_id,
            tf,
            open_time: Ts(open_time),
            open: Px(open),
            high: Px(high),
            low: Px(low),
            close: Px(close),
            volume: Vol(volume),
            finalized,
            bar_source_revision,
            late,
        })
    }
}
impl Compact for Bar {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        BarFields::write(self, serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Self::try_from(BarFields::read(deserializer)?).map_err(D::Error::custom)
    }
}
impl<T: Compact> Compact for Option<T> {
    fn write<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        self.as_ref().map(Ref).serialize(serializer)
    }
    fn read<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Option::<Value<T>>::deserialize(deserializer).map(|value| value.map(|value| value.0))
    }
}

/// Artifact-only bar slots shared by owned map and bar-book views. The enclosing artifact
/// supplies the version; canonical BarFields serde and the domain constructor are unchanged.
pub fn serialize_bar_fields_artifact<S: Serializer>(
    fields: &BarFields,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    fields.write(serializer)
}
pub fn deserialize_bar_fields_artifact<'de, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<BarFields, D::Error> {
    BarFields::read(deserializer)
}
