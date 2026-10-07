mod kernel_fixture;

use crypto_data::bars::{BarAggregator, BarStatus};
use crypto_domain::bar::Bar;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Venue;
use crypto_domain::time::Tf;
use kernel_fixture::{Fallible, MINUTE, SYNTH_START, minute_bar};

#[test]
fn open_minutes_gaps_corrections_and_emissions_bind_actual_state() -> Fallible<()> {
    let first = minute_bar(SYNTH_START, 10., 12., 9., 11.)?;
    let mut left = BarAggregator::new(first.series_id)?;
    for i in 0..60 {
        left.apply_minute(minute_bar(SYNTH_START + i * MINUTE, 10., 12., 9., 11.)?)?;
    }
    left.materialize_through(Ts(SYNTH_START + 60 * MINUTE))?;
    let mut right = left.clone();
    left.apply_minute(minute_bar(SYNTH_START + 60 * MINUTE, 10., 12., 9., 11.)?)?;
    right.apply_minute(minute_bar(SYNTH_START + 60 * MINUTE, 10., 13., 9., 11.)?)?;
    assert_eq!(left.read_series(Tf::H1)?, right.read_series(Tf::H1)?);
    assert!(
        left.read_series(Tf::H1)?
            .iter()
            .all(|row| row.status() == BarStatus::Finalized)
    );
    assert_ne!(
        left.capture_snapshot_identity()?,
        right.capture_snapshot_identity()?
    );
    assert_eq!(
        left.capture_snapshot_identity()?,
        left.capture_snapshot_identity()?
    );
    let restored = BarAggregator::restore_snapshot_checked(left.capture_snapshot())?;
    assert_eq!(
        left.capture_snapshot_identity()?,
        restored.capture_snapshot_identity()?
    );

    let before = left.capture_snapshot_identity()?;
    left.materialize_through(Ts(SYNTH_START + 70 * MINUTE))?;
    assert_ne!(before, left.capture_snapshot_identity()?);
    let before = left.capture_snapshot_identity()?;
    let mut revision = first.into_fields();
    revision.bar_source_revision = 1;
    revision.late = true;
    left.apply_minute(Bar::try_from(revision)?)?;
    assert_ne!(before, left.capture_snapshot_identity()?);
    let before = left.capture_snapshot_identity()?;
    left.materialize_through(Ts(SYNTH_START + 70 * MINUTE))?;
    assert_ne!(before, left.capture_snapshot_identity()?);
    Ok(())
}

#[test]
fn sealing_changes_the_owned_identity() -> Fallible<()> {
    let july = SYNTH_START;
    let august = july + 31 * 1440 * MINUTE;
    let boundary = august + 4 * 1440 * MINUTE;
    let mut first = minute_bar(july, 10., 12., 9., 11.)?.into_fields();
    first.series_id.venue = Venue::Kraken;
    let mut owner = BarAggregator::new(first.series_id)?;
    for at in [july, july + 30 * 1440 * MINUTE, august] {
        first.open_time = Ts(at);
        owner.apply_minute(Bar::try_from(first.clone())?)?;
    }
    owner.materialize_through(Ts(boundary))?;
    let before = owner.capture_snapshot_identity()?;
    assert_eq!(owner.apply_retention()?.minutes, 2);
    assert_ne!(before, owner.capture_snapshot_identity()?);
    let restored = BarAggregator::restore_snapshot_checked(owner.capture_snapshot())?;
    assert_eq!(
        owner.capture_snapshot_identity()?,
        restored.capture_snapshot_identity()?
    );
    Ok(())
}
