//! Isolated capture rollup continuations through JSON; no IO or public transport.
#![cfg(feature = "live")]
use crypto_domain::{
    num::{Dur, Px, Qty, Ts, Vol},
    shadow::MarkSource,
    snapshot::SnapshotLimits,
    symbol::Symbol,
};
use crypto_runtime::live::{
    normalize::{AggTrade, KlineBar, MarkKline},
    rollup::{BarDeduper, MarkRowSelector, TradeMinuteBuilder},
};
use crypto_store::lake::MarkRow;
type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
const START: i64 = 1_706_745_600_000_000;
fn at(min: i64) -> Ts {
    Ts(START + min * 60_000_000)
}
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 32,
        max_string_bytes: 1024,
    }
}
fn bar(min: i64) -> KlineBar {
    KlineBar {
        open_time: at(min),
        open: Px(100),
        high: Px(110),
        low: Px(90),
        close: Px(105),
        volume: Vol(100),
        quote_volume: Vol(10000),
        trade_count: 2,
        taker_buy_volume: Vol(50),
        taker_buy_quote_volume: Vol(5000),
        closed: true,
    }
}
#[test]
fn bar_dedup_cursor_survives_json_and_refuses_bad_keys_or_future() -> Fallible<()> {
    let mut native = BarDeduper::default();
    assert!(native.build_bar_row(Symbol::BTC, &bar(0), at(1))?.is_some());
    let dto = native.capture_snapshot();
    assert_eq!(dto.budget_usage()?.max_entries, 1);
    let mut restored = BarDeduper::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&dto)?)?,
        at(1),
        limits(),
    )?;
    for min in [0, 1, 1, 2] {
        assert_eq!(
            native.build_bar_row(Symbol::BTC, &bar(min), at(min + 1))?,
            restored.build_bar_row(Symbol::BTC, &bar(min), at(min + 1))?
        );
    }
    assert_eq!(native.capture_snapshot(), restored.capture_snapshot());
    let mut bad = dto.clone();
    bad.last_open.push(bad.last_open[0]);
    assert!(BarDeduper::restore_snapshot_checked(bad, at(1), limits()).is_err());
    assert!(BarDeduper::restore_snapshot_checked(dto, at(0), limits()).is_err());
    Ok(())
}
fn sampled(min: i64, source: MarkSource, price: i64) -> MarkRow {
    MarkRow {
        open_time_us: at(min).0,
        revision: 0,
        available_at_us: at(min + 1).0,
        open_e8: price,
        high_e8: price + 1,
        low_e8: price - 1,
        close_e8: price,
        mark_source: source,
    }
}
#[test]
fn selector_preserves_ws_priority_official_replacement_and_lazy_release() -> Fallible<()> {
    let mut native = MarkRowSelector::new(Dur::MINUTE);
    native.record_sampled(sampled(0, MarkSource::MarkSampled, 100));
    native.record_sampled(sampled(0, MarkSource::MarkWs, 101));
    native.record_sampled(sampled(0, MarkSource::MarkSampled, 102));
    native.record_sampled(sampled(1, MarkSource::MarkSampled, 103));
    let dto = native.capture_snapshot();
    assert_eq!(dto.pending[0].source, MarkSource::MarkWs);
    assert_eq!(dto.budget_usage()?.max_entries, 2);
    // Pending past its deadline is valid until release_due is actually called.
    let mut restored = MarkRowSelector::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&dto)?)?,
        at(3),
        Dur::MINUTE,
        limits(),
    )?;
    let official = MarkKline {
        open_time: at(1),
        open: Px(104),
        high: Px(105),
        low: Px(103),
        close: Px(104),
    };
    assert_eq!(
        native.record_official(&official, at(2))?,
        restored.record_official(&official, at(2))?
    );
    native.record_sampled(sampled(2, MarkSource::MarkSampled, 105));
    restored.record_sampled(sampled(2, MarkSource::MarkSampled, 105));
    assert_eq!(native.release_due(at(4))?, restored.release_due(at(4))?);
    assert_eq!(native.capture_snapshot(), restored.capture_snapshot());
    let mut bad = dto.clone();
    bad.pending.push(bad.pending[0].clone());
    assert!(MarkRowSelector::restore_snapshot_checked(bad, at(3), Dur::MINUTE, limits()).is_err());
    let mut bad = dto.clone();
    bad.pending[0].low = Px(0);
    assert!(MarkRowSelector::restore_snapshot_checked(bad, at(3), Dur::MINUTE, limits()).is_err());
    assert!(MarkRowSelector::restore_snapshot_checked(dto, at(3), Dur(1), limits()).is_err());
    Ok(())
}
fn trade(id: u64, min: i64, sell: bool) -> AggTrade {
    AggTrade {
        id,
        px: Px(100),
        qty: Qty(10),
        trade_time: Ts(at(min).0 + 1_000_000),
        buyer_is_maker: sell,
    }
}
#[test]
fn trades_preserve_late_consumed_ids_partial_reset_and_gap_continuation() -> Fallible<()> {
    let mut native = TradeMinuteBuilder::new(Symbol::BTC);
    for (id, min, sell) in [(1, 0, false), (2, 1, true), (3, 1, false), (4, 0, true)] {
        native.record_trade(&trade(id, min, sell), at(min + 1))?;
    }
    let dto = native.capture_snapshot();
    assert_eq!(dto.last_id, Some(4));
    assert_eq!(dto.open.as_ref().ok_or("open missing")?.last_id, 3);
    let mut restored = TradeMinuteBuilder::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&dto)?)?,
        at(2),
        Symbol::BTC,
        limits(),
    )?;
    for (id, min, sell) in [(4, 1, false), (5, 1, true), (6, 2, false)] {
        assert_eq!(
            native.record_trade(&trade(id, min, sell), at(min + 1))?,
            restored.record_trade(&trade(id, min, sell), at(min + 1))?
        );
    }
    assert!(native.record_trade(&trade(8, 2, false), at(3)).is_err());
    assert!(restored.record_trade(&trade(8, 2, false), at(3)).is_err());
    native.reset_after_gap();
    restored.reset_after_gap();
    let reset = native.capture_snapshot();
    assert!(reset.first_is_partial && reset.last_emitted.is_some());
    restored = TradeMinuteBuilder::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&reset)?)?,
        at(3),
        Symbol::BTC,
        limits(),
    )?;
    for (id, min, sell) in [(8, 3, false), (9, 4, true), (10, 4, false)] {
        assert_eq!(
            native.record_trade(&trade(id, min, sell), at(min + 1))?,
            restored.record_trade(&trade(id, min, sell), at(min + 1))?
        );
    }
    assert_eq!(
        native.close_due(at(6), Dur(0))?,
        restored.close_due(at(6), Dur(0))?
    );
    assert_eq!(native.capture_snapshot(), restored.capture_snapshot());
    let mut bad = dto.clone();
    bad.open.as_mut().ok_or("open missing")?.cvd = Vol(999);
    assert!(
        TradeMinuteBuilder::restore_snapshot_checked(bad, at(2), Symbol::BTC, limits()).is_err()
    );
    let mut bad = dto.clone();
    bad.last_id = Some(2);
    assert!(
        TradeMinuteBuilder::restore_snapshot_checked(bad, at(2), Symbol::BTC, limits()).is_err()
    );
    assert!(
        TradeMinuteBuilder::restore_snapshot_checked(dto.clone(), at(2), Symbol::ETH, limits())
            .is_err()
    );
    assert!(
        TradeMinuteBuilder::restore_snapshot_checked(
            dto,
            at(2),
            Symbol::BTC,
            SnapshotLimits {
                max_entries: 0,
                ..limits()
            }
        )
        .is_err()
    );
    Ok(())
}
