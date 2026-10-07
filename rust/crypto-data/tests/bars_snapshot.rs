//! Full working-set checkpoint equivalence, including dirty revisions, GAP records and sealing.
mod bar_fixture;

use crypto_data::bars::{BarAggregator, BarAggregatorSnapshot, BarStatus, DERIVED_TFS};
use crypto_domain::bar::SeriesOrigin;
use crypto_domain::num::{Px, Vol};
use crypto_domain::symbol::Venue;
use crypto_domain::time::Tf;

use bar_fixture::{TestResult, after, at, minute, native, revise, synthetic};

fn roundtrip(aggregator: &BarAggregator) -> Result<BarAggregator, Box<dyn std::error::Error>> {
    let snapshot = aggregator.capture_snapshot();
    let json = serde_json::to_vec(&snapshot)?;
    let decoded: BarAggregatorSnapshot = serde_json::from_slice(&json)?;
    assert_eq!(decoded, snapshot);
    let restored = BarAggregator::restore_snapshot_checked(decoded)?;
    assert_eq!(restored.capture_snapshot(), snapshot);
    Ok(restored)
}

#[test]
fn empty_and_pre_boundary_state_roundtrip_without_precision_loss() -> TestResult {
    let mut source = BarAggregator::new(native(Venue::BinanceUm))?;
    roundtrip(&source)?;
    let start = at(2024, 7, 1, 0, 0)?;
    source.apply_minute(minute(
        Venue::BinanceUm,
        start,
        [10, 12, 9, 11],
        i128::from(i64::MAX) + 42,
    )?)?;
    let mut restored = roundtrip(&source)?;
    assert_eq!(
        source.materialize_through(after(start, 5))?,
        restored.materialize_through(after(start, 5))?
    );
    assert_eq!(source.capture_snapshot(), restored.capture_snapshot());
    Ok(())
}

#[test]
fn dirty_revision_gap_and_partial_month_continue_identically() -> TestResult {
    let venue = Venue::BinanceUm;
    let start = at(2024, 7, 31, 23, 50)?;
    let mut source = BarAggregator::new(native(venue))?;
    for index in [0, 1, 2, 3, 4, 10, 11] {
        source.apply_minute(synthetic(venue, start, index)?)?;
    }
    source.materialize_through(after(start, 12))?;
    // The empty 23:55 M5 interval already emitted; a late minute and correction dirty records.
    source.apply_minute(synthetic(venue, start, 6)?)?;
    source.apply_minute(revise(&synthetic(venue, start, 0)?, 2, |fields| {
        fields.high = Px(fields.high.0 + 5)
    })?)?;
    // Future applied minutes are retained too; materialization must still respect its boundary.
    source.apply_minute(synthetic(venue, start, 20)?)?;
    let mut restored = roundtrip(&source)?;
    for tf in DERIVED_TFS {
        assert_eq!(
            source.read_provisional(tf, after(start, 12))?,
            restored.read_provisional(tf, after(start, 12))?
        );
    }
    for boundary in [12, 15, 21, 30, 70] {
        source.apply_minute(synthetic(venue, start, boundary - 1)?)?;
        restored.apply_minute(synthetic(venue, start, boundary - 1)?)?;
        assert_eq!(
            source.materialize_through(after(start, boundary))?,
            restored.materialize_through(after(start, boundary))?
        );
        assert_eq!(source.capture_snapshot(), restored.capture_snapshot());
    }
    Ok(())
}

