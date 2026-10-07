//! Pure Binance USD-M depth reconciliation contracts; no network or operational store.
use crypto_data::orderbook::{BookError, BookPolicy, DepthSnapshot, DepthUpdate, OrderBook};
use crypto_domain::capability::CapabilityState;
use crypto_domain::num::{E8, Px, Qty, Ts};

const EPOCH: u64 = 1;

fn policy() -> BookPolicy {
    BookPolicy {
        max_levels_per_side: 8,
        max_buffered_diffs: 4,
        max_buffered_levels: 24,
        publish_levels: 2,
    }
}

fn levels(rows: &[(i64, i64)]) -> Vec<(Px, Qty)> {
    rows.iter()
        .map(|&(price, quantity)| (Px(price * E8), Qty(quantity * E8)))
        .collect()
}

fn snapshot() -> DepthSnapshot {
    DepthSnapshot {
        last_update_id: 100,
        source_time: Ts(900),
        transaction_time: Ts(850),
        received_at: Ts(2_000),
        // Unsorted wire levels must become descending bids / ascending asks.
        bids: levels(&[(97, 3), (99, 1), (98, 2)]),
        asks: levels(&[(103, 3), (101, 1), (102, 2)]),
    }
}

fn update(first: u64, last: u64, previous: u64) -> DepthUpdate {
    DepthUpdate {
        first_update_id: first,
        final_update_id: last,
        prev_final_update_id: previous,
        source_time: Ts(1_000),
        transaction_time: Ts(950),
        received_at: Ts(1_100),
        bids: Vec::new(),
        asks: Vec::new(),
    }
}

fn create_book(policy: BookPolicy) -> Result<OrderBook, BookError> {
    let mut book = OrderBook::new(policy)?;
    assert!(book.begin_epoch(EPOCH));
    Ok(book)
}

fn create_ready_book(policy: BookPolicy) -> Result<OrderBook, BookError> {
    let mut book = create_book(policy)?;
    assert_eq!(
        book.apply_snapshot(EPOCH, snapshot()),
        CapabilityState::Recovering
    );
    // The first overlap does not require pu == snapshot.last_update_id.
    assert_eq!(
        book.apply_diff(EPOCH, update(99, 101, 98)),
        CapabilityState::Ready
    );
    Ok(book)
}

fn assert_unavailable(book: &OrderBook) {
    assert_ne!(book.state(), CapabilityState::Ready);
    assert!(book.needs_snapshot());
    assert!(book.top().is_none());
}

#[test]
fn buffered_overlap_and_successor_publish_coherent_book_at_snapshot_receipt()
-> Result<(), BookError> {
    let mut book = create_book(policy())?;
    // Entirely old events are discarded, even with an irrelevant pu.
    book.apply_diff(EPOCH, update(95, 99, 1));
    let mut overlap = update(99, 101, 98);
    overlap.bids = levels(&[(99, 4)]);
    assert_eq!(book.apply_diff(EPOCH, overlap), CapabilityState::Recovering);
    let mut successor = update(102, 103, 101);
    successor.source_time = Ts(1_200);
    successor.transaction_time = Ts(1_150);
    successor.received_at = Ts(1_300);
    successor.asks = levels(&[(101, 5)]);
    assert_eq!(
        book.apply_diff(EPOCH, successor),
        CapabilityState::Recovering
    );
    assert!(book.top().is_none());

    assert_eq!(
        book.apply_snapshot(EPOCH, snapshot()),
        CapabilityState::Ready
    );
    assert!(!book.needs_snapshot());
    let top = book.top().expect("reconciled top");
    assert_eq!(top.epoch, EPOCH);
    assert_eq!(top.update_id, 103);
    assert_eq!(top.source_time, Ts(1_200));
    assert_eq!(top.transaction_time, Ts(1_150));
    // No buffered event may become available before its later REST snapshot.
    assert_eq!(top.received_at, Ts(2_000));
    assert_eq!(top.bids, levels(&[(99, 4), (98, 2)]));
    assert_eq!(top.asks, levels(&[(101, 5), (102, 2)]));
    Ok(())
}

