//! Typed lake rows (`bar_ohlcv.v1` → [`BarRow`], `mark_ohlc.v1` → [`MarkRow`]): decoding from and
//! encoding to Arrow record batches of the lake schema, and the value row rules of each schema.
//!
//! Decoding assumes a batch whose schema passed `schema::validate_lake_arrow_schema` (column order
//! = `schema::BAR_COLUMNS` / `MARK_COLUMNS`); timestamps are read as µs whatever the accepted zone
//! annotation ("UTC" or "+00:00"), and batches are always built with the lake schema ("UTC"), which
//! is how the zone is normalized.
use std::fmt;
use std::sync::Arc;

use arrow::array::{
    Array, ArrayRef, AsArray, Decimal128Array, Int32Array, Int64Array, PrimitiveArray, StringArray,
    TimestampMicrosecondArray,
};
use arrow::datatypes::{
    ArrowPrimitiveType, Decimal128Type, Int32Type, Int64Type, SchemaRef, TimestampMicrosecondType,
};
use arrow::error::ArrowError;
use arrow::record_batch::RecordBatch;
use crypto_domain::shadow::MarkSource;

use super::error::RowRule;
use super::schema::LakeStream;

/// Decimal precision of `decimal128_38_8` columns.
const DECIMAL_PRECISION: u8 = 38;
const DECIMAL_SCALE: i8 = 8;
/// Largest unscaled value of precision 38 (38 nines).
const DECIMAL_MAX: i128 = 10_i128.pow(DECIMAL_PRECISION as u32) - 1;

/// Why a batch could not be decoded: a row rule of a single row (`row`), or a column problem.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DecodeFailure {
    pub row: Option<usize>,
    pub rule: Option<RowRule>,
    pub detail: String,
}

impl DecodeFailure {
    pub(crate) fn column(detail: String) -> Self {
        Self {
            row: None,
            rule: None,
            detail,
        }
    }
}

impl fmt::Display for DecodeFailure {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match (self.row, self.rule) {
            (Some(row), Some(rule)) => write!(f, "row {row}: {rule} ({})", self.detail),
            (Some(row), None) => write!(f, "row {row}: {}", self.detail),
            _ => f.write_str(&self.detail),
        }
    }
}

/// One lake row of one stream. The key is `(open_time_us, revision)`.
pub trait LakeRow: Clone + PartialEq + Eq + fmt::Debug + Sized {
    const STREAM: LakeStream;

    fn open_time_us(&self) -> i64;
    fn revision(&self) -> i32;
    fn available_at_us(&self) -> i64;

    fn key(&self) -> (i64, i32) {
        (self.open_time_us(), self.revision())
    }

    /// Value row rules of the stream (prices, volumes, source tag); the time and key rules are
    /// shared and checked by the staging validation.
    fn validate_values(&self) -> Result<(), (RowRule, String)>;

    /// Rows of a batch whose schema passed the lake schema check.
    fn decode_batch(batch: &RecordBatch) -> Result<Vec<Self>, DecodeFailure>;

    /// Record batch of `rows` with the lake schema `schema` (zone "UTC").
    fn build_batch(rows: &[Self], schema: &SchemaRef) -> Result<RecordBatch, ArrowError>;
}

/// One `bars_1m` row (registry R1, `bar_ohlcv.v1`).
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BarRow {
    pub open_time_us: i64,
    pub revision: i32,
    pub available_at_us: i64,
    pub open_e8: i64,
    pub high_e8: i64,
    pub low_e8: i64,
    pub close_e8: i64,
    pub volume_e8: i128,
    pub quote_volume_e8: Option<i128>,
    pub trade_count: Option<i64>,
    pub taker_buy_volume_e8: Option<i128>,
    pub taker_buy_quote_volume_e8: Option<i128>,
}

/// One `mark_1m` row (registry R3, `mark_ohlc.v1`).
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MarkRow {
    pub open_time_us: i64,
    pub revision: i32,
    pub available_at_us: i64,
    pub open_e8: i64,
    pub high_e8: i64,
    pub low_e8: i64,
    pub close_e8: i64,
    pub mark_source: MarkSource,
}

