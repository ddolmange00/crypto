//! Checked checkpoints continue the native live and pinned LSM producers without state loss.
mod lsm_fixture;

use crypto_domain::level::{
    EpisodeGeom, EpisodeGeomFields, LevelEventKind, LsmPhase, LsmRow, RelativePosition,
};
use crypto_domain::num::{Px, Ts};
use crypto_map::lsm::{
    LevelTrack, LevelTrackSnapshot, LevelTrackSnapshotError, PinnedBar, RangeSource, StfClose,
    create_level_track, create_pinned_track, lsm_on_1m, lsm_on_stf_close, lsm_pinned_step,
};
use lsm_fixture::*;

const MAX_HISTORY: usize = 4;
const TOUCH: Ohlc = Ohlc(9990, 10010, 9985, 9995);
const BEYOND: Ohlc = Ohlc(10050, 10140, 10040, 10130);

fn closed(bar: &crypto_domain::bar::Bar) -> StfClose<'_> {
    StfClose::Closed {
        bar,
        range_source: RangeSource::Intrabar,
    }
}

fn live_testing() -> Fallible<LevelTrack> {
    let view = zone_entry(RelativePosition::Below)?;
    let track = create_level_track(&view, &h1(0, Ohlc(9900, 9900, 9900, 9900))?)?;
    let bar = m1(1, 0, TOUCH)?;
    let (track, events) = lsm_on_1m(
        &track,
        Some(&view),
        &bar,
        &ctx(bar.close_time()?),
        &policy(),
    )?;
    assert_eq!(
        rows_kinds(&events),
        [
            (LsmRow::L02, LevelEventKind::LevelApproach),
            (LsmRow::L02, LevelEventKind::Touch)
        ]
    );
    Ok(track)
}

fn live_broken() -> Fallible<LevelTrack> {
    let bar = h1(1, BEYOND)?;
    let (track, events) = lsm_on_stf_close(
        &live_testing()?,
        Some(&zone_entry(RelativePosition::Below)?),
        closed(&bar),
        &ctx(bar.close_time()?),
        &policy(),
    )?;
    assert_eq!(
        rows_kinds(&events),
        [(LsmRow::L05, LevelEventKind::CloseBreak)]
    );
    Ok(track)
}

fn assert_same_track(expected: &LevelTrack, actual: &LevelTrack) {
    assert_eq!(
        LevelTrackSnapshot::capture(actual),
        LevelTrackSnapshot::capture(expected)
    );
}

#[test]
fn live_held_separation_run_continues_into_the_same_retouch_after_restore() -> TestResult {
    let view = zone_entry(RelativePosition::Below)?;
    let bar = h1(1, Ohlc(9990, 10060, 9950, 9970))?;
    let (held, events) = lsm_on_stf_close(
        &live_testing()?,
        Some(&view),
        closed(&bar),
        &ctx(bar.close_time()?),
        &policy(),
    )?;
    assert_eq!(held.state.phase, LsmPhase::Held);
    assert_eq!(
        rows_kinds(&events),
        [(LsmRow::L06, LevelEventKind::LevelHeld)]
    );
    let outside = Ohlc(9900, 9950, 9890, 9940);
    let first = m1(2, 0, outside)?;
    let (mut original, _) = lsm_on_1m(
        &held,
        Some(&view),
        &first,
        &ctx(first.close_time()?),
        &policy(),
    )?;
    assert_eq!(original.progress.separation.fine, 1);
    let snapshot = LevelTrackSnapshot::capture(&original);
    let mut restored = snapshot
        .clone()
        .restore_checked(first.close_time()?, MAX_HISTORY)?;
    assert_eq!(LevelTrackSnapshot::capture(&restored), snapshot);
    for (minute, ohlc) in [(1, outside), (2, outside), (3, TOUCH)] {
        let bar = m1(2, minute, ohlc)?;
        let expected = lsm_on_1m(
            &original,
            Some(&view),
            &bar,
            &ctx(bar.close_time()?),
            &policy(),
        )?;
        let actual = lsm_on_1m(
            &restored,
            Some(&view),
            &bar,
            &ctx(bar.close_time()?),
            &policy(),
        )?;
        assert_same_track(&expected.0, &actual.0);
        assert_eq!(actual.1, expected.1);
        if minute == 2 {
            assert!(actual.0.progress.separated);
        }
        if minute == 3 {
            assert_eq!(
                rows_kinds(&actual.1),
                [(LsmRow::L16, LevelEventKind::Touch)]
            );
            assert_eq!(actual.0.state.retest_count, 1);
            assert_eq!(actual.0.state.episode_id.0, 2);
        }
        original = expected.0;
        restored = actual.0;
    }
    Ok(())
}

