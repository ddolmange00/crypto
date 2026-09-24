//! Retention of the bar SSOT aggregator (review F8; `bars` module rules "Retention"): sealing
//! changes no emission, keeps the working set to the open week/month plus GAPPED stretches, refuses
//! every offer into a sealed interval explicitly, and still lets a late minute complete a GAPPED
//! month (T115).
mod bar_fixture;

use crypto_data::bars::{BarAggregator, BarError, MinuteApplied};
use crypto_domain::num::Px;
use crypto_domain::symbol::Venue;
use crypto_domain::time::Tf;

use bar_fixture::{TestResult, after, at, native, revise, synthetic};

const DAY: i64 = 1_440;

#[test]
fn retention_keeps_emissions_bounds_the_working_set_and_refuses_sealed_offers() -> TestResult {
    // Binance 2024-07-01 (a Monday and a month start) … 09-10, one barrier per day; the minute
    // 2024-08-21 10:00 is missing, so August (and its week) is GAPPED.
    let venue = Venue::BinanceUm;
    let start = at(2024, 7, 1, 0, 0)?;
    let (days, missing) = (72, 51 * DAY + 600);
    let mut plain = BarAggregator::new(native(venue))?;
    let mut bounded = BarAggregator::new(native(venue))?;
    for day in 0..days {
        for index in day * DAY..(day + 1) * DAY {
            if index == missing {
                continue;
            }
            let bar = synthetic(venue, start, index)?;
            plain.apply_minute(bar.clone())?;
            bounded.apply_minute(bar)?;
        }
        let boundary = after(start, (day + 1) * DAY);
        let emitted = plain.materialize_through(boundary)?;
        assert_eq!(bounded.materialize_through(boundary)?, emitted, "day {day}");
        bounded.apply_retention()?;
    }
    // July is sealed (its last days once the week of 07-29 closed on 08-05); August is GAPPED and
    // September's month is still open, so both keep their minutes.
    let total = plain.read_working_set();
    let kept = bounded.read_working_set();
    let all_minutes = usize::try_from(days * DAY - 1)?;
    assert_eq!(total.minutes, all_minutes);
    assert_eq!(kept.minutes, all_minutes - 31 * 1_440);
    // Dropped records: M5 · M15 · 1H · 4H · D1 of the 31 July days, the 5 weeks meeting July and
    // July's MO1.
    assert_eq!(
        total.records - kept.records,
        31 * (288 + 96 + 24 + 6 + 1) + 5 + 1
    );

    // Every offer into a sealed interval is refused, whatever it is: a duplicate of 07-10 (its
    // month is sealed) and a correction of 08-02 (its week 07-29..08-05 meets sealed days).
    let july_10 = synthetic(venue, start, 9 * DAY + 5)?;
    let refused = bounded.apply_minute(july_10.clone());
    assert!(
        matches!(refused, Err(BarError::Sealed { tf: Tf::MO1, .. })),
        "{refused:?}"
    );
    let raise = |fields: &mut crypto_domain::bar::BarFields| fields.high = Px(fields.high.0 + 1);
    let august_2 = revise(&synthetic(venue, start, 32 * DAY)?, 1, raise)?;
    let refused = bounded.apply_minute(august_2);
    assert!(
        matches!(refused, Err(BarError::Sealed { tf: Tf::W1, .. })),
        "{refused:?}"
    );
    assert_eq!(plain.apply_minute(july_10)?, MinuteApplied::Duplicate);

    // T115 in a GAPPED stretch: the missing minute arrives late, August re-emits FINALIZED (same
    // records as without retention) and is sealed in turn.
    let late = synthetic(venue, start, missing)?;
    assert_eq!(bounded.apply_minute(late.clone())?, MinuteApplied::Inserted);
    plain.apply_minute(late)?;
    let boundary = after(start, days * DAY);
    let emitted = plain.materialize_through(boundary)?;
    assert!(!emitted.is_empty());
    assert_eq!(bounded.materialize_through(boundary)?, emitted);
    bounded.apply_retention()?;
    let kept = bounded.read_working_set();
    assert_eq!(kept.minutes, all_minutes + 1 - 62 * 1_440);
    Ok(())
}
