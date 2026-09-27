//! US Eastern wall time → UTC (STRATEGY §21-1 "서머타임 = 3월 둘째 일요일~11월 첫째 일요일"; 15 U.S.C. §260a as
//! amended by the Energy Policy Act of 2005, in force since 2007: daylight time from the second Sunday of March 02:00
//! to the first Sunday of November 02:00 local). Integer civil dates (`crypto_domain::time::days_from_civil`), no tz
//! database: deterministic on every host. Twin of `python/src/crypto_etl/macro_calendar.py::eastern_to_utc_us`.
//!
//! The skipped hour (02:00–03:00 on the March day) and the repeated hour (01:00–02:00 on the November day) are
//! refused rather than guessed; release times (08:30, 10:00, 14:00) and day ends (00:00) never fall in them.
use crypto_domain::num::{Dur, Ts};
use crypto_domain::time::days_from_civil;

/// An ET wall time that does not name one instant, or a date outside the civil calendar.
#[derive(Debug, Clone, Copy, PartialEq, Eq, thiserror::Error)]
pub enum EasternError {
    #[error("{0}-{1:02}-{2:02} is not a civil date")]
    Date(i64, u32, u32),
    #[error("minute of day {0} is outside 0..1440")]
    Minute(u32),
    #[error("ET wall time is skipped by the daylight-time switch")]
    Nonexistent,
    #[error("ET wall time is repeated by the standard-time switch")]
    Ambiguous,
}

/// 0 = Monday … 6 = Sunday (1970-01-01 was a Thursday).
fn weekday(days: i64) -> i64 {
    (days + 3).rem_euclid(7)
}

fn nth_sunday(year: i64, month: u32, n: i64) -> Result<i64, EasternError> {
    let first = days_from_civil(year, month, 1).map_err(|_| EasternError::Date(year, month, 1))?;
    Ok(first + (6 - weekday(first)).rem_euclid(7) + 7 * (n - 1))
}

/// Daylight time at ET wall time `minute_of_day` of civil date `(year, month, day)` (module docs).
pub fn is_eastern_daylight(
    year: i64,
    month: u32,
    day: u32,
    minute_of_day: u32,
) -> Result<bool, EasternError> {
    if minute_of_day >= 1440 {
        return Err(EasternError::Minute(minute_of_day));
    }
    let days =
        days_from_civil(year, month, day).map_err(|_| EasternError::Date(year, month, day))?;
    let (start, end) = (nth_sunday(year, 3, 2)?, nth_sunday(year, 11, 1)?);
    if days == start {
        return match minute_of_day {
            0..120 => Ok(false),
            120..180 => Err(EasternError::Nonexistent),
            _ => Ok(true),
        };
    }
    if days == end {
        return match minute_of_day {
            0..60 => Ok(true),
            60..120 => Err(EasternError::Ambiguous),
            _ => Ok(false),
        };
    }
    Ok(start < days && days < end)
}

/// The UTC instant of ET wall time `minute_of_day` on `(year, month, day)`.
pub fn eastern_to_utc(
    year: i64,
    month: u32,
    day: u32,
    minute_of_day: u32,
) -> Result<Ts, EasternError> {
    let offset_hours = if is_eastern_daylight(year, month, day, minute_of_day)? {
        4
    } else {
        5
    };
    let days =
        days_from_civil(year, month, day).map_err(|_| EasternError::Date(year, month, day))?;
    Ok(Ts(days * Dur::DAY.0
        + i64::from(minute_of_day) * Dur::MINUTE.0
        + offset_hours * Dur::HOUR.0))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn utc(year: i64, month: u32, day: u32, hour: i64, minute: i64) -> Ts {
        let days = days_from_civil(year, month, day).unwrap();
        Ts(days * Dur::DAY.0 + (hour * 60 + minute) * Dur::MINUTE.0)
    }

    #[test]
    fn known_release_days_convert_across_both_switches() {
        let cases = [
            ((2024, 3, 8, 8 * 60 + 30), utc(2024, 3, 8, 13, 30)),
            ((2024, 3, 12, 8 * 60 + 30), utc(2024, 3, 12, 12, 30)),
            ((2024, 11, 1, 8 * 60 + 30), utc(2024, 11, 1, 12, 30)),
            ((2024, 11, 7, 14 * 60), utc(2024, 11, 7, 19, 0)),
            ((2021, 11, 3, 14 * 60), utc(2021, 11, 3, 18, 0)),
            ((2026, 8, 12, 8 * 60 + 30), utc(2026, 8, 12, 12, 30)),
            ((2025, 12, 5, 10 * 60), utc(2025, 12, 5, 15, 0)),
        ];
        for ((y, m, d, minute), expected) in cases {
            assert_eq!(
                eastern_to_utc(y, m, d, minute),
                Ok(expected),
                "{y}-{m}-{d} {minute}"
            );
        }
    }

    #[test]
    fn switch_days_resolve_by_wall_time() {
        assert_eq!(eastern_to_utc(2024, 3, 10, 0), Ok(utc(2024, 3, 10, 5, 0)));
        assert_eq!(eastern_to_utc(2024, 3, 10, 180), Ok(utc(2024, 3, 10, 7, 0)));
        assert_eq!(
            eastern_to_utc(2024, 3, 10, 150),
            Err(EasternError::Nonexistent)
        );
        assert_eq!(eastern_to_utc(2024, 11, 3, 30), Ok(utc(2024, 11, 3, 4, 30)));
        assert_eq!(
            eastern_to_utc(2024, 11, 3, 90),
            Err(EasternError::Ambiguous)
        );
        assert_eq!(eastern_to_utc(2024, 11, 3, 120), Ok(utc(2024, 11, 3, 7, 0)));
    }
}