#[test]
fn pinned_geometry_bits_departure_progress_and_break_fail_continue_exactly() -> TestResult {
    let native = live_broken()?;
    let geom = EpisodeGeom::try_from(EpisodeGeomFields {
        a_f64: 100.000_000_000_012_3,
        ..frozen_geom()?.into_fields()
    })?;
    let pinned = create_pinned_track(&native, &geom);
    assert_eq!(pinned.progress.bound, None);
    let outside = m1(2, 0, Ohlc(10130, 10145, 10126, 10135))?;
    let (original, _) = lsm_pinned_step(
        &pinned,
        &geom,
        PinnedBar::Intrabar(&outside),
        &ctx(outside.close_time()?),
        &policy(),
    )?;
    assert_eq!(original.progress.departure.fine, 1);
    let snapshot = LevelTrackSnapshot::capture(&original);
    assert_eq!(
        snapshot
            .state
            .geom
            .as_ref()
            .ok_or("active geometry")?
            .a_bits,
        geom.a_f64.to_bits()
    );
    // Serialized integration is covered by runtime's full campaign/thesis wire roundtrip;
    // this pure crate keeps its existing dependency boundary.
    let restored = snapshot
        .clone()
        .restore_checked(outside.close_time()?, MAX_HISTORY)?;
    assert_eq!(
        restored
            .state
            .geom
            .ok_or("restored geometry")?
            .a_f64
            .to_bits(),
        geom.a_f64.to_bits()
    );
    assert_eq!(LevelTrackSnapshot::capture(&restored), snapshot);
    let fail = h1(2, Ohlc(10060, 10070, 10030, 10040))?;
    let expected = lsm_pinned_step(
        &original,
        &geom,
        PinnedBar::Close(closed(&fail)),
        &ctx(fail.close_time()?),
        &policy(),
    )?;
    let actual = lsm_pinned_step(
        &restored,
        &geom,
        PinnedBar::Close(closed(&fail)),
        &ctx(fail.close_time()?),
        &policy(),
    )?;
    assert_same_track(&expected.0, &actual.0);
    assert_eq!(actual.1, expected.1);
    assert_eq!(
        rows_kinds(&actual.1),
        [(LsmRow::L14, LevelEventKind::BreakFail)]
    );
    assert_eq!(actual.0.state.fail_count, 1);
    let restored =
        LevelTrackSnapshot::capture(&actual.0).restore_checked(fail.close_time()?, MAX_HISTORY)?;
    let next = h1(3, Ohlc(10100, 10135, 10095, 10130))?;
    let expected = lsm_pinned_step(
        &expected.0,
        &geom,
        PinnedBar::Close(closed(&next)),
        &ctx(next.close_time()?),
        &policy(),
    )?;
    let actual = lsm_pinned_step(
        &restored,
        &geom,
        PinnedBar::Close(closed(&next)),
        &ctx(next.close_time()?),
        &policy(),
    )?;
    assert_same_track(&expected.0, &actual.0);
    assert_eq!(actual.1, expected.1);
    assert_eq!(
        rows_kinds(&actual.1),
        [(LsmRow::L05, LevelEventKind::CloseBreak)]
    );
    Ok(())
}

#[test]
fn a_gap_newer_than_the_finalized_cursor_remains_unapplied_after_restore() -> TestResult {
    let view = zone_entry(RelativePosition::Below)?;
    let initial = create_level_track(&view, &h1(0, Ohlc(9900, 9900, 9900, 9900))?)?;
    let bar = h1(1, Ohlc(9900, 9910, 9890, 9900))?;
    let (gapped, events) = lsm_on_stf_close(
        &initial,
        Some(&view),
        StfClose::Gapped {
            bar_ref: bar.bar_ref()?,
        },
        &ctx(hour(2)),
        &policy(),
    )?;
    assert_eq!(
        rows_kinds(&events),
        [(LsmRow::L20, LevelEventKind::CapabilityGap)]
    );
    assert_eq!(gapped.progress.last_stf_close, Some(hour(1)));
    assert_eq!(gapped.progress.gap_reported, Some(hour(2)));
    let restored = LevelTrackSnapshot::capture(&gapped).restore_checked(hour(2), MAX_HISTORY)?;
    let expected = lsm_on_stf_close(&gapped, Some(&view), closed(&bar), &ctx(hour(2)), &policy())?;
    let actual = lsm_on_stf_close(
        &restored,
        Some(&view),
        closed(&bar),
        &ctx(hour(2)),
        &policy(),
    )?;
    assert_same_track(&expected.0, &actual.0);
    assert_eq!(actual.1, expected.1);
    assert_eq!(actual.0.progress.last_stf_close, Some(hour(2)));
    let later = h1(2, Ohlc(9900, 9910, 9890, 9900))?;
    let (later, _) = lsm_on_stf_close(
        &actual.0,
        Some(&view),
        closed(&later),
        &ctx(hour(3)),
        &policy(),
    )?;
    let restored = LevelTrackSnapshot::capture(&later).restore_checked(hour(3), MAX_HISTORY)?;
    assert_same_track(&later, &restored);
    assert_eq!(restored.progress.gap_reported, Some(hour(2)));
    Ok(())
}

