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

#[test]
fn legacy_feed_and_cost_owners_migrate_without_changing_closed_bars() {
    use crypto_data::bars::BarAggregator;
    use crypto_domain::snapshot::SnapshotLimits;
    use crypto_runtime::replay::inputs::FiveMinuteBars;

    let mut full = BarAggregator::new(minute(0).series_id).unwrap();
    let mut feed = TriggerSeries::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    let mut costs = FiveMinuteBars::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    for i in (0..58).filter(|i| *i != 17) {
        let bar = minute(i);
        full.apply_minute(bar.clone()).unwrap();
        full.materialize_through(bar.close_time().unwrap()).unwrap();
        full.apply_retention().unwrap();
        feed.apply_minute(&bar).unwrap();
        costs.apply_minute(&bar).unwrap();
    }
    // Native legacy aggregator and native emitted feeds at the same cut; no fabricated values.
    let at = Ts(58 * Dur::MINUTE.0);
    let mut saved_feed = feed.capture_snapshot_checked(at).unwrap();
    saved_feed.aggregator = full.capture_snapshot();
    let mut saved_costs = costs.capture_snapshot_checked(at).unwrap();
    saved_costs.aggregator = full.capture_snapshot();
    let mut restored_feed = restore(saved_feed.clone());
    let mut restored_costs = FiveMinuteBars::restore_snapshot_checked(
        saved_costs.clone(),
        Venue::BinanceUm,
        Symbol::BTC,
        at,
        SnapshotLimits {
            max_entries: 10_000,
            max_string_bytes: 10_000,
        },
    )
    .unwrap();
    assert_eq!(
        restored_feed.capture_snapshot_checked(at).unwrap(),
        saved_feed
    );
    assert_eq!(
        restored_costs.capture_snapshot_checked(at).unwrap(),
        saved_costs
    );
    for i in 58..123 {
        let bar = minute(i);
        feed.apply_minute(&bar).unwrap();
        restored_feed.apply_minute(&bar).unwrap();
        costs.apply_minute(&bar).unwrap();
        restored_costs.apply_minute(&bar).unwrap();
        let at = bar.close_time().unwrap();
        assert_eq!(
            feed.capture_snapshot_checked(at).unwrap(),
            restored_feed.capture_snapshot_checked(at).unwrap()
        );
        assert_eq!(
            costs.capture_snapshot_checked(at).unwrap(),
            restored_costs.capture_snapshot_checked(at).unwrap()
        );
    }
}

fn checkpoint_retained_inputs(
    root: &std::path::Path,
    feed: &TriggerSeries,
    costs: &crypto_runtime::replay::inputs::FiveMinuteBars,
    at: Ts,
) -> (
    TriggerSeries,
    crypto_runtime::replay::inputs::FiveMinuteBars,
    u64,
    u64,
) {
    use crypto_domain::snapshot::SnapshotLimits;
    use crypto_runtime::replay::inputs::{FiveMinuteBars, FiveMinuteBarsSnapshot};
    use crypto_store::checkpoint::{
        CheckpointEncodingObservation, CheckpointLimits, read_checkpoint, write_checkpoint_observed,
    };
    let limits = CheckpointLimits {
        max_file_bytes: 32 << 20,
        max_frame_bytes: 4 << 20,
        max_frame_uncompressed_bytes: 4 << 20,
        max_tokens: 8_000_000,
        max_text_bytes: 32 << 20,
        max_scalar_bytes: 65_536,
        max_depth: 128,
        frame_rows: 4096,
        frame_text_bytes: 65_536,
    };
    let snapshots = (
        feed.capture_snapshot_checked(at).unwrap(),
        costs.capture_snapshot_checked(at).unwrap(),
    );
    let mut observation = CheckpointEncodingObservation::default();
    let file = write_checkpoint_observed(root, "cp", &snapshots, limits, &mut observation).unwrap();
    let restored: (TriggerSeriesSnapshot, FiveMinuteBarsSnapshot) =
        read_checkpoint(root, &file, limits).unwrap();
    assert_eq!(snapshots, restored);
    let owner_limits = SnapshotLimits {
        max_entries: 100_000,
        max_string_bytes: 32 << 20,
    };
    let next_feed = TriggerSeries::restore_snapshot_checked(
        restored.0,
        Venue::BinanceUm,
        Symbol::BTC,
        at,
        owner_limits.max_entries,
    )
    .unwrap();
    let next_costs = FiveMinuteBars::restore_snapshot_checked(
        restored.1,
        Venue::BinanceUm,
        Symbol::BTC,
        at,
        owner_limits,
    )
    .unwrap();
    assert!(observation.serialization_completed && observation.artifact_published);
    (
        next_feed,
        next_costs,
        observation.accepted.variable_bytes,
        file.bytes,
    )
}

