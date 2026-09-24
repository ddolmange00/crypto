//! C20-10 PIT (plan/scenario_first_v3.md; STRATEGY §3 OBS-01 I1; ARCHITECTURE.md §5-3 · §5-5):
//! T01 — a fact available after the decision is invisible (with the seconds↔milliseconds fixture);
//! recording refuses early, equal-instant, out-of-order, conflicting and unfinalized facts; T115 —
//! a live bar after a WS gap and the official backfill are separate revisions, a replay at the live
//! decision_at sees exactly what live saw and a later decision_at sees the backfill.
mod bar_fixture;

use std::error::Error;

use bar_fixture::{
    DAY, Row, SECOND, TestResult, after, at, bar_of, find, native, revise, row, series_hashes,
    stamp, synthetic,
};
use crypto_data::bars::{BarAggregator, BarError, BarStatus, DerivedInterval};
use crypto_data::pit::{BarKey, PitError, PitRecorded, PitStore, PitVersion};
use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::Venue;
use crypto_domain::time::{self, EpochUnit, MARKET_DATA_EPOCH_WINDOW, Tf, TimeError};

/// The 1m bar opening at 1726963200 s (2024-09-22 00:00 UTC) and its close.
fn t01_bar() -> Result<(Bar, Ts), Box<dyn Error>> {
    // 1726963200 are seconds; read as milliseconds they would be 1970-01-20 and are refused.
    let raw = 1_726_963_200;
    let misread = time::parse_epoch(raw, EpochUnit::Millis, MARKET_DATA_EPOCH_WINDOW);
    let implausible = TimeError::Implausible {
        raw,
        unit: EpochUnit::Millis,
    };
    assert_eq!(misread, Err(implausible));
    let open = time::parse_epoch(raw, EpochUnit::Seconds, MARKET_DATA_EPOCH_WINDOW)?;
    assert_eq!(open, at(2024, 9, 22, 0, 0)?);
    Ok((synthetic(Venue::BinanceUm, open, 0)?, after(open, 1)))
}

#[test]
fn t01_fact_available_after_the_decision_is_invisible() -> TestResult {
    let (bar, close) = t01_bar()?;
    let key = BarKey::of(&bar);
    let mut store = PitStore::new();
    let available_at = Ts(close.0 + 30 * SECOND);
    assert_eq!(
        store.record(bar.clone(), available_at)?,
        PitRecorded::Recorded
    );
    // At `before` the bar lies in the past but is not yet available: excluded from every read.
    let before = Ts(available_at.0 - 1);
    assert!(store.read_key_as_of(&key, before).is_none());
    assert!(store.read_as_of(before).is_empty());
    let series = native(Venue::BinanceUm);
    assert!(store.read_series_as_of(series, Tf::M1, before).is_empty());
    let visible = store.read_key_as_of(&key, available_at);
    assert_eq!(visible.map(PitVersion::revision), Some(0));
    // A correction stays invisible until its own available_at.
    let corrected = revise(&bar, 1, |fields| fields.high = Px(fields.high.0 + 1))?;
    let corrected_at = Ts(close.0 + DAY);
    assert_eq!(
        store.record(corrected.clone(), corrected_at)?,
        PitRecorded::Recorded
    );
    let just_before = store.read_key_as_of(&key, Ts(corrected_at.0 - 1));
    assert_eq!(just_before.map(PitVersion::bar), Some(&bar));
    let latest = store
        .read_series_as_of(series, Tf::M1, corrected_at)
        .into_iter();
    assert_eq!(
        latest.map(PitVersion::bar).collect::<Vec<_>>(),
        vec![&corrected]
    );
    Ok(())
}

