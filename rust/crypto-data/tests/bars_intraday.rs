//! Consumer scope preserves M5/M15 folds and repairs without retaining unrelated month sources.
mod bar_fixture;

use bar_fixture::{TestResult, after, at, native, revise, synthetic};
use crypto_data::bars::{BarAggregator, BarError, DerivedInterval};
use crypto_domain::num::Px;
use crypto_domain::symbol::Venue;
use crypto_domain::time::Tf;

fn intraday(rows: Vec<DerivedInterval>) -> Vec<DerivedInterval> {
    rows.into_iter()
        .filter(|r| matches!(r.tf(), Tf::M5 | Tf::M15))
        .collect()
}

fn restore(owner: &BarAggregator) -> Result<BarAggregator, Box<dyn std::error::Error>> {
    let bytes = serde_json::to_vec(&owner.capture_snapshot())?;
    Ok(BarAggregator::restore_intraday_snapshot_checked(
        serde_json::from_slice(&bytes)?,
    )?)
}

#[test]
fn scoped_sources_stay_bounded_across_months_and_late_gap_repairs() -> TestResult {
    let venue = Venue::BinanceUm;
    let start = at(2024, 7, 1, 0, 0)?;
    let holes = [15 * 1440 + 602, 48 * 1440 + 302];
    let mut full = BarAggregator::new(native(venue))?;
    let mut scoped = BarAggregator::new_intraday(native(venue))?;
    let mut max_json = 0;
    for day in 0..72 {
        for i in day * 1440..(day + 1) * 1440 {
            if holes.contains(&i) {
                continue;
            }
            let bar = synthetic(venue, start, i)?;
            full.apply_minute(bar.clone())?;
            scoped.apply_minute(bar)?;
        }
        let cut = after(start, (day + 1) * 1440);
        assert_eq!(
            scoped.materialize_through(cut)?,
            intraday(full.materialize_through(cut)?)
        );
        full.apply_retention()?;
        scoped.apply_retention()?;
        // Only fourteen source minutes for each still repairable M15 hole survive a day cut.
        let missing = holes.iter().filter(|&&i| i < (day + 1) * 1440).count();
        assert_eq!(scoped.read_working_set().minutes, missing * 14);
        assert!(scoped.capture_snapshot().sealed.len() <= missing + 1);
        let saved = scoped.capture_snapshot();
        max_json = max_json.max(serde_json::to_vec(&saved)?.len());
        scoped = restore(&scoped)?;
        assert_eq!(saved, scoped.capture_snapshot());
    }
    // Filling the old gaps is still legal even after many later source intervals were sealed.
    for i in holes {
        let bar = synthetic(venue, start, i)?;
        full.apply_minute(bar.clone())?;
        scoped.apply_minute(bar)?;
    }
    let cut = after(start, 72 * 1440);
    assert_eq!(
        scoped.materialize_through(cut)?,
        intraday(full.materialize_through(cut)?)
    );
    scoped.apply_retention()?;
    assert_eq!(scoped.read_working_set().minutes, 0);
    assert_eq!(scoped.capture_snapshot().sealed.len(), 1);
    assert_eq!(
        restore(&scoped)?.capture_snapshot(),
        scoped.capture_snapshot()
    );
    assert!(matches!(
        scoped.apply_minute(synthetic(venue, start, holes[0])?),
        Err(BarError::Sealed { .. })
    ));
    eprintln!(
        "intraday 72-day retained-source JSON max={max_json}B; final={}B",
        serde_json::to_vec(&scoped.capture_snapshot())?.len()
    );
    Ok(())
}

#[test]
fn original_full_snapshot_migrates_only_after_explicit_consumer_selection() -> TestResult {
    let venue = Venue::BinanceUm;
    let start = at(2024, 7, 1, 0, 0)?;
    let mut original = BarAggregator::new(native(venue))?;
    for i in 0..37 {
        original.apply_minute(synthetic(venue, start, i)?)?;
    }
    original.materialize_through(after(start, 37))?;
    let old = original.capture_snapshot();
    let mut scoped = restore(&original)?;
    assert_eq!(old, scoped.capture_snapshot());
    scoped.retain_intraday_inputs();
    scoped.apply_retention()?;
    assert_eq!(scoped.read_working_set().minutes, 7);
    assert!(scoped.read_series(Tf::H1).is_err());
    assert!(scoped.read_provisional(Tf::H1, after(start, 37)).is_err());
    for i in 37..92 {
        let bar = synthetic(venue, start, i)?;
        original.apply_minute(bar.clone())?;
        scoped.apply_minute(bar)?;
        let cut = after(start, i + 1);
        assert_eq!(
            scoped.materialize_through(cut)?,
            intraday(original.materialize_through(cut)?)
        );
        scoped.apply_retention()?;
    }
    let new = scoped.capture_snapshot();
    assert!(BarAggregator::restore_snapshot_checked(new.clone()).is_err());
    assert_eq!(restore(&scoped)?.capture_snapshot(), new);
    let mut bad = new.clone();
    bad.schema_version = 1;
    assert!(BarAggregator::restore_intraday_snapshot_checked(bad).is_err());
    let mut bad = old;
    bad.schema_version = 2;
    assert!(BarAggregator::restore_intraday_snapshot_checked(bad).is_err());
    let mut bad = new;
    bad.pending[0].tf = Tf::H1;
    assert!(BarAggregator::restore_intraday_snapshot_checked(bad).is_err());
    Ok(())
}

#[test]
fn same_cut_corrections_and_no_trade_initial_partial_day_keep_original_rules() -> TestResult {
    let venue = Venue::BinanceUm;
    let start = at(2024, 7, 1, 0, 0)?;
    let mut full = BarAggregator::new(native(venue))?;
    let mut scoped = BarAggregator::new_intraday(native(venue))?;
    for i in 0..5 {
        let bar = synthetic(venue, start, i)?;
        full.apply_minute(bar.clone())?;
        scoped.apply_minute(bar)?;
    }
    let cut = after(start, 5);
    assert_eq!(
        scoped.materialize_through(cut)?,
        intraday(full.materialize_through(cut)?)
    );
    scoped.apply_retention()?;
    let revised = revise(&synthetic(venue, start, 4)?, 1, |b| {
        b.high = Px(b.high.0 + 1)
    })?;
    full.apply_minute(revised.clone())?;
    scoped.apply_minute(revised)?;
    assert_eq!(
        scoped.materialize_through(cut)?,
        intraday(full.materialize_through(cut)?)
    );
    assert_eq!(
        restore(&scoped)?.capture_snapshot(),
        scoped.capture_snapshot()
    );

    let mut kraken = BarAggregator::new(native(Venue::Kraken))?;
    kraken.apply_minute(synthetic(Venue::Kraken, start, 17)?)?;
    kraken.materialize_through(at(2024, 8, 5, 0, 0)?)?;
    kraken.apply_retention()?;
    assert_eq!(kraken.read_working_set().minutes, 0);
    kraken.retain_intraday_inputs();
    assert_eq!(
        restore(&kraken)?.capture_snapshot(),
        kraken.capture_snapshot()
    );
    Ok(())
}