/// The four `MarkSource` serde names (`mark_ohlc.v1` row rule); the match is exhaustive, so a new
/// variant does not compile until it is named here.
pub const fn mark_source_name(source: MarkSource) -> &'static str {
    match source {
        MarkSource::MarkWs => "MARK_WS",
        MarkSource::MarkSampled => "MARK_SAMPLED",
        MarkSource::MarkOfficial => "MARK_OFFICIAL",
        MarkSource::Last1m => "LAST_1M",
    }
}

const MARK_SOURCES: [MarkSource; 4] = [
    MarkSource::MarkWs,
    MarkSource::MarkSampled,
    MarkSource::MarkOfficial,
    MarkSource::Last1m,
];

pub(crate) fn parse_mark_source(name: &str) -> Option<MarkSource> {
    MARK_SOURCES
        .into_iter()
        .find(|source| mark_source_name(*source) == name)
}

/// Detail of a broken value rule: open_time and column names only, never the values.
pub(crate) fn describe_value_break(open_time_us: i64, columns: &str) -> String {
    format!("open_time_us {open_time_us}, column {columns}")
}

/// Shared price rule `0 < low <= min(open, close)` and `max(open, close) <= high`.
fn validate_prices(
    open_time_us: i64,
    [open, high, low, close]: [i64; 4],
) -> Result<(), (RowRule, String)> {
    if 0 < low && low <= open.min(close) && open.max(close) <= high {
        Ok(())
    } else {
        Err((
            RowRule::PriceOrder,
            describe_value_break(open_time_us, "open_e8/high_e8/low_e8/close_e8"),
        ))
    }
}

impl LakeRow for BarRow {
    const STREAM: LakeStream = LakeStream::Bars1m;

    fn open_time_us(&self) -> i64 {
        self.open_time_us
    }

    fn revision(&self) -> i32 {
        self.revision
    }

    fn available_at_us(&self) -> i64 {
        self.available_at_us
    }

    fn validate_values(&self) -> Result<(), (RowRule, String)> {
        let prices = [self.open_e8, self.high_e8, self.low_e8, self.close_e8];
        validate_prices(self.open_time_us, prices)?;
        let negative = |value: Option<i128>| value.is_some_and(|v| v < 0);
        let checks = [
            (self.volume_e8 < 0, RowRule::VolumeNonNegative, "volume_e8"),
            (
                negative(self.quote_volume_e8),
                RowRule::QuoteVolumeNonNegative,
                "quote_volume_e8",
            ),
            (
                negative(self.taker_buy_volume_e8),
                RowRule::TakerBuyVolumeNonNegative,
                "taker_buy_volume_e8",
            ),
            (
                negative(self.taker_buy_quote_volume_e8),
                RowRule::TakerBuyQuoteVolumeNonNegative,
                "taker_buy_quote_volume_e8",
            ),
            (
                self.taker_buy_volume_e8.is_some_and(|v| v > self.volume_e8),
                RowRule::TakerBuyWithinVolume,
                "taker_buy_volume_e8/volume_e8",
            ),
            (
                matches!((self.taker_buy_quote_volume_e8, self.quote_volume_e8),
                    (Some(taker), Some(quote)) if taker > quote),
                RowRule::TakerBuyQuoteWithinQuoteVolume,
                "taker_buy_quote_volume_e8/quote_volume_e8",
            ),
            (
                self.trade_count.is_some_and(|v| v < 0),
                RowRule::TradeCountNonNegative,
                "trade_count",
            ),
        ];
        match checks.into_iter().find(|(broken, _, _)| *broken) {
            Some((_, rule, column)) => Err((rule, describe_value_break(self.open_time_us, column))),
            None => Ok(()),
        }
    }

