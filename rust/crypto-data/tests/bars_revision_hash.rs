//! C20-10 bar revisions and series hash (plan/scenario_first_v3.md; STRATEGY §3 OBS-02;
//! ARCHITECTURE.md §3-10 `BarRevised` · §5-5 · §5-6): a 1m correction re-emits every containing
//! derived interval with a higher data revision; the data revision (MO1 = its D1 records summed)
//! is the same at live cadence, in one materialization and after a cold-boot restore; T38′ — the
//! same input sequence twice gives identical emissions and series hashes, one changed value moves
//! the hash, and the hash is the tagged canonical document.
mod bar_fixture;

use std::collections::BTreeMap;
use std::error::Error;

use bar_fixture::{
    Row, TestResult, after, at, bar_of, derived, find, keys, minute, native, revise, row,
    series_hashes, series_rows, synthetic,
};
use crypto_data::bars::{
    BAR_SERIES_HASH_TAG, BarAggregator, BarError, BarStatus, DerivedInterval, MinuteApplied,
    compute_series_hash,
};
use crypto_domain::bar::{Bar, BarFields};
use crypto_domain::canonical::tagged_hash;
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Px, Ts, Vol};
use crypto_domain::symbol::Venue;
use crypto_domain::time::Tf;

/// `(aggregator, start, boundary, first emissions)`.
type CorrectionSetup = (BarAggregator, Ts, Ts, Vec<DerivedInterval>);

/// Kraken 2024-09-30 00:00..00:14 materialized through 2024-10-07, when every interval that
/// contains them has closed.
fn correction_setup() -> Result<CorrectionSetup, Box<dyn Error>> {
    let start = at(2024, 9, 30, 0, 0)?;
    let mut aggregator = BarAggregator::new(native(Venue::Kraken))?;
    for index in 0..15 {
        aggregator.apply_minute(synthetic(Venue::Kraken, start, index)?)?;
    }
    let boundary = at(2024, 10, 7, 0, 0)?;
    let first = aggregator.materialize_through(boundary)?;
    Ok((aggregator, start, boundary, first))
}

const CORRECTED_HIGH: Px = Px(7_000_000_000_000);

/// Official correction of 00:07 with a new high: revision 1 of that minute.
fn corrected_0007(start: Ts) -> Result<(Bar, Bar), Box<dyn Error>> {
    let original = synthetic(Venue::Kraken, start, 7)?;
    let corrected = revise(&original, 1, |fields| fields.high = CORRECTED_HIGH)?;
    Ok((original, corrected))
}

#[test]
fn minute_correction_re_emits_each_containing_interval_with_a_higher_revision() -> TestResult {
    let (mut aggregator, start, boundary, first) = correction_setup()?;
    let month = at(2024, 9, 1, 0, 0)?;
    let all = vec![
        (Tf::M5, start),
        (Tf::M5, after(start, 5)),
        (Tf::M15, start),
        (Tf::M5, after(start, 10)),
        (Tf::H1, start),
        (Tf::H4, start),
        (Tf::MO1, month),
        (Tf::D1, start),
        (Tf::W1, start),
    ];
    assert_eq!(
        keys(&first),
        all,
        "close time, then tf_rank, then open time"
    );
    let revisions: Vec<u32> = first.iter().map(DerivedInterval::revision).collect();
    assert_eq!(revisions, vec![5, 5, 15, 5, 15, 15, 15, 15, 15]);
    assert!(first.iter().all(|record| !record.is_revision()));
    let (_, corrected) = corrected_0007(start)?;
    let revised = MinuteApplied::Revised { from: 0, to: 1 };
    assert_eq!(aggregator.apply_minute(corrected)?, revised);
    let second = aggregator.materialize_through(boundary)?;
    let containing = vec![
        (Tf::M5, after(start, 5)),
        (Tf::M15, start),
        (Tf::H1, start),
        (Tf::H4, start),
        (Tf::MO1, month),
        (Tf::D1, start),
        (Tf::W1, start),
    ];
    assert_eq!(keys(&second), containing);
    for record in &second {
        // 00:07 went from revision 0 to 1, so Σ (1 + revision) of each containing interval
        // rises by exactly one, and the new record carries the corrected high.
        let before = find(&first, record.tf(), record.open_time())?;
        assert_eq!(record.revision(), before.revision() + 1);
        assert!(record.is_revision());
        assert!(bar_of(before)?.high < CORRECTED_HIGH);
        assert_eq!(bar_of(record)?.high, CORRECTED_HIGH);
    }
    let m5 = aggregator.read_series(Tf::M5)?.into_iter();
    let m5_revisions: Vec<u32> = m5.map(DerivedInterval::revision).collect();
    assert_eq!(m5_revisions, vec![5, 6, 5]);
    Ok(())
}

