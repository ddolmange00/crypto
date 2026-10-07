#![allow(clippy::unwrap_used)]

mod kernel_fixture;
#[path = "../../crypto-scenario/tests/trigger_fixture/mod.rs"]
mod trigger_fixture;

use crypto_domain::ids::LevelTrackId;
use crypto_domain::level::{LevelEvent, LevelEventKind, LsmRow};
use crypto_domain::num::{Dur, Ts};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_runtime::replay::inputs::{
    FiveMinuteBars, FiveMinuteBarsSnapshot, SweepBook, SweepBookSnapshot,
};

const LIMITS: SnapshotLimits = SnapshotLimits {
    max_entries: 100_000,
    max_string_bytes: 10_000,
};

fn minute(index: i64) -> crypto_domain::bar::Bar {
    kernel_fixture::minute_bar(index * Dur::MINUTE.0, 100.0, 110.0, 90.0, 105.0).unwrap()
}

fn restore_five(saved: FiveMinuteBarsSnapshot) -> FiveMinuteBars {
    let at = saved.captured_at;
    let bytes = serde_json::to_vec(&saved).unwrap();
    FiveMinuteBars::restore_snapshot_checked(
        serde_json::from_slice(&bytes).unwrap(),
        Venue::BinanceUm,
        Symbol::BTC,
        at,
        LIMITS,
    )
    .unwrap()
}

fn touch(track: LevelTrackId) -> LevelEvent {
    let mut fields = trigger_fixture::level_event(LevelEventKind::LevelHeld, 0)
        .unwrap()
        .into_fields();
    fields.kind = LevelEventKind::Touch;
    fields.lsm_row = LsmRow::L02;
    fields.held_shape = None;
    fields.track_id = track;
    LevelEvent::try_from(fields).unwrap()
}

#[test]
fn five_minute_json_retains_partial_interval_gap_and_bounded_tail() {
    let mut original = FiveMinuteBars::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    for index in 0..17 {
        original.apply_minute(&minute(index)).unwrap();
    }
    let mut restored = restore_five(
        original
            .capture_snapshot_checked(Ts(17 * Dur::MINUTE.0))
            .unwrap(),
    );
    // Skip 17, so the next 5m interval is gapped; later intervals fill and recover.
    for index in 18..341 {
        let bar = minute(index);
        original.apply_minute(&bar).unwrap();
        restored.apply_minute(&bar).unwrap();
        assert_eq!(original.read(), restored.read());
        if [19, 24, 339, 340].contains(&index) {
            let at = Ts((index + 1) * Dur::MINUTE.0);
            assert_eq!(
                original.capture_snapshot_checked(at).unwrap(),
                restored.capture_snapshot_checked(at).unwrap()
            );
            restored = restore_five(restored.capture_snapshot_checked(at).unwrap());
        }
    }
    assert_eq!(restored.read().len(), 64);
    assert!(
        restored
            .read()
            .iter()
            .all(|bar| bar.open_time != Ts(15 * Dur::MINUTE.0))
    );
}

#[test]
fn five_minute_rejects_scope_future_retention_and_bad_domain_bar() {
    let mut owner = FiveMinuteBars::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    for index in 0..7 {
        owner.apply_minute(&minute(index)).unwrap();
    }
    let at = Ts(7 * Dur::MINUTE.0);
    let saved = owner.capture_snapshot_checked(at).unwrap();
    let rejects = |s| {
        assert!(
            FiveMinuteBars::restore_snapshot_checked(s, Venue::BinanceUm, Symbol::BTC, at, LIMITS)
                .is_err()
        )
    };
    let mut s = saved.clone();
    s.aggregator.source.symbol = Symbol::ETH;
    rejects(s);
    let mut s = saved.clone();
    s.aggregator.boundary = Some(Ts(at.0 + Dur::MINUTE.0));
    rejects(s);
    let mut s = saved.clone();
    s.bars[0].high.0 = 1;
    rejects(s);
    let mut s = saved.clone();
    s.bars = vec![s.bars[0].clone(); 65];
    rejects(s);
    assert!(
        owner
            .capture_snapshot_checked(Ts(4 * Dur::MINUTE.0))
            .is_err()
    );
    assert!(
        FiveMinuteBars::restore_snapshot_checked(
            saved,
            Venue::BinanceUm,
            Symbol::BTC,
            at,
            SnapshotLimits {
                max_entries: 1,
                ..LIMITS
            }
        )
        .is_err()
    );
}

