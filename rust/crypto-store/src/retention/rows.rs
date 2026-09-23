//! Logical hash of archived rows (ARCHITECTURE.md §3-0 DP-7, §3-6 ②·⑤).
//!
//! Every row is encoded with the `crypto.v3.archive.row.v1` canonical row encoding
//! (`crypto_domain::canonical`): an object `{column name: value}` with keys in byte order;
//! Int8/16/32/64 → integer, Boolean → bool, Utf8 → string, Timestamp(µs, "UTC") → integer µs,
//! Decimal128 → `{"i128":"<unscaled>"}`, Float64 → `{"f64b":"<bits>"}`,
//! Binary/FixedSizeBinary → `{"hex":"…"}`, null (and the Null type) → null. Other Arrow types are
//! outside the archive allow-list (§10-5) and rejected.
//!
//! The sealed schema is bound into the hash through a schema descriptor `S`: the canonical JSON
//! object `{column name: {"nullable": bool, "type": label}}` with the labels `null`, `bool`,
//! `int8`, `int16`, `int32`, `int64`, `utf8`, `binary`, `fixed_size_binary(<width>)`,
//! `decimal128(<precision>,<scale>)`, `float64`, `timestamp(us,UTC)`.
//!
//! `logical_hash = SHA-256("crypto.v3.archive.rows.v2" ‖ 0x00 ‖ u64 BE len(S) ‖ S ‖
//! Σ_rows (u64 BE length ‖ row))` over the rows in file order. The hash depends on the schema
//! descriptor and the values only (not on column order, compression or file format), so
//! re-compression or a Parquet copy of an Arrow IPC stream keeps it (T114), while a copy whose
//! decimal precision/scale, timestamp unit/zone or nullability differs does not match. v1 hashed
//! the values alone and is retired.
use arrow::array::{
    Array, ArrayRef, AsArray, BinaryArray, BooleanArray, Decimal128Array, FixedSizeBinaryArray,
    Float64Array, Int8Array, Int16Array, Int32Array, Int64Array, StringArray,
    TimestampMicrosecondArray,
};
use arrow::datatypes::{
    DataType, Decimal128Type, Float64Type, Int8Type, Int16Type, Int32Type, Int64Type, Schema,
    TimeUnit, TimestampMicrosecondType,
};
use arrow::record_batch::RecordBatch;
use crypto_domain::canonical::{
    TaggedHasher, encode_bytes_into, encode_canonical, encode_f64_bits_into, encode_hex,
    encode_i64_into, encode_i128_into, encode_str_into,
};
use serde_json::{Map, Value, json};

use super::error::RetentionError;

/// Tag of the logical row hash (schema descriptor + rows, see the module docs).
pub const LOGICAL_ROWS_HASH_TAG: &str = "crypto.v3.archive.rows.v2";

/// Streaming logical hash over record batches of one fixed schema.
pub(crate) struct LogicalHasher {
    /// (column index, column name, pre-encoded `"name":` prefix) in key byte order.
    columns: Vec<(usize, String, Vec<u8>)>,
    hasher: TaggedHasher,
    rows: u64,
    row: Vec<u8>,
}

