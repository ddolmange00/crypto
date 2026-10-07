//! Incremental serde visitor over authenticated, bounded columnar events. No whole Value tree.
use super::token::{Token, TokenKind, TokenSource};
use super::{CheckpointError, CheckpointLimits, Result};
use serde::de::{self, DeserializeOwned, DeserializeSeed, Visitor};

pub(super) struct TypedSeed<T>(pub std::marker::PhantomData<T>);
impl<'de, T: DeserializeOwned> DeserializeSeed<'de> for TypedSeed<T> {
    type Value = T;
    fn deserialize<D: de::Deserializer<'de>>(
        self,
        deserializer: D,
    ) -> std::result::Result<T, D::Error> {
        T::deserialize(deserializer)
    }
}
pub(super) fn read_with_seed<S, T>(
    source: &mut impl TokenSource,
    limits: CheckpointLimits,
    seed: S,
) -> Result<T>
where
    S: for<'de> DeserializeSeed<'de, Value = T>,
{
    limits.validate()?;
    let mut decoder = Decoder {
        source,
        depth: 0,
        limits,
    };
    let value = seed.deserialize(&mut decoder)?;
    if decoder.depth != 0 || decoder.source.peek()?.is_some() {
        return Err(fail("trailing or unfinished native state"));
    }
    Ok(value)
}

fn fail(message: &str) -> CheckpointError {
    CheckpointError::Format(message.into())
}

struct Decoder<'a, S> {
    source: &'a mut S,
    depth: usize,
    limits: CheckpointLimits,
}
impl<S: TokenSource> Decoder<'_, S> {
    fn enter(&mut self) -> Result<()> {
        if self.depth >= self.limits.max_depth {
            return Err(CheckpointError::Limit("nesting depth"));
        }
        self.depth += 1;
        Ok(())
    }
    fn end(&mut self, kind: TokenKind) -> Result<()> {
        if self.source.take()?.kind() != kind {
            return Err(fail("container end differs"));
        }
        Ok(())
    }
    fn container<'de, V: Visitor<'de>>(
        &mut self,
        len: Option<u64>,
        map: bool,
        visitor: V,
    ) -> Result<V::Value> {
        if len.is_some_and(|n| n > self.limits.max_tokens) {
            return Err(CheckpointError::Limit("container length"));
        }
        self.enter()?;
        let mut access = Container {
            decoder: self,
            expected: len,
            count: 0,
            map,
            value_due: false,
            done: false,
        };
        let value = if map {
            visitor.visit_map(&mut access)?
        } else {
            visitor.visit_seq(&mut access)?
        };
        access.finish()?;
        self.depth -= 1;
        Ok(value)
    }
}

impl<'de, S: TokenSource> de::Deserializer<'de> for &mut Decoder<'_, S> {
    type Error = CheckpointError;
    fn deserialize_any<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value> {
        match self.source.take()? {
            Token::Unit => visitor.visit_unit(),
            Token::None => visitor.visit_none(),
            Token::Some => {
                self.enter()?;
                let value = visitor.visit_some(&mut *self)?;
                self.depth -= 1;
                Ok(value)
            }
            Token::Bool(v) => visitor.visit_bool(v),
            Token::I64(v) => visitor.visit_i64(v),
            Token::U64(v) => visitor.visit_u64(v),
            Token::I128(v) => visitor.visit_i128(v),
            Token::U128(v) => visitor.visit_u128(v),
            Token::F32(v) => visitor.visit_f32(f32::from_bits(v)),
            Token::F64(v) => visitor.visit_f64(f64::from_bits(v)),
            Token::Text(v) => visitor.visit_str(v),
            Token::Bytes(v) => visitor.visit_bytes(v),
            Token::SeqStart(len) => self.container(len, false, visitor),
            Token::MapStart(len) => self.container(len, true, visitor),
            Token::SeqEnd | Token::MapEnd => Err(fail("unexpected container end")),
        }
    }
    fn deserialize_option<V: Visitor<'de>>(self, visitor: V) -> Result<V::Value> {
        match self.source.peek()? {
            Some(TokenKind::None) => {
                self.source.take()?;
                visitor.visit_none()
            }
            Some(TokenKind::Some) => {
                self.source.take()?;
                self.enter()?;
                let value = visitor.visit_some(&mut *self)?;
                self.depth -= 1;
                Ok(value)
            }
            _ => Err(fail("option marker required")),
        }
    }
    fn deserialize_newtype_struct<V: Visitor<'de>>(
        self,
        _: &'static str,
        visitor: V,
    ) -> Result<V::Value> {
        visitor.visit_newtype_struct(self)
    }
    fn deserialize_enum<V: Visitor<'de>>(
        self,
        _: &'static str,
        _: &'static [&'static str],
        visitor: V,
    ) -> Result<V::Value> {
        let payload = match self.source.peek()? {
            Some(TokenKind::Text) => false,
            Some(TokenKind::MapStart) => {
                match self.source.take()? {
                    Token::MapStart(Some(1) | None) => (),
                    _ => return Err(fail("enum map must contain one variant")),
                }
                self.enter()?;
                true
            }
            _ => return Err(fail("enum variant marker required")),
        };
        let variant = match self.source.take()? {
            Token::Text(v) => v.to_string(),
            _ => return Err(fail("enum variant name required")),
        };
        let value = visitor.visit_enum(Enum {
            decoder: &mut *self,
            variant,
            payload,
        })?;
        if payload {
            self.end(TokenKind::MapEnd)?;
            self.depth -= 1;
        }
        Ok(value)
    }
    fn is_human_readable(&self) -> bool {
        true
    }
    serde::forward_to_deserialize_any! {
        bool i8 i16 i32 i64 i128 u8 u16 u32 u64 u128 f32 f64 char str string bytes byte_buf
        unit unit_struct seq tuple tuple_struct map struct identifier ignored_any
    }
}

