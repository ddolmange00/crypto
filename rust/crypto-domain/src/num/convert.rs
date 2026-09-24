//! Boundary conversions between text, floats and e8 integers (ARCHITECTURE.md §5-2 · §5-4). No IO.
//!
//! | §5-2 row | rule | function |
//! |---|---|---|
//! | 원천 문자열 → e8 | decimal text → integer, never through a float | [`parse_decimal_e8`] |
//! | e8 정수 → f64 | exactly rounded (ties to even) | [`e8_to_f64`] |
//! | stat → 해시 입력 | `(x*1e8).round_ties_even()` | [`stat_to_hash_e8`] |
//! | ZoneView lo / hi · ε (stat → Px) | floor / ceil of `x*1e8` | [`stat_to_e8`], [`Px::from_stat`] |
//! | float 기원 수량 (research, golden) | Arm A snap | [`quantize_from_f64_snap`] |
//!
//! Python twin: `python/src/crypto_contracts/num.py`; both are pinned by
//! `rust/crypto-domain/tests/golden/num_v1.json` (C20-08).
use super::{NumError, Px, Qty, Rate, Rounding, Vol};

/// At most this many exponent digits in decimal text (`1e-8`, `1.5E+3`).
const MAX_EXPONENT_DIGITS: usize = 4;

/// Arm A `_STEP_SNAP_FRACTION = Decimal("1e-9")` (`00_auto_trade/src/auto_trade/risk/models.py:715`):
/// a fractional step `>= 1 − 1e-9 = 999_999_999 / 10^9` is float noise and snaps up one step.
const SNAP_THRESHOLD: u128 = 999_999_999;
const SNAP_THRESHOLD_SCALE: u128 = 1_000_000_000;

/// Significant digits of the Python `decimal` default context, which the Arm A quantizer divides in.
const DECIMAL_CONTEXT_PRECISION: u32 = 28;

/// 2^63 as f64 (exact).
const TWO_POW_63: f64 = 9_223_372_036_854_775_808.0;

fn overflow(op: &'static str) -> NumError {
    NumError::Overflow { op }
}

fn is_ascii_digits(text: &str) -> bool {
    text.bytes().all(|byte| byte.is_ascii_digit())
}

/// Splits an optional leading `+`/`-`.
fn split_sign(text: &str) -> (bool, &str) {
    match text.as_bytes().first() {
        Some(b'-') => (true, &text[1..]),
        Some(b'+') => (false, &text[1..]),
        _ => (false, text),
    }
}

/// Source decimal text → e8 integer (i128), exact.
///
/// Grammar: `[+-]? (digits ('.' digits?)? | '.' digits) ([eE] [+-]? digits{1,4})?` with ASCII
/// digits only — no whitespace, `_`, `NaN` or `inf`. A non-zero digit below 1e-8 is
/// [`NumError::PrecisionLoss`] (never rounded silently); trailing zeros are fine
/// (`"82150.10000000"`).
pub fn parse_decimal_e8(text: &str) -> Result<i128, NumError> {
    let invalid = || NumError::InvalidDecimal {
        text: text.to_string(),
    };
    let (negative, unsigned) = split_sign(text);
    let (mantissa, exponent) = match unsigned.find(['e', 'E']) {
        Some(at) => (&unsigned[..at], Some(&unsigned[at + 1..])),
        None => (unsigned, None),
    };
    let (int_part, frac_part) = mantissa.split_once('.').unwrap_or((mantissa, ""));
    if (int_part.is_empty() && frac_part.is_empty())
        || !is_ascii_digits(int_part)
        || !is_ascii_digits(frac_part)
    {
        return Err(invalid());
    }
    let exponent: i64 = match exponent {
        None => 0,
        Some(text_exponent) => {
            let (exponent_negative, digits) = split_sign(text_exponent);
            if digits.is_empty() || digits.len() > MAX_EXPONENT_DIGITS || !is_ascii_digits(digits) {
                return Err(invalid());
            }
            let magnitude: i64 = digits.parse().map_err(|_| invalid())?;
            if exponent_negative {
                -magnitude
            } else {
                magnitude
            }
        }
    };
    let digits = [int_part, frac_part].concat();
    let without_leading = digits.trim_start_matches('0');
    if without_leading.is_empty() {
        return Ok(0);
    }
    let significant = without_leading.trim_end_matches('0');
    let trailing_zeros = (without_leading.len() - significant.len()) as i64;
    // value · 1e8 = significant · 10^power
    let power = trailing_zeros - frac_part.len() as i64 + exponent + 8;
    if power < 0 {
        return Err(NumError::PrecisionLoss {
            text: text.to_string(),
        });
    }
    // 10^39 > i128::MAX: anything with 40+ integer digits overflows.
    if significant.len() as i64 + power > 39 {
        return Err(overflow("decimal → e8"));
    }
    let base: u128 = significant.parse().map_err(|_| overflow("decimal → e8"))?;
    let scale = u32::try_from(power)
        .ok()
        .and_then(|power| 10u128.checked_pow(power))
        .ok_or(overflow("decimal → e8"))?;
    let magnitude = base.checked_mul(scale).ok_or(overflow("decimal → e8"))?;
    if negative {
        0i128
            .checked_sub_unsigned(magnitude)
            .ok_or(overflow("decimal → e8"))
    } else {
        i128::try_from(magnitude).map_err(|_| overflow("decimal → e8"))
    }
}

