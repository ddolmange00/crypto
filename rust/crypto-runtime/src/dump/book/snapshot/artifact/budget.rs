//! Explicit per-owner logical allocation accounting; no global or format-supplied limits.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use serde::de::{DeserializeSeed, Error as _};

#[derive(Clone, Copy)]
pub(crate) enum Format {
    Native,
    Artifact,
}
pub(crate) struct Budget {
    limits: SnapshotLimits,
    entries: usize,
    text: usize,
}
impl Budget {
    pub(crate) fn limits(&self) -> SnapshotLimits {
        self.limits
    }
    pub(crate) fn new(limits: SnapshotLimits) -> Self {
        Self {
            limits,
            entries: 0,
            text: 0,
        }
    }
    pub(crate) fn charge<E: serde::de::Error>(&mut self, count: usize) -> Result<(), E> {
        self.entries = self
            .entries
            .checked_add(count)
            .filter(|n| *n <= self.limits.max_entries)
            .ok_or_else(|| E::custom("native history decode entry bound"))?;
        Ok(())
    }
    pub(crate) fn check_hint<E: serde::de::Error>(&self, hint: Option<usize>) -> Result<(), E> {
        if hint.is_some_and(|n| n > self.limits.max_entries.saturating_sub(self.entries)) {
            return Err(E::custom("native history decode entry bound"));
        }
        Ok(())
    }
    pub(crate) fn reserve<T, E: serde::de::Error>(&self, rows: &mut Vec<T>) -> Result<(), E> {
        if rows.len() == rows.capacity() {
            let next = rows
                .capacity()
                .saturating_mul(2)
                .max(rows.len().saturating_add(1))
                .min(self.limits.max_entries);
            rows.try_reserve_exact(next.saturating_sub(rows.len()))
                .map_err(E::custom)?;
        }
        Ok(())
    }
    pub(crate) fn check_rows<E: serde::de::Error>(&self, count: usize) -> Result<(), E> {
        if count > self.limits.max_entries {
            return Err(E::custom("native history decode entry bound"));
        }
        Ok(())
    }
    fn charge_text<E: serde::de::Error>(&mut self, count: usize) -> Result<(), E> {
        self.text = self
            .text
            .checked_add(count)
            .filter(|n| *n <= self.limits.max_string_bytes)
            .ok_or_else(|| E::custom("native history decode string bound"))?;
        Ok(())
    }
}
pub(crate) struct Plain<T>(pub PhantomData<T>);
impl<'de, T: Deserialize<'de>> DeserializeSeed<'de> for Plain<T> {
    type Value = T;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<T, D::Error> {
        T::deserialize(d)
    }
}
pub(crate) struct ReadSeed<'a, T> {
    pub budget: &'a mut Budget,
    pub format: Format,
    pub marker: PhantomData<T>,
}
impl<'a, T> ReadSeed<'a, T> {
    pub(crate) fn new(budget: &'a mut Budget, format: Format) -> Self {
        Self {
            budget,
            format,
            marker: PhantomData,
        }
    }
}
impl<'de, T: Artifact + Deserialize<'de>> DeserializeSeed<'de> for ReadSeed<'_, T> {
    type Value = T;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<T, D::Error> {
        T::read_bounded(d, self.budget, self.format)
    }
}
pub(crate) struct ReadVec<'a, T> {
    pub budget: &'a mut Budget,
    pub format: Format,
    pub weight: usize,
    pub marker: PhantomData<T>,
}
pub(crate) struct PlainVec<'a, T> {
    pub budget: &'a mut Budget,
    pub marker: PhantomData<T>,
}
impl<'a, T> ReadVec<'a, T> {
    pub(crate) fn new(budget: &'a mut Budget, format: Format) -> Self {
        Self {
            budget,
            format,
            weight: 1,
            marker: PhantomData,
        }
    }
}
impl<'a, T> PlainVec<'a, T> {
    pub(crate) fn new(budget: &'a mut Budget) -> Self {
        Self {
            budget,
            marker: PhantomData,
        }
    }
}
struct Charged<'a, S> {
    budget: &'a mut Budget,
    seed: S,
}
impl<'de, S: DeserializeSeed<'de>> DeserializeSeed<'de> for Charged<'_, S> {
    type Value = S::Value;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        self.budget.charge::<D::Error>(1)?;
        self.seed.deserialize(d)
    }
}
impl<'de, T: Deserialize<'de>> DeserializeSeed<'de> for PlainVec<'_, T> {
    type Value = Vec<T>;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        struct Rows<'a, T>(PlainVec<'a, T>);
        impl<'de, T: Deserialize<'de>> Visitor<'de> for Rows<'_, T> {
            type Value = Vec<T>;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("caller-bounded native entries")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                self.0.budget.check_hint(seq.size_hint())?;
                let mut rows = Vec::new();
                while let Some(row) = seq.next_element_seed(Charged {
                    budget: &mut *self.0.budget,
                    seed: Plain::<T>(PhantomData),
                })? {
                    self.0.budget.reserve(&mut rows)?;
                    rows.push(row);
                }
                Ok(rows)
            }
        }
        d.deserialize_seq(Rows(self))
    }
}
impl<'de, T: Artifact + Deserialize<'de>> DeserializeSeed<'de> for ReadVec<'_, T> {
    type Value = Vec<T>;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        struct Rows<'a, T>(ReadVec<'a, T>);
        struct Element<'a, T>(ReadVec<'a, T>, usize);
        impl<'de, T: Artifact + Deserialize<'de>> DeserializeSeed<'de> for Element<'_, T> {
            type Value = T;
            fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<T, D::Error> {
                self.0
                    .budget
                    .check_rows::<D::Error>(self.1.saturating_add(1))?;
                self.0.budget.charge::<D::Error>(self.0.weight)?;
                T::read_bounded(d, self.0.budget, self.0.format)
            }
        }
        impl<'de, T: Artifact + Deserialize<'de>> Visitor<'de> for Rows<'_, T> {
            type Value = Vec<T>;
            fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str("caller-bounded artifact entries")
            }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                if self.0.weight == 0 {
                    if let Some(n) = seq.size_hint() {
                        self.0.budget.check_rows(n)?;
                    }
                } else {
                    self.0.budget.check_hint(seq.size_hint())?;
                }
                let mut rows = Vec::new();
                while let Some(row) = seq.next_element_seed(Element(
                    ReadVec::<T> {
                        budget: &mut *self.0.budget,
                        format: self.0.format,
                        weight: self.0.weight,
                        marker: PhantomData,
                    },
                    rows.len(),
                ))? {
                    self.0.budget.reserve(&mut rows)?;
                    rows.push(row);
                }
                Ok(rows)
            }
        }
        d.deserialize_seq(Rows(self))
    }
}
pub(crate) struct Text<'a>(pub &'a mut Budget);
impl<'de> Visitor<'de> for Text<'_> {
    type Value = String;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("caller-bounded schema string")
    }
    fn visit_str<E: serde::de::Error>(self, value: &str) -> Result<String, E> {
        self.0.charge_text(value.len())?;
        Ok(value.to_owned())
    }
}
impl<'de> DeserializeSeed<'de> for Text<'_> {
    type Value = String;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<String, D::Error> {
        d.deserialize_str(self)
    }
}
pub(crate) fn required_seed<'de, A: SeqAccess<'de>, S: DeserializeSeed<'de>>(
    seq: &mut A,
    seed: S,
) -> Result<S::Value, A::Error> {
    seq.next_element_seed(seed)?
        .ok_or_else(|| A::Error::custom("missing bounded native slot"))
}
// Native maps retain their original named DTO schema and reject duplicate/unknown fields.
macro_rules! fields {
    ($map:ident, {$($field:ident : $ty:ty => $seed:expr),+ $(,)?}) => {{
        $(let mut $field: Option<$ty> = None;)+
        while let Some(key) = $map.next_key::<String>()? {
            match key.as_str() {
                $(stringify!($field) => {
                    if $field.is_some() { return Err(<A::Error as serde::de::Error>::duplicate_field(stringify!($field))); }
                    $field = Some($map.next_value_seed($seed)?);
                },)+
                _ => return Err(<A::Error as serde::de::Error>::unknown_field(&key, &[$(stringify!($field)),+])),
            }
        }
        ($($field.ok_or_else(|| <A::Error as serde::de::Error>::missing_field(stringify!($field)))?,)+)
    }};
}
pub(crate) use fields;
pub(crate) struct Maybe<'a, T>(pub ReadSeed<'a, T>);
impl<'de, T: Artifact + Deserialize<'de>> Visitor<'de> for Maybe<'_, T> {
    type Value = Option<T>;
    fn expecting(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("original optional bounded owner")
    }
    fn visit_none<E: serde::de::Error>(self) -> Result<Self::Value, E> {
        Ok(None)
    }
    fn visit_unit<E: serde::de::Error>(self) -> Result<Self::Value, E> {
        Ok(None)
    }
    fn visit_some<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        self.0.deserialize(d).map(Some)
    }
}
impl<'de, T: Artifact + Deserialize<'de>> DeserializeSeed<'de> for Maybe<'_, T> {
    type Value = Option<T>;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        d.deserialize_option(self)
    }
}