#[test]
fn minute_offers_are_duplicate_stale_conflicting_or_value_neutral() -> TestResult {
    let (mut aggregator, start, boundary, _) = correction_setup()?;
    let (original, corrected) = corrected_0007(start)?;
    aggregator.apply_minute(corrected.clone())?;
    assert_eq!(
        aggregator.apply_minute(corrected)?,
        MinuteApplied::Duplicate
    );
    let open_time = original.open_time;
    assert_eq!(
        aggregator.apply_minute(original.clone()),
        Err(BarError::StaleRevision {
            open_time,
            held: 1,
            offered: 0
        })
    );
    let conflicting = revise(&original, 1, |fields| {
        fields.high = Px(CORRECTED_HIGH.0 + 1);
    })?;
    assert_eq!(
        aggregator.apply_minute(conflicting),
        Err(BarError::RevisionConflict {
            open_time,
            revision: 1
        })
    );
    let previous = aggregator.materialize_through(boundary)?;
    assert_eq!(previous.len(), 7);
    // 00:06 is no interval's first or last minute: moving its close inside its range leaves every
    // value unchanged, yet the correction raises each containing revision by one.
    let quiet = revise(&synthetic(Venue::Kraken, start, 6)?, 1, |fields| {
        fields.close = fields.low;
    })?;
    let revised = MinuteApplied::Revised { from: 0, to: 1 };
    assert_eq!(aggregator.apply_minute(quiet)?, revised);
    let neutral = aggregator.materialize_through(boundary)?;
    assert_eq!(keys(&neutral), keys(&previous));
    for (now, before) in neutral.iter().zip(&previous) {
        let (now, before) = (row(now), row(before));
        assert_eq!(now.2, before.2, "OHLCV unchanged");
        assert_eq!(now.6, before.6 + 1, "revision + 1");
    }
    Ok(())
}

/// One barrier: the minutes offered before it, then its boundary.
type Step = (Vec<Bar>, Ts);

/// Binance 2024-09-29 00:00 … 10-01 23:59 at live cadence (one barrier per minute). Minutes 100
/// and 2_999 and the whole M5 1_500..1_504 never arrive; 700 arrives late with minute 900; 10 is
/// corrected with minute 400 (revision 1) and minute 1_000 (revision 2).
fn sequence() -> Result<Vec<Step>, Box<dyn Error>> {
    let start = at(2024, 9, 29, 0, 0)?;
    let bar = |index| synthetic(Venue::BinanceUm, start, index);
    let raise = |by: i64| move |fields: &mut BarFields| fields.high = Px(fields.high.0 + by);
    let mut steps = Vec::new();
    for index in 0..3 * 1_440 {
        let mut offered = Vec::new();
        if ![100, 700, 2_999].contains(&index) && !(1_500..1_505).contains(&index) {
            offered.push(bar(index)?);
        }
        match index {
            400 => offered.push(revise(&bar(10)?, 1, raise(1))?),
            900 => offered.push(bar(700)?),
            1_000 => offered.push(revise(&bar(10)?, 2, raise(2))?),
            _ => {}
        }
        steps.push((offered, after(start, index + 1)));
    }
    Ok(steps)
}

/// Final aggregator and the emissions of every barrier.
type Run = (BarAggregator, Vec<Vec<DerivedInterval>>);