#[test]
fn pit_record_refuses_early_equal_out_of_order_conflicting_and_unfinalized_facts() -> TestResult {
    let (bar, close) = t01_bar()?;
    let key = BarKey::of(&bar);
    let mut store = PitStore::new();
    // A Binance closeTime (close − 1 ms) is never an available_at.
    let close_time = Ts(close.0 - 1_000);
    let early = TimeError::AvailableBeforeClose {
        available_at: close_time,
        close,
    };
    assert_eq!(
        store.record(bar.clone(), close_time),
        Err(PitError::Time(early))
    );
    assert_eq!(store.record(bar.clone(), close)?, PitRecorded::Recorded);
    let version = |revision: u32| {
        revise(&bar, revision, |fields| {
            fields.high = Px(fields.high.0 + i64::from(revision));
        })
    };
    let out_of_order = |revision: u32| -> Result<PitRecorded, PitError> {
        Err(PitError::AvailabilityOrder { key, revision })
    };
    // A higher revision must become usable strictly after every lower one: equality is refused.
    assert_eq!(store.record(version(1)?, close), out_of_order(1));
    let (day_1, day_2, day_3) = (
        Ts(close.0 + DAY),
        Ts(close.0 + 2 * DAY),
        Ts(close.0 + 3 * DAY),
    );
    assert_eq!(store.record(version(2)?, day_2)?, PitRecorded::Recorded);
    // Revision 1 recorded after revision 2 must fall strictly between its neighbours.
    assert_eq!(store.record(version(1)?, day_2), out_of_order(1));
    assert_eq!(store.record(version(1)?, day_3), out_of_order(1));
    assert_eq!(store.record(version(1)?, day_1)?, PitRecorded::Recorded);
    assert_eq!(store.record(version(1)?, day_1)?, PitRecorded::Duplicate);
    assert_eq!(
        store.record(version(1)?, Ts(day_1.0 + 1)),
        Err(PitError::RevisionConflict { key, revision: 1 })
    );
    let unfinished = revise(&bar, 3, |fields| fields.finalized = false)?;
    assert_eq!(
        store.record(unfinished, day_3),
        Err(PitError::NotFinalized { key })
    );
    let visible = |decision_at: Ts| {
        store
            .read_key_as_of(&key, decision_at)
            .map(PitVersion::revision)
    };
    let seen = [visible(close), visible(day_1), visible(day_2)];
    assert_eq!(seen, [Some(0), Some(1), Some(2)]);
    Ok(())
}

/// 2024-09-23 08:00–09:59 BTC 1m on Binance, as `(available_at, bar)`. 08:20–08:24 fall in a WS
/// gap: 08:20, 08:21, 08:23 and 08:24 arrive late at 08:26:30 (08:23 rebuilt with a spurious
/// high), 08:22 never arrives live. At 10:00:00.5 the official backfill brings 08:22 (revision 0)
/// and 08:23 (revision 1).
fn t115_events(start: Ts) -> Result<Vec<(Ts, Bar)>, ContractError> {
    let reconnect = Ts(after(start, 26).0 + 30 * SECOND);
    let backfill = Ts(after(start, 120).0 + SECOND / 2);
    let mut events = Vec::new();
    for index in 0..120 {
        let bar = synthetic(Venue::BinanceUm, start, index)?;
        let received = Ts(after(bar.open_time, 1).0 + SECOND / 2);
        match index {
            20 | 21 | 24 => {
                events.push((reconnect, revise(&bar, 0, |fields| fields.late = true)?));
            }
            22 => events.push((backfill, bar)),
            23 => {
                let spurious = revise(&bar, 0, |fields| {
                    fields.high = Px(6_100_000_000_000);
                    fields.late = true;
                })?;
                events.push((reconnect, spurious));
                events.push((backfill, revise(&bar, 1, |_| {})?));
            }
            _ => events.push((received, bar)),
        }
    }
    events.sort_by_key(|(available_at, bar)| (*available_at, bar.open_time));
    Ok(events)
}

/// `(boundary, decision_at)` of the barriers 08:01 … 10:01, each decided one second late.
fn t115_barriers(start: Ts) -> Vec<(Ts, Ts)> {
    (1..=121)
        .map(|k| (after(start, k), Ts(after(start, k).0 + SECOND)))
        .collect()
}

/// A fresh aggregator fed with the PIT view at `decision_at`, materialized through `boundary`.
fn t115_read_as_of(
    tape: &PitStore,
    decision_at: Ts,
    boundary: Ts,
) -> Result<BarAggregator, BarError> {
    let series = native(Venue::BinanceUm);
    let mut aggregator = BarAggregator::new(series)?;
    for version in tape.read_series_as_of(series, Tf::M1, decision_at) {
        aggregator.apply_minute(version.bar().clone())?;
    }
    aggregator.materialize_through(boundary)?;
    Ok(aggregator)
}

/// Emissions of every barrier and the final aggregator.
type Steps = (BarAggregator, Vec<Vec<DerivedInterval>>);

/// Live: each bar is applied at the first barrier decided after it arrived.
fn t115_live(start: Ts, events: &[(Ts, Bar)]) -> Result<Steps, BarError> {
    let mut live = BarAggregator::new(native(Venue::BinanceUm))?;
    let mut steps = Vec::new();
    let mut arrivals = events.iter().peekable();
    for (boundary, decision_at) in t115_barriers(start) {
        let arrived = |event: &&(Ts, Bar)| event.0 <= decision_at;
        while let Some((_, bar)) = arrivals.next_if(arrived) {
            live.apply_minute(bar.clone())?;
        }
        steps.push(live.materialize_through(boundary)?);
    }
    Ok((live, steps))
}

