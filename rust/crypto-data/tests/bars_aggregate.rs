//! C20-10 bar aggregation (plan/scenario_first_v3.md; STRATEGY §3 OBS-02 봉 SSOT; ARCHITECTURE.md
//! §3-10 · §5-5): hand-computed OHLCV golden, W1 Monday / MO1 calendar months, GAP records vs
//! NO_TRADE silence, T02 (a provisional bar is never finalized), NO_TRADE insert refusal, cold-boot
//! restore with bars closed while stopped emitted late and in order, and input checks.
mod bar_fixture;

use std::error::Error;

use bar_fixture::{
    TestResult, after, at, bar_of, derived, find, keys, minute, native, revise, row, stamp,
    synthetic,
};
use crypto_data::bars::{
    BarAggregator, BarError, BarStatus, Coverage, DERIVED_TFS, DerivedInterval, MinuteApplied,
};
use crypto_domain::num::{Ts, Vol};
use crypto_domain::symbol::Venue;
use crypto_domain::time::{Tf, TimeError};

#[test]
fn golden_ohlcv_of_hand_computed_minutes() -> TestResult {
    let start = at(2024, 9, 23, 0, 0)?;
    let rows: [([i64; 4], i128); 10] = [
        ([100, 105, 99, 104], 10),
        ([104, 110, 103, 108], 20),
        ([108, 109, 101, 102], 30),
        ([102, 103, 95, 96], 40),
        ([96, 100, 96, 99], 50),
        ([99, 120, 98, 118], 60),
        ([118, 119, 110, 111], 70),
        ([111, 112, 90, 91], 80),
        ([91, 95, 91, 94], 90),
        ([94, 97, 93, 97], 100),
    ];
    let mut aggregator = BarAggregator::new(native(Venue::BinanceUm))?;
    for (index, (ohlc, volume)) in (0..).zip(rows) {
        let bar = minute(Venue::BinanceUm, after(start, index), ohlc, volume)?;
        assert_eq!(aggregator.apply_minute(bar)?, MinuteApplied::Inserted);
    }
    let boundary = after(start, 10);
    let emitted = aggregator.materialize_through(boundary)?;
    // Revision = Σ (1 + 0) over five minutes.
    let first = Some(([100, 110, 95, 99], 150));
    let second = Some(([99, 120, 90, 97], 400));
    let done = BarStatus::Finalized;
    let m5 = vec![
        (Tf::M5, start, first, 5, 5, done, 5),
        (Tf::M5, after(start, 5), second, 5, 5, done, 5),
    ];
    assert_eq!(emitted.iter().map(row).collect::<Vec<_>>(), m5);
    // late = close < boundary: 00:05 < 00:10, 00:10 = 00:10.
    let stamps: Vec<_> = emitted.iter().map(stamp).collect();
    assert_eq!(stamps, vec![(true, false, true), (false, false, true)]);
    let binance = derived(Venue::BinanceUm);
    let own = |record: &DerivedInterval| {
        record.series_id() == binance && bar_of(record).is_ok_and(|bar| bar.series_id == binance)
    };
    assert!(emitted.iter().all(own));
    // Coarser intervals are still open at 00:10 (2024-09-23 is a Monday; September has 30 days).
    let open = [
        (Tf::MO1, at(2024, 9, 1, 0, 0)?, 30 * 1_440),
        (Tf::W1, start, 7 * 1_440),
        (Tf::D1, start, 1_440),
        (Tf::H4, start, 240),
        (Tf::H1, start, 60),
        (Tf::M15, start, 15),
    ];
    let (all, provisional) = (Some(([100, 120, 90, 97], 550)), BarStatus::Provisional);
    for (tf, open_time, expected) in open {
        let record = aggregator.read_provisional(tf, boundary)?.ok_or("none")?;
        let value = (tf, open_time, all, 10, expected, provisional, 10);
        assert_eq!(
            (row(&record), stamp(&record)),
            (value, (false, false, false))
        );
    }
    Ok(())
}

/// Kraken minutes around W1 (Monday) and MO1 (month) boundaries, both Februaries included,
/// materialized through 2024-11-01.
fn calendar_run() -> Result<BarAggregator, Box<dyn Error>> {
    let minutes = [
        at(2023, 1, 15, 12, 0)?,
        at(2023, 2, 15, 12, 0)?,
        at(2024, 2, 29, 23, 59)?,
        at(2024, 3, 1, 0, 0)?,
        at(2024, 4, 15, 12, 0)?,
        at(2024, 9, 22, 23, 59)?,
        at(2024, 9, 23, 0, 0)?,
        at(2024, 9, 30, 23, 59)?,
        at(2024, 10, 1, 0, 0)?,
    ];
    let mut aggregator = BarAggregator::new(native(Venue::Kraken))?;
    for open_time in minutes {
        let bar = minute(Venue::Kraken, open_time, [100, 101, 99, 100], 1)?;
        aggregator.apply_minute(bar)?;
    }
    aggregator.materialize_through(at(2024, 11, 1, 0, 0)?)?;
    Ok(aggregator)
}

