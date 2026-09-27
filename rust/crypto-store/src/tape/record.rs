//! Tape record encoding: one Arrow row per consumed envelope (ARCHITECTURE.md §3-2 row h · §5-5
//! · §5-6).
//!
//! Columns (all in the §10-5 allow-list): `tape_seq` int64 (1, 2, … over the whole Tape, the
//! write-ahead = consumption order) · the §5-5 total-order key `available_at` timestamp µs UTC,
//! `class_rank` int32, `tf_rank` / `symbol_rank` / `venue_rank` int32 nullable, `venue_seq` /
//! `ingest_seq` int64 nullable · `record` utf8 = canonical JSON (§5-6)
//! `{"envelope": <EventEnvelope>, "payload": <object>}`.
//!
//! Decision (canon silent on the Tape row layout): the key is stored beside the record so a
//! reader or the seal job can order and select without parsing JSON, and the record keeps the
//! envelope and payload byte-exact (canonical) so replay feeds exactly what live consumed.
use std::sync::{Arc, LazyLock};

use arrow::array::{
    Array, ArrayRef, AsArray, Int32Array, Int64Array, PrimitiveArray, StringArray,
    TimestampMicrosecondArray,
};
use arrow::datatypes::{
    ArrowPrimitiveType, DataType, Field, Int32Type, Int64Type, Schema, SchemaRef, TimeUnit,
    TimestampMicrosecondType,
};
use arrow::record_batch::RecordBatch;
use crypto_domain::canonical::encode_canonical;
use crypto_domain::envelope::{EventEnvelope, TapeOrderKey};
use crypto_domain::num::Ts;
use crypto_domain::symbol::{symbol_rank, venue_rank};
use serde_json::{Map, Value};

use super::error::TapeError;

/// Tape Arrow schema (module docs), identical in every segment.
pub static TAPE_SCHEMA: LazyLock<SchemaRef> = LazyLock::new(|| {
    let ts = DataType::Timestamp(TimeUnit::Microsecond, Some("UTC".into()));
    Arc::new(Schema::new(vec![
        Field::new("tape_seq", DataType::Int64, false),
        Field::new("available_at", ts, false),
        Field::new("class_rank", DataType::Int32, false),
        Field::new("tf_rank", DataType::Int32, true),
        Field::new("symbol_rank", DataType::Int32, true),
        Field::new("venue_rank", DataType::Int32, true),
        Field::new("venue_seq", DataType::Int64, true),
        Field::new("ingest_seq", DataType::Int64, true),
        Field::new("record", DataType::Utf8, false),
    ]))
});

/// One consumed input: its total-order key, envelope and payload object.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TapeRecord {
    pub key: TapeOrderKey,
    pub envelope: EventEnvelope,
    /// Canonical-JSON-compatible object (no floats, integers within i64).
    pub payload: Value,
}

/// A record read back, with its Tape position.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StoredTapeRecord {
    pub tape_seq: u64,
    pub record: TapeRecord,
}

/// A record checked and encoded for one row.
pub(crate) struct EncodedRecord {
    pub key: TapeOrderKey,
    pub json: String,
}

/// Key ↔ envelope consistency (the parts of the key the envelope carries), then canonical bytes.
pub(crate) fn encode_record(
    record: &TapeRecord,
    max_bytes: usize,
) -> Result<EncodedRecord, TapeError> {
    let invalid = |reason: String| TapeError::InvalidRecord { reason };
    let envelope = &record.envelope;
    let key = &record.key;
    let consistent = key.available_at == envelope.available_at
        && key.venue_seq == envelope.venue_seq
        && key.ingest_seq == envelope.ingest_seq
        && key.symbol_rank == envelope.symbol.map(symbol_rank)
        && key.venue_rank == Some(venue_rank(envelope.venue));
    if !consistent {
        return Err(invalid(format!(
            "order key {key:?} disagrees with envelope {:?}",
            envelope.event_id
        )));
    }
    if !record.payload.is_object() {
        return Err(invalid("payload is not a JSON object".to_string()));
    }
    let mut object = Map::new();
    let envelope_value =
        serde_json::to_value(envelope).map_err(|error| invalid(error.to_string()))?;
    object.insert("envelope".to_string(), envelope_value);
    object.insert("payload".to_string(), record.payload.clone());
    let bytes =
        encode_canonical(&Value::Object(object)).map_err(|error| invalid(error.to_string()))?;
    if bytes.len() > max_bytes {
        return Err(invalid(format!(
            "record is {} bytes, above max_record_bytes {max_bytes}",
            bytes.len()
        )));
    }
    let json = String::from_utf8(bytes).map_err(|error| invalid(error.to_string()))?;
    Ok(EncodedRecord { key: *key, json })
}

fn to_i64(value: Option<u64>, what: &str) -> Result<Option<i64>, TapeError> {
    value
        .map(|v| {
            i64::try_from(v).map_err(|_| TapeError::InvalidRecord {
                reason: format!("{what} {v} exceeds i64"),
            })
        })
        .transpose()
}

