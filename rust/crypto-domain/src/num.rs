//! Fixed-point numeric newtypes and exact integer arithmetic (ARCHITECTURE.md §5-1 · §5-2). No IO.
//!
//! | type | inner | scale | use |
//! |---|---|---|---|
//! | [`Px`] | i64 | 1e-8 quote | quote, stop, zone, limit price |
//! | [`Qty`] | i64 | 1e-8 base | order and layer quantity |
//! | [`Vol`] | i128 | 1e-8 base | bar volume, OI notional |
//! | [`Money`] | i128 | **1e-16** quote | notional, PnL, fee, R_cash (`px_e8 × qty_e8` exact) |
//! | [`Rate`] | i64 | 1e-8 | fractions, multipliers, fee/funding rate, mmr |
//! | [`Ts`] · [`Dur`] | i64 | µs, UTC epoch | every time axis |
//!
//! Arithmetic is checked and returns [`NumError`]; there are no operator impls that could panic
//! under `overflow-checks`. Tick/step alignment is here; conversions from text and floats (§5-2
//! rows "stat", "e8 → f64", "원천 문자열", `quantize_from_f64_snap`) are in [`convert`].
//! `i128` values serialize as `{"i128":"<decimal>"}` (§5-6).
pub mod convert;

use serde::de::Error as _;
use serde::{Deserialize, Deserializer, Serialize, Serializer};

use crate::symbol::Side;

/// Version of the numeric contract (types, scales, §5-2 rounding) for `SemanticFingerprint`.
pub const NUMERIC_CONTRACT_VERSION: &str = "crypto.v3.numeric.v1";

/// 10^8, the e8 scale (and the e16 → e8 divisor).
pub const E8: i64 = 100_000_000;
const E8_I128: i128 = 100_000_000;

/// Price, 1e-8 quote.
#[derive(
    Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize,
)]
#[serde(transparent)]
pub struct Px(pub i64);

/// Quantity, 1e-8 base.
#[derive(
    Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize,
)]
#[serde(transparent)]
pub struct Qty(pub i64);

/// Ratio, 1e-8 (`Rate(100_000_000)` = 1.0).
#[derive(
    Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize,
)]
#[serde(transparent)]
pub struct Rate(pub i64);

/// Volume or aggregate, 1e-8 base in i128 (an i64 e8 monthly XRP volume can overflow).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Vol(pub i128);

/// Money, 1e-16 quote in i128: `Money::notional(px, qty)` is the exact `px_e8 × qty_e8`.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Money(pub i128);

/// Instant, µs since 1970-01-01T00:00:00Z.
#[derive(
    Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize,
)]
#[serde(transparent)]
pub struct Ts(pub i64);

/// Duration, µs.
#[derive(
    Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize,
)]
#[serde(transparent)]
pub struct Dur(pub i64);

