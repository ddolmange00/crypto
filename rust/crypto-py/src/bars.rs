//! Bar table parsing shared by `map_snapshot` and `evaluate_trigger` (ARCHITECTURE.md §2 `Bar`).
//! One Arrow IPC `RecordBatch`, one row per bar, columns `venue · symbol · origin · tf ·
//! open_time_us · open_e8 · high_e8 · low_e8 · close_e8 · volume_e8 · finalized ·
//! bar_source_revision · late` (the `Bar`/`BarFields` fields, ARCHITECTURE.md §5-2). `volume_e8`
//! is carried as `Int64`, not the lake's `Decimal128(38,8)` (canon silent on crypto-py's Arrow
//! column layout; a lake-schema-exact columnation is future work, PLAN follow-up) — a volume
//! beyond `i64` range is refused rather than silently truncated.
use arrow::record_batch::RecordBatch;
use crypto_domain::bar::{Bar, BarFields, SeriesId};
use crypto_domain::num::{Px, Ts, Vol};
use pyo3::PyResult;

use crate::arrow_io::{
    bool_column, int32_column, int64_column, required_bool, required_i32, required_i64, utf8_column,
};
use crate::pyerr::to_value_error;
use crate::vocab::{parse_origin, parse_symbol, parse_tf, parse_venue};

/// One `Bar` per row of `batch`, in row order (callers group/sort as their consumer needs).
pub fn read_bars(batch: &RecordBatch) -> PyResult<Vec<Bar>> {
    let venue = utf8_column(batch, "venue")?;
    let symbol = utf8_column(batch, "symbol")?;
    let origin = utf8_column(batch, "origin")?;
    let tf = utf8_column(batch, "tf")?;
    let open_time_us = int64_column(batch, "open_time_us")?;
    let open_e8 = int64_column(batch, "open_e8")?;
    let high_e8 = int64_column(batch, "high_e8")?;
    let low_e8 = int64_column(batch, "low_e8")?;
    let close_e8 = int64_column(batch, "close_e8")?;
    let volume_e8 = int64_column(batch, "volume_e8")?;
    let finalized = bool_column(batch, "finalized")?;
    let bar_source_revision = int32_column(batch, "bar_source_revision")?;
    let late = bool_column(batch, "late")?;

    let mut bars = Vec::with_capacity(batch.num_rows());
    for row in 0..batch.num_rows() {
        let fields = BarFields {
            series_id: SeriesId {
                venue: parse_venue(&required_string(venue, row, "venue")?)?,
                symbol: parse_symbol(&required_string(symbol, row, "symbol")?)?,
                origin: parse_origin(&required_string(origin, row, "origin")?)?,
            },
            tf: parse_tf(&required_string(tf, row, "tf")?)?,
            open_time: Ts(required_i64(open_time_us, row, "open_time_us")?),
            open: Px(required_i64(open_e8, row, "open_e8")?),
            high: Px(required_i64(high_e8, row, "high_e8")?),
            low: Px(required_i64(low_e8, row, "low_e8")?),
            close: Px(required_i64(close_e8, row, "close_e8")?),
            volume: Vol(i128::from(required_i64(volume_e8, row, "volume_e8")?)),
            finalized: required_bool(finalized, row, "finalized")?,
            bar_source_revision: u32::try_from(required_i32(
                bar_source_revision,
                row,
                "bar_source_revision",
            )?)
            .map_err(|error| to_value_error(format!("row {row}: bar_source_revision: {error}")))?,
            late: required_bool(late, row, "late")?,
        };
        bars.push(Bar::try_from(fields).map_err(to_value_error)?);
    }
    Ok(bars)
}

fn required_string(array: &arrow::array::StringArray, row: usize, name: &str) -> PyResult<String> {
    crate::arrow_io::required_utf8(array, row, name)
}