#[test]
fn sealed_days_and_cross_week_retained_minutes_roundtrip() -> TestResult {
    let venue = Venue::Kraken;
    let july = at(2024, 7, 1, 0, 0)?;
    let august = at(2024, 8, 1, 0, 0)?;
    let boundary = at(2024, 8, 5, 0, 0)?;
    let mut source = BarAggregator::new(native(venue))?;
    source.apply_minute(synthetic(venue, july, 0)?)?;
    source.apply_minute(synthetic(venue, july, 30 * 1_440)?)?;
    source.apply_minute(synthetic(venue, august, 0)?)?;
    source.materialize_through(boundary)?;
    assert_eq!(source.apply_retention()?.minutes, 2);
    let snapshot = source.capture_snapshot();
    assert_eq!(snapshot.minutes.len(), 1);
    assert_eq!(snapshot.sealed.len(), 2);
    let mut restored = roundtrip(&source)?;
    let sealed_offer = synthetic(venue, july, 0)?;
    assert_eq!(
        source.apply_minute(sealed_offer.clone()),
        restored.apply_minute(sealed_offer)
    );
    // The retained August minute's week meets sealed July. Preserve that offer refusal too.
    let frozen_week = revise(&synthetic(venue, august, 0)?, 1, |fields| {
        fields.volume = Vol(fields.volume.0 + 1)
    })?;
    assert!(source.apply_minute(frozen_week.clone()).is_err());
    assert_eq!(
        source.apply_minute(frozen_week.clone()),
        restored.apply_minute(frozen_week)
    );
    let next = synthetic(venue, boundary, 0)?;
    source.apply_minute(next.clone())?;
    restored.apply_minute(next)?;
    assert_eq!(
        source.materialize_through(after(boundary, 5))?,
        restored.materialize_through(after(boundary, 5))?
    );
    assert_eq!(source.capture_snapshot(), restored.capture_snapshot());
    let mut bad = snapshot.clone();
    bad.sealed[0].end = after(bad.sealed[0].end, 1);
    assert!(BarAggregator::restore_snapshot_checked(bad).is_err());
    let mut bad = snapshot.clone();
    bad.sealed.push(bad.sealed[0]);
    assert!(BarAggregator::restore_snapshot_checked(bad).is_err());
    let mut bad = snapshot;
    bad.boundary = Some(august);
    assert!(BarAggregator::restore_snapshot_checked(bad).is_err());
    Ok(())
}

#[test]
fn malformed_identity_order_contract_and_pending_states_are_refused() -> TestResult {
    let venue = Venue::BinanceUm;
    let start = at(2024, 7, 1, 0, 0)?;
    let mut source = BarAggregator::new(native(venue))?;
    for index in 0..6 {
        source.apply_minute(synthetic(venue, start, index)?)?;
    }
    source.materialize_through(after(start, 6))?;
    let valid = source.capture_snapshot();
    let mut cases = Vec::new();
    let mut bad = valid.clone();
    bad.schema_version += 1;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.source.origin = SeriesOrigin::Derived;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.source_tf = Tf::M5;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.derived_tfs.reverse();
    cases.push(bad);
    let mut bad = valid.clone();
    bad.minutes.swap(0, 1);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.minutes.insert(0, bad.minutes[0].clone());
    cases.push(bad);
    let mut bad = valid.clone();
    bad.minutes[0].low = Px(0);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.minutes[0].finalized = false;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.minutes[0].tf = Tf::M5;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.first_minute = None;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.pending.push(bad.pending[0]);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.pending.remove(0);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.materialized.push(bad.materialized[0].clone());
    cases.push(bad);
    let mut bad = valid.clone();
    bad.materialized[0].coverage.expected += 1;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.materialized[0].status = BarStatus::Provisional;
    cases.push(bad);
    let mut bad = valid.clone();
    bad.boundary = Some(after(start, 4));
    cases.push(bad);
    for (index, bad) in cases.into_iter().enumerate() {
        assert!(
            BarAggregator::restore_snapshot_checked(bad).is_err(),
            "malformed case {index}"
        );
    }
    assert_eq!(source.capture_snapshot(), valid);
    Ok(())
}

#[test]
fn settled_values_and_non_advancing_pending_revisions_are_refused() -> TestResult {
    let venue = Venue::BinanceUm;
    let start = at(2024, 7, 1, 0, 0)?;
    let mut source = BarAggregator::new(native(venue))?;
    for index in 0..5 {
        source.apply_minute(synthetic(venue, start, index)?)?;
    }
    source.materialize_through(after(start, 5))?;
    let mut bad = source.capture_snapshot();
    let record = bad.materialized.first_mut().ok_or("missing M5 record")?;
    record.bar.as_mut().ok_or("missing M5 bar")?.volume = Vol(1);
    assert!(BarAggregator::restore_snapshot_checked(bad).is_err());
    source.apply_minute(revise(&synthetic(venue, start, 0)?, 1, |_| {})?)?;
    roundtrip(&source)?;
    let mut bad = source.capture_snapshot();
    bad.minutes[0].bar_source_revision = 0;
    assert!(BarAggregator::restore_snapshot_checked(bad).is_err());
    let mut bad = source.capture_snapshot();
    bad.minutes[0].bar_source_revision = u32::MAX;
    assert!(BarAggregator::restore_snapshot_checked(bad).is_err());
    Ok(())
}
