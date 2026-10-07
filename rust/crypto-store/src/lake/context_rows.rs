//! Typed rows of the context lake streams (PLAN I38-a · I38-b): `funding_rate.v1` → [`FundingRow`]
//! (registry R4 settlements), `positioning.v1` → [`PositioningRow`] (registry R12 5m long/short
//! ratio snapshots) and `open_interest_hist.v1` → [`OpenInterestHistRow`] (registry R12 5m open
//! interest snapshots). Arrow batch decoding/encoding and the value row rules of each schema;
//! column order = `schema::{FUNDING,POSITIONING,OPEN_INTEREST_HIST}_COLUMNS`. Helpers are shared
//! with [`super::rows`] and [`super::sample_rows`].
use std::sync::Arc;

use arrow::array::{ArrayRef, Int32Array, Int64Array};
use arrow::datatypes::{Int32Type, Int64Type, SchemaRef, TimestampMicrosecondType};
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
/// µs of the 5m snapshot grid of `positioning.v1`.
const FIVE_MINUTES_US: i64 = 5 * MINUTE_US;
/// Bounds of `funding_interval_hours` (`funding_rate.v1` row rule).
const FUNDING_INTERVAL_HOURS: std::ops::RangeInclusive<i32> = 1..=24;

/// One `funding_1m` row (registry R4 settlement, `funding_rate.v1`).
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FundingRow {
    pub open_time_us: i64,
    pub revision: i32,
    pub available_at_us: i64,
    /// Settlement instant (`calc_time`).
    pub funding_time_us: i64,
    pub funding_interval_hours: i32,
    /// Settled rate per interval × 1e8, positive = longs pay.
    pub funding_rate_e8: i64,
}

/// One `positioning_1m` row (registry R12, `positioning.v1`): a 5m snapshot.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PositioningRow {
    /// Snapshot instant (a whole 5m boundary) = the minute label.
    pub open_time_us: i64,
    pub revision: i32,
    pub available_at_us: i64,
    pub global_long_short_ratio_e8: i64,
    pub top_position_long_short_ratio_e8: i64,
}

/// One `open_interest_hist_1m` row (registry R12, `open_interest_hist.v1`): a 5m OI snapshot.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OpenInterestHistRow {
    /// Snapshot instant (a whole 5m boundary) = the minute label.
    pub open_time_us: i64,
    pub revision: i32,
    pub available_at_us: i64,
    /// Open interest in base-asset units × 1e8.
    pub sum_open_interest_e8: i128,
}

impl LakeRow for FundingRow {
    const STREAM: LakeStream = LakeStream::Funding1m;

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
        let outside = self.funding_time_us <= self.open_time_us
            || self.funding_time_us > self.open_time_us.saturating_add(MINUTE_US)
            || self.funding_time_us > self.available_at_us;
        first_broken(
            self.open_time_us,
            &[
                (outside, RowRule::FundingTimeInsideMinute, "funding_time"),
                (
                    !FUNDING_INTERVAL_HOURS.contains(&self.funding_interval_hours),
                    RowRule::FundingIntervalHours,
                    "funding_interval_hours",
                ),
            ],
        )
    }

    fn decode_batch(batch: &RecordBatch) -> Result<Vec<Self>, DecodeFailure> {
        let open_time = primitive_column::<TimestampMicrosecondType>(batch, 0)?;
        let revision = primitive_column::<Int32Type>(batch, 1)?;
        let available_at = primitive_column::<TimestampMicrosecondType>(batch, 2)?;
        let funding_time = primitive_column::<TimestampMicrosecondType>(batch, 3)?;
        let hours = primitive_column::<Int32Type>(batch, 4)?;
        let rate = primitive_column::<Int64Type>(batch, 5)?;
        (0..batch.num_rows())
            .map(|row| {
                Ok(FundingRow {
                    open_time_us: required(open_time, row)?,
                    revision: required(revision, row)?,
                    available_at_us: required(available_at, row)?,
                    funding_time_us: required(funding_time, row)?,
                    funding_interval_hours: required(hours, row)?,
                    funding_rate_e8: required(rate, row)?,
                })
            })
            .collect()
    }

    fn build_batch(rows: &[Self], schema: &SchemaRef) -> Result<RecordBatch, ArrowError> {
        let mut columns = build_key_columns(rows);
        columns.extend([
            timestamp_array(rows.iter().map(|r| r.funding_time_us)),
            Arc::new(Int32Array::from_iter_values(
                rows.iter().map(|r| r.funding_interval_hours),
            )) as ArrayRef,
            Arc::new(Int64Array::from_iter_values(
                rows.iter().map(|r| r.funding_rate_e8),
            )),
        ]);
        RecordBatch::try_new(Arc::clone(schema), columns)
    }
}