fn narrow_to_i64(value: i128) -> Result<i64, NumError> {
    i64::try_from(value).map_err(|_| overflow("e8 → i64"))
}

impl Px {
    /// Source price text (`"82150.10"`) → `Px`, exact (§5-2).
    pub fn from_decimal_str(text: &str) -> Result<Px, NumError> {
        narrow_to_i64(parse_decimal_e8(text)?).map(Px)
    }

    /// Statistic price (VP, cluster, ATR-derived bound) → `Px` with an explicit direction (§5-2:
    /// ZoneView lo floor / hi ceil, ε and buffers ceil).
    pub fn from_stat(value: f64, rounding: Rounding) -> Result<Px, NumError> {
        stat_to_e8(value, rounding).map(Px)
    }

    pub fn to_f64(self) -> f64 {
        e8_to_f64(i128::from(self.0))
    }
}

impl Qty {
    pub fn from_decimal_str(text: &str) -> Result<Qty, NumError> {
        narrow_to_i64(parse_decimal_e8(text)?).map(Qty)
    }

    pub fn to_f64(self) -> f64 {
        e8_to_f64(i128::from(self.0))
    }
}

impl Rate {
    pub fn from_decimal_str(text: &str) -> Result<Rate, NumError> {
        narrow_to_i64(parse_decimal_e8(text)?).map(Rate)
    }

    pub fn to_f64(self) -> f64 {
        e8_to_f64(i128::from(self.0))
    }
}

impl Vol {
    pub fn from_decimal_str(text: &str) -> Result<Vol, NumError> {
        parse_decimal_e8(text).map(Vol)
    }

    pub fn to_f64(self) -> f64 {
        e8_to_f64(self.0)
    }
}

/// e8 integer → f64, exactly rounded (ties to even): `|value| < 2^53` casts exactly and divides
/// once by 1e8 (one IEEE rounding); larger values take an exact integer quotient. Equals Python
/// `value / 100_000_000` (int true division is correctly rounded).
pub fn e8_to_f64(value: i128) -> f64 {
    const EXACT_LIMIT: i128 = 1 << 53;
    if -EXACT_LIMIT < value && value < EXACT_LIMIT {
        return value as f64 / 1e8;
    }
    ratio_to_f64(value < 0, value.unsigned_abs(), 100_000_000)
}

