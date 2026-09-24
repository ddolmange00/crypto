//! Time charter (ARCHITECTURE.md §5-3 · §5-5 tf_rank). No IO, no wall clock.
//!
//! - Every instant is [`Ts`] = i64 µs since the UTC epoch; timezone text is only `"UTC"` or
//!   `"+00:00"` and normalizes to `"UTC"` ([`normalize_tz`]).
//! - Raw venue integers carry a declared unit; [`parse_epoch`] refuses a result outside a
//!   plausibility window, so seconds read as milliseconds (1726963200 → 1970-01-20) or the reverse
//!   fail loudly (T01 fixture).
//! - A bar is the half-open interval `[open, open + interval)` labelled by `open`; W1 opens Monday
//!   00:00 UTC and MO1 on the 1st of the month (STRATEGY §3 OBS-02 · OBS-04 PIT table), computed
//!   with integer civil-calendar arithmetic ([`days_from_civil`], [`civil_from_days`]).
//! - Historical `available_at = open + interval + publish_lag` and always
//!   `available_at >= open + interval`; Binance `closeTime` (`open + interval − 1 ms`) is therefore
//!   never an `available_at` ([`check_bar_available_at`]).
//!
//! Python twin: `python/src/crypto_contracts/timeutil.py`, pinned by
//! `rust/crypto-domain/tests/golden/time_v1.json` (C20-08).
use serde::{Deserialize, Serialize};

use crate::num::{Dur, Ts};

/// Version of the time charter (units, bar calendar, available_at rule) for `SemanticFingerprint`.
pub const TIME_CONTRACT_VERSION: &str = "crypto.v3.time.v1";

const DAY_US: i64 = 86_400_000_000;

/// Timeframes of the v3 hierarchy (STRATEGY §3 OBS-02; §5-5 Bar order MO1 > … > 1m).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum Tf {
    M1,
    M5,
    M15,
    H1,
    H4,
    D1,
    W1,
    MO1,
}

/// Tape total-order key component within the Bar class (§5-5: MO1 > W1 > D1 > 4H > 1H > 15m >
/// 5m > 1m, higher timeframe first): MO1 0 … 1m 7.
pub const fn tf_rank(tf: Tf) -> u8 {
    match tf {
        Tf::MO1 => 0,
        Tf::W1 => 1,
        Tf::D1 => 2,
        Tf::H4 => 3,
        Tf::H1 => 4,
        Tf::M15 => 5,
        Tf::M5 => 6,
        Tf::M1 => 7,
    }
}

/// Why a time value was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum TimeError {
    #[error("time arithmetic overflow")]
    Overflow,
    #[error("{at:?} is not a {tf:?} bar boundary")]
    Misaligned { tf: Tf, at: Ts },
    #[error(
        "{raw} read as {unit:?} lies outside the plausible window (seconds/milliseconds mix-up?)"
    )]
    Implausible { raw: i64, unit: EpochUnit },
    #[error("timezone `{tz}` is not \"UTC\" or \"+00:00\"")]
    UnsupportedTz { tz: String },
    #[error("an INSTANT label does not name a bar")]
    NotABarLabel,
    #[error("publish lag must not be negative")]
    NegativeLag,
    #[error("available_at {available_at:?} is before the bar close {close:?}")]
    AvailableBeforeClose { available_at: Ts, close: Ts },
    #[error("{year}-{month}-{day} is not a proleptic Gregorian date")]
    InvalidDate { year: i64, month: u32, day: u32 },
}

fn checked_days_to_ts(days: i64) -> Result<Ts, TimeError> {
    days.checked_mul(DAY_US).map(Ts).ok_or(TimeError::Overflow)
}

fn is_leap_year(year: i64) -> bool {
    year.rem_euclid(4) == 0 && (year.rem_euclid(100) != 0 || year.rem_euclid(400) == 0)
}

