#![allow(clippy::unwrap_used)]

mod kernel_fixture;

use crypto_domain::num::{Dur, Ts};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_runtime::dump::book::{BarBook, BarBookSnapshot, MAP_TFS};
use crypto_runtime::dump::{UnreadKind, UnreadSpan};

const LIMITS: SnapshotLimits = SnapshotLimits {
    max_entries: 100_000,
    max_string_bytes: 10_000,
};

fn minute(index: i64) -> crypto_domain::bar::Bar {
    kernel_fixture::minute_bar(index * Dur::MINUTE.0, 100.0, 110.0, 90.0, 105.0).unwrap()
}

fn restore(s: BarBookSnapshot) -> BarBook {
    let at = s.captured_at;
    let bytes = serde_json::to_vec(&s).unwrap();
    BarBook::restore_snapshot_checked(
        serde_json::from_slice(&bytes).unwrap(),
        Venue::BinanceUm,
        Symbol::BTC,
        at,
        LIMITS,
    )
    .unwrap()
}

fn compare(original: &BarBook, restored: &BarBook, at: Ts) {
    assert_eq!(
        original.capture_snapshot_checked(at).unwrap(),
        restored.capture_snapshot_checked(at).unwrap()
    );
    assert_eq!(
        original.latest_minute_close(),
        restored.latest_minute_close()
    );
    for tf in MAP_TFS {
        assert_eq!(
            original.read_closed(tf, Ts(0), at),
            restored.read_closed(tf, Ts(0), at)
        );
    }
    assert_eq!(
        original.find_unread(0, at.0, true),
        restored.find_unread(0, at.0, true)
    );
}

#[test]
fn json_restores_history_pending_minutes_gaps_and_unread_restart() {
    let mut original = BarBook::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    for index in 0..125 {
        original.apply_minute(minute(index)).unwrap();
    }
    original
        .materialize_through(Ts(120 * Dur::MINUTE.0))
        .unwrap();
    let at = Ts(125 * Dur::MINUTE.0);
    let mut restored = restore(original.capture_snapshot_checked(at).unwrap());
    compare(&original, &restored, at);
    // A real missing source minute causes a higher-timeframe gap.
    for index in 126..180 {
        original.apply_minute(minute(index)).unwrap();
        restored.apply_minute(minute(index)).unwrap();
    }
    let at = Ts(180 * Dur::MINUTE.0);
    assert_eq!(
        original.materialize_through(at).unwrap(),
        restored.materialize_through(at).unwrap()
    );
    compare(&original, &restored, at);
    assert_eq!(
        restored
            .read_closed(Tf::H1, Ts(120 * Dur::MINUTE.0), at)
            .unwrap()
            .len(),
        0
    );
    let span = UnreadSpan {
        t0_us: at.0,
        t1_us: 240 * Dur::MINUTE.0,
        kind: UnreadKind::Refused,
        reason: "fixture holdout refusal".into(),
    };
    original.record_unread(span.clone()).unwrap();
    restored.record_unread(span).unwrap();
    let at = Ts(240 * Dur::MINUTE.0);
    compare(&original, &restored, at);
    restored = restore(restored.capture_snapshot_checked(at).unwrap());
    for index in 240..305 {
        original.apply_minute(minute(index)).unwrap();
        restored.apply_minute(minute(index)).unwrap();
    }
    let at = Ts(305 * Dur::MINUTE.0);
    assert_eq!(
        original.materialize_through(at).unwrap(),
        restored.materialize_through(at).unwrap()
    );
    compare(&original, &restored, at);
    original.trim_before(Ts(60 * Dur::MINUTE.0));
    restored.trim_before(Ts(60 * Dur::MINUTE.0));
    compare(&original, &restored, at);
}