#[test]
fn accepted_history_and_retained_identities_survive_and_malformed_inputs_fail() -> TestResult {
    let view = zone_entry(RelativePosition::Below)?;
    let accept = h1(2, BEYOND)?;
    let (accepted, events) = lsm_on_stf_close(
        &live_broken()?,
        Some(&view),
        closed(&accept),
        &ctx(hour(3)),
        &policy(),
    )?;
    assert_eq!(
        rows_kinds(&events),
        [
            (LsmRow::L10, LevelEventKind::Accept),
            (LsmRow::L10, LevelEventKind::RoleFlip)
        ]
    );
    assert_eq!(accepted.state.phase, LsmPhase::Idle);
    assert_eq!(accepted.state.episode_id.0, 1);
    assert_eq!(
        accepted.state.break_id.ok_or("retained break identity")?.0,
        1
    );
    let source = LevelTrackSnapshot::capture(&accepted);
    let restored = source.clone().restore_checked(hour(3), MAX_HISTORY)?;
    assert_same_track(&accepted, &restored);
    assert!(matches!(
        source.clone().restore_checked(hour(3), 0),
        Err(LevelTrackSnapshotError::Capacity { .. })
    ));
    let mut wrong_tf = source.clone();
    wrong_tf.state.stf = crypto_domain::time::Tf::M1;
    assert!(wrong_tf.restore_checked(hour(3), MAX_HISTORY).is_err());
    let mut future = source.clone();
    future.progress.last_intrabar_close = Some(hour(4));
    assert!(future.restore_checked(hour(3), MAX_HISTORY).is_err());
    let mut reversed = source.clone();
    reversed.progress.last_intrabar_close = Some(hour(2));
    assert!(reversed.restore_checked(hour(3), MAX_HISTORY).is_err());
    let mut off_grid = source.clone();
    off_grid.progress.gap_reported = Some(Ts(hour(3).0 + 1));
    assert!(
        off_grid
            .restore_checked(Ts(hour(3).0 + 1), MAX_HISTORY)
            .is_err()
    );
    let mut unordered = source.clone();
    let first = unordered.state.role_history[0];
    unordered
        .state
        .role_history
        .push(crypto_domain::level::RoleChange {
            at: hour(2),
            from: first.to,
            to: first.from,
        });
    assert!(unordered.restore_checked(hour(3), MAX_HISTORY).is_err());
    let mut duplicate = source.clone();
    duplicate
        .state
        .role_history
        .push(duplicate.state.role_history[0]);
    assert!(duplicate.restore_checked(hour(3), MAX_HISTORY).is_err());
    let mut future_history = source.clone();
    future_history.state.role_history[0].at = hour(4);
    assert!(
        future_history
            .restore_checked(hour(3), MAX_HISTORY)
            .is_err()
    );
    let mut wrong_bound = source.clone();
    wrong_bound.progress.bound.as_mut().ok_or("live bound")?.lo = px(HI + 1);
    assert!(wrong_bound.restore_checked(hour(3), MAX_HISTORY).is_err());

    let active = LevelTrackSnapshot::capture(&live_broken()?);
    let mut missing = active.clone();
    missing.state.geom = None;
    assert!(missing.restore_checked(hour(2), MAX_HISTORY).is_err());
    let mut no_touch = active.clone();
    no_touch.state.touch_id = None;
    assert!(no_touch.restore_checked(hour(2), MAX_HISTORY).is_err());
    let mut no_break = active.clone();
    no_break.state.break_id = None;
    assert!(no_break.restore_checked(hour(2), MAX_HISTORY).is_err());
    let mut invalid_geometry = active.clone();
    invalid_geometry.state.geom.as_mut().ok_or("geometry")?.eps = Px(0);
    assert!(
        invalid_geometry
            .restore_checked(hour(2), MAX_HISTORY)
            .is_err()
    );
    let mut invalid_stat = active;
    invalid_stat.state.geom.as_mut().ok_or("geometry")?.a_bits = f64::NAN.to_bits();
    assert!(invalid_stat.restore_checked(hour(2), MAX_HISTORY).is_err());
    Ok(())
}
