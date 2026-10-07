//! Fixed typed token columns; scalar bit patterns never pass through JSON numbers.
use std::sync::{Arc, LazyLock};

use arrow::array::{
    Array, BinaryArray, BinaryBuilder, Int64Array, Int64Builder, StringArray, StringBuilder,
    UInt8Array, UInt8Builder, UInt64Array, UInt64Builder,
};
use arrow::datatypes::{DataType, Field, Schema, SchemaRef};
use arrow::record_batch::RecordBatch;

use super::token::{Token, TokenKind};
use super::{CheckpointError, Result};

pub(super) static SCHEMA: LazyLock<SchemaRef> = LazyLock::new(|| {
    Arc::new(Schema::new(vec![
        Field::new("opcode", DataType::UInt8, false),
        Field::new("i64", DataType::Int64, true),
        Field::new("u64", DataType::UInt64, true),
        Field::new("text", DataType::Utf8, true),
        Field::new("bytes", DataType::Binary, true),
    ]))
});

#[derive(Default)]
pub(super) struct Columns {
    opcode: UInt8Builder,
    signed: Int64Builder,
    unsigned: UInt64Builder,
    text: StringBuilder,
    bytes: BinaryBuilder,
}

impl Columns {
    pub(super) fn push(&mut self, token: Token<'_>) {
        self.opcode.append_value(token.kind() as u8);
        let signed: Option<i64>;
        let unsigned: Option<u64>;
        let text: Option<&str>;
        let bytes: Option<&[u8]>;
        let raw;
        match token {
            Token::I64(v) => (signed, unsigned, text, bytes) = (Some(v), None, None, None),
            Token::Bool(v) => {
                (signed, unsigned, text, bytes) = (None, Some(u64::from(v)), None, None)
            }
            Token::U64(v) | Token::F64(v) => {
                (signed, unsigned, text, bytes) = (None, Some(v), None, None)
            }
            Token::F32(v) => {
                (signed, unsigned, text, bytes) = (None, Some(u64::from(v)), None, None)
            }
            Token::SeqStart(v) | Token::MapStart(v) => {
                (signed, unsigned, text, bytes) = (None, v, None, None)
            }
            Token::Text(v) => (signed, unsigned, text, bytes) = (None, None, Some(v), None),
            Token::Bytes(v) => (signed, unsigned, text, bytes) = (None, None, None, Some(v)),
            Token::I128(v) => {
                raw = v.to_le_bytes();
                (signed, unsigned, text, bytes) = (None, None, None, Some(raw.as_slice()));
            }
            Token::U128(v) => {
                raw = v.to_le_bytes();
                (signed, unsigned, text, bytes) = (None, None, None, Some(raw.as_slice()));
            }
            _ => (signed, unsigned, text, bytes) = (None, None, None, None),
        }
        self.signed.append_option(signed);
        self.unsigned.append_option(unsigned);
        self.text.append_option(text);
        self.bytes.append_option(bytes);
    }

    pub(super) fn finish(&mut self) -> Result<RecordBatch> {
        Ok(RecordBatch::try_new(
            Arc::clone(&SCHEMA),
            vec![
                Arc::new(self.opcode.finish()),
                Arc::new(self.signed.finish()),
                Arc::new(self.unsigned.finish()),
                Arc::new(self.text.finish()),
                Arc::new(self.bytes.finish()),
            ],
        )?)
    }
}

pub(super) fn kind(batch: &RecordBatch, row: usize) -> Result<TokenKind> {
    let opcode = batch
        .column(0)
        .as_any()
        .downcast_ref::<UInt8Array>()
        .ok_or_else(|| invalid("opcode type"))?;
    if opcode.is_null(row) {
        return Err(invalid("null opcode"));
    }
    Ok(match opcode.value(row) {
        0 => TokenKind::Unit,
        1 => TokenKind::None,
        2 => TokenKind::Some,
        3 => TokenKind::Bool,
        4 => TokenKind::I64,
        5 => TokenKind::U64,
        6 => TokenKind::I128,
        7 => TokenKind::U128,
        8 => TokenKind::F32,
        9 => TokenKind::F64,
        10 => TokenKind::Text,
        11 => TokenKind::Bytes,
        12 => TokenKind::SeqStart,
        13 => TokenKind::SeqEnd,
        14 => TokenKind::MapStart,
        15 => TokenKind::MapEnd,
        _ => return Err(invalid("unknown token opcode")),
    })
}

pub(super) fn token(batch: &RecordBatch, row: usize) -> Result<Token<'_>> {
    let signed = batch
        .column(1)
        .as_any()
        .downcast_ref::<Int64Array>()
        .ok_or_else(|| invalid("i64 type"))?;
    let unsigned = batch
        .column(2)
        .as_any()
        .downcast_ref::<UInt64Array>()
        .ok_or_else(|| invalid("u64 type"))?;
    let text = batch
        .column(3)
        .as_any()
        .downcast_ref::<StringArray>()
        .ok_or_else(|| invalid("text type"))?;
    let bytes = batch
        .column(4)
        .as_any()
        .downcast_ref::<BinaryArray>()
        .ok_or_else(|| invalid("bytes type"))?;
    let k = kind(batch, row)?;
    let shape = (
        !signed.is_null(row),
        !unsigned.is_null(row),
        !text.is_null(row),
        !bytes.is_null(row),
    );
    let expected = match k {
        TokenKind::I64 => (true, false, false, false),
        TokenKind::Bool | TokenKind::U64 | TokenKind::F32 | TokenKind::F64 => {
            (false, true, false, false)
        }
        TokenKind::Text => (false, false, true, false),
        TokenKind::Bytes | TokenKind::I128 | TokenKind::U128 => (false, false, false, true),
        TokenKind::SeqStart | TokenKind::MapStart => (false, shape.1, false, false),
        _ => (false, false, false, false),
    };
    if shape != expected {
        return Err(invalid("noncanonical token columns"));
    }
    let u = || unsigned.value(row);
    Ok(match k {
        TokenKind::Unit => Token::Unit,
        TokenKind::None => Token::None,
        TokenKind::Some => Token::Some,
        TokenKind::Bool => match u() {
            0 => Token::Bool(false),
            1 => Token::Bool(true),
            _ => return Err(invalid("bool value")),
        },
        TokenKind::I64 => Token::I64(signed.value(row)),
        TokenKind::U64 => Token::U64(u()),
        TokenKind::I128 => Token::I128(i128::from_le_bytes(
            bytes
                .value(row)
                .try_into()
                .map_err(|_| invalid("i128 length"))?,
        )),
        TokenKind::U128 => Token::U128(u128::from_le_bytes(
            bytes
                .value(row)
                .try_into()
                .map_err(|_| invalid("u128 length"))?,
        )),
        TokenKind::F32 => Token::F32(u32::try_from(u()).map_err(|_| invalid("f32 bits"))?),
        TokenKind::F64 => Token::F64(u()),
        TokenKind::Text => Token::Text(text.value(row)),
        TokenKind::Bytes => Token::Bytes(bytes.value(row)),
        TokenKind::SeqStart => Token::SeqStart(shape.1.then(u)),
        TokenKind::SeqEnd => Token::SeqEnd,
        TokenKind::MapStart => Token::MapStart(shape.1.then(u)),
        TokenKind::MapEnd => Token::MapEnd,
    })
}

fn invalid(reason: &str) -> CheckpointError {
    CheckpointError::Format(reason.into())
}