impl LakeRow for PositioningRow {
    const STREAM: LakeStream = LakeStream::Positioning1m;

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
        first_broken(
            self.open_time_us,
            &[
                (
                    self.open_time_us.rem_euclid(FIVE_MINUTES_US) != 0,
                    RowRule::SnapshotOnFiveMinutes,
                    "open_time",
                ),
                (
                    self.global_long_short_ratio_e8 <= 0
                        || self.top_position_long_short_ratio_e8 <= 0,
                    RowRule::RatioPositive,
                    "global_long_short_ratio_e8/top_position_long_short_ratio_e8",
                ),
            ],
        )
    }

    fn decode_batch(batch: &RecordBatch) -> Result<Vec<Self>, DecodeFailure> {
        let open_time = primitive_column::<TimestampMicrosecondType>(batch, 0)?;
        let revision = primitive_column::<Int32Type>(batch, 1)?;
        let available_at = primitive_column::<TimestampMicrosecondType>(batch, 2)?;
        let global = primitive_column::<Int64Type>(batch, 3)?;
        let top = primitive_column::<Int64Type>(batch, 4)?;
        (0..batch.num_rows())
            .map(|row| {
                Ok(PositioningRow {
                    open_time_us: required(open_time, row)?,
                    revision: required(revision, row)?,
                    available_at_us: required(available_at, row)?,
                    global_long_short_ratio_e8: required(global, row)?,
                    top_position_long_short_ratio_e8: required(top, row)?,
                })
            })
            .collect()
    }

    fn build_batch(rows: &[Self], schema: &SchemaRef) -> Result<RecordBatch, ArrowError> {
        let mut columns = build_key_columns(rows);
        columns.extend([
            Arc::new(Int64Array::from_iter_values(
                rows.iter().map(|r| r.global_long_short_ratio_e8),
            )) as ArrayRef,
            Arc::new(Int64Array::from_iter_values(
                rows.iter().map(|r| r.top_position_long_short_ratio_e8),
            )),
        ]);
        RecordBatch::try_new(Arc::clone(schema), columns)
    }
}

impl LakeRow for OpenInterestHistRow {
    const STREAM: LakeStream = LakeStream::OpenInterestHist1m;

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
        first_broken(
            self.open_time_us,
            &[
                (
                    self.open_time_us.rem_euclid(FIVE_MINUTES_US) != 0,
                    RowRule::SnapshotOnFiveMinutes,
                    "open_time",
                ),
                (
                    self.sum_open_interest_e8 < 0,
                    RowRule::OpenInterestNonNegative,
                    "sum_open_interest_e8",
                ),
            ],
        )
    }

    fn decode_batch(batch: &RecordBatch) -> Result<Vec<Self>, DecodeFailure> {
        let open_time = primitive_column::<TimestampMicrosecondType>(batch, 0)?;
        let revision = primitive_column::<Int32Type>(batch, 1)?;
        let available_at = primitive_column::<TimestampMicrosecondType>(batch, 2)?;
        let open_interest = decimal_column(batch, 3)?;
        (0..batch.num_rows())
            .map(|row| {
                Ok(OpenInterestHistRow {
                    open_time_us: required(open_time, row)?,
                    revision: required(revision, row)?,
                    available_at_us: required(available_at, row)?,
                    sum_open_interest_e8: required(open_interest, row)?,
                })
            })
            .collect()
    }

    fn build_batch(rows: &[Self], schema: &SchemaRef) -> Result<RecordBatch, ArrowError> {
        let mut columns = build_key_columns(rows);
        columns.push(decimal_array(
            rows.iter().map(|r| Some(r.sum_open_interest_e8)),
        )?);
        RecordBatch::try_new(Arc::clone(schema), columns)
    }
}
