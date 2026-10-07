//! Streaming serde traversal. Compound lengths and nesting are checked before publication.
use super::token::{TextClass, Token, TokenSink};
use super::{CheckpointError, CheckpointLimits, Result};
use serde::Serialize;
use serde::ser::{self, SerializeMap, SerializeSeq};

pub(super) fn write<T: Serialize + ?Sized>(
    value: &T,
    sink: &mut impl TokenSink,
    limits: CheckpointLimits,
) -> Result<()> {
    limits.validate()?;
    let mut encoder = Encoder {
        sink,
        depth: 0,
        limits,
    };
    value.serialize(&mut encoder)?;
    if encoder.depth != 0 {
        return Err(CheckpointError::Format(
            "unfinished serializer compound".into(),
        ));
    }
    Ok(())
}

struct Encoder<'a, S> {
    sink: &'a mut S,
    depth: usize,
    limits: CheckpointLimits,
}
impl<'s, S: TokenSink> Encoder<'s, S> {
    fn begin(&mut self, token: Token<'_>) -> Result<()> {
        if self.depth >= self.limits.max_depth {
            return Err(CheckpointError::Limit("nesting depth"));
        }
        self.sink.push(token)?;
        self.depth += 1;
        Ok(())
    }
    fn end(&mut self, token: Token<'_>) -> Result<()> {
        self.sink.push(token)?;
        self.depth -= 1;
        Ok(())
    }
    fn compound(
        &mut self,
        len: Option<usize>,
        map: bool,
        variant: bool,
    ) -> Result<Compound<'_, 's, S>> {
        let len = len.map(|n| n as u64);
        if len.is_some_and(|n| n > self.limits.max_tokens) {
            return Err(CheckpointError::Limit("container length"));
        }
        self.begin(if map {
            Token::MapStart(len)
        } else {
            Token::SeqStart(len)
        })?;
        Ok(Compound {
            encoder: self,
            expected: len,
            count: 0,
            map,
            value_due: false,
            variant,
            schema: false,
        })
    }
    fn variant(&mut self, name: &'static str) -> Result<()> {
        self.begin(Token::MapStart(Some(1)))?;
        self.sink.push_text(name, TextClass::EnumTag)
    }
}

macro_rules! integer {
    ($method:ident, $ty:ty, $token:ident, $wide:ty) => {
        fn $method(self, value: $ty) -> Result<()> {
            self.sink.push(Token::$token(value as $wide))
        }
    };
}