    fn decode_batch(batch: &RecordBatch) -> Result<Vec<Self>, DecodeFailure> {
        let open_time = primitive_column::<TimestampMicrosecondType>(batch, 0)?;
        let revision = primitive_column::<Int32Type>(batch, 1)?;
        let available_at = primitive_column::<TimestampMicrosecondType>(batch, 2)?;
        let prices = [3, 4, 5, 6]
            .map(|index| primitive_column::<Int64Type>(batch, index))
            .into_iter()
            .collect::<Result<Vec<_>, _>>()?;
        let volume = decimal_column(batch, 7)?;
        let quote_volume = decimal_column(batch, 8)?;
        let trade_count = primitive_column::<Int64Type>(batch, 9)?;
        let taker_buy_volume = decimal_column(batch, 10)?;
        let taker_buy_quote_volume = decimal_column(batch, 11)?;
        (0..batch.num_rows())
            .map(|row| {
                Ok(BarRow {
                    open_time_us: required(open_time, row)?,
                    revision: required(revision, row)?,
                    available_at_us: required(available_at, row)?,
                    open_e8: required(prices[0], row)?,
                    high_e8: required(prices[1], row)?,
                    low_e8: required(prices[2], row)?,
                    close_e8: required(prices[3], row)?,
                    volume_e8: required(volume, row)?,
                    quote_volume_e8: optional(quote_volume, row),
                    trade_count: optional(trade_count, row),
                    taker_buy_volume_e8: optional(taker_buy_volume, row),
                    taker_buy_quote_volume_e8: optional(taker_buy_quote_volume, row),
                })
            })
            .collect()
    }

    fn build_batch(rows: &[Self], schema: &SchemaRef) -> Result<RecordBatch, ArrowError> {
        let columns: Vec<ArrayRef> = vec![
            timestamp_array(rows.iter().map(|r| r.open_time_us)),
            Arc::new(Int32Array::from_iter_values(
                rows.iter().map(|r| r.revision),
            )),
            timestamp_array(rows.iter().map(|r| r.available_at_us)),
            Arc::new(Int64Array::from_iter_values(rows.iter().map(|r| r.open_e8))),
            Arc::new(Int64Array::from_iter_values(rows.iter().map(|r| r.high_e8))),
            Arc::new(Int64Array::from_iter_values(rows.iter().map(|r| r.low_e8))),
            Arc::new(Int64Array::from_iter_values(
                rows.iter().map(|r| r.close_e8),
            )),
            decimal_array(rows.iter().map(|r| Some(r.volume_e8)))?,
            decimal_array(rows.iter().map(|r| r.quote_volume_e8))?,
            Arc::new(Int64Array::from(
                rows.iter().map(|r| r.trade_count).collect::<Vec<_>>(),
            )),
            decimal_array(rows.iter().map(|r| r.taker_buy_volume_e8))?,
            decimal_array(rows.iter().map(|r| r.taker_buy_quote_volume_e8))?,
        ];
        RecordBatch::try_new(Arc::clone(schema), columns)
    }
}

impl LakeRow for MarkRow {
    const STREAM: LakeStream = LakeStream::Mark1m;

    fn open_time_us(&self) -> i64 {
        self.open_time_us
    }

    fn revision(&self) -> i32 {
        self.revision
    }

    fn available_at_us(&self) -> i64 {
        self.available_at_us
    }

    fn validate_values(&self) -> Result<(), (RowRule, String)> {
        let prices = [self.open_e8, self.high_e8, self.low_e8, self.close_e8];
        validate_prices(self.open_time_us, prices)
    }

    fn decode_batch(batch: &RecordBatch) -> Result<Vec<Self>, DecodeFailure> {
        let open_time = primitive_column::<TimestampMicrosecondType>(batch, 0)?;
        let revision = primitive_column::<Int32Type>(batch, 1)?;
        let available_at = primitive_column::<TimestampMicrosecondType>(batch, 2)?;
        let prices = [3, 4, 5, 6]
            .map(|index| primitive_column::<Int64Type>(batch, index))
            .into_iter()
            .collect::<Result<Vec<_>, _>>()?;
        let sources = batch
            .column(7)
            .as_string_opt::<i32>()
            .ok_or_else(|| DecodeFailure::column("column 7 is not Utf8".to_string()))?;
        (0..batch.num_rows())
            .map(|row| {
                Ok(MarkRow {
                    open_time_us: required(open_time, row)?,
                    revision: required(revision, row)?,
                    available_at_us: required(available_at, row)?,
                    open_e8: required(prices[0], row)?,
                    high_e8: required(prices[1], row)?,
                    low_e8: required(prices[2], row)?,
                    close_e8: required(prices[3], row)?,
                    mark_source: decode_mark_source(sources, row)?,
                })
            })
            .collect()
    }