/// `(open_time, present, expected)` of every materialized `tf` record.
fn calendar_opens(aggregator: &BarAggregator, tf: Tf) -> Result<Vec<(Ts, u32, u32)>, BarError> {
    let series = aggregator.read_series(tf)?.into_iter();
    Ok(series
        .map(|record| {
            let coverage = record.coverage();
            (record.open_time(), coverage.present, coverage.expected)
        })
        .collect())
}

#[test]
fn w1_opens_on_monday_00_utc() -> TestResult {
    // 2023-01-15 and 2024-09-22 are Sundays; the weeks of 2024-02-26 and 2024-09-30 straddle a
    // month end.
    let week = 7 * 1_440;
    let w1 = vec![
        (at(2023, 1, 9, 0, 0)?, 1, week),
        (at(2023, 2, 13, 0, 0)?, 1, week),
        (at(2024, 2, 26, 0, 0)?, 2, week),
        (at(2024, 4, 15, 0, 0)?, 1, week),
        (at(2024, 9, 16, 0, 0)?, 1, week),
        (at(2024, 9, 23, 0, 0)?, 1, week),
        (at(2024, 9, 30, 0, 0)?, 2, week),
    ];
    assert_eq!(calendar_opens(&calendar_run()?, Tf::W1)?, w1);
    Ok(())
}

#[test]
fn mo1_follows_calendar_month_lengths() -> TestResult {
    let mo1 = vec![
        (at(2023, 1, 1, 0, 0)?, 1, 31 * 1_440),
        (at(2023, 2, 1, 0, 0)?, 1, 28 * 1_440),
        (at(2024, 2, 1, 0, 0)?, 1, 29 * 1_440),
        (at(2024, 3, 1, 0, 0)?, 1, 31 * 1_440),
        (at(2024, 4, 1, 0, 0)?, 1, 30 * 1_440),
        (at(2024, 9, 1, 0, 0)?, 3, 30 * 1_440),
        (at(2024, 10, 1, 0, 0)?, 1, 31 * 1_440),
    ];
    let kraken = calendar_run()?;
    assert_eq!(calendar_opens(&kraken, Tf::MO1)?, mo1);
    // Absent Kraken minutes are NO_TRADE: every materialized interval is FINALIZED.
    for tf in DERIVED_TFS {
        let series = kraken.read_series(tf)?;
        assert!(!series.is_empty(), "{tf:?} has records");
        let finalized = |record: &&DerivedInterval| record.status() == BarStatus::Finalized;
        assert!(series.iter().all(finalized), "{tf:?}");
    }
    Ok(())
}

#[test]
fn empty_gap_interval_is_recorded_without_a_bar_and_no_trade_stays_silent() -> TestResult {
    let start = at(2024, 9, 23, 0, 0)?;
    // 00:30 is missing and 00:40..00:44 are missing entirely.
    let missing = |index: i64| index == 30 || (40..45).contains(&index);
    let mut values = Vec::new();
    for venue in [Venue::BinanceUm, Venue::Kraken] {
        let mut aggregator = BarAggregator::new(native(venue))?;
        for index in (0..60).filter(|&index| !missing(index)) {
            aggregator.apply_minute(synthetic(venue, start, index)?)?;
        }
        let emitted = aggregator.materialize_through(after(start, 60))?;
        let h1 = find(&emitted, Tf::H1, start)?;
        let m5 = find(&emitted, Tf::M5, after(start, 30))?;
        let coverages = (h1.coverage().present, m5.coverage().present);
        assert_eq!(coverages, (54, 4));
        let empty = find(&emitted, Tf::M5, after(start, 40));
        let (status, finalized) = match venue {
            Venue::BinanceUm => {
                let gap = empty?;
                let value = (Tf::M5, after(start, 40), None, 0, 5, BarStatus::Gapped, 0);
                assert_eq!(row(gap), value);
                assert_eq!(stamp(gap), (true, false, false));
                let without_bar = emitted.iter().filter(|record| record.bar().is_none());
                assert_eq!(without_bar.count(), 1);
                (BarStatus::Gapped, false)
            }
            Venue::Kraken => {
                assert!(empty.is_err(), "NO_TRADE: no record without a minute");
                (BarStatus::Finalized, true)
            }
            Venue::Hyperliquid => return Err("the loop covers bar venues only".into()),
        };
        for record in [h1, m5] {
            assert_eq!((record.status(), stamp(record).2), (status, finalized));
        }
        values.push(row(h1).2);
    }
    // The rule decides eligibility only; both venues fold the same OHLCV.
    assert_eq!(values.first(), values.last());
    Ok(())
}