/// Why a numeric operation or conversion was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum NumError {
    #[error("integer overflow in `{op}`")]
    Overflow { op: &'static str },
    #[error("`{what}` must be positive")]
    NotPositive { what: &'static str },
    #[error("`{what}` must not be negative")]
    Negative { what: &'static str },
    #[error("float is NaN or infinite")]
    NonFinite,
    #[error("float result does not fit {target}")]
    OutOfRange { target: &'static str },
    #[error("`{text}` is not a plain decimal number")]
    InvalidDecimal { text: String },
    #[error("`{text}` has a non-zero digit below 1e-8 (no silent rounding of source text)")]
    PrecisionLoss { text: String },
    #[error("`{text}` is not a canonical i128 decimal string")]
    InvalidI128 { text: String },
}

/// Direction of a division remainder.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Rounding {
    /// Toward −∞.
    Floor,
    /// Toward +∞.
    Ceil,
}

/// Which way a fee or funding amount moves (§5-2 "수수료·펀딩: 지불 ceil, 수취 floor").
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CashFlow {
    /// The account pays: the amount rounds up.
    Pay,
    /// The account receives: the amount rounds down.
    Receive,
}

fn overflow(op: &'static str) -> NumError {
    NumError::Overflow { op }
}

/// Largest multiple of `unit` that is `<= value` (`unit > 0`).
fn floor_multiple(value: i64, unit: i64, what: &'static str) -> Result<i64, NumError> {
    if unit <= 0 {
        return Err(NumError::NotPositive { what });
    }
    value
        .checked_sub(value.rem_euclid(unit))
        .ok_or(overflow("floor_multiple"))
}

/// Smallest multiple of `unit` that is `>= value` (`unit > 0`).
fn ceil_multiple(value: i64, unit: i64, what: &'static str) -> Result<i64, NumError> {
    if unit <= 0 {
        return Err(NumError::NotPositive { what });
    }
    match value.rem_euclid(unit) {
        0 => Ok(value),
        rem => value
            .checked_add(unit - rem)
            .ok_or(overflow("ceil_multiple")),
    }
}

/// Largest tick multiple `<= px` (buy entry limit, long target, zone `lo`).
pub fn floor_to_tick(px: Px, tick: Px) -> Result<Px, NumError> {
    floor_multiple(px.0, tick.0, "tick").map(Px)
}

/// Smallest tick multiple `>= px` (sell entry limit, short target, zone `hi`, ε).
pub fn ceil_to_tick(px: Px, tick: Px) -> Result<Px, NumError> {
    ceil_multiple(px.0, tick.0, "tick").map(Px)
}

/// Stop and emergency line aligned outward: long floor, short ceil (§5-2). §5-2 row 3 (take-profit
/// limit and room-gate target, toward the entry) uses the same side mapping.
pub fn stop_outward(px: Px, tick: Px, side: Side) -> Result<Px, NumError> {
    match side {
        Side::Long => floor_to_tick(px, tick),
        Side::Short => ceil_to_tick(px, tick),
    }
}

/// Largest step multiple `<= qty`; never rounds up (§5-2 수량 "올림 금지"). The venue minimum
/// check is `InstrumentSpec::floor_qty`.
pub fn floor_to_step(qty: Qty, step: Qty) -> Result<Qty, NumError> {
    if qty.0 < 0 {
        return Err(NumError::Negative { what: "qty" });
    }
    floor_multiple(qty.0, step.0, "step").map(Qty)
}

impl Px {
    pub fn checked_add(self, other: Px) -> Result<Px, NumError> {
        self.0
            .checked_add(other.0)
            .map(Px)
            .ok_or(overflow("Px + Px"))
    }

    pub fn checked_sub(self, other: Px) -> Result<Px, NumError> {
        self.0
            .checked_sub(other.0)
            .map(Px)
            .ok_or(overflow("Px - Px"))
    }
}

impl Qty {
    pub fn checked_add(self, other: Qty) -> Result<Qty, NumError> {
        self.0
            .checked_add(other.0)
            .map(Qty)
            .ok_or(overflow("Qty + Qty"))
    }

    pub fn checked_sub(self, other: Qty) -> Result<Qty, NumError> {
        self.0
            .checked_sub(other.0)
            .map(Qty)
            .ok_or(overflow("Qty - Qty"))
    }
}

impl Vol {
    pub fn checked_add(self, other: Vol) -> Result<Vol, NumError> {
        self.0
            .checked_add(other.0)
            .map(Vol)
            .ok_or(overflow("Vol + Vol"))
    }
}

impl Money {
    /// Exact `px_e8 × qty_e8` (e16). Two i64 factors always fit an i128 (|product| ≤ 2^126).
    pub fn notional(px: Px, qty: Qty) -> Money {
        Money(i128::from(px.0) * i128::from(qty.0))
    }

    pub fn checked_add(self, other: Money) -> Result<Money, NumError> {
        self.0
            .checked_add(other.0)
            .map(Money)
            .ok_or(overflow("Money + Money"))
    }

    pub fn checked_sub(self, other: Money) -> Result<Money, NumError> {
        self.0
            .checked_sub(other.0)
            .map(Money)
            .ok_or(overflow("Money - Money"))
    }

    /// `self × rate` (e16 × e8 → e16), the e8 remainder rounded by `rounding`.
    pub fn mul_rate(self, rate: Rate, rounding: Rounding) -> Result<Money, NumError> {
        let product = self
            .0
            .checked_mul(i128::from(rate.0))
            .ok_or(overflow("Money × Rate"))?;
        let quotient = product.div_euclid(E8_I128);
        let exact = product.rem_euclid(E8_I128) == 0;
        Ok(Money(match rounding {
            Rounding::Floor => quotient,
            Rounding::Ceil if exact => quotient,
            // quotient ≤ i128::MAX / 1e8, so +1 cannot overflow.
            Rounding::Ceil => quotient + 1,
        }))
    }
}

/// Fee or funding amount `base × rate` for non-negative magnitudes: [`CashFlow::Pay`] rounds up,
/// [`CashFlow::Receive`] rounds down (§5-2). The caller decides the direction.
pub fn settle_cash_flow(base: Money, rate: Rate, flow: CashFlow) -> Result<Money, NumError> {
    if base.0 < 0 {
        return Err(NumError::Negative { what: "base" });
    }
    if rate.0 < 0 {
        return Err(NumError::Negative { what: "rate" });
    }
    base.mul_rate(
        rate,
        match flow {
            CashFlow::Pay => Rounding::Ceil,
            CashFlow::Receive => Rounding::Floor,
        },
    )
}

impl Dur {
    pub const MICROSECOND: Dur = Dur(1);
    pub const MILLISECOND: Dur = Dur(1_000);
    pub const SECOND: Dur = Dur(1_000_000);
    pub const MINUTE: Dur = Dur(60_000_000);
    pub const HOUR: Dur = Dur(3_600_000_000);
    pub const DAY: Dur = Dur(86_400_000_000);

    pub fn checked_mul(self, factor: i64) -> Result<Dur, NumError> {
        self.0
            .checked_mul(factor)
            .map(Dur)
            .ok_or(overflow("Dur × i64"))
    }

    pub fn checked_add(self, other: Dur) -> Result<Dur, NumError> {
        self.0
            .checked_add(other.0)
            .map(Dur)
            .ok_or(overflow("Dur + Dur"))
    }
}

impl Ts {
    pub fn checked_add(self, duration: Dur) -> Result<Ts, NumError> {
        self.0
            .checked_add(duration.0)
            .map(Ts)
            .ok_or(overflow("Ts + Dur"))
    }

    pub fn checked_sub(self, duration: Dur) -> Result<Ts, NumError> {
        self.0
            .checked_sub(duration.0)
            .map(Ts)
            .ok_or(overflow("Ts - Dur"))
    }

    /// `self − earlier`.
    pub fn duration_since(self, earlier: Ts) -> Result<Dur, NumError> {
        self.0
            .checked_sub(earlier.0)
            .map(Dur)
            .ok_or(overflow("Ts - Ts"))
    }
}

/// Parses `text` as an i128 written exactly as `i128::to_string` writes it (no `+`, no leading
/// zeros, no `-0`), so every value has one wire form.
pub fn parse_canonical_i128(text: &str) -> Result<i128, NumError> {
    let invalid = || NumError::InvalidI128 {
        text: text.to_string(),
    };
    let value: i128 = text.parse().map_err(|_| invalid())?;
    if value.to_string() == text {
        Ok(value)
    } else {
        Err(invalid())
    }
}

/// `{"i128":"<decimal>"}` wire form (§5-6).
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct I128Repr {
    i128: String,
}

fn serialize_i128<S: Serializer>(value: i128, serializer: S) -> Result<S::Ok, S::Error> {
    I128Repr {
        i128: value.to_string(),
    }
    .serialize(serializer)
}

fn deserialize_i128<'de, D: Deserializer<'de>>(deserializer: D) -> Result<i128, D::Error> {
    let repr = I128Repr::deserialize(deserializer)?;
    parse_canonical_i128(&repr.i128).map_err(D::Error::custom)
}

impl Serialize for Vol {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serialize_i128(self.0, serializer)
    }
}

impl<'de> Deserialize<'de> for Vol {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserialize_i128(deserializer).map(Vol)
    }
}

impl Serialize for Money {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serialize_i128(self.0, serializer)
    }
}

impl<'de> Deserialize<'de> for Money {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserialize_i128(deserializer).map(Money)
    }
}