fn days_in_month(year: i64, month: u32) -> u32 {
    match month {
        2 if is_leap_year(year) => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

/// Days since 1970-01-01 of the proleptic Gregorian date `year-month-day`. A day that does not
/// exist is [`TimeError::InvalidDate`]; a result outside i64 is [`TimeError::Overflow`].
pub fn days_from_civil(year: i64, month: u32, day: u32) -> Result<i64, TimeError> {
    if !(1..=12).contains(&month) || day == 0 || day > days_in_month(year, month) {
        return Err(TimeError::InvalidDate { year, month, day });
    }
    let year = if month <= 2 {
        year.checked_sub(1).ok_or(TimeError::Overflow)?
    } else {
        year
    };
    let era = year.div_euclid(400);
    let year_of_era = year.rem_euclid(400);
    let shifted_month = i64::from((month + 9) % 12);
    let day_of_year = (153 * shifted_month + 2) / 5 + i64::from(day) - 1;
    let day_of_era = year_of_era * 365 + year_of_era / 4 - year_of_era / 100 + day_of_year;
    era.checked_mul(146_097)
        .and_then(|days| days.checked_add(day_of_era))
        .and_then(|days| days.checked_sub(719_468))
        .ok_or(TimeError::Overflow)
}

/// Inverse of [`days_from_civil`]: `(year, month, day)`.
pub fn civil_from_days(days: i64) -> Result<(i64, u32, u32), TimeError> {
    let shifted = days.checked_add(719_468).ok_or(TimeError::Overflow)?;
    let era = shifted.div_euclid(146_097);
    let day_of_era = shifted - era * 146_097;
    let year_of_era =
        (day_of_era - day_of_era / 1_460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let shifted_month = (5 * day_of_year + 2) / 153;
    // day in 1..=31 and month in 1..=12 by construction.
    let day = (day_of_year - (153 * shifted_month + 2) / 5 + 1) as u32;
    let month = (if shifted_month < 10 {
        shifted_month + 3
    } else {
        shifted_month - 9
    }) as u32;
    let year = year_of_era + era * 400 + i64::from(month <= 2);
    Ok((year, month, day))
}

impl Tf {
    /// Interval of every bar, `None` for MO1 (calendar months differ in length).
    pub const fn fixed_interval(self) -> Option<Dur> {
        match self {
            Tf::M1 => Some(Dur::MINUTE),
            Tf::M5 => Some(Dur(5 * Dur::MINUTE.0)),
            Tf::M15 => Some(Dur(15 * Dur::MINUTE.0)),
            Tf::H1 => Some(Dur::HOUR),
            Tf::H4 => Some(Dur(4 * Dur::HOUR.0)),
            Tf::D1 => Some(Dur::DAY),
            Tf::W1 => Some(Dur(7 * Dur::DAY.0)),
            Tf::MO1 => None,
        }
    }

    /// Open of the bar that contains `at`.
    pub fn bar_open(self, at: Ts) -> Result<Ts, TimeError> {
        let days = at.0.div_euclid(DAY_US);
        match (self, self.fixed_interval()) {
            // 1970-01-01 was a Thursday: (days + 3) mod 7 counts the days since Monday.
            (Tf::W1, _) => checked_days_to_ts(days - (days + 3).rem_euclid(7)),
            (_, Some(interval)) => {
                at.0.checked_sub(at.0.rem_euclid(interval.0))
                    .map(Ts)
                    .ok_or(TimeError::Overflow)
            }
            (_, None) => {
                let (year, month, _) = civil_from_days(days)?;
                checked_days_to_ts(days_from_civil(year, month, 1)?)
            }
        }
    }

    /// Whether `at` is a bar open of this timeframe.
    pub fn is_bar_open(self, at: Ts) -> Result<bool, TimeError> {
        Ok(self.bar_open(at)? == at)
    }

    /// Exclusive end of the bar opening at `open` (= the next bar's open).
    pub fn bar_close(self, open: Ts) -> Result<Ts, TimeError> {
        if !self.is_bar_open(open)? {
            return Err(TimeError::Misaligned { tf: self, at: open });
        }
        match self.fixed_interval() {
            Some(interval) => open.checked_add(interval).map_err(|_| TimeError::Overflow),
            None => {
                let (year, month, _) = civil_from_days(open.0.div_euclid(DAY_US))?;
                let (next_year, next_month) = if month == 12 {
                    (year.checked_add(1).ok_or(TimeError::Overflow)?, 1)
                } else {
                    (year, month + 1)
                };
                checked_days_to_ts(days_from_civil(next_year, next_month, 1)?)
            }
        }
    }
}

/// Declared unit of a raw integer timestamp.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EpochUnit {
    Seconds,
    Millis,
    Micros,
}

/// Half-open window `[start, end)` a parsed timestamp must fall in.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EpochWindow {
    pub start: Ts,
    pub end: Ts,
}

/// Venue market data: 2010-01-01T00:00:00Z ≤ t < 2100-01-01T00:00:00Z. `# unverified initial`
/// (the lake starts after 2013 — Kraken OHLCVT — and Binance USDⓈ-M after 2019; the upper bound
/// only has to reject a milliseconds-as-seconds reading, which lands tens of thousands of years
/// ahead).
pub const MARKET_DATA_EPOCH_WINDOW: EpochWindow = EpochWindow {
    start: Ts(1_262_304_000_000_000),
    end: Ts(4_102_444_800_000_000),
};

/// Raw venue integer in `unit` → [`Ts`], refused outside `window` (T01: 1726963200 seconds read
/// as milliseconds is 1970-01-20T23:42:43.200Z and fails).
pub fn parse_epoch(raw: i64, unit: EpochUnit, window: EpochWindow) -> Result<Ts, TimeError> {
    let micros = match unit {
        EpochUnit::Seconds => raw.checked_mul(1_000_000),
        EpochUnit::Millis => raw.checked_mul(1_000),
        EpochUnit::Micros => Some(raw),
    }
    .ok_or(TimeError::Overflow)?;
    if window.start.0 <= micros && micros < window.end.0 {
        Ok(Ts(micros))
    } else {
        Err(TimeError::Implausible { raw, unit })
    }
}

/// Timezone annotation of a timestamp column: `"UTC"` and `"+00:00"` → `"UTC"`, anything else
/// (including `"Z"`, `"utc"`, `"Etc/UTC"`, empty) is refused.
pub fn normalize_tz(tz: &str) -> Result<&'static str, TimeError> {
    match tz {
        "UTC" | "+00:00" => Ok("UTC"),
        _ => Err(TimeError::UnsupportedTz { tz: tz.to_string() }),
    }
}