struct Container<'a, 's, S> {
    decoder: &'a mut Decoder<'s, S>,
    expected: Option<u64>,
    count: u64,
    map: bool,
    value_due: bool,
    done: bool,
}
impl<S: TokenSource> Container<'_, '_, S> {
    fn next(&mut self) -> Result<bool> {
        if self.done {
            return Ok(false);
        }
        let end = if self.map {
            TokenKind::MapEnd
        } else {
            TokenKind::SeqEnd
        };
        if self.decoder.source.peek()? == Some(end) {
            self.decoder.source.take()?;
            self.done = true;
            return Ok(false);
        }
        self.count = self
            .count
            .checked_add(1)
            .ok_or(CheckpointError::Limit("container count overflow"))?;
        if self.count > self.decoder.limits.max_tokens
            || self.expected.is_some_and(|n| self.count > n)
        {
            return Err(fail("container exceeds declared length"));
        }
        Ok(true)
    }
    fn finish(self) -> Result<()> {
        if self.value_due || self.expected.is_some_and(|n| n != self.count) {
            return Err(fail("unfinished container/declared length differs"));
        }
        if !self.done {
            self.decoder.end(if self.map {
                TokenKind::MapEnd
            } else {
                TokenKind::SeqEnd
            })?;
        }
        Ok(())
    }
    fn hint(&self) -> Option<usize> {
        // A claimed count never causes one huge preallocation before its rows have been seen.
        self.expected.map(|n| {
            n.saturating_sub(self.count)
                .min(self.decoder.limits.frame_rows as u64) as usize
        })
    }
}
impl<'de, S: TokenSource> de::SeqAccess<'de> for &mut Container<'_, '_, S> {
    type Error = CheckpointError;
    fn next_element_seed<T: DeserializeSeed<'de>>(&mut self, seed: T) -> Result<Option<T::Value>> {
        if !self.next()? {
            return Ok(None);
        }
        seed.deserialize(&mut *self.decoder).map(Some)
    }
    fn size_hint(&self) -> Option<usize> {
        self.hint()
    }
}
impl<'de, S: TokenSource> de::MapAccess<'de> for &mut Container<'_, '_, S> {
    type Error = CheckpointError;
    fn next_key_seed<K: DeserializeSeed<'de>>(&mut self, seed: K) -> Result<Option<K::Value>> {
        if self.value_due {
            return Err(fail("map key before value"));
        }
        if !self.next()? {
            return Ok(None);
        }
        self.value_due = true;
        seed.deserialize(&mut *self.decoder).map(Some)
    }
    fn next_value_seed<V: DeserializeSeed<'de>>(&mut self, seed: V) -> Result<V::Value> {
        if !self.value_due {
            return Err(fail("map value before key"));
        }
        let value = seed.deserialize(&mut *self.decoder)?;
        self.value_due = false;
        Ok(value)
    }
    fn size_hint(&self) -> Option<usize> {
        self.hint()
    }
}

struct Enum<'a, 's, S> {
    decoder: &'a mut Decoder<'s, S>,
    variant: String,
    payload: bool,
}
impl<'de, 'a, 's, S: TokenSource> de::EnumAccess<'de> for Enum<'a, 's, S> {
    type Error = CheckpointError;
    type Variant = Variant<'a, 's, S>;
    fn variant_seed<V: DeserializeSeed<'de>>(self, seed: V) -> Result<(V::Value, Self::Variant)> {
        let variant = seed.deserialize(de::value::StringDeserializer::<CheckpointError>::new(
            self.variant,
        ))?;
        Ok((
            variant,
            Variant {
                decoder: self.decoder,
                payload: self.payload,
            },
        ))
    }
}
struct Variant<'a, 's, S> {
    decoder: &'a mut Decoder<'s, S>,
    payload: bool,
}
impl<'de, S: TokenSource> de::VariantAccess<'de> for Variant<'_, '_, S> {
    type Error = CheckpointError;
    fn unit_variant(self) -> Result<()> {
        if self.payload {
            return Err(fail("unit variant has payload"));
        }
        Ok(())
    }
    fn newtype_variant_seed<T: DeserializeSeed<'de>>(self, seed: T) -> Result<T::Value> {
        if !self.payload {
            return Err(fail("variant payload missing"));
        }
        seed.deserialize(self.decoder)
    }
    fn tuple_variant<V: Visitor<'de>>(self, len: usize, visitor: V) -> Result<V::Value> {
        if !self.payload {
            return Err(fail("variant payload missing"));
        }
        de::Deserializer::deserialize_tuple(self.decoder, len, visitor)
    }
    fn struct_variant<V: Visitor<'de>>(
        self,
        fields: &'static [&'static str],
        visitor: V,
    ) -> Result<V::Value> {
        if !self.payload {
            return Err(fail("variant payload missing"));
        }
        de::Deserializer::deserialize_struct(self.decoder, "", fields, visitor)
    }
}