/// Correctly rounded `magnitude / divisor` for `magnitude >= 2^53` and `1 <= divisor < 2^27`.
fn ratio_to_f64(negative: bool, magnitude: u128, divisor: u128) -> f64 {
    // Scale so the integer quotient keeps at least 55 significant bits (53 + guard + round).
    let magnitude_bits = 128 - magnitude.leading_zeros();
    let shift = 83u32.saturating_sub(magnitude_bits);
    let scaled = magnitude << shift;
    let quotient = scaled / divisor;
    let sticky = !scaled.is_multiple_of(divisor);
    let quotient_bits = 128 - quotient.leading_zeros();
    let mut dropped_bits = quotient_bits - 53;
    let mut mantissa = quotient >> dropped_bits;
    let dropped = quotient & ((1u128 << dropped_bits) - 1);
    let half = 1u128 << (dropped_bits - 1);
    if dropped > half || (dropped == half && (sticky || mantissa & 1 == 1)) {
        mantissa += 1;
        if mantissa == 1u128 << 53 {
            mantissa >>= 1;
            dropped_bits += 1;
        }
    }
    // value = mantissa · 2^(dropped_bits − shift) with mantissa in [2^52, 2^53).
    let exponent = i64::from(dropped_bits) - i64::from(shift) + 52;
    let biased = (exponent + 1023) as u64;
    let fraction = (mantissa as u64) & ((1u64 << 52) - 1);
    f64::from_bits((u64::from(negative) << 63) | (biased << 52) | fraction)
}

/// An integral f64 → i64, refusing anything outside `[-2^63, 2^63)`.
fn integral_f64_to_i64(value: f64) -> Result<i64, NumError> {
    if (-TWO_POW_63..TWO_POW_63).contains(&value) {
        Ok(value as i64)
    } else {
        Err(NumError::OutOfRange { target: "i64" })
    }
}

/// Statistic → hash input e8 integer: `(x*1e8).round_ties_even()` (§5-2). Equals Python
/// `round(x * 1e8)`.
pub fn stat_to_hash_e8(value: f64) -> Result<i64, NumError> {
    if !value.is_finite() {
        return Err(NumError::NonFinite);
    }
    integral_f64_to_i64((value * 1e8).round_ties_even())
}

/// Statistic → e8 integer rounded in a stated direction: `floor(x*1e8)` / `ceil(x*1e8)` on the
/// IEEE product, as Python `math.floor(x * 1e8)` / `math.ceil(x * 1e8)`.
pub fn stat_to_e8(value: f64, rounding: Rounding) -> Result<i64, NumError> {
    if !value.is_finite() {
        return Err(NumError::NonFinite);
    }
    let scaled = value * 1e8;
    integral_f64_to_i64(match rounding {
        Rounding::Floor => scaled.floor(),
        Rounding::Ceil => scaled.ceil(),
    })
}

/// Shortest round-trip decimal of a finite positive double: `(digits, exponent)` with
/// `value = digits · 10^exponent` (the digits Python `repr(value)` prints).
fn shortest_decimal(value: f64) -> Result<(u128, i64), NumError> {
    let text = format!("{value:e}");
    let unexpected = || NumError::InvalidDecimal { text: text.clone() };
    let (mantissa, exponent) = text.split_once('e').ok_or_else(unexpected)?;
    let exponent: i64 = exponent.parse().map_err(|_| unexpected())?;
    let (int_part, frac_part) = mantissa.split_once('.').unwrap_or((mantissa, ""));
    let digits: u128 = [int_part, frac_part]
        .concat()
        .parse()
        .map_err(|_| unexpected())?;
    Ok((digits, exponent - frac_part.len() as i64))
}