#[test]
fn refuses_wrong_identity_future_order_unread_and_resource_bounds() {
    let mut book = BarBook::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    for index in 0..125 {
        book.apply_minute(minute(index)).unwrap();
    }
    let at = Ts(125 * Dur::MINUTE.0);
    book.materialize_through(at).unwrap();
    let cut = book.capture_snapshot_checked(at).unwrap();
    let rejects = |s: BarBookSnapshot| {
        assert!(
            BarBook::restore_snapshot_checked(s, Venue::BinanceUm, Symbol::BTC, at, LIMITS)
                .is_err()
        )
    };
    let mut s = cut.clone();
    s.source.symbol = Symbol::ETH;
    rejects(s);
    let mut s = cut.clone();
    s.latest_minute_close = Some(Ts(at.0 + Dur::MINUTE.0));
    rejects(s);
    let mut s = cut.clone();
    s.series.swap(0, 1);
    rejects(s);
    let mut s = cut.clone();
    let bars = &mut s
        .series
        .iter_mut()
        .find(|series| series.tf == Tf::H1)
        .unwrap()
        .bars;
    bars.swap(0, 1);
    rejects(s);
    let mut s = cut.clone();
    s.series.last_mut().unwrap().bars[0].high.0 = 1;
    rejects(s);
    let mut s = cut.clone();
    s.unread
        .push(crypto_runtime::dump::book::UnreadSpanSnapshot {
            t0_us: Dur::MINUTE.0,
            t1_us: 0,
            kind: crypto_runtime::dump::book::UnreadKindSnapshot::NotCollected,
            reason: "corrupt span".into(),
        });
    rejects(s);
    assert!(
        BarBook::restore_snapshot_checked(
            cut.clone(),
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
    assert!(
        BarBook::restore_snapshot_checked(
            cut,
            Venue::BinanceUm,
            Symbol::BTC,
            at,
            SnapshotLimits {
                max_string_bytes: 1,
                ..LIMITS
            }
        )
        .is_err()
    );
}

/// D-50: a book that keeps 15m bars captures them as a sixth timeframe entry, restores them
/// (including the derived 15m start) and keeps tracking new 15m closes exactly like the original;
/// the five map entries are byte-identical to a book without 15m.
#[test]
fn m15_section_roundtrips_and_leaves_the_map_entries_byte_identical() {
    let mut plain = BarBook::new(Venue::BinanceUm, Symbol::BTC).unwrap();
    let mut original = BarBook::create_with_m15(Venue::BinanceUm, Symbol::BTC, Ts(0)).unwrap();
    for index in 0..125 {
        plain.apply_minute(minute(index)).unwrap();
        original.apply_minute(minute(index)).unwrap();
    }
    let boundary = Ts(120 * Dur::MINUTE.0);
    plain.materialize_through(boundary).unwrap();
    original.materialize_through(boundary).unwrap();
    let at = Ts(125 * Dur::MINUTE.0);
    let m15_bars = |book: &BarBook, at: Ts| book.read_closed(Tf::M15, Ts(0), at).unwrap().to_vec();
    assert_eq!(m15_bars(&original, at).len(), 8);
    assert!(plain.read_closed(Tf::M15, Ts(0), at).is_none());

    let plain_cut = plain.capture_snapshot_checked(at).unwrap();
    let cut = original.capture_snapshot_checked(at).unwrap();
    assert_eq!(plain_cut.series.len(), MAP_TFS.len());
    assert_eq!(cut.series.len(), MAP_TFS.len() + 1);
    assert_eq!(cut.series[MAP_TFS.len()].tf, Tf::M15);
    let mut without_m15 = cut.clone();
    without_m15.series.pop();
    assert_eq!(
        serde_json::to_vec(&without_m15).unwrap(),
        serde_json::to_vec(&plain_cut).unwrap(),
        "the five map entries are produced by the unchanged path"
    );

    let mut restored = restore(cut.clone());
    assert!(restored.is_tracking_m15());
    assert!(!restore(plain_cut).is_tracking_m15());
    compare(&original, &restored, at);
    assert_eq!(m15_bars(&original, at), m15_bars(&restored, at));
    // A missing minute (125) gaps the 15m interval [120, 135); later closes keep tracking.
    for index in 126..180 {
        original.apply_minute(minute(index)).unwrap();
        restored.apply_minute(minute(index)).unwrap();
    }
    let at = Ts(180 * Dur::MINUTE.0);
    assert_eq!(
        original.materialize_through(at).unwrap(),
        restored.materialize_through(at).unwrap()
    );
    compare(&original, &restored, at);
    assert_eq!(m15_bars(&original, at), m15_bars(&restored, at));
    assert_eq!(m15_bars(&restored, at).len(), 11);

    // A sixth entry that is not 15m, or a seventh entry, is refused.
    let rejects = |s: BarBookSnapshot| {
        assert!(
            BarBook::restore_snapshot_checked(
                s,
                Venue::BinanceUm,
                Symbol::BTC,
                Ts(125 * Dur::MINUTE.0),
                LIMITS
            )
            .is_err()
        )
    };
    let mut s = cut.clone();
    s.series[MAP_TFS.len()].tf = Tf::H1;
    rejects(s);
    let mut s = cut.clone();
    let extra = s.series[MAP_TFS.len()].clone();
    s.series.push(extra);
    rejects(s);
}