#[test]
fn t02_provisional_bar_is_never_finalized_before_its_close() -> TestResult {
    let venue = Venue::BinanceUm;
    let start = at(2024, 9, 23, 8, 0)?;
    let mut aggregator = BarAggregator::new(native(venue))?;
    for index in 0..30 {
        aggregator.apply_minute(synthetic(venue, start, index)?)?;
    }
    let half = after(start, 30);
    let emitted = aggregator.materialize_through(half)?;
    assert_eq!(emitted.len(), 8, "M5 ×6 and M15 ×2 closed");
    assert!(
        emitted
            .iter()
            .all(|record| record.tf() <= Tf::M15 && stamp(record).2)
    );
    assert!(aggregator.read_series(Tf::H1)?.is_empty());
    let provisional = aggregator.read_provisional(Tf::H1, half)?.ok_or("no H1")?;
    let thirty = Coverage {
        present: 30,
        expected: 60,
    };
    assert_eq!(
        (
            provisional.status(),
            stamp(&provisional),
            provisional.coverage()
        ),
        (BarStatus::Provisional, (false, false, false), thirty)
    );
    // A read may not look from before the last materialization.
    let earlier = after(start, 29);
    assert_eq!(
        aggregator.read_provisional(Tf::H1, earlier).err(),
        Some(BarError::BoundaryRegressed {
            previous: half,
            offered: earlier
        })
    );
    // Every minute but the last is in hand: still provisional, still not materialized.
    for index in 30..59 {
        aggregator.apply_minute(synthetic(venue, start, index)?)?;
    }
    let last = after(start, 59);
    let emitted = aggregator.materialize_through(last)?;
    assert!(emitted.iter().all(|record| record.tf() != Tf::H1));
    let almost = aggregator.read_provisional(Tf::H1, last)?.ok_or("no H1")?;
    let almost_value = (almost.status(), stamp(&almost).2);
    assert_eq!(almost_value, (BarStatus::Provisional, false));
    aggregator.apply_minute(synthetic(venue, start, 59)?)?;
    let close = after(start, 60);
    let emitted = aggregator.materialize_through(close)?;
    let h1 = find(&emitted, Tf::H1, start)?;
    let h1_value = (h1.status(), stamp(h1), h1.revision());
    assert_eq!(h1_value, (BarStatus::Finalized, (false, false, true), 60));
    assert!(h1.coverage().is_complete());
    let next = aggregator.read_provisional(Tf::H1, close)?;
    assert!(next.is_none(), "the next H1 has no minute before its open");
    Ok(())
}

#[test]
fn no_trade_minute_inserted_into_a_finalized_interval_is_refused() -> TestResult {
    let venue = Venue::Kraken;
    let start = at(2024, 9, 23, 0, 0)?;
    let mut aggregator = BarAggregator::new(native(venue))?;
    for index in [0, 1, 3, 4] {
        aggregator.apply_minute(synthetic(venue, start, index)?)?;
    }
    let emitted = aggregator.materialize_through(after(start, 5))?;
    let m5 = find(&emitted, Tf::M5, start)?;
    let m5_value = (m5.status(), m5.coverage().present, m5.revision());
    assert_eq!(m5_value, (BarStatus::Finalized, 4, 4));
    // 00:02 comes after the boundary that finalized its M5 as NO_TRADE: refused, state unchanged.
    let refused = aggregator.apply_minute(synthetic(venue, start, 2)?);
    let error = BarError::NoTradeIntoFinalized {
        open_time: after(start, 2),
        tf: Tf::M5,
        interval_open: start,
    };
    assert_eq!(refused, Err(error));
    // A correction of a present minute stays allowed and re-emits the interval.
    let first = synthetic(venue, start, 1)?;
    let corrected = revise(&first, 1, |fields| fields.volume = Vol(fields.volume.0 + 1))?;
    let revised = MinuteApplied::Revised { from: 0, to: 1 };
    assert_eq!(aggregator.apply_minute(corrected)?, revised);
    let emitted = aggregator.materialize_through(after(start, 6))?;
    let again = find(&emitted, Tf::M5, start)?;
    let again_value = (again.coverage().present, again.revision(), stamp(again));
    assert_eq!(again_value, (4, 5, (true, true, true)));
    Ok(())
}