impl<'a, 's, S: TokenSink> ser::Serializer for &'a mut Encoder<'s, S> {
    type Ok = ();
    type Error = CheckpointError;
    type SerializeSeq = Compound<'a, 's, S>;
    type SerializeTuple = Compound<'a, 's, S>;
    type SerializeTupleStruct = Compound<'a, 's, S>;
    type SerializeTupleVariant = Compound<'a, 's, S>;
    type SerializeMap = Compound<'a, 's, S>;
    type SerializeStruct = Compound<'a, 's, S>;
    type SerializeStructVariant = Compound<'a, 's, S>;
    fn serialize_bool(self, v: bool) -> Result<()> {
        self.sink.push(Token::Bool(v))
    }
    integer!(serialize_i8, i8, I64, i64);
    integer!(serialize_i16, i16, I64, i64);
    integer!(serialize_i32, i32, I64, i64);
    integer!(serialize_i64, i64, I64, i64);
    integer!(serialize_i128, i128, I128, i128);
    integer!(serialize_u8, u8, U64, u64);
    integer!(serialize_u16, u16, U64, u64);
    integer!(serialize_u32, u32, U64, u64);
    integer!(serialize_u64, u64, U64, u64);
    integer!(serialize_u128, u128, U128, u128);
    fn serialize_f32(self, v: f32) -> Result<()> {
        self.sink.push(Token::F32(v.to_bits()))
    }
    fn serialize_f64(self, v: f64) -> Result<()> {
        self.sink.push(Token::F64(v.to_bits()))
    }
    fn serialize_char(self, v: char) -> Result<()> {
        self.serialize_str(v.encode_utf8(&mut [0; 4]))
    }
    fn serialize_str(self, v: &str) -> Result<()> {
        self.sink.push(Token::Text(v))
    }
    fn serialize_bytes(self, v: &[u8]) -> Result<()> {
        self.sink.push(Token::Bytes(v))
    }
    fn serialize_none(self) -> Result<()> {
        self.sink.push(Token::None)
    }
    fn serialize_some<T: Serialize + ?Sized>(self, v: &T) -> Result<()> {
        self.begin(Token::Some)?;
        v.serialize(&mut *self)?;
        self.depth -= 1;
        Ok(())
    }
    fn serialize_unit(self) -> Result<()> {
        self.sink.push(Token::Unit)
    }
    fn serialize_unit_struct(self, _: &'static str) -> Result<()> {
        self.serialize_unit()
    }
    fn serialize_unit_variant(
        self,
        name: &'static str,
        _: u32,
        variant: &'static str,
    ) -> Result<()> {
        self.sink.begin_schema(name);
        self.sink.push_text(variant, TextClass::EnumTag)?;
        self.sink.end_schema();
        Ok(())
    }
    fn serialize_newtype_struct<T: Serialize + ?Sized>(
        self,
        name: &'static str,
        v: &T,
    ) -> Result<()> {
        self.sink.begin_schema(name);
        v.serialize(&mut *self)?;
        self.sink.end_schema();
        Ok(())
    }
    fn serialize_newtype_variant<T: Serialize + ?Sized>(
        self,
        name: &'static str,
        _: u32,
        variant: &'static str,
        v: &T,
    ) -> Result<()> {
        self.sink.begin_schema(name);
        self.variant(variant)?;
        v.serialize(&mut *self)?;
        self.end(Token::MapEnd)?;
        self.sink.end_schema();
        Ok(())
    }
    fn serialize_seq(self, len: Option<usize>) -> Result<Self::SerializeSeq> {
        self.compound(len, false, false)
    }
    fn serialize_tuple(self, len: usize) -> Result<Self::SerializeTuple> {
        self.compound(Some(len), false, false)
    }
    fn serialize_tuple_struct(
        self,
        name: &'static str,
        len: usize,
    ) -> Result<Self::SerializeTupleStruct> {
        self.sink.begin_schema(name);
        let mut compound = self.compound(Some(len), false, false)?;
        compound.schema = true;
        Ok(compound)
    }
    fn serialize_tuple_variant(
        self,
        name: &'static str,
        _: u32,
        variant: &'static str,
        len: usize,
    ) -> Result<Self::SerializeTupleVariant> {
        self.sink.begin_schema(name);
        self.variant(variant)?;
        let mut compound = self.compound(Some(len), false, true)?;
        compound.schema = true;
        Ok(compound)
    }
    fn serialize_map(self, len: Option<usize>) -> Result<Self::SerializeMap> {
        self.compound(len, true, false)
    }
    fn serialize_struct(self, name: &'static str, len: usize) -> Result<Self::SerializeStruct> {
        self.sink.begin_schema(name);
        let mut compound = self.compound(Some(len), true, false)?;
        compound.schema = true;
        Ok(compound)
    }
    fn serialize_struct_variant(
        self,
        name: &'static str,
        _: u32,
        variant: &'static str,
        len: usize,
    ) -> Result<Self::SerializeStructVariant> {
        self.sink.begin_schema(name);
        self.variant(variant)?;
        let mut compound = self.compound(Some(len), true, true)?;
        compound.schema = true;
        Ok(compound)
    }
    fn is_human_readable(&self) -> bool {
        true
    }
}

