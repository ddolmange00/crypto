#![allow(clippy::unwrap_used)]

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{Dur, Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_runtime::kernel::feed::{
    TriggerFeedStatusSnapshot, TriggerSeries, TriggerSeriesSnapshot,
};

fn minute(index: i64) -> Bar {
    Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            origin: SeriesOrigin::Native,
        },
        tf: Tf::M1,
        open_time: Ts(index * Dur::MINUTE.0),
        open: Px(100),
        high: Px(110),
        low: Px(90),
        close: Px(105),
        volume: Vol(10),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })
    .unwrap()
}

fn restore(snapshot: TriggerSeriesSnapshot) -> TriggerSeries {
    let at = snapshot.captured_at;
    TriggerSeries::restore_snapshot_checked(snapshot, Venue::BinanceUm, Symbol::BTC, at, 10_000)
        .unwrap()
}

#[test]
fn checkpoint_preserves_open_aggregation_gap_and_recovery() {
    let mut original = TriggerSeries::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    for index in 0..17 {
        original.apply_minute(&minute(index)).unwrap();
    }
    let at = Ts(18 * Dur::MINUTE.0);
    let snapshot = original.capture_snapshot_checked(at).unwrap();
    let wire = serde_json::to_vec(&snapshot).unwrap();
    let mut restored = restore(serde_json::from_slice(&wire).unwrap());
    assert_eq!(snapshot, restored.capture_snapshot_checked(at).unwrap());
    // Missing minute 17 gaps the unfinished 5m/15m intervals; later complete intervals recover.
    for index in 18..46 {
        original.apply_minute(&minute(index)).unwrap();
        restored.apply_minute(&minute(index)).unwrap();
        let at = Ts((index + 1) * Dur::MINUTE.0);
        assert_eq!(
            original.capture_snapshot_checked(at).unwrap(),
            restored.capture_snapshot_checked(at).unwrap()
        );
        if index == 19 {
            assert_eq!(
                restored.capture_snapshot_checked(at).unwrap().m5.status,
                TriggerFeedStatusSnapshot::Missing
            );
        }
    }
    assert_eq!(
        restored.m15.bars.last().unwrap().bar.open_time,
        Ts(30 * Dur::MINUTE.0)
    );
}

#[test]
fn rejects_wrong_owner_future_discontinuity_status_and_bound() {
    let mut feed = TriggerSeries::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    for index in 0..16 {
        feed.apply_minute(&minute(index)).unwrap();
    }
    let at = Ts(16 * Dur::MINUTE.0);
    let snapshot = feed.capture_snapshot_checked(at).unwrap();
    assert!(
        TriggerSeries::restore_snapshot_checked(
            snapshot.clone(),
            Venue::BinanceUm,
            Symbol::ETH,
            at,
            10_000
        )
        .is_err()
    );
    assert!(
        TriggerSeries::restore_snapshot_checked(
            snapshot.clone(),
            Venue::BinanceUm,
            Symbol::BTC,
            at,
            1
        )
        .is_err()
    );
    assert!(
        feed.capture_snapshot_checked(Ts(at.0 - Dur::MINUTE.0))
            .is_err()
    );
    let mut broken = snapshot.clone();
    broken.m1.bars.remove(3);
    assert!(
        TriggerSeries::restore_snapshot_checked(broken, Venue::BinanceUm, Symbol::BTC, at, 10_000)
            .is_err()
    );
    let mut broken = snapshot.clone();
    broken.m5.status = TriggerFeedStatusSnapshot::Missing;
    assert!(
        TriggerSeries::restore_snapshot_checked(broken, Venue::BinanceUm, Symbol::BTC, at, 10_000)
            .is_err()
    );
    let mut broken = snapshot;
    broken.m15.bars[0].available_at = Ts(at.0 + 1);
    assert!(
        TriggerSeries::restore_snapshot_checked(broken, Venue::BinanceUm, Symbol::BTC, at, 10_000)
            .is_err()
    );
}