/// Applies every step, materializing at each barrier (`live`) or never.
fn run(steps: &[Step], live: bool) -> Result<Run, BarError> {
    let mut aggregator = BarAggregator::new(native(Venue::BinanceUm))?;
    let mut emissions = Vec::new();
    for (offered, boundary) in steps {
        for bar in offered {
            aggregator.apply_minute(bar.clone())?;
        }
        if live {
            emissions.push(aggregator.materialize_through(*boundary)?);
        }
    }
    Ok((aggregator, emissions))
}

/// Expected September MO1 of `aggregator`: its D1 records of 09-29 and 09-30 re-aggregated
/// (OHLCV, present minutes and revision summed).
fn compute_september_from_d1(aggregator: &BarAggregator) -> Result<Row, Box<dyn Error>> {
    let (september, october) = (at(2024, 9, 1, 0, 0)?, at(2024, 10, 1, 0, 0)?);
    let days: Vec<&DerivedInterval> = aggregator
        .read_series(Tf::D1)?
        .into_iter()
        .filter(|record| record.open_time() < october)
        .collect();
    let bars: Vec<&Bar> = days
        .iter()
        .map(|record| bar_of(record))
        .collect::<Result<_, _>>()?;
    let high = bars.iter().map(|bar| bar.high.0).max().ok_or("no D1")?;
    let low = bars.iter().map(|bar| bar.low.0).min().ok_or("no D1")?;
    let (first, last) = (bars.first().ok_or("no D1")?, bars.last().ok_or("no D1")?);
    let volume: i128 = bars.iter().map(|bar| bar.volume.0).sum();
    let present: u32 = days.iter().map(|record| record.coverage().present).sum();
    let revision: u32 = days.iter().map(|record| record.revision()).sum();
    let ohlcv = Some(([first.open.0, high, low, last.close.0], volume));
    let gapped = BarStatus::Gapped;
    Ok((
        Tf::MO1,
        september,
        ohlcv,
        present,
        30 * 1_440,
        gapped,
        revision,
    ))
}

#[test]
fn derived_revision_is_determined_by_the_minutes_whatever_the_cadence() -> TestResult {
    let steps = sequence()?;
    let end = steps.last().ok_or("no step")?.1;
    let (live, emissions) = run(&steps, true)?;
    let (mut once, _) = run(&steps, false)?;
    once.materialize_through(end)?;
    let (mut booted, _) = run(&steps, false)?;
    booted.restore_through(end)?;
    let rows = series_rows(&live)?;
    assert_eq!(series_rows(&once)?, rows, "one materialization");
    assert_eq!(series_rows(&booted)?, rows, "cold-boot restore");
    // Σ (1 + revision): 09-29 lacks minute 100 and holds minute 10 at revision 2, 09-30 lacks
    // 1_500..1_504, 10-01 lacks 2_999. MO1 sums the month's D1 records.
    let d1 = live.read_series(Tf::D1)?.into_iter();
    let d1_revisions: Vec<u32> = d1.map(DerivedInterval::revision).collect();
    assert_eq!(d1_revisions, vec![1_439 + 2, 1_435, 1_439]);
    let september = find(live.read_series(Tf::MO1)?, Tf::MO1, at(2024, 9, 1, 0, 0)?)?;
    assert_eq!(row(september), compute_september_from_d1(&live)?);
    // Along live emissions, each interval's revision strictly increases.
    let mut latest: BTreeMap<(Tf, Ts), u32> = BTreeMap::new();
    let mut revisions = 0;
    for record in emissions.iter().flatten() {
        let key = (record.tf(), record.open_time());
        if let Some(earlier) = latest.insert(key, record.revision()) {
            assert!(record.revision() > earlier, "{key:?}");
            revisions += 1;
        }
    }
    assert!(revisions > 0, "the sequence re-emits intervals");
    Ok(())
}