/// Float-born quantity → step multiple, Arm A `VenueBracket.quantize_quantity` semantics
/// (`risk/models.py:778-798`, golden-pinned): `units = Decimal(repr(qty)) / step` in a 28-digit
/// half-even decimal context, `floor(units)`, plus one step when the fractional part is
/// `>= 1 − 1e-9` (float noise, never a policy round-up). Research and golden inputs only; kernel
/// integer paths use [`super::floor_to_step`] and have no snap.
///
/// Differences from Arm A on invalid input only: NaN/∞ and negative quantities are errors instead
/// of `0.0`. Zero and sub-step quantities return `Qty(0)`; the caller denies them.
pub fn quantize_from_f64_snap(qty: f64, step: Qty) -> Result<Qty, NumError> {
    if !qty.is_finite() {
        return Err(NumError::NonFinite);
    }
    if step.0 <= 0 {
        return Err(NumError::NotPositive { what: "step" });
    }
    if qty < 0.0 {
        return Err(NumError::Negative { what: "qty" });
    }
    if qty <= 0.0 {
        return Ok(Qty(0));
    }
    let step_units = step.0.unsigned_abs() as u128;
    let (digits, exponent) = shortest_decimal(qty)?;
    // units = digits · 10^(exponent + 8) / step_units
    let power = exponent + 8;
    let (numerator, denominator) = if power >= 0 {
        let scale = u32::try_from(power)
            .ok()
            .and_then(|power| 10u128.checked_pow(power))
            .ok_or(overflow("quantize_from_f64_snap"))?;
        (
            digits
                .checked_mul(scale)
                .ok_or(overflow("quantize_from_f64_snap"))?,
            step_units,
        )
    } else {
        // digits < 10^17 and step >= 1: a shift beyond 18 digits leaves units < 0.01.
        let shift = power.unsigned_abs();
        if shift > 18 {
            return Ok(Qty(0));
        }
        // step < 2^63 and 10^18 keep the denominator below 10^37.
        (digits, step_units * 10u128.pow(shift as u32))
    };
    let mut integer = numerator / denominator;
    let mut remainder = numerator % denominator;
    if integer > i64::MAX as u128 {
        return Err(overflow("quantize_from_f64_snap"));
    }
    let mut integer_digits = 0u32;
    let mut rest = integer;
    while rest > 0 {
        integer_digits += 1;
        rest /= 10;
    }
    // Long division to the 28th significant digit, then half-even rounding on the next digit
    // and the remainder (sticky).
    let fraction_digits = DECIMAL_CONTEXT_PRECISION - integer_digits;
    let mut fraction: u128 = 0;
    for _ in 0..fraction_digits {
        remainder *= 10;
        fraction = fraction * 10 + remainder / denominator;
        remainder %= denominator;
    }
    remainder *= 10;
    let next_digit = remainder / denominator;
    let sticky = !remainder.is_multiple_of(denominator);
    let fraction_scale = 10u128.pow(fraction_digits);
    if next_digit > 5 || (next_digit == 5 && (sticky || fraction % 2 == 1)) {
        fraction += 1;
        if fraction == fraction_scale {
            fraction = 0;
            integer += 1;
        }
    }
    if fraction * SNAP_THRESHOLD_SCALE >= SNAP_THRESHOLD * fraction_scale {
        integer += 1;
    }
    let units = i64::try_from(integer).map_err(|_| overflow("quantize_from_f64_snap"))?;
    units
        .checked_mul(step.0)
        .map(Qty)
        .ok_or(overflow("quantize_from_f64_snap"))
}

/// Serde `with` module for statistic (`*_f64`) fields: written as the §5-2 hash input
/// ([`stat_to_hash_e8`], so canonical JSON never sees a float) and read back with [`e8_to_f64`].
/// A NaN/∞ statistic is a serialization error.
pub mod stat_e8 {
    use serde::ser::Error as _;
    use serde::{Deserialize, Deserializer, Serializer};

    pub fn serialize<S: Serializer>(value: &f64, serializer: S) -> Result<S::Ok, S::Error> {
        let e8 = super::stat_to_hash_e8(*value).map_err(S::Error::custom)?;
        serializer.serialize_i64(e8)
    }

    pub fn deserialize<'de, D: Deserializer<'de>>(deserializer: D) -> Result<f64, D::Error> {
        i64::deserialize(deserializer).map(|e8| super::e8_to_f64(i128::from(e8)))
    }
}