/// Replay: at each barrier, the PIT view as of its decision_at.
fn t115_replay(start: Ts, tape: &PitStore) -> Result<Steps, BarError> {
    let series = native(Venue::BinanceUm);
    let mut replay = BarAggregator::new(series)?;
    let mut steps = Vec::new();
    for (boundary, decision_at) in t115_barriers(start) {
        for version in tape.read_series_as_of(series, Tf::M1, decision_at) {
            replay.apply_minute(version.bar().clone())?;
        }
        steps.push(replay.materialize_through(boundary)?);
    }
    Ok((replay, steps))
}

/// `(status, present, revision, stamp)` of a record.
type View = (BarStatus, u32, u32, (bool, bool, bool));

/// View of the `tf` record at `open` emitted at barrier index `step`.
fn view_of(steps: &[Vec<DerivedInterval>], step: usize, tf: Tf, open: Ts) -> Result<View, String> {
    let emitted = steps.get(step).ok_or_else(|| format!("no step {step}"))?;
    let record = find(emitted, tf, open)?;
    let present = record.coverage().present;
    Ok((record.status(), present, record.revision(), stamp(record)))
}

/// Checks what live emitted (the step of boundary hh:mm is index minutes-since-08:00 − 1) and
/// returns the rows of H1 08:00 as emitted at 09:00 and at 10:00.
fn validate_t115_live(
    start: Ts,
    steps: &[Vec<DerivedInterval>],
) -> Result<(Row, Row), Box<dyn Error>> {
    let (gap_m5, gapped, done) = (after(start, 20), BarStatus::Gapped, BarStatus::Finalized);
    // 08:25: the WS gap leaves M5 08:20 without any minute; 08:27: four minutes arrive late.
    assert_eq!(
        view_of(steps, 24, Tf::M5, gap_m5)?,
        (gapped, 0, 0, (false, false, false))
    );
    assert_eq!(
        view_of(steps, 26, Tf::M5, gap_m5)?,
        (gapped, 4, 4, (true, true, false))
    );
    // 09:00: H1 08:00 lacks 08:22 and carries the spurious 08:23 high.
    assert_eq!(
        view_of(steps, 59, Tf::H1, start)?,
        (gapped, 59, 59, (false, false, false))
    );
    // 10:00: the backfill completes both; 08:23 at revision 1 makes Σ (1 + revision) = 61.
    assert_eq!(
        view_of(steps, 119, Tf::H1, start)?,
        (done, 60, 61, (true, true, true))
    );
    assert_eq!(
        view_of(steps, 119, Tf::M5, gap_m5)?,
        (done, 5, 6, (true, true, true))
    );
    let next = view_of(steps, 119, Tf::H1, after(start, 60))?;
    assert_eq!(next, (done, 60, 60, (false, false, true)));
    let gap = find(&steps[24], Tf::M5, gap_m5)?;
    let (h1_live, h1_backfilled) = (
        find(&steps[59], Tf::H1, start)?,
        find(&steps[119], Tf::H1, start)?,
    );
    let spurious = Px(6_100_000_000_000);
    assert!(gap.bar().is_none());
    assert_eq!(bar_of(h1_live)?.high, spurious);
    assert!(bar_of(h1_backfilled)?.high < spurious);
    Ok((row(h1_live), row(h1_backfilled)))
}

#[test]
fn t115_replay_sees_what_live_saw_and_later_decisions_see_the_backfill() -> TestResult {
    let start = at(2024, 9, 23, 8, 0)?;
    let events = t115_events(start)?;
    let mut tape = PitStore::new();
    for (available_at, bar) in &events {
        tape.record(bar.clone(), *available_at)?;
    }
    let (live, live_steps) = t115_live(start, &events)?;
    let (replay, replay_steps) = t115_replay(start, &tape)?;
    assert_eq!(replay_steps, live_steps);
    assert_eq!(series_hashes(&replay)?, series_hashes(&live)?);
    let (h1_live, h1_backfilled) = validate_t115_live(start, &live_steps)?;
    // One-shot reads: the live value and revision at a live decision_at, the backfill later.
    let at_live = t115_read_as_of(&tape, Ts(after(start, 90).0 + SECOND), after(start, 90))?;
    assert_eq!(
        row(find(at_live.read_series(Tf::H1)?, Tf::H1, start)?),
        h1_live
    );
    let later = t115_read_as_of(&tape, Ts(after(start, 121).0 + SECOND), after(start, 121))?;
    assert_eq!(
        row(find(later.read_series(Tf::H1)?, Tf::H1, start)?),
        h1_backfilled
    );
    Ok(())
}