/// One record batch of `records` starting at `first_seq`.
pub(crate) fn build_batch(
    first_seq: u64,
    records: &[EncodedRecord],
) -> Result<RecordBatch, TapeError> {
    let mut seqs = Vec::with_capacity(records.len());
    let mut venue_seqs = Vec::with_capacity(records.len());
    let mut ingest_seqs = Vec::with_capacity(records.len());
    for (offset, record) in records.iter().enumerate() {
        let seq = first_seq + offset as u64;
        seqs.push(to_i64(Some(seq), "tape_seq")?.unwrap_or(0));
        venue_seqs.push(to_i64(record.key.venue_seq, "venue_seq")?);
        ingest_seqs.push(to_i64(record.key.ingest_seq, "ingest_seq")?);
    }
    let rank = |f: fn(&TapeOrderKey) -> Option<u8>| -> ArrayRef {
        Arc::new(Int32Array::from(
            records
                .iter()
                .map(|r| f(&r.key).map(i32::from))
                .collect::<Vec<_>>(),
        ))
    };
    let columns: Vec<ArrayRef> = vec![
        Arc::new(Int64Array::from(seqs)),
        Arc::new(
            TimestampMicrosecondArray::from_iter_values(
                records.iter().map(|r| r.key.available_at.0),
            )
            .with_timezone("UTC"),
        ),
        Arc::new(Int32Array::from_iter_values(
            records.iter().map(|r| i32::from(r.key.class_rank)),
        )),
        rank(|k| k.tf_rank),
        rank(|k| k.symbol_rank),
        rank(|k| k.venue_rank),
        Arc::new(Int64Array::from(venue_seqs)),
        Arc::new(Int64Array::from(ingest_seqs)),
        Arc::new(StringArray::from_iter_values(
            records.iter().map(|r| r.json.as_str()),
        )),
    ];
    RecordBatch::try_new(Arc::clone(&TAPE_SCHEMA), columns).map_err(|source| TapeError::Arrow {
        path: std::path::PathBuf::new(),
        source,
    })
}

fn column<T: ArrowPrimitiveType>(
    batch: &RecordBatch,
    index: usize,
) -> Result<&PrimitiveArray<T>, String> {
    batch.column(index).as_primitive_opt::<T>().ok_or_else(|| {
        format!(
            "column {index} has type {}",
            batch.column(index).data_type()
        )
    })
}

fn read_u8(array: &PrimitiveArray<Int32Type>, row: usize) -> Result<Option<u8>, String> {
    if array.is_null(row) {
        return Ok(None);
    }
    u8::try_from(array.value(row))
        .map(Some)
        .map_err(|_| format!("rank {} is not a u8", array.value(row)))
}

fn read_u64(array: &PrimitiveArray<Int64Type>, row: usize) -> Result<Option<u64>, String> {
    if array.is_null(row) {
        return Ok(None);
    }
    u64::try_from(array.value(row))
        .map(Some)
        .map_err(|_| format!("sequence {} is negative", array.value(row)))
}

/// Rows of one batch; the schema was checked equal to [`TAPE_SCHEMA`].
pub(crate) fn decode_batch(batch: &RecordBatch) -> Result<Vec<StoredTapeRecord>, String> {
    let seq = column::<Int64Type>(batch, 0)?;
    let available_at = column::<TimestampMicrosecondType>(batch, 1)?;
    let class_rank = column::<Int32Type>(batch, 2)?;
    let ranks = [3, 4, 5]
        .map(|index| column::<Int32Type>(batch, index))
        .into_iter()
        .collect::<Result<Vec<_>, _>>()?;
    let venue_seq = column::<Int64Type>(batch, 6)?;
    let ingest_seq = column::<Int64Type>(batch, 7)?;
    let records = batch
        .column(8)
        .as_string_opt::<i32>()
        .ok_or("column 8 is not Utf8")?;
    (0..batch.num_rows())
        .map(|row| {
            let key = TapeOrderKey {
                available_at: Ts(available_at.value(row)),
                class_rank: read_u8(class_rank, row)?.ok_or("class_rank is null")?,
                tf_rank: read_u8(ranks[0], row)?,
                symbol_rank: read_u8(ranks[1], row)?,
                venue_rank: read_u8(ranks[2], row)?,
                venue_seq: read_u64(venue_seq, row)?,
                ingest_seq: read_u64(ingest_seq, row)?,
            };
            let tape_seq = read_u64(seq, row)?.ok_or("tape_seq is null")?;
            let record = decode_record(key, records.value(row))
                .map_err(|reason| format!("tape_seq {tape_seq}: {reason}"))?;
            Ok(StoredTapeRecord { tape_seq, record })
        })
        .collect()
}

/// Canonical record JSON → envelope + payload, re-checked against the key.
fn decode_record(key: TapeOrderKey, json: &str) -> Result<TapeRecord, String> {
    let value: Value = serde_json::from_str(json).map_err(|e| e.to_string())?;
    let canonical = encode_canonical(&value).map_err(|e| e.to_string())?;
    if canonical != json.as_bytes() {
        return Err("record is not canonical JSON".to_string());
    }
    let Value::Object(mut object) = value else {
        return Err("record is not an object".to_string());
    };
    let payload = object.remove("payload").ok_or("record has no payload")?;
    let envelope = object.remove("envelope").ok_or("record has no envelope")?;
    if !object.is_empty() {
        return Err("record has keys other than envelope and payload".to_string());
    }
    let envelope: EventEnvelope = serde_json::from_value(envelope).map_err(|e| e.to_string())?;
    let record = TapeRecord {
        key,
        envelope,
        payload,
    };
    encode_record(&record, usize::MAX).map_err(|e| e.to_string())?;
    Ok(record)
}