/// Meaning of a source timestamp field (§5-3 registry field `label_semantics`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum LabelSemantics {
    /// The bar open (Kraken OHLCVT, Binance kline `openTime`).
    Start,
    /// The exclusive bar end `open + interval` (never Binance `closeTime`, which is 1 ms earlier).
    End,
    /// A point event, not a bar.
    Instant,
}

/// Bar open named by a bar label; the label must sit on a bar boundary.
pub fn bar_open_from_label(label: Ts, semantics: LabelSemantics, tf: Tf) -> Result<Ts, TimeError> {
    let misaligned = TimeError::Misaligned { tf, at: label };
    match semantics {
        LabelSemantics::Start if tf.is_bar_open(label)? => Ok(label),
        LabelSemantics::Start => Err(misaligned),
        LabelSemantics::End => {
            let before = label
                .checked_sub(Dur::MICROSECOND)
                .map_err(|_| TimeError::Overflow)?;
            let open = tf.bar_open(before)?;
            if tf.bar_close(open)? == label {
                Ok(open)
            } else {
                Err(misaligned)
            }
        }
        LabelSemantics::Instant => Err(TimeError::NotABarLabel),
    }
}

/// Historical `available_at = open + interval + publish_lag` (lag recorded in the manifest).
pub fn historical_available_at(open: Ts, tf: Tf, publish_lag: Dur) -> Result<Ts, TimeError> {
    if publish_lag.0 < 0 {
        return Err(TimeError::NegativeLag);
    }
    tf.bar_close(open)?
        .checked_add(publish_lag)
        .map_err(|_| TimeError::Overflow)
}

/// Loader invariant `available_at >= open + interval` for the bar opening at `open`.
pub fn check_bar_available_at(open: Ts, tf: Tf, available_at: Ts) -> Result<(), TimeError> {
    let close = tf.bar_close(open)?;
    if available_at < close {
        return Err(TimeError::AvailableBeforeClose {
            available_at,
            close,
        });
    }
    Ok(())
}