#[test]
fn five_minute_preserves_native_same_cut_revision_append_order() {
    let mut owner = FiveMinuteBars::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    for index in 0..5 {
        owner.apply_minute(&minute(index)).unwrap();
    }
    let mut fields = minute(4).into_fields();
    fields.bar_source_revision = 1;
    fields.close.0 += 1;
    let revised = crypto_domain::bar::Bar::try_from(fields).unwrap();
    owner.apply_minute(&revised).unwrap();
    assert_eq!(owner.read().len(), 2);
    assert_eq!(owner.read()[0].open_time, owner.read()[1].open_time);
    let saved = owner
        .capture_snapshot_checked(Ts(5 * Dur::MINUTE.0))
        .unwrap();
    let mut restored = restore_five(saved.clone());
    assert_eq!(
        saved,
        restored
            .capture_snapshot_checked(Ts(5 * Dur::MINUTE.0))
            .unwrap()
    );
    for index in 5..10 {
        owner.apply_minute(&minute(index)).unwrap();
        restored.apply_minute(&minute(index)).unwrap();
    }
    assert_eq!(owner.read(), restored.read());
}

#[test]
fn sweep_json_preserves_widen_touch_reset_and_per_timeframe_retention() {
    let mut original = SweepBook::default();
    original.record_touches(
        Tf::H1,
        &[touch(LevelTrackId(1)), touch(LevelTrackId(2))],
        &minute(0),
    );
    original.record_touches(Tf::H4, &[touch(LevelTrackId(1))], &minute(0));
    let bytes = serde_json::to_vec(&original.capture_snapshot()).unwrap();
    let mut restored = SweepBook::restore_snapshot_checked(
        serde_json::from_slice(&bytes).unwrap(),
        &[Tf::H1, Tf::H4],
        LIMITS,
    )
    .unwrap();
    let wide = kernel_fixture::minute_bar(Dur::MINUTE.0, 100.0, 120.0, 80.0, 105.0).unwrap();
    for owner in [&mut original, &mut restored] {
        owner.apply_minute(&wide);
    }
    assert_eq!(original.capture_snapshot(), restored.capture_snapshot());
    for owner in [&mut original, &mut restored] {
        owner.record_touches(Tf::H1, &[touch(LevelTrackId(1))], &minute(2));
        owner.retain_tracks(Tf::H1, &[LevelTrackId(1)]);
    }
    assert_eq!(original.capture_snapshot(), restored.capture_snapshot());
    assert_eq!(restored.read(Tf::H1).len(), 1);
    assert_eq!(restored.read(Tf::H4)[0].low, wide.low);
    assert_eq!(restored.read(Tf::H1)[0].low, minute(2).low);
    restored.apply_minute(&wide);
    original.apply_minute(&wide);
    assert_eq!(original.capture_snapshot(), restored.capture_snapshot());
}

#[test]
fn sweep_rejects_duplicate_order_geometry_scope_and_bounds() {
    let mut owner = SweepBook::default();
    owner.record_touches(
        Tf::H1,
        &[touch(LevelTrackId(1)), touch(LevelTrackId(2))],
        &minute(0),
    );
    let saved = owner.capture_snapshot();
    let rejects = |s: SweepBookSnapshot| {
        assert!(SweepBook::restore_snapshot_checked(s, &[Tf::H1, Tf::H4], LIMITS).is_err())
    };
    let mut s = saved.clone();
    s.sweeps.swap(0, 1);
    rejects(s);
    let mut s = saved.clone();
    s.sweeps[1] = s.sweeps[0];
    rejects(s);
    let mut s = saved.clone();
    s.sweeps[0].low.0 = 0;
    rejects(s);
    let mut s = saved.clone();
    s.sweeps[0].stf = Tf::D1;
    rejects(s);
    assert!(
        SweepBook::restore_snapshot_checked(
            saved,
            &[Tf::H1],
            SnapshotLimits {
                max_entries: 1,
                ..LIMITS
            }
        )
        .is_err()
    );
}