struct Compound<'a, 's, S> {
    encoder: &'a mut Encoder<'s, S>,
    expected: Option<u64>,
    count: u64,
    map: bool,
    value_due: bool,
    variant: bool,
    schema: bool,
}
impl<S: TokenSink> Compound<'_, '_, S> {
    fn count_entry(&mut self) -> Result<()> {
        self.count = self
            .count
            .checked_add(1)
            .ok_or(CheckpointError::Limit("container count overflow"))?;
        if self.count > self.encoder.limits.max_tokens
            || self.expected.is_some_and(|n| self.count > n)
        {
            return Err(CheckpointError::Format(
                "container exceeds declared length".into(),
            ));
        }
        Ok(())
    }
    fn finish(self) -> Result<()> {
        if self.value_due || self.expected.is_some_and(|n| n != self.count) {
            return Err(CheckpointError::Format(
                "unfinished container/declared length differs".into(),
            ));
        }
        self.encoder.end(if self.map {
            Token::MapEnd
        } else {
            Token::SeqEnd
        })?;
        if self.variant {
            self.encoder.end(Token::MapEnd)?;
        }
        if self.schema {
            self.encoder.sink.end_schema();
        }
        Ok(())
    }
}
impl<S: TokenSink> SerializeSeq for Compound<'_, '_, S> {
    type Ok = ();
    type Error = CheckpointError;
    fn serialize_element<T: Serialize + ?Sized>(&mut self, v: &T) -> Result<()> {
        self.count_entry()?;
        self.encoder.sink.begin_element(self.count - 1);
        v.serialize(&mut *self.encoder)?;
        self.encoder.sink.end_element();
        Ok(())
    }
    fn end(self) -> Result<()> {
        self.finish()
    }
}
impl<S: TokenSink> SerializeMap for Compound<'_, '_, S> {
    type Ok = ();
    type Error = CheckpointError;
    fn serialize_key<T: Serialize + ?Sized>(&mut self, key: &T) -> Result<()> {
        if self.value_due {
            return Err(CheckpointError::Format("map key before value".into()));
        }
        self.count_entry()?;
        key.serialize(&mut *self.encoder)?;
        self.value_due = true;
        Ok(())
    }
    fn serialize_value<T: Serialize + ?Sized>(&mut self, value: &T) -> Result<()> {
        if !self.value_due {
            return Err(CheckpointError::Format("map value before key".into()));
        }
        value.serialize(&mut *self.encoder)?;
        self.value_due = false;
        Ok(())
    }
    fn end(self) -> Result<()> {
        self.finish()
    }
}
macro_rules! sequence {
    ($trait:ident, $method:ident) => {
        impl<S: TokenSink> ser::$trait for Compound<'_, '_, S> {
            type Ok = ();
            type Error = CheckpointError;
            fn $method<T: Serialize + ?Sized>(&mut self, value: &T) -> Result<()> {
                SerializeSeq::serialize_element(self, value)
            }
            fn end(self) -> Result<()> {
                self.finish()
            }
        }
    };
}
sequence!(SerializeTuple, serialize_element);
sequence!(SerializeTupleStruct, serialize_field);
sequence!(SerializeTupleVariant, serialize_field);
macro_rules! fields {
    ($trait:ident) => {
        impl<S: TokenSink> ser::$trait for Compound<'_, '_, S> {
            type Ok = ();
            type Error = CheckpointError;
            fn serialize_field<T: Serialize + ?Sized>(
                &mut self,
                key: &'static str,
                value: &T,
            ) -> Result<()> {
                if self.value_due {
                    return Err(CheckpointError::Format("map key before value".into()));
                }
                self.count_entry()?;
                self.encoder.sink.begin_field(key);
                self.encoder.sink.push_text(key, TextClass::FieldKey)?;
                self.value_due = true;
                SerializeMap::serialize_value(self, value)?;
                self.encoder.sink.end_field();
                Ok(())
            }
            fn end(self) -> Result<()> {
                self.finish()
            }
        }
    };
}
fields!(SerializeStruct);
fields!(SerializeStructVariant);