pub(crate) struct OwnerSeed<T> {
    limits: SnapshotLimits,
    format: Format,
    marker: PhantomData<T>,
}
impl<T> OwnerSeed<T> {
    pub(crate) fn new(limits: SnapshotLimits, format: Format) -> Self {
        Self {
            limits,
            format,
            marker: PhantomData,
        }
    }
}
impl<'de, T: Artifact + Deserialize<'de>> DeserializeSeed<'de> for OwnerSeed<T> {
    type Value = T;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<T, D::Error> {
        T::read_bounded(d, &mut Budget::new(self.limits), self.format)
    }
}
pub(crate) struct PlainOwnerVec<T>(pub SnapshotLimits, pub PhantomData<T>);
impl<'de, T: Deserialize<'de>> DeserializeSeed<'de> for PlainOwnerVec<T> {
    type Value = Vec<T>;
    fn deserialize<D: Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        PlainVec::<T>::new(&mut Budget::new(self.0)).deserialize(d)
    }
}
// Only the private artifact reader uses positional slots. Canonical DTO serialization stays named.
macro_rules! body {
    ($d:ident, $budget:ident, $format:ident, $owner:ident, $slots:expr, {$($field:ident : $ty:ty => $native:expr ; $artifact:expr),+ $(,)?}) => {{
        struct Body<'a> { budget: &'a mut Budget, format: Format }
        impl<'de> Visitor<'de> for Body<'_> {
            type Value = $owner;
            fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { f.write_str("caller-bounded native owner") }
            fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Self::Value, A::Error> {
                let $budget = self.budget;
                let $format = self.format;
                let _ = $format;
                $(let $field: $ty = required_seed(&mut seq, $artifact)?;)+
                if seq.next_element::<serde::de::IgnoredAny>()?.is_some() { return Err(<A::Error as serde::de::Error>::custom("extra bounded native slot")); }
                Ok($owner { $($field),+ })
            }
            fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
                let $budget = self.budget;
                let $format = self.format;
                let _ = $format;
                let ($($field,)+) = fields!(map, {$($field: $ty => $native),+});
                Ok($owner { $($field),+ })
            }
        }
        match $format {
            Format::Native => $d.deserialize_map(Body { budget: $budget, format: $format }),
            Format::Artifact => $d.deserialize_tuple($slots, Body { budget: $budget, format: $format }),
        }
    }};
}
pub(crate) use body;
