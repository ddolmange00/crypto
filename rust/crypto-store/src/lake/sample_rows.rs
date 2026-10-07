//! Typed rows of the live-capture lake streams (`agg_trade_flow.v1` → [`TradeRow`],
//! `open_interest.v1` → [`OpenInterestRow`], `premium_index.v1` → [`PremiumRow`]): Arrow batch
//! decoding/encoding and the value row rules of each schema (ARCHITECTURE.md §3-3 R9 · R5 · R6).
//! Column order = `schema::{TRADE,OPEN_INTEREST,PREMIUM}_COLUMNS`; helpers are shared with
//! [`super::rows`].
use std::sync::Arc;

use arrow::array::{Array, ArrayRef, AsArray, Int32Array, Int64Array, StringArray};
use arrow::datatypes::{Int32Type, Int64Type, SchemaRef, TimestampMicrosecondType};
use arrow::error::ArrowError;
use arrow::record_batch::RecordBatch;
use crypto_domain::shadow::MarkSource;

use super::error::RowRule;
use super::rows::{
    DecodeFailure, LakeRow, decimal_array, decimal_column, describe_value_break, mark_source_name,
    primitive_column, required, timestamp_array,
};
use super::schema::LakeStream;

/// µs of the M1 interval (every lake schema is M1, `schema::validate_table`).
const MINUTE_US: i64 = 60_000_000;

/// One `trades_1m` row (registry R9 rollup, `agg_trade_flow.v1`).
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TradeRow {
    pub open_time_us: i64,
    pub revision: i32,
    pub available_at_us: i64,
    pub taker_buy_volume_e8: i128,
    pub taker_sell_volume_e8: i128,
    pub cvd_e8: i128,
    pub agg_trade_count: i64,
    pub first_agg_trade_id: i64,
    pub last_agg_trade_id: i64,
}

/// One `open_interest_1m` row (registry R5, `open_interest.v1`).
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OpenInterestRow {
    pub open_time_us: i64,
    pub revision: i32,
    pub available_at_us: i64,
    pub sample_time_us: i64,
    pub open_interest_e8: i128,
}

/// One `premium_1m` row (registry R6, `premium_index.v1`).
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PremiumRow {
    pub open_time_us: i64,
    pub revision: i32,
    pub available_at_us: i64,
    pub sample_time_us: i64,
    pub mark_e8: i64,
    pub index_e8: i64,
    pub basis_e8: i64,
    pub last_funding_rate_e8: i64,
    pub next_funding_time_us: i64,
    /// `MarkSampled` (REST premiumIndex) or `MarkWs` (WS markPrice@1s).
    pub sample_source: MarkSource,
}

pub(crate) fn first_broken(
    open_time_us: i64,
    checks: &[(bool, RowRule, &str)],
) -> Result<(), (RowRule, String)> {
    match checks.iter().find(|(broken, _, _)| *broken) {
        Some((_, rule, columns)) => Err((*rule, describe_value_break(open_time_us, columns))),
        None => Ok(()),
    }
}

/// `open ≤ sample < open + 1m` and `sample ≤ available_at`.
fn is_sample_outside(open_time_us: i64, sample_time_us: i64, available_at_us: i64) -> bool {
    sample_time_us < open_time_us
        || sample_time_us >= open_time_us.saturating_add(MINUTE_US)
        || sample_time_us > available_at_us
}

pub(crate) fn build_key_columns<R: LakeRow>(rows: &[R]) -> Vec<ArrayRef> {
    vec![
        timestamp_array(rows.iter().map(LakeRow::open_time_us)),
        Arc::new(Int32Array::from_iter_values(
            rows.iter().map(LakeRow::revision),
        )),
        timestamp_array(rows.iter().map(LakeRow::available_at_us)),
    ]
}

macro_rules! key_accessors {
    () => {
        fn open_time_us(&self) -> i64 {
            self.open_time_us
        }

        fn revision(&self) -> i32 {
            self.revision
        }

        fn available_at_us(&self) -> i64 {
            self.available_at_us
        }
    };
}

impl LakeRow for TradeRow {
    const STREAM: LakeStream = LakeStream::Trades1m;

    key_accessors!();

