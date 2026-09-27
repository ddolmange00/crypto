//! Arrow IPC stream helpers shared by the boundary functions (ARCHITECTURE.md §1-1 row 10:
//! "입출력 = Arrow IPC bytes"). Column readers are plain typed downcasts; no `serde` is used
//! anywhere in this crate (task brief: no new Cargo dependencies beyond the already-declared
//! `arrow`/`pyo3`).
use std::io::Cursor;

use arrow::array::{Array, ArrayRef, BooleanArray, Int32Array, Int64Array, StringArray};
use arrow::datatypes::SchemaRef;
use arrow::ipc::reader::StreamReader;
use arrow::ipc::writer::StreamWriter;
use arrow::record_batch::RecordBatch;
use pyo3::PyResult;

use crate::pyerr::to_value_error;

/// Reads exactly one `RecordBatch` from an Arrow IPC stream (empty stream and multi-batch streams
/// are both refused: every function here is one call = one batch).
pub fn read_one_batch(bytes: &[u8]) -> PyResult<RecordBatch> {
    let mut reader = StreamReader::try_new(Cursor::new(bytes), None).map_err(to_value_error)?;
    let batch = reader
        .next()
        .ok_or_else(|| to_value_error("Arrow IPC stream has no RecordBatch"))?
        .map_err(to_value_error)?;
    if reader.next().is_some() {
        return Err(to_value_error(
            "Arrow IPC stream has more than one RecordBatch (exactly one expected)",
        ));
    }
    Ok(batch)
}

/// Writes one `RecordBatch` as a self-contained Arrow IPC stream.
pub fn write_one_batch(schema: SchemaRef, columns: Vec<ArrayRef>) -> PyResult<Vec<u8>> {
    let batch = RecordBatch::try_new(schema.clone(), columns).map_err(to_value_error)?;
    let mut buffer = Vec::new();
    {
        let mut writer = StreamWriter::try_new(&mut buffer, &schema).map_err(to_value_error)?;
        writer.write(&batch).map_err(to_value_error)?;
        writer.finish().map_err(to_value_error)?;
    }
    Ok(buffer)
}

fn column<'a>(batch: &'a RecordBatch, name: &str) -> PyResult<&'a ArrayRef> {
    batch
        .column_by_name(name)
        .ok_or_else(|| to_value_error(format!("Arrow batch is missing column `{name}`")))
}

pub fn utf8_column<'a>(batch: &'a RecordBatch, name: &str) -> PyResult<&'a StringArray> {
    column(batch, name)?
        .as_any()
        .downcast_ref::<StringArray>()
        .ok_or_else(|| to_value_error(format!("column `{name}` must be Utf8")))
}

pub fn int64_column<'a>(batch: &'a RecordBatch, name: &str) -> PyResult<&'a Int64Array> {
    column(batch, name)?
        .as_any()
        .downcast_ref::<Int64Array>()
        .ok_or_else(|| to_value_error(format!("column `{name}` must be Int64")))
}

pub fn int32_column<'a>(batch: &'a RecordBatch, name: &str) -> PyResult<&'a Int32Array> {
    column(batch, name)?
        .as_any()
        .downcast_ref::<Int32Array>()
        .ok_or_else(|| to_value_error(format!("column `{name}` must be Int32")))
}

pub fn bool_column<'a>(batch: &'a RecordBatch, name: &str) -> PyResult<&'a BooleanArray> {
    column(batch, name)?
        .as_any()
        .downcast_ref::<BooleanArray>()
        .ok_or_else(|| to_value_error(format!("column `{name}` must be Boolean")))
}

/// Required (non-null) Utf8 cell.
pub fn required_utf8(array: &StringArray, row: usize, name: &str) -> PyResult<String> {
    if array.is_null(row) {
        return Err(to_value_error(format!("row {row}: `{name}` is required")));
    }
    Ok(array.value(row).to_string())
}

pub fn required_i64(array: &Int64Array, row: usize, name: &str) -> PyResult<i64> {
    if array.is_null(row) {
        return Err(to_value_error(format!("row {row}: `{name}` is required")));
    }
    Ok(array.value(row))
}

pub fn required_i32(array: &Int32Array, row: usize, name: &str) -> PyResult<i32> {
    if array.is_null(row) {
        return Err(to_value_error(format!("row {row}: `{name}` is required")));
    }
    Ok(array.value(row))
}

pub fn required_bool(array: &BooleanArray, row: usize, name: &str) -> PyResult<bool> {
    if array.is_null(row) {
        return Err(to_value_error(format!("row {row}: `{name}` is required")));
    }
    Ok(array.value(row))
}