#[test]
fn snapshot_alone_cannot_assert_ready_and_overlap_includes_both_endpoints() -> Result<(), BookError>
{
    for (first, last) in [(100, 100), (99, 100), (100, 101)] {
        let mut book = create_book(policy())?;
        assert_eq!(
            book.apply_snapshot(EPOCH, snapshot()),
            CapabilityState::Recovering
        );
        assert!(book.top().is_none());
        assert_eq!(
            book.apply_diff(EPOCH, update(first, last, 7)),
            CapabilityState::Ready
        );
        assert_eq!(book.top().expect("inclusive overlap").update_id, last);
    }
    Ok(())
}

#[test]
fn first_event_after_snapshot_must_overlap_not_start_at_last_id_plus_one() -> Result<(), BookError>
{
    let mut book = create_book(policy())?;
    book.apply_snapshot(EPOCH, snapshot());
    book.apply_diff(EPOCH, update(101, 102, 100));
    assert_unavailable(&book);
    Ok(())
}

#[test]
fn updates_replace_absolute_quantity_and_zero_removes_known_or_unknown_level()
-> Result<(), BookError> {
    let mut book = create_ready_book(policy())?;
    let mut diff = update(102, 102, 101);
    diff.bids = levels(&[(99, 4), (97, 0), (96, 0)]);
    diff.asks = levels(&[(101, 5), (103, 0), (104, 0)]);
    assert_eq!(book.apply_diff(EPOCH, diff), CapabilityState::Ready);
    let top = book.top().expect("absolute sizes with zero deletion");
    assert_eq!(top.bids, levels(&[(99, 4), (98, 2)]));
    assert_eq!(top.asks, levels(&[(101, 5), (102, 2)]));
    Ok(())
}

#[test]
fn new_best_prices_reorder_both_sides_and_keep_exact_fixed_point_values() -> Result<(), BookError> {
    let mut book = create_ready_book(policy())?;
    let mut diff = update(102, 102, 101);
    let new_bid = Px(99 * E8 + E8 / 2);
    let new_ask = Px(101 * E8 - E8 / 2);
    diff.bids = vec![(new_bid, Qty(E8 / 4))];
    diff.asks = vec![(new_ask, Qty(E8 / 8))];
    assert_eq!(book.apply_diff(EPOCH, diff), CapabilityState::Ready);
    let top = book.top().expect("sorted exact-price top");
    assert_eq!(
        top.bids,
        vec![(new_bid, Qty(E8 / 4)), (Px(99 * E8), Qty(E8))]
    );
    assert_eq!(
        top.asks,
        vec![(new_ask, Qty(E8 / 8)), (Px(101 * E8), Qty(E8))]
    );
    Ok(())
}

#[test]
fn continuity_uses_previous_final_id_and_gap_removes_previously_ready_output()
-> Result<(), BookError> {
    let mut book = create_ready_book(policy())?;
    // U overlaps prior u, but pu proves a missing event: U alone cannot pass.
    book.apply_diff(EPOCH, update(101, 103, 102));
    assert_unavailable(&book);
    Ok(())
}

#[test]
fn buffered_gap_cannot_publish_partially_reconciled_snapshot() -> Result<(), BookError> {
    let mut book = create_book(policy())?;
    book.apply_diff(EPOCH, update(99, 101, 98));
    book.apply_diff(EPOCH, update(103, 104, 102));
    book.apply_snapshot(EPOCH, snapshot());
    assert_unavailable(&book);
    Ok(())
}

#[test]
fn duplicate_or_old_event_never_refreshes_receipt_or_mutates_levels() -> Result<(), BookError> {
    let mut book = create_ready_book(policy())?;
    let before = book.top().expect("ready before duplicate");
    let mut duplicate = update(99, 101, 98);
    duplicate.received_at = Ts(9_000);
    assert_eq!(book.apply_diff(EPOCH, duplicate), CapabilityState::Ready);
    let mut old = update(95, 100, 94);
    old.received_at = Ts(10_000);
    old.asks = levels(&[(101, 88)]);
    assert_eq!(book.apply_diff(EPOCH, old), CapabilityState::Ready);
    let after = book.top().expect("ready after ignored events");
    assert_eq!(after.update_id, before.update_id);
    assert_eq!(after.received_at, before.received_at);
    assert_eq!(after.source_time, before.source_time);
    assert_eq!(after.transaction_time, before.transaction_time);
    assert_eq!(after.bids, before.bids);
    assert_eq!(after.asks, before.asks);
    Ok(())
}