    fn validate_values(&self) -> Result<(), (RowRule, String)> {
        let span = i128::from(self.last_agg_trade_id) - i128::from(self.first_agg_trade_id) + 1;
        first_broken(
            self.open_time_us,
            &[
                (
                    self.taker_buy_volume_e8 < 0 || self.taker_sell_volume_e8 < 0,
                    RowRule::TradeVolumeNonNegative,
                    "taker_buy_volume_e8/taker_sell_volume_e8",
                ),
                (
                    self.taker_buy_volume_e8
                        .checked_sub(self.taker_sell_volume_e8)
                        != Some(self.cvd_e8),
                    RowRule::CvdIsDelta,
                    "cvd_e8",
                ),
                (
                    self.agg_trade_count < 1
                        || self.first_agg_trade_id < 0
                        || self.first_agg_trade_id > self.last_agg_trade_id
                        || span != i128::from(self.agg_trade_count),
                    RowRule::AggTradeIdSpan,
                    "agg_trade_count/first_agg_trade_id/last_agg_trade_id",
                ),
            ],
        )
    }

    fn decode_batch(batch: &RecordBatch) -> Result<Vec<Self>, DecodeFailure> {
        let open_time = primitive_column::<TimestampMicrosecondType>(batch, 0)?;
        let revision = primitive_column::<Int32Type>(batch, 1)?;
        let available_at = primitive_column::<TimestampMicrosecondType>(batch, 2)?;
        let buy = decimal_column(batch, 3)?;
        let sell = decimal_column(batch, 4)?;
        let cvd = decimal_column(batch, 5)?;
        let ints = [6, 7, 8]
            .map(|index| primitive_column::<Int64Type>(batch, index))
            .into_iter()
            .collect::<Result<Vec<_>, _>>()?;
        (0..batch.num_rows())
            .map(|row| {
                Ok(TradeRow {
                    open_time_us: required(open_time, row)?,
                    revision: required(revision, row)?,
                    available_at_us: required(available_at, row)?,
                    taker_buy_volume_e8: required(buy, row)?,
                    taker_sell_volume_e8: required(sell, row)?,
                    cvd_e8: required(cvd, row)?,
                    agg_trade_count: required(ints[0], row)?,
                    first_agg_trade_id: required(ints[1], row)?,
                    last_agg_trade_id: required(ints[2], row)?,
                })
            })
            .collect()
    }

    fn build_batch(rows: &[Self], schema: &SchemaRef) -> Result<RecordBatch, ArrowError> {
        let mut columns = build_key_columns(rows);
        columns.extend([
            decimal_array(rows.iter().map(|r| Some(r.taker_buy_volume_e8)))?,
            decimal_array(rows.iter().map(|r| Some(r.taker_sell_volume_e8)))?,
            decimal_array(rows.iter().map(|r| Some(r.cvd_e8)))?,
            Arc::new(Int64Array::from_iter_values(
                rows.iter().map(|r| r.agg_trade_count),
            )) as ArrayRef,
            Arc::new(Int64Array::from_iter_values(
                rows.iter().map(|r| r.first_agg_trade_id),
            )),
            Arc::new(Int64Array::from_iter_values(
                rows.iter().map(|r| r.last_agg_trade_id),
            )),
        ]);
        RecordBatch::try_new(Arc::clone(schema), columns)
    }
}

impl LakeRow for OpenInterestRow {
    const STREAM: LakeStream = LakeStream::OpenInterest1m;

    key_accessors!();

    fn validate_values(&self) -> Result<(), (RowRule, String)> {
        first_broken(
            self.open_time_us,
            &[
                (
                    is_sample_outside(self.open_time_us, self.sample_time_us, self.available_at_us),
                    RowRule::SampleInsideMinute,
                    "sample_time",
                ),
                (
                    self.open_interest_e8 < 0,
                    RowRule::OpenInterestNonNegative,
                    "open_interest_e8",
                ),
            ],
        )
    }

    fn decode_batch(batch: &RecordBatch) -> Result<Vec<Self>, DecodeFailure> {
        let open_time = primitive_column::<TimestampMicrosecondType>(batch, 0)?;
        let revision = primitive_column::<Int32Type>(batch, 1)?;
        let available_at = primitive_column::<TimestampMicrosecondType>(batch, 2)?;
        let sample_time = primitive_column::<TimestampMicrosecondType>(batch, 3)?;
        let open_interest = decimal_column(batch, 4)?;
        (0..batch.num_rows())
            .map(|row| {
                Ok(OpenInterestRow {
                    open_time_us: required(open_time, row)?,
                    revision: required(revision, row)?,
                    available_at_us: required(available_at, row)?,
                    sample_time_us: required(sample_time, row)?,
                    open_interest_e8: required(open_interest, row)?,
                })
            })
            .collect()
    }