#[test]
fn restore_is_silent_and_bars_closed_while_stopped_come_late_in_order() -> TestResult {
    let venue = Venue::BinanceUm;
    let start = at(2024, 9, 23, 8, 0)?;
    let stop = after(start, 30);
    let mut live = BarAggregator::new(native(venue))?;
    let mut booted = BarAggregator::new(native(venue))?;
    for index in 0..30 {
        live.apply_minute(synthetic(venue, start, index)?)?;
        booted.apply_minute(synthetic(venue, start, index)?)?;
    }
    // Live reached 08:30 and stopped; a cold boot restores the same state without emitting.
    assert_eq!(live.materialize_through(stop)?.len(), 8);
    booted.restore_through(stop)?;
    for tf in DERIVED_TFS {
        assert_eq!(booted.read_series(tf)?, live.read_series(tf)?, "{tf:?}");
    }
    // Bars closed while stopped (08:30..08:59) are applied at 09:05: in order and LATE.
    for index in 30..60 {
        booted.apply_minute(synthetic(venue, start, index)?)?;
    }
    let resumed = booted.materialize_through(after(start, 65))?;
    let expected = vec![
        (Tf::M5, after(start, 30)),
        (Tf::M5, after(start, 35)),
        (Tf::M15, after(start, 30)),
        (Tf::M5, after(start, 40)),
        (Tf::M5, after(start, 45)),
        (Tf::M5, after(start, 50)),
        (Tf::H1, start),
        (Tf::M15, after(start, 45)),
        (Tf::M5, after(start, 55)),
        (Tf::M5, after(start, 60)),
    ];
    assert_eq!(
        keys(&resumed),
        expected,
        "close time, then tf_rank, then open time"
    );
    let (gap, bars) = resumed.split_last().ok_or("no records")?;
    assert!(
        bars.iter()
            .all(|record| stamp(record) == (true, false, true))
    );
    assert_eq!(
        (gap.bar().is_none(), stamp(gap)),
        (true, (false, false, false))
    );
    // Only a fresh aggregator can be restored.
    let again = booted.restore_through(after(start, 70)).err();
    let previous = after(start, 65);
    assert_eq!(again, Some(BarError::RestoreAfterBoundary { previous }));
    Ok(())
}

#[test]
fn series_identity_and_inputs_are_checked() -> TestResult {
    let start = at(2024, 9, 23, 0, 0)?;
    let binance = native(Venue::BinanceUm);
    assert_eq!(
        BarAggregator::new(derived(Venue::BinanceUm)).err(),
        Some(BarError::SourceNotNative {
            series_id: derived(Venue::BinanceUm)
        })
    );
    let mut aggregator = BarAggregator::new(binance)?;
    assert_eq!(aggregator.derived_series(), derived(Venue::BinanceUm));
    let kraken = synthetic(Venue::Kraken, start, 0)?;
    let found = native(Venue::Kraken);
    assert_eq!(
        aggregator.apply_minute(kraken),
        Err(BarError::SeriesMismatch {
            expected: binance,
            found
        })
    );
    let first = synthetic(Venue::BinanceUm, start, 0)?;
    let unfinished = revise(&first, 0, |fields| fields.finalized = false)?;
    assert_eq!(
        aggregator.apply_minute(unfinished),
        Err(BarError::SourceNotFinalized { open_time: start })
    );
    let hourly = revise(&first, 0, |fields| fields.tf = Tf::H1)?;
    assert_eq!(
        aggregator.apply_minute(hourly),
        Err(BarError::TfMismatch {
            expected: Tf::M1,
            found: Tf::H1
        })
    );
    assert_eq!(
        aggregator.read_series(Tf::M1).err(),
        Some(BarError::NotDerivedTf { tf: Tf::M1 })
    );
    let misaligned = Ts(start.0 + 1);
    let misaligned_error = TimeError::Misaligned {
        tf: Tf::M1,
        at: misaligned,
    };
    assert_eq!(
        aggregator.materialize_through(misaligned).err(),
        Some(BarError::Time(misaligned_error))
    );
    let previous = after(start, 5);
    aggregator.materialize_through(previous)?;
    let regressed = BarError::BoundaryRegressed {
        previous,
        offered: start,
    };
    assert_eq!(aggregator.materialize_through(start).err(), Some(regressed));
    Ok(())
}