#[test]
fn conflicting_duplicate_invalidates_an_existing_book() -> Result<(), BookError> {
    let mut book = create_ready_book(policy())?;
    let mut conflicting = update(99, 101, 98);
    conflicting.received_at = Ts(9_000);
    conflicting.bids = levels(&[(99, 77)]);
    assert_eq!(
        book.apply_diff(EPOCH, conflicting),
        CapabilityState::Conflicted
    );
    assert_unavailable(&book);
    Ok(())
}

#[test]
fn later_accepted_diff_advances_receipt_beyond_snapshot_availability() -> Result<(), BookError> {
    let mut book = create_ready_book(policy())?;
    let mut diff = update(102, 102, 101);
    diff.source_time = Ts(2_100);
    diff.transaction_time = Ts(2_050);
    diff.received_at = Ts(2_200);
    assert_eq!(book.apply_diff(EPOCH, diff), CapabilityState::Ready);
    let top = book.top().expect("ready later event");
    assert_eq!(top.received_at, Ts(2_200));
    assert_eq!(top.source_time, Ts(2_100));
    assert_eq!(top.transaction_time, Ts(2_050));
    Ok(())
}

#[test]
fn reconnect_resets_and_late_old_epoch_snapshot_or_diff_cannot_restore_output()
-> Result<(), BookError> {
    let mut book = create_ready_book(policy())?;
    assert!(book.begin_epoch(2));
    assert_unavailable(&book);
    book.apply_snapshot(EPOCH, snapshot());
    book.apply_diff(EPOCH, update(102, 102, 101));
    assert_unavailable(&book);
    assert_eq!(
        book.apply_snapshot(2, snapshot()),
        CapabilityState::Recovering
    );
    assert_eq!(
        book.apply_diff(2, update(99, 101, 98)),
        CapabilityState::Ready
    );
    assert_eq!(book.top().expect("new epoch reconciled").epoch, 2);
    Ok(())
}

#[test]
fn equal_or_older_epoch_request_preserves_current_ready_book() -> Result<(), BookError> {
    let mut book = create_ready_book(policy())?;
    assert!(!book.begin_epoch(EPOCH));
    assert!(!book.begin_epoch(0));
    assert_eq!(book.state(), CapabilityState::Ready);
    let top = book.top().expect("epoch not reset");
    assert_eq!(top.epoch, EPOCH);
    assert_eq!(top.update_id, 101);
    assert_eq!(top.bids, levels(&[(99, 1), (98, 2)]));
    Ok(())
}

#[test]
fn stale_epoch_input_cannot_mutate_new_epoch_ready_book() -> Result<(), BookError> {
    let mut book = create_ready_book(policy())?;
    assert!(book.begin_epoch(2));
    book.apply_snapshot(2, snapshot());
    book.apply_diff(2, update(99, 101, 98));
    let mut old_snapshot = snapshot();
    old_snapshot.last_update_id = 999;
    old_snapshot.bids = levels(&[(99, 77), (98, 88), (97, 99)]);
    book.apply_snapshot(EPOCH, old_snapshot);
    let mut old_diff = update(102, 999, 101);
    old_diff.bids = levels(&[(99, 66)]);
    book.apply_diff(EPOCH, old_diff);
    assert_eq!(book.state(), CapabilityState::Ready);
    let top = book.top().expect("current epoch survived stale callbacks");
    assert_eq!(top.epoch, 2);
    assert_eq!(top.update_id, 101);
    assert_eq!(top.bids, levels(&[(99, 1), (98, 2)]));
    assert_eq!(top.received_at, Ts(2_000));
    Ok(())
}

#[test]
fn crossed_or_locked_diff_fails_closed() -> Result<(), BookError> {
    for price in [101, 102] {
        let mut book = create_ready_book(policy())?;
        let mut diff = update(102, 102, 101);
        diff.bids = levels(&[(price, 1)]);
        book.apply_diff(EPOCH, diff);
        assert_unavailable(&book);
    }
    Ok(())
}

