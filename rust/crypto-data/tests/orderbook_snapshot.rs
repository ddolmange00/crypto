//! Pure exact depth reconstruction, including buffered overlap and failure states.
use crypto_data::orderbook::{
    BookPolicy, DepthSnapshot, DepthUpdate, OrderBook, OrderBookSnapshot,
};
use crypto_domain::capability::CapabilityState as S;
use crypto_domain::num::{Px, Qty, Ts};
use crypto_domain::snapshot::SnapshotLimits;
type Fallible<T = ()> = Result<T, Box<dyn std::error::Error>>;
fn policy() -> BookPolicy {
    BookPolicy {
        max_levels_per_side: 8,
        max_buffered_diffs: 4,
        max_buffered_levels: 24,
        publish_levels: 2,
    }
}
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100,
        max_string_bytes: 1000,
    }
}
fn snapshot() -> DepthSnapshot {
    DepthSnapshot {
        last_update_id: 100,
        source_time: Ts(900),
        transaction_time: Ts(850),
        received_at: Ts(2000),
        bids: vec![(Px(97), Qty(3)), (Px(99), Qty(1)), (Px(98), Qty(2))],
        asks: vec![(Px(103), Qty(3)), (Px(101), Qty(1)), (Px(102), Qty(2))],
    }
}
fn diff(first: u64, last: u64, previous: u64) -> DepthUpdate {
    DepthUpdate {
        first_update_id: first,
        final_update_id: last,
        prev_final_update_id: previous,
        source_time: Ts(1000),
        transaction_time: Ts(950),
        received_at: Ts(1100),
        bids: vec![],
        asks: vec![],
    }
}
fn restore(book: &OrderBook) -> Fallible<OrderBook> {
    let dto: OrderBookSnapshot =
        serde_json::from_slice(&serde_json::to_vec(&book.capture_snapshot())?)?;
    Ok(OrderBook::restore_snapshot_checked(
        dto,
        Ts(3000),
        policy(),
        limits(),
    )?)
}
fn equal(a: &OrderBook, b: &OrderBook) {
    assert_eq!(a.capture_snapshot(), b.capture_snapshot());
    assert_eq!(a.top(), b.top());
}

#[test]
fn buffered_overlap_json_restore_and_retransmission_preserve_native_book() -> Fallible {
    let mut native = OrderBook::new(policy())?;
    native.begin_epoch(1);
    native.apply_diff(1, diff(95, 99, 1));
    let mut overlap = diff(99, 101, 98);
    overlap.bids = vec![(Px(99), Qty(4))];
    native.apply_diff(1, overlap.clone());
    let mut successor = diff(102, 103, 101);
    successor.source_time = Ts(1200);
    successor.transaction_time = Ts(1150);
    successor.received_at = Ts(1300);
    successor.asks = vec![(Px(101), Qty(5))];
    native.apply_diff(1, successor.clone());
    let mut resumed = restore(&native)?;
    equal(&native, &resumed);
    assert_eq!(native.apply_snapshot(1, snapshot()), S::Ready);
    assert_eq!(resumed.apply_snapshot(1, snapshot()), S::Ready);
    equal(&native, &resumed);
    // Snapshot receipt can be later than the accepted overlap diff's receipt.
    assert_eq!(native.top().ok_or("coherent")?.received_at, Ts(2000));
    resumed = restore(&native)?;
    successor.received_at = Ts(2500);
    native.apply_diff(1, successor.clone());
    resumed.apply_diff(1, successor);
    equal(&native, &resumed);
    let mut next = diff(104, 105, 103);
    next.source_time = Ts(1400);
    next.transaction_time = Ts(1350);
    next.received_at = Ts(2600);
    next.bids = vec![(Px(99), Qty(0)), (Px(100), Qty(2))];
    assert_eq!(native.apply_diff(1, next.clone()), S::Ready);
    assert_eq!(resumed.apply_diff(1, next), S::Ready);
    equal(&native, &resumed);
    Ok(())
}

#[test]
fn recovering_unbridged_gap_and_insufficient_coverage_states_roundtrip() -> Fallible {
    let mut native = OrderBook::new(policy())?;
    native.begin_epoch(1);
    native.apply_snapshot(1, snapshot());
    let mut resumed = restore(&native)?;
    assert_eq!(native.state(), S::Recovering);
    native.apply_diff(1, diff(102, 103, 100));
    resumed.apply_diff(1, diff(102, 103, 100));
    assert_eq!(native.state(), S::Gapped);
    equal(&native, &resumed);
    resumed = restore(&native)?;
    native.apply_snapshot(1, snapshot());
    resumed.apply_snapshot(1, snapshot());
    let mut overlap = diff(99, 101, 98);
    overlap.bids = vec![(Px(97), Qty(0)), (Px(98), Qty(0)), (Px(96), Qty(20))];
    native.apply_diff(1, overlap.clone());
    resumed.apply_diff(1, overlap);
    assert_eq!(native.state(), S::Degraded);
    equal(&native, &resumed);
    equal(&native, &restore(&native)?);
    // Native accepts physical buffered order even when a later snapshot will expose a gap.
    native.apply_diff(1, diff(105, 106, 104));
    native.apply_diff(1, diff(99, 101, 98));
    resumed = restore(&native)?;
    native.apply_snapshot(1, snapshot());
    resumed.apply_snapshot(1, snapshot());
    equal(&native, &resumed);
    Ok(())
}

#[test]
fn malformed_book_geometry_continuity_buffer_and_limits_are_refused() -> Fallible {
    let mut native = OrderBook::new(policy())?;
    native.begin_epoch(1);
    native.apply_snapshot(1, snapshot());
    native.apply_diff(1, diff(99, 101, 98));
    let dto = native.capture_snapshot();
    let usage = dto.budget_usage()?;
    assert!(
        OrderBook::restore_snapshot_checked(
            dto.clone(),
            Ts(3000),
            policy(),
            SnapshotLimits {
                max_entries: usage.max_entries - 1,
                max_string_bytes: 1000
            }
        )
        .is_err()
    );
    assert!(
        OrderBook::restore_snapshot_checked(dto.clone(), Ts(1999), policy(), limits()).is_err()
    );
    let mut changed = policy();
    changed.publish_levels = 1;
    assert!(OrderBook::restore_snapshot_checked(dto.clone(), Ts(3000), changed, limits()).is_err());
    for case in 0..7 {
        let mut bad = dto.clone();
        match case {
            0 => bad.needs_snapshot = true,
            1 => bad.revision.as_mut().ok_or("revision")?.bids.reverse(),
            2 => {
                let r = bad.revision.as_mut().ok_or("revision")?;
                r.bids.push(r.bids[0]);
            }
            3 => bad.revision.as_mut().ok_or("revision")?.bid_floor = Px(100),
            4 => {
                bad.revision
                    .as_mut()
                    .ok_or("revision")?
                    .last
                    .as_mut()
                    .ok_or("last")?
                    .final_update_id = 102
            }
            5 => bad.revision.as_mut().ok_or("revision")?.bids[0].1 = Qty(0),
            _ => bad.buffered_levels = 1,
        }
        assert!(OrderBook::restore_snapshot_checked(bad, Ts(3000), policy(), limits()).is_err());
    }
    let mut buffered = OrderBook::new(policy())?;
    buffered.begin_epoch(1);
    buffered.apply_diff(1, diff(99, 101, 98));
    let mut bad = buffered.capture_snapshot();
    bad.pending.push(bad.pending[0].clone());
    assert!(OrderBook::restore_snapshot_checked(bad, Ts(3000), policy(), limits()).is_err());
    Ok(())
}
