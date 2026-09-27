//! Typed reads of Binance JSON fields. Prices, quantities and rates arrive as decimal strings and
//! are parsed exactly into e8 integers (ARCHITECTURE §5-2, no f64); times arrive as ms epochs and
//! are refused outside `MARKET_DATA_EPOCH_WINDOW` (T01 seconds/ms mix-up).
use crypto_domain::num::{Px, Qty, Rate, Ts, Vol};
use crypto_domain::time::{EpochUnit, MARKET_DATA_EPOCH_WINDOW, parse_epoch};
use serde_json::{Map, Value};

use crate::live::error::LiveError;

pub(crate) fn read_object<'a>(
    value: &'a Value,
    what: &str,
) -> Result<&'a Map<String, Value>, LiveError> {
    value
        .as_object()
        .ok_or_else(|| LiveError::frame(format!("{what} is not an object")))
}

pub(crate) fn read_array<'a>(value: &'a Value, what: &str) -> Result<&'a [Value], LiveError> {
    value
        .as_array()
        .map(Vec::as_slice)
        .ok_or_else(|| LiveError::frame(format!("{what} is not an array")))
}

pub(crate) fn read_field<'a>(
    object: &'a Map<String, Value>,
    key: &str,
) -> Result<&'a Value, LiveError> {
    object
        .get(key)
        .ok_or_else(|| LiveError::frame(format!("field `{key}` missing")))
}

pub(crate) fn read_str<'a>(value: &'a Value, what: &str) -> Result<&'a str, LiveError> {
    value
        .as_str()
        .ok_or_else(|| LiveError::frame(format!("`{what}` is not a string")))
}

pub(crate) fn read_u64(value: &Value, what: &str) -> Result<u64, LiveError> {
    value
        .as_u64()
        .ok_or_else(|| LiveError::frame(format!("`{what}` is not a non-negative integer")))
}

pub(crate) fn read_bool(value: &Value, what: &str) -> Result<bool, LiveError> {
    value
        .as_bool()
        .ok_or_else(|| LiveError::frame(format!("`{what}` is not a boolean")))
}

/// Millisecond epoch → µs `Ts` inside the market-data window.
pub(crate) fn read_ms_time(value: &Value, what: &str) -> Result<Ts, LiveError> {
    let raw = value
        .as_i64()
        .ok_or_else(|| LiveError::frame(format!("`{what}` is not an integer ms epoch")))?;
    Ok(parse_epoch(
        raw,
        EpochUnit::Millis,
        MARKET_DATA_EPOCH_WINDOW,
    )?)
}

pub(crate) fn read_px(value: &Value, what: &str) -> Result<Px, LiveError> {
    Ok(Px::from_decimal_str(read_str(value, what)?)?)
}

pub(crate) fn read_qty(value: &Value, what: &str) -> Result<Qty, LiveError> {
    Ok(Qty::from_decimal_str(read_str(value, what)?)?)
}

pub(crate) fn read_rate(value: &Value, what: &str) -> Result<Rate, LiveError> {
    Ok(Rate::from_decimal_str(read_str(value, what)?)?)
}

pub(crate) fn read_vol(value: &Value, what: &str) -> Result<Vol, LiveError> {
    Ok(Vol::from_decimal_str(read_str(value, what)?)?)
}

/// Element `index` of a positional row (Binance kline arrays).
pub(crate) fn read_index(row: &[Value], index: usize) -> Result<&Value, LiveError> {
    row.get(index)
        .ok_or_else(|| LiveError::frame(format!("row has no element {index}")))
}

/// `[[price, qty], …]` book levels.
pub(crate) fn read_levels(value: &Value, what: &str) -> Result<Vec<(Px, Qty)>, LiveError> {
    read_array(value, what)?
        .iter()
        .map(|level| {
            let pair = read_array(level, what)?;
            Ok((
                read_px(read_index(pair, 0)?, what)?,
                read_qty(read_index(pair, 1)?, what)?,
            ))
        })
        .collect()
}