#[test]
fn invalid_price_quantity_or_update_range_fails_closed() -> Result<(), BookError> {
    for (price, quantity, first, last) in [
        (0, E8, 102, 102),
        (-E8, E8, 102, 102),
        (99 * E8, -1, 102, 102),
        (99 * E8, E8, 103, 102),
    ] {
        let mut book = create_ready_book(policy())?;
        let mut diff = update(first, last, 101);
        diff.bids = vec![(Px(price), Qty(quantity))];
        book.apply_diff(EPOCH, diff);
        assert_unavailable(&book);
    }
    Ok(())
}

#[test]
fn invalid_or_crossed_snapshot_cannot_publish_after_overlap() -> Result<(), BookError> {
    for rows in [
        vec![(Px(0), Qty(E8))],
        vec![(Px(99 * E8), Qty(-1))],
        levels(&[(102, 1), (98, 1), (97, 1)]),
    ] {
        let mut book = create_book(policy())?;
        let mut invalid = snapshot();
        invalid.bids = rows;
        book.apply_snapshot(EPOCH, invalid);
        book.apply_diff(EPOCH, update(99, 101, 98));
        assert_unavailable(&book);
    }
    Ok(())
}

#[test]
fn levels_beyond_fixed_snapshot_coverage_cannot_replace_missing_known_top() -> Result<(), BookError>
{
    for bid_side in [true, false] {
        let mut book = create_ready_book(policy())?;
        let mut diff = update(102, 102, 101);
        if bid_side {
            // 96 is outside the snapshot's known bid floor, 97.
            diff.bids = levels(&[(99, 0), (98, 0), (96, 1)]);
        } else {
            // 104 is outside the snapshot's known ask ceiling, 103.
            diff.asks = levels(&[(101, 0), (102, 0), (104, 1)]);
        }
        book.apply_diff(EPOCH, diff);
        assert_unavailable(&book);
    }
    Ok(())
}

#[test]
fn insufficient_snapshot_coverage_cannot_publish_requested_level_count() -> Result<(), BookError> {
    let mut book = create_book(policy())?;
    let mut thin = snapshot();
    thin.asks = levels(&[(101, 1)]);
    book.apply_snapshot(EPOCH, thin);
    book.apply_diff(EPOCH, update(99, 101, 98));
    assert_unavailable(&book);
    Ok(())
}

#[test]
fn snapshot_or_live_level_capacity_exhaustion_fails_closed() -> Result<(), BookError> {
    let mut bounded = policy();
    bounded.max_levels_per_side = 3;
    let mut book = create_book(bounded)?;
    let mut oversized = snapshot();
    oversized.bids.push((Px(96 * E8), Qty(E8)));
    book.apply_snapshot(EPOCH, oversized);
    assert_unavailable(&book);

    let mut bounded = policy();
    bounded.max_levels_per_side = 3;
    let mut book = create_ready_book(bounded)?;
    let mut diff = update(102, 102, 101);
    diff.bids = vec![(Px(98 * E8 + E8 / 2), Qty(E8))];
    book.apply_diff(EPOCH, diff);
    assert_unavailable(&book);
    Ok(())
}

#[test]
fn buffered_diff_count_and_total_level_capacity_fail_closed() -> Result<(), BookError> {
    let mut bounded = policy();
    bounded.max_buffered_diffs = 1;
    let mut book = create_book(bounded)?;
    book.apply_diff(EPOCH, update(99, 101, 98));
    book.apply_diff(EPOCH, update(102, 102, 101));
    assert_unavailable(&book);

    bounded = policy();
    bounded.max_buffered_levels = 3;
    let mut book = create_book(bounded)?;
    let mut diff = update(99, 101, 98);
    diff.bids = levels(&[(99, 1), (98, 1)]);
    diff.asks = levels(&[(101, 1), (102, 1)]);
    book.apply_diff(EPOCH, diff);
    assert_unavailable(&book);
    Ok(())
}

#[test]
fn zero_or_impossible_policy_bounds_are_rejected() {
    for invalid in [
        BookPolicy {
            max_levels_per_side: 0,
            ..policy()
        },
        BookPolicy {
            max_buffered_diffs: 0,
            ..policy()
        },
        BookPolicy {
            max_buffered_levels: 0,
            ..policy()
        },
        BookPolicy {
            publish_levels: 0,
            ..policy()
        },
        BookPolicy {
            publish_levels: 9,
            ..policy()
        },
    ] {
        assert!(OrderBook::new(invalid).is_err());
    }
}