    fn build_batch(rows: &[Self], schema: &SchemaRef) -> Result<RecordBatch, ArrowError> {
        let mut columns = build_key_columns(rows);
        columns.push(timestamp_array(rows.iter().map(|r| r.sample_time_us)));
        columns.push(decimal_array(
            rows.iter().map(|r| Some(r.open_interest_e8)),
        )?);
        RecordBatch::try_new(Arc::clone(schema), columns)
    }
}

const PREMIUM_SOURCES: [MarkSource; 2] = [MarkSource::MarkSampled, MarkSource::MarkWs];

impl LakeRow for PremiumRow {
    const STREAM: LakeStream = LakeStream::Premium1m;

    key_accessors!();

    fn validate_values(&self) -> Result<(), (RowRule, String)> {
        first_broken(
            self.open_time_us,
            &[
                (
                    is_sample_outside(self.open_time_us, self.sample_time_us, self.available_at_us),
                    RowRule::SampleInsideMinute,
                    "sample_time",
                ),
                (
                    self.mark_e8 <= 0 || self.index_e8 <= 0,
                    RowRule::PremiumPricePositive,
                    "mark_e8/index_e8",
                ),
                (
                    self.mark_e8.checked_sub(self.index_e8) != Some(self.basis_e8),
                    RowRule::BasisIsDelta,
                    "basis_e8",
                ),
                (
                    !PREMIUM_SOURCES.contains(&self.sample_source),
                    RowRule::SampleSourceName,
                    "sample_source",
                ),
            ],
        )
    }

    fn decode_batch(batch: &RecordBatch) -> Result<Vec<Self>, DecodeFailure> {
        let open_time = primitive_column::<TimestampMicrosecondType>(batch, 0)?;
        let revision = primitive_column::<Int32Type>(batch, 1)?;
        let available_at = primitive_column::<TimestampMicrosecondType>(batch, 2)?;
        let sample_time = primitive_column::<TimestampMicrosecondType>(batch, 3)?;
        let ints = [4, 5, 6, 7]
            .map(|index| primitive_column::<Int64Type>(batch, index))
            .into_iter()
            .collect::<Result<Vec<_>, _>>()?;
        let next_funding = primitive_column::<TimestampMicrosecondType>(batch, 8)?;
        let sources = batch
            .column(9)
            .as_string_opt::<i32>()
            .ok_or_else(|| DecodeFailure::column("column 9 is not Utf8".to_string()))?;
        (0..batch.num_rows())
            .map(|row| {
                Ok(PremiumRow {
                    open_time_us: required(open_time, row)?,
                    revision: required(revision, row)?,
                    available_at_us: required(available_at, row)?,
                    sample_time_us: required(sample_time, row)?,
                    mark_e8: required(ints[0], row)?,
                    index_e8: required(ints[1], row)?,
                    basis_e8: required(ints[2], row)?,
                    last_funding_rate_e8: required(ints[3], row)?,
                    next_funding_time_us: required(next_funding, row)?,
                    sample_source: decode_sample_source(sources, row)?,
                })
            })
            .collect()
    }

    fn build_batch(rows: &[Self], schema: &SchemaRef) -> Result<RecordBatch, ArrowError> {
        let mut columns = build_key_columns(rows);
        columns.extend([
            timestamp_array(rows.iter().map(|r| r.sample_time_us)),
            Arc::new(Int64Array::from_iter_values(rows.iter().map(|r| r.mark_e8))) as ArrayRef,
            Arc::new(Int64Array::from_iter_values(
                rows.iter().map(|r| r.index_e8),
            )),
            Arc::new(Int64Array::from_iter_values(
                rows.iter().map(|r| r.basis_e8),
            )),
            Arc::new(Int64Array::from_iter_values(
                rows.iter().map(|r| r.last_funding_rate_e8),
            )),
            timestamp_array(rows.iter().map(|r| r.next_funding_time_us)),
            Arc::new(StringArray::from_iter_values(
                rows.iter().map(|r| mark_source_name(r.sample_source)),
            )),
        ]);
        RecordBatch::try_new(Arc::clone(schema), columns)
    }
}

fn decode_sample_source(sources: &StringArray, row: usize) -> Result<MarkSource, DecodeFailure> {
    let source = if sources.is_null(row) {
        None
    } else {
        PREMIUM_SOURCES
            .into_iter()
            .find(|source| mark_source_name(*source) == sources.value(row))
    };
    source.ok_or_else(|| DecodeFailure {
        row: Some(row),
        rule: Some(RowRule::SampleSourceName),
        detail: "column sample_source".to_string(),
    })
}
