//! Decimal text field of a package (ARCHITECTURE §5-6: TOML floats are forbidden; a fraction is an
//! integer with a unit or a decimal string such as `"0.25"`).
//!
//! The text is parsed exactly into an e8 integer ([`parse_decimal_e8`], no float) and re-written in
//! one canonical form (no `+`, no exponent, no trailing fractional zeros, `0` for zero), so `"0.50"`
//! and `"0.5"` freeze to the same bytes and the same fingerprint (§5-6 "파싱 값의 정준 해시").
use serde::de::Error as _;
use serde::{Deserialize, Deserializer, Serialize, Serializer};

use crypto_domain::num::convert::parse_decimal_e8;

const E8_DIGITS: usize = 8;
const E8_SCALE: i128 = 100_000_000;

/// A decimal number carried as text; `e8` is its exact value × 1e8.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct DecimalText {
    pub e8: i128,
}

impl DecimalText {
    /// Exact parse of `text`; below 1e-8 or malformed is an error.
    pub fn parse(text: &str) -> Result<DecimalText, String> {
        parse_decimal_e8(text)
            .map(|e8| DecimalText { e8 })
            .map_err(|error| format!("`{text}` is not an exact decimal: {error}"))
    }

    /// Canonical text: `-`? integer part, then `.` and the fraction without trailing zeros.
    pub fn to_canonical_text(self) -> String {
        let sign = if self.e8 < 0 { "-" } else { "" };
        let magnitude = self.e8.unsigned_abs();
        let scale = E8_SCALE.unsigned_abs();
        let whole = magnitude / scale;
        let fraction = magnitude % scale;
        if fraction == 0 {
            return format!("{sign}{whole}");
        }
        let digits = format!("{fraction:0width$}", width = E8_DIGITS);
        format!("{sign}{whole}.{}", digits.trim_end_matches('0'))
    }
}

impl Serialize for DecimalText {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(&self.to_canonical_text())
    }
}

impl<'de> Deserialize<'de> for DecimalText {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let text = String::deserialize(deserializer)?;
        DecimalText::parse(&text).map_err(D::Error::custom)
    }
}