#[test]
fn t38_same_input_sequence_twice_gives_identical_emissions_and_hashes() -> TestResult {
    let steps = sequence()?;
    let (first, first_emissions) = run(&steps, true)?;
    let (second, second_emissions) = run(&steps, true)?;
    assert_eq!(second_emissions, first_emissions);
    let hashes = series_hashes(&first)?;
    assert_eq!(series_hashes(&second)?, hashes);
    // The sequence covers records without a bar, late records and revisions.
    let records: Vec<&DerivedInterval> = first_emissions.iter().flatten().collect();
    assert!(records.iter().any(|record| record.bar().is_none()));
    assert!(records.iter().any(|record| record.is_late()));
    assert!(records.iter().any(|record| record.is_revision()));
    // One changed value (volume of 09-29 00:11) changes every series that contains it.
    let mut changed = steps.clone();
    let (offered, _) = changed.get_mut(11).ok_or("no step 11")?;
    let eleven = offered.first_mut().ok_or("no minute 11")?;
    *eleven = revise(eleven, 0, |fields| fields.volume = Vol(fields.volume.0 + 1))?;
    let (other, _) = run(&changed, true)?;
    let other_hashes = series_hashes(&other)?;
    assert!(
        hashes
            .iter()
            .zip(&other_hashes)
            .all(|(before, now)| before != now)
    );
    Ok(())
}

#[test]
fn t38_series_hash_is_the_tagged_canonical_document() -> TestResult {
    let start = at(2024, 9, 23, 0, 0)?;
    let mut aggregator = BarAggregator::new(native(Venue::BinanceUm))?;
    let first = minute(Venue::BinanceUm, start, [100, 105, 99, 104], 10)?;
    let second = minute(Venue::BinanceUm, after(start, 1), [104, 110, 103, 108], 20)?;
    aggregator.apply_minute(first)?;
    aggregator.apply_minute(second)?;
    aggregator.materialize_through(after(start, 10))?;
    let series = aggregator.read_series(Tf::M5)?;
    // Hand-written canonical JSON (§5-6): sorted keys, no whitespace, i128 as {"i128": "…"}.
    let id = r#"{"origin":"DERIVED","symbol":"BTC","venue":"binance_um"}"#;
    let bar_fields = [
        r#""bar_source_revision":2,"close":108,"finalized":false,"high":110"#.to_string(),
        r#""late":true,"low":99,"open":100"#.to_string(),
        format!(r#""open_time":{},"series_id":{id},"tf":"M5""#, start.0),
        r#""volume":{"i128":"30"}"#.to_string(),
    ];
    let bar = format!("{{{}}}", bar_fields.join(","));
    let record = |bar: &str, present: u32, late: bool, open: Ts| {
        let fields = [
            format!(r#""bar":{bar},"coverage":{{"expected":5,"present":{present}}}"#),
            format!(r#""late":{late},"open_time":{},"revises":false"#, open.0),
            format!(r#""series_id":{id},"status":"GAPPED","tf":"M5""#),
        ];
        format!("{{{}}}", fields.join(","))
    };
    let records = [
        record(&bar, 2, true, start),
        record("null", 0, false, after(start, 5)),
    ];
    let document = format!(
        r#"{{"bars":[{}],"series_id":{id},"tf":"M5"}}"#,
        records.join(",")
    );
    let expected = Digest32(tagged_hash(BAR_SERIES_HASH_TAG, document.as_bytes()));
    let binance = derived(Venue::BinanceUm);
    let hash = compute_series_hash(binance, Tf::M5, series.iter().copied())?;
    assert_eq!(hash, expected);
    let empty = format!(r#"{{"bars":[],"series_id":{id},"tf":"M5"}}"#);
    let empty_expected = Digest32(tagged_hash(BAR_SERIES_HASH_TAG, empty.as_bytes()));
    let nothing: Vec<&DerivedInterval> = Vec::new();
    assert_eq!(
        compute_series_hash(binance, Tf::M5, nothing)?,
        empty_expected
    );
    // Members must belong to the series and ascend strictly.
    let wrong_tf = compute_series_hash(binance, Tf::H4, series.iter().copied());
    assert!(matches!(wrong_tf, Err(BarError::TfMismatch { .. })));
    let native_id = native(Venue::BinanceUm);
    let wrong_series = compute_series_hash(native_id, Tf::M5, series.iter().copied());
    assert!(matches!(wrong_series, Err(BarError::SeriesMismatch { .. })));
    let twice = [series[0], series[0]];
    assert_eq!(
        compute_series_hash(binance, Tf::M5, twice).err(),
        Some(BarError::SeriesNotIncreasing { open_time: start })
    );
    Ok(())
}