    fn build_batch(rows: &[Self], schema: &SchemaRef) -> Result<RecordBatch, ArrowError> {
        let columns: Vec<ArrayRef> = vec![
            timestamp_array(rows.iter().map(|r| r.open_time_us)),
            Arc::new(Int32Array::from_iter_values(
                rows.iter().map(|r| r.revision),
            )),
            timestamp_array(rows.iter().map(|r| r.available_at_us)),
            Arc::new(Int64Array::from_iter_values(rows.iter().map(|r| r.open_e8))),
            Arc::new(Int64Array::from_iter_values(rows.iter().map(|r| r.high_e8))),
            Arc::new(Int64Array::from_iter_values(rows.iter().map(|r| r.low_e8))),
            Arc::new(Int64Array::from_iter_values(
                rows.iter().map(|r| r.close_e8),
            )),
            Arc::new(StringArray::from_iter_values(
                rows.iter().map(|r| mark_source_name(r.mark_source)),
            )),
        ];
        RecordBatch::try_new(Arc::clone(schema), columns)
    }
}

fn decode_mark_source(sources: &StringArray, row: usize) -> Result<MarkSource, DecodeFailure> {
    let source = if sources.is_null(row) {
        None
    } else {
        parse_mark_source(sources.value(row))
    };
    source.ok_or_else(|| DecodeFailure {
        row: Some(row),
        rule: Some(RowRule::MarkSourceName),
        detail: "column mark_source".to_string(),
    })
}

pub(crate) fn primitive_column<T: ArrowPrimitiveType>(
    batch: &RecordBatch,
    index: usize,
) -> Result<&PrimitiveArray<T>, DecodeFailure> {
    let column = batch
        .columns()
        .get(index)
        .ok_or_else(|| DecodeFailure::column(format!("batch has no column {index}")))?;
    column.as_primitive_opt::<T>().ok_or_else(|| {
        DecodeFailure::column(format!(
            "column {index} has type {}, expected {}",
            column.data_type(),
            T::DATA_TYPE
        ))
    })
}

/// A `decimal128_38_8` column whose values all fit precision 38 (the first row that does not is
/// [`RowRule::DecimalPrecision`]).
pub(crate) fn decimal_column(
    batch: &RecordBatch,
    index: usize,
) -> Result<&PrimitiveArray<Decimal128Type>, DecodeFailure> {
    let column = primitive_column::<Decimal128Type>(batch, index)?;
    let outside = column
        .iter()
        .position(|value| value.is_some_and(|v| !(-DECIMAL_MAX..=DECIMAL_MAX).contains(&v)));
    match outside {
        Some(row) => Err(DecodeFailure {
            row: Some(row),
            rule: Some(RowRule::DecimalPrecision),
            detail: format!(
                "column {} exceeds precision {DECIMAL_PRECISION}",
                batch.schema().field(index).name()
            ),
        }),
        None => Ok(column),
    }
}

pub(crate) fn required<T: ArrowPrimitiveType>(
    array: &PrimitiveArray<T>,
    row: usize,
) -> Result<T::Native, DecodeFailure> {
    if array.is_null(row) {
        return Err(DecodeFailure {
            row: Some(row),
            rule: None,
            detail: "null in a non-nullable column".to_string(),
        });
    }
    Ok(array.value(row))
}

fn optional<T: ArrowPrimitiveType>(array: &PrimitiveArray<T>, row: usize) -> Option<T::Native> {
    if array.is_null(row) {
        None
    } else {
        Some(array.value(row))
    }
}

pub(crate) fn timestamp_array(values: impl Iterator<Item = i64>) -> ArrayRef {
    Arc::new(TimestampMicrosecondArray::from_iter_values(values).with_timezone("UTC"))
}

pub(crate) fn decimal_array(
    values: impl Iterator<Item = Option<i128>>,
) -> Result<ArrayRef, ArrowError> {
    Ok(Arc::new(
        values
            .collect::<Decimal128Array>()
            .with_precision_and_scale(DECIMAL_PRECISION, DECIMAL_SCALE)?,
    ))
}
