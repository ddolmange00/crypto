//! Unit value types of the storage policy TOML (no TOML floats, ARCHITECTURE.md §5-6); the
//! accepted grammar is documented in [`super::policy`].
use serde::Deserialize;
use serde::de::{self, Deserializer};

/// Byte count parsed from `"10GB"` / `"76.5GB"` (binary multiples, see [`super::policy`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct ByteSize(pub u64);

/// Milliseconds parsed from `"30d"` / `"24h"` / `"5m"` / `"10s"`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct DurationMs(pub i64);

/// Decimal string such as `"1.5"` stored as thousandths (1500); at most 3 fraction digits.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct DecimalMilli(pub i64);

impl ByteSize {
    /// `"<digits>[.<digits>]<unit>"`, unit ∈ B, KB, MB, GB, TB (binary multiples); the value must
    /// be a whole number of bytes.
    pub fn parse(text: &str) -> Result<Self, String> {
        let number_end = text
            .find(|c: char| !c.is_ascii_digit() && c != '.')
            .ok_or_else(|| format!("byte size {text:?} has no unit (B, KB, MB, GB, TB)"))?;
        let (number, unit) = text.split_at(number_end);
        let multiplier: u128 = match unit {
            "B" => 1,
            "KB" => 1 << 10,
            "MB" => 1 << 20,
            "GB" => 1 << 30,
            "TB" => 1 << 40,
            _ => return Err(format!("byte size {text:?} has unknown unit {unit:?}")),
        };
        let (scaled, divisor) = parse_decimal(number)
            .ok_or_else(|| format!("byte size {text:?} has a malformed number"))?;
        let product = scaled
            .checked_mul(multiplier)
            .ok_or_else(|| format!("byte size {text:?} overflows"))?;
        if product % divisor != 0 {
            return Err(format!("byte size {text:?} is not a whole number of bytes"));
        }
        u64::try_from(product / divisor)
            .map(ByteSize)
            .map_err(|_| format!("byte size {text:?} overflows u64"))
    }
}

impl DurationMs {
    /// `"<positive integer><unit>"`, unit ∈ s, m (minutes), h, d.
    pub fn parse(text: &str) -> Result<Self, String> {
        let unit_start = text
            .find(|c: char| !c.is_ascii_digit())
            .ok_or_else(|| format!("duration {text:?} has no unit (s, m, h, d)"))?;
        let (number, unit) = text.split_at(unit_start);
        let unit_ms: i64 = match unit {
            "s" => 1_000,
            "m" => 60_000,
            "h" => 3_600_000,
            "d" => 86_400_000,
            _ => return Err(format!("duration {text:?} has unknown unit {unit:?}")),
        };
        let count: i64 = number
            .parse()
            .map_err(|_| format!("duration {text:?} has a malformed number"))?;
        if count <= 0 {
            return Err(format!("duration {text:?} must be positive"));
        }
        count
            .checked_mul(unit_ms)
            .map(DurationMs)
            .ok_or_else(|| format!("duration {text:?} overflows"))
    }
}

impl DecimalMilli {
    /// `"<digits>[.<up to 3 digits>]"` → thousandths.
    pub fn parse(text: &str) -> Result<Self, String> {
        let (scaled, divisor) =
            parse_decimal(text).ok_or_else(|| format!("decimal {text:?} is malformed"))?;
        let milli = scaled
            .checked_mul(1000)
            .ok_or_else(|| format!("decimal {text:?} overflows"))?;
        if milli % divisor != 0 {
            return Err(format!("decimal {text:?} has more than 3 fraction digits"));
        }
        i64::try_from(milli / divisor)
            .map(DecimalMilli)
            .map_err(|_| format!("decimal {text:?} overflows"))
    }
}

/// `"12.345"` → (12345, 1000). Digits only, at most one '.', both sides non-empty when present.
fn parse_decimal(text: &str) -> Option<(u128, u128)> {
    let (int_part, frac_part) = match text.split_once('.') {
        Some((i, f)) => (i, f),
        None => (text, ""),
    };
    let valid = |s: &str| !s.is_empty() && s.len() <= 18 && s.bytes().all(|b| b.is_ascii_digit());
    if !valid(int_part) || (text.contains('.') && !valid(frac_part)) {
        return None;
    }
    let divisor = 10u128.pow(u32::try_from(frac_part.len()).ok()?);
    let int_value: u128 = int_part.parse().ok()?;
    let frac_value: u128 = if frac_part.is_empty() {
        0
    } else {
        frac_part.parse().ok()?
    };
    Some((int_value * divisor + frac_value, divisor))
}

fn deserialize_parsed<'de, D, T>(
    deserializer: D,
    parse: fn(&str) -> Result<T, String>,
) -> Result<T, D::Error>
where
    D: Deserializer<'de>,
{
    let text = String::deserialize(deserializer)?;
    parse(&text).map_err(de::Error::custom)
}

impl<'de> Deserialize<'de> for ByteSize {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserialize_parsed(deserializer, ByteSize::parse)
    }
}

impl<'de> Deserialize<'de> for DurationMs {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserialize_parsed(deserializer, DurationMs::parse)
    }
}

impl<'de> Deserialize<'de> for DecimalMilli {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserialize_parsed(deserializer, DecimalMilli::parse)
    }
}
