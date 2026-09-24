//! Bar fixtures shared by the crypto-data integration tests (C20-10). Each test crate uses a
//! subset of them, hence the module-wide `dead_code` allowance.
#![allow(dead_code)]

use std::error::Error;

use crypto_data::bars::compute_series_hash;
use crypto_data::bars::{BarAggregator, BarError, BarStatus, DERIVED_TFS, DerivedInterval};
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::error::ContractError;
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::{self, Tf, TimeError};

pub type TestResult = Result<(), Box<dyn Error>>;

pub const MINUTE: i64 = 60_000_000;
pub const HOUR: i64 = 60 * MINUTE;
pub const DAY: i64 = 24 * HOUR;
pub const SECOND: i64 = 1_000_000;

/// UTC instant of a civil date and time.
pub fn at(year: i64, month: u32, day: u32, hour: i64, minute: i64) -> Result<Ts, TimeError> {
    let days = time::days_from_civil(year, month, day)?;
    Ok(Ts(days * DAY + hour * HOUR + minute * MINUTE))
}

pub fn after(ts: Ts, minutes: i64) -> Ts {
    Ts(ts.0 + minutes * MINUTE)
}

pub fn native(venue: Venue) -> SeriesId {
    SeriesId {
        venue,
        symbol: Symbol::BTC,
        origin: SeriesOrigin::Native,
    }
}

pub fn derived(venue: Venue) -> SeriesId {
    SeriesId {
        origin: SeriesOrigin::Derived,
        ..native(venue)
    }
}

/// Finalized native 1m bar from `[open, high, low, close]`, revision 0.
pub fn minute(
    venue: Venue,
    open_time: Ts,
    ohlc: [i64; 4],
    volume: i128,
) -> Result<Bar, ContractError> {
    let [open, high, low, close] = ohlc;
    Bar::try_from(BarFields {
        series_id: native(venue),
        tf: Tf::M1,
        open_time,
        open: Px(open),
        high: Px(high),
        low: Px(low),
        close: Px(close),
        volume: Vol(volume),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })
}

/// Minute `index` of a deterministic integer price path starting at `start`.
pub fn synthetic(venue: Venue, start: Ts, index: i64) -> Result<Bar, ContractError> {
    let level = |i: i64| 6_000_000_000_000 + (i * 7_919).rem_euclid(2_003) * 1_000_000;
    let (open, close) = (level(index), level(index + 1));
    let high = open.max(close) + (index % 7 + 1) * 1_000_000;
    let low = open.min(close) - (index % 5 + 1) * 1_000_000;
    let volume = i128::from(index % 97 + 1) * 10_000_000;
    minute(venue, after(start, index), [open, high, low, close], volume)
}

/// `bar` as revision `revision`, edited by `edit`.
pub fn revise(
    bar: &Bar,
    revision: u32,
    edit: impl FnOnce(&mut BarFields),
) -> Result<Bar, ContractError> {
    let mut fields = bar.clone().into_fields();
    fields.bar_source_revision = revision;
    edit(&mut fields);
    Bar::try_from(fields)
}

/// `(tf, open, Some(([o, h, l, c], volume)) or None without a bar, present, expected, status,
/// revision)`: the value of a record — everything but `late` and `is_revision`.
pub type Row = (Tf, Ts, Option<([i64; 4], i128)>, u32, u32, BarStatus, u32);

pub fn row(record: &DerivedInterval) -> Row {
    let ohlcv = record.bar().map(|bar| {
        let ohlc = [bar.open.0, bar.high.0, bar.low.0, bar.close.0];
        (ohlc, bar.volume.0)
    });
    let coverage = record.coverage();
    (
        record.tf(),
        record.open_time(),
        ohlcv,
        coverage.present,
        coverage.expected,
        record.status(),
        record.revision(),
    )
}

/// `(late, is_revision, finalized)`: the emission stamp of a record.
pub fn stamp(record: &DerivedInterval) -> (bool, bool, bool) {
    let finalized = record.bar().is_some_and(|bar| bar.finalized);
    (record.is_late(), record.is_revision(), finalized)
}

/// `(tf, open_time)` of each record, in order.
pub fn keys(records: &[DerivedInterval]) -> Vec<(Tf, Ts)> {
    records
        .iter()
        .map(|record| (record.tf(), record.open_time()))
        .collect()
}

pub fn find<'a>(
    records: impl IntoIterator<Item = &'a DerivedInterval>,
    tf: Tf,
    open: Ts,
) -> Result<&'a DerivedInterval, String> {
    records
        .into_iter()
        .find(|record| record.tf() == tf && record.open_time() == open)
        .ok_or_else(|| format!("no {tf:?} record at {open:?}"))
}

pub fn bar_of(record: &DerivedInterval) -> Result<&Bar, String> {
    record.bar().ok_or_else(|| {
        format!(
            "{:?} record at {:?} has no bar",
            record.tf(),
            record.open_time()
        )
    })
}

/// Series hash of every derived timeframe, in `DERIVED_TFS` order.
pub fn series_hashes(aggregator: &BarAggregator) -> Result<Vec<Digest32>, BarError> {
    let series_id = aggregator.derived_series();
    DERIVED_TFS
        .into_iter()
        .map(|tf| compute_series_hash(series_id, tf, aggregator.read_series(tf)?))
        .collect()
}

/// Value rows of every materialized series, in `DERIVED_TFS` order.
pub fn series_rows(aggregator: &BarAggregator) -> Result<Vec<Vec<Row>>, BarError> {
    DERIVED_TFS
        .into_iter()
        .map(|tf| Ok(aggregator.read_series(tf)?.into_iter().map(row).collect()))
        .collect()
}