enum ColumnView<'a> {
    Null,
    Boolean(&'a BooleanArray),
    Int8(&'a Int8Array),
    Int16(&'a Int16Array),
    Int32(&'a Int32Array),
    Int64(&'a Int64Array),
    Utf8(&'a StringArray),
    Binary(&'a BinaryArray),
    FixedSizeBinary(&'a FixedSizeBinaryArray),
    TimestampMicros(&'a TimestampMicrosecondArray),
    Decimal128(&'a Decimal128Array),
    Float64(&'a Float64Array),
}

impl LogicalHasher {
    /// Validates the schema against the allow-list, fixes the key order and hashes the schema
    /// descriptor first.
    pub(crate) fn try_new(schema: &Schema) -> Result<Self, RetentionError> {
        let mut named: Vec<(usize, &str)> = Vec::with_capacity(schema.fields().len());
        let mut descriptor = Map::new();
        for (index, field) in schema.fields().iter().enumerate() {
            let Some(label) = build_type_label(field.data_type()) else {
                return Err(RetentionError::UnsupportedArrowType {
                    column: field.name().clone(),
                    data_type: field.data_type().to_string(),
                });
            };
            named.push((index, field.name().as_str()));
            descriptor.insert(
                field.name().clone(),
                json!({"nullable": field.is_nullable(), "type": label}),
            );
        }
        named.sort_by(|a, b| a.1.as_bytes().cmp(b.1.as_bytes()));
        if let Some(pair) = named.windows(2).find(|pair| pair[0].1 == pair[1].1) {
            return Err(RetentionError::InvalidRequest(format!(
                "duplicate column name {:?}",
                pair[0].1
            )));
        }
        let columns = named
            .into_iter()
            .map(|(index, name)| {
                let mut prefix = Vec::with_capacity(name.len() + 3);
                encode_str_into(&mut prefix, name);
                prefix.push(b':');
                (index, name.to_string(), prefix)
            })
            .collect();
        let descriptor = encode_canonical(&Value::Object(descriptor))?;
        let mut hasher = TaggedHasher::new(LOGICAL_ROWS_HASH_TAG);
        hasher.update(&(descriptor.len() as u64).to_be_bytes());
        hasher.update(&descriptor);
        Ok(Self {
            columns,
            hasher,
            rows: 0,
            row: Vec::new(),
        })
    }

    pub(crate) fn update_batch(&mut self, batch: &RecordBatch) -> Result<(), RetentionError> {
        if batch.num_columns() != self.columns.len() {
            return Err(RetentionError::InvalidRequest(format!(
                "record batch has {} columns, schema has {}",
                batch.num_columns(),
                self.columns.len()
            )));
        }
        let mut views = Vec::with_capacity(self.columns.len());
        for (index, name, prefix) in &self.columns {
            let column = batch.column(*index);
            let view = build_view(column).ok_or_else(|| RetentionError::UnsupportedArrowType {
                column: name.clone(),
                data_type: column.data_type().to_string(),
            })?;
            views.push((column, prefix.as_slice(), view));
        }
        for row in 0..batch.num_rows() {
            self.row.clear();
            self.row.push(b'{');
            for (position, (column, prefix, view)) in views.iter().enumerate() {
                if position > 0 {
                    self.row.push(b',');
                }
                self.row.extend_from_slice(prefix);
                encode_cell_into(&mut self.row, column, view, row);
            }
            self.row.push(b'}');
            self.hasher.update(&(self.row.len() as u64).to_be_bytes());
            self.hasher.update(&self.row);
            self.rows += 1;
        }
        Ok(())
    }

    /// (row count, hex logical hash).
    pub(crate) fn finalize(self) -> (u64, String) {
        (self.rows, encode_hex(&self.hasher.finalize()))
    }
}

/// Schema descriptor label of an allow-listed Arrow type; `None` = outside the allow-list.
fn build_type_label(data_type: &DataType) -> Option<String> {
    Some(match data_type {
        DataType::Null => "null".to_string(),
        DataType::Boolean => "bool".to_string(),
        DataType::Int8 => "int8".to_string(),
        DataType::Int16 => "int16".to_string(),
        DataType::Int32 => "int32".to_string(),
        DataType::Int64 => "int64".to_string(),
        DataType::Utf8 => "utf8".to_string(),
        DataType::Binary => "binary".to_string(),
        DataType::FixedSizeBinary(width) => format!("fixed_size_binary({width})"),
        DataType::Decimal128(precision, scale) => format!("decimal128({precision},{scale})"),
        DataType::Float64 => "float64".to_string(),
        DataType::Timestamp(TimeUnit::Microsecond, Some(tz)) if tz.as_ref() == "UTC" => {
            "timestamp(us,UTC)".to_string()
        }
        _ => return None,
    })
}

fn build_view(column: &ArrayRef) -> Option<ColumnView<'_>> {
    Some(match column.data_type() {
        DataType::Null => ColumnView::Null,
        DataType::Boolean => ColumnView::Boolean(column.as_boolean_opt()?),
        DataType::Int8 => ColumnView::Int8(column.as_primitive_opt::<Int8Type>()?),
        DataType::Int16 => ColumnView::Int16(column.as_primitive_opt::<Int16Type>()?),
        DataType::Int32 => ColumnView::Int32(column.as_primitive_opt::<Int32Type>()?),
        DataType::Int64 => ColumnView::Int64(column.as_primitive_opt::<Int64Type>()?),
        DataType::Utf8 => ColumnView::Utf8(column.as_string_opt::<i32>()?),
        DataType::Binary => ColumnView::Binary(column.as_binary_opt::<i32>()?),
        DataType::FixedSizeBinary(_) => {
            ColumnView::FixedSizeBinary(column.as_fixed_size_binary_opt()?)
        }
        DataType::Timestamp(TimeUnit::Microsecond, Some(tz)) if tz.as_ref() == "UTC" => {
            ColumnView::TimestampMicros(column.as_primitive_opt::<TimestampMicrosecondType>()?)
        }
        DataType::Decimal128(_, _) => {
            ColumnView::Decimal128(column.as_primitive_opt::<Decimal128Type>()?)
        }
        DataType::Float64 => ColumnView::Float64(column.as_primitive_opt::<Float64Type>()?),
        _ => return None,
    })
}

fn encode_cell_into(out: &mut Vec<u8>, column: &ArrayRef, view: &ColumnView<'_>, row: usize) {
    if column.is_null(row) {
        out.extend_from_slice(b"null");
        return;
    }
    match view {
        ColumnView::Null => out.extend_from_slice(b"null"),
        ColumnView::Boolean(a) => out.extend_from_slice(if a.value(row) {
            b"true".as_slice()
        } else {
            b"false"
        }),
        ColumnView::Int8(a) => encode_i64_into(out, i64::from(a.value(row))),
        ColumnView::Int16(a) => encode_i64_into(out, i64::from(a.value(row))),
        ColumnView::Int32(a) => encode_i64_into(out, i64::from(a.value(row))),
        ColumnView::Int64(a) => encode_i64_into(out, a.value(row)),
        ColumnView::TimestampMicros(a) => encode_i64_into(out, a.value(row)),
        ColumnView::Utf8(a) => encode_str_into(out, a.value(row)),
        ColumnView::Binary(a) => encode_bytes_into(out, a.value(row)),
        ColumnView::FixedSizeBinary(a) => encode_bytes_into(out, a.value(row)),
        ColumnView::Decimal128(a) => encode_i128_into(out, a.value(row)),
        ColumnView::Float64(a) => encode_f64_bits_into(out, a.value(row)),
    }
}
