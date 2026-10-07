//! Typed row of the Hyperliquid context lake stream (PLAN I38-b C90-16): `hl_asset_ctx.v1` →
//! [`HlAssetCtxRow`] (registry R13, venue `hyperliquid`, forward collection only). Arrow batch
//! decoding/encoding and the value row rules; column order = `schema::HL_ASSET_CTX_COLUMNS`.
//! Helpers are shared with [`super::rows`] and [`super::sample_rows`].
use std::sync::Arc;

use arrow::array::{ArrayRef, Int32Array};
use arrow::datatypes::{Int32Type, SchemaRef, TimestampMicrosecondType};
use arrow::error::ArrowError;
use arrow::record_batch::RecordBatch;

use super::error::RowRule;
use super::rows::{
    DecodeFailure, LakeRow, decimal_array, decimal_column, primitive_column, required,
    timestamp_array,
};
use super::sample_rows::{build_key_columns, first_broken};
use super::schema::LakeStream;

/// µs of the M1 interval (every lake schema is M1, `schema::validate_table`).
const MINUTE_US: i64 = 60_000_000;
/// Bounds of `max_leverage` (`hl_asset_ctx.v1` row rule). Hyperliquid lists 3x~40x (docs
/// "Liquidations"); the bound leaves room for a venue change without admitting nonsense.
const MAX_LEVERAGE: std::ops::RangeInclusive<i32> = 1..=200;

/// One `hl_asset_ctx_1m` row (registry R13, `hl_asset_ctx.v1`).
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HlAssetCtxRow {
    pub open_time_us: i64,
    pub revision: i32,
    pub available_at_us: i64,
    pub sample_time_us: i64,
    /// Open interest in coins × 1e8.
    pub open_interest_e8: i128,
    pub max_leverage: i32,
}

impl LakeRow for HlAssetCtxRow {
    const STREAM: LakeStream = LakeStream::HlAssetCtx1m;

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
        let sample_outside = self.sample_time_us < self.open_time_us
            || self.sample_time_us >= self.open_time_us.saturating_add(MINUTE_US)
            || self.sample_time_us > self.available_at_us;
        first_broken(
            self.open_time_us,
            &[
                (sample_outside, RowRule::SampleInsideMinute, "sample_time"),
                (
                    self.open_interest_e8 < 0,
                    RowRule::OpenInterestNonNegative,
                    "open_interest_e8",
                ),
                (
                    !MAX_LEVERAGE.contains(&self.max_leverage),
                    RowRule::MaxLeverageRange,
                    "max_leverage",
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
        let max_leverage = primitive_column::<Int32Type>(batch, 5)?;
        (0..batch.num_rows())
            .map(|row| {
                Ok(HlAssetCtxRow {
                    open_time_us: required(open_time, row)?,
                    revision: required(revision, row)?,
                    available_at_us: required(available_at, row)?,
                    sample_time_us: required(sample_time, row)?,
                    open_interest_e8: required(open_interest, row)?,
                    max_leverage: required(max_leverage, row)?,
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
        columns.push(Arc::new(Int32Array::from_iter_values(
            rows.iter().map(|r| r.max_leverage),
        )) as ArrayRef);
        RecordBatch::try_new(Arc::clone(schema), columns)
    }
}