#[test]
fn input_working_set_crosses_two_retention_cycles_with_physical_recovery() {
    use crypto_runtime::replay::inputs::FiveMinuteBars;
    let root = tempfile::tempdir().unwrap();
    let mut feed = TriggerSeries::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    let mut costs = FiveMinuteBars::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    let active_minutes = usize::try_from(TriggerSeries::RETENTION.0 / Dur::MINUTE.0).unwrap();
    let mut maximum = [0; 3];
    let mut text_bound = None;
    let mut after_boundary = Vec::new();
    for i in 0..19 * 1440 {
        let bar = minute(i);
        feed.apply_minute(&bar).unwrap();
        costs.apply_minute(&bar).unwrap();
        for (slot, (series, scale)) in [&feed.m1, &feed.m5, &feed.m15]
            .into_iter()
            .zip([1, 5, 15])
            .enumerate()
        {
            maximum[slot] = maximum[slot].max(series.bars.len());
            assert!(series.bars.len() < 2 * active_minutes / scale);
        }
        let day = (i + 1) / 1440;
        if (i + 1) % 1440 != 0 || ![6, 11, 12, 13, 19].contains(&day) {
            continue;
        }
        let at = bar.close_time().unwrap();
        let from = at.checked_sub(TriggerSeries::RETENTION).unwrap();
        for (series, scale) in [&feed.m1, &feed.m5, &feed.m15].into_iter().zip([1, 5, 15]) {
            assert_eq!(series.read_from(from).len(), active_minutes / scale);
        }
        let saved = feed.capture_snapshot_checked(at).unwrap();
        assert_eq!(saved.aggregator.minutes.len(), 0);
        assert_eq!(saved.aggregator.sealed.len(), 1);
        let cost = costs.capture_snapshot_checked(at).unwrap();
        assert_eq!(cost.aggregator.minutes.len(), 0);
        assert_eq!(cost.bars.len(), 64);
        let (next_feed, next_costs, text, bytes) =
            checkpoint_retained_inputs(root.path(), &feed, &costs, at);
        // Every physical feed has less than twice the active window, plus fixed owner metadata.
        // TF grids make their lazy trim instants differ; equal calendar days need not be equal bytes.
        let bound = *text_bound.get_or_insert(2 * text);
        assert!(text <= bound);
        eprintln!(
            "intraday input day={day} m1={} m5={} m15={} variable_bytes={text} physical_bytes={bytes}",
            saved.m1.bars.len(),
            saved.m5.bars.len(),
            saved.m15.bars.len()
        );
        if day == 13 || day == 19 {
            after_boundary.push((saved.m1.bars.len(), text));
        }
        feed = next_feed;
        costs = next_costs;
    }
    // M1 has the same phase six days later. M5/M15 are independently bounded above; their
    // trim phase can move by a few bars without accumulating an unbounded prefix.
    assert_eq!(after_boundary.len(), 2);
    assert_eq!(after_boundary[0].0, after_boundary[1].0);
    eprintln!(
        "intraday input 19-day max_m1_m5_m15={maximum:?}; source aggregators have no complete-period prefix"
    );
}
