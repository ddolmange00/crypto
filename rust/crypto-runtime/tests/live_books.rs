//! Public decoder -> bounded reconstruction -> exact live decision facts, entirely offline.
#![cfg(feature = "live")]
#[path = "live_books/snapshot.rs"]
mod snapshot;

use crypto_data::orderbook::BookPolicy;
use crypto_domain::capability::{Capability, CapabilityState as S};
use crypto_domain::num::{E8, Px, Ts};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use crypto_runtime::kernel::event::{BookFact, BookSource, EventPayload};
use crypto_runtime::live::books::LiveBooks;
use crypto_runtime::live::depth_fetch::SnapshotRequest;
use crypto_runtime::live::endpoint::PublicRestRequest;
use crypto_runtime::live::normalize::DecodedFrame;
use crypto_runtime::live::normalize::rest::decode_rest_body;
use crypto_runtime::live::normalize::ws::decode_ws_text;

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
const BASE_MS: i64 = 1_780_000_000_000;

fn at(offset_ms: i64) -> Ts {
    Ts((BASE_MS + offset_ms) * 1000)
}

fn policy() -> BookPolicy {
    BookPolicy {
        max_levels_per_side: 4,
        max_buffered_diffs: 2,
        max_buffered_levels: 8,
        publish_levels: 2,
    }
}

fn diff(first: u64, last: u64, previous: u64, offset: i64, qty: &str) -> Fallible<DecodedFrame> {
    let text = serde_json::json!({
        "stream": "btcusdt@depth@100ms",
        "data": {
            "e": "depthUpdate", "s": "BTCUSDT", "E": BASE_MS + offset,
            "T": BASE_MS + offset - 1,
            "U": first, "u": last, "pu": previous,
            "b": [["100", qty]], "a": [],
        },
    })
    .to_string();
    Ok(decode_ws_text(&text, at(offset + 5))?)
}

fn snapshot(id: u64, source_offset: i64, receipt_offset: i64) -> Fallible<DecodedFrame> {
    let request = PublicRestRequest::depth_snapshot(Symbol::BTC, 5)?;
    // The decoder/pure reconstruction accept either ordering and materialize sorted top-N.
    let body = serde_json::json!({
        "lastUpdateId": id, "E": BASE_MS + source_offset,
        "T": BASE_MS + source_offset - 1,
        "bids": [["99", "3"], ["100", "4"]],
        "asks": [["102", "5"], ["101", "6"]],
    });
    decode_rest_body(&request, &serde_json::to_vec(&body)?, at(receipt_offset))?
        .into_iter()
        .next()
        .ok_or_else(|| "missing decoded snapshot".into())
}

fn one_request(books: &mut LiveBooks, now: Ts) -> Fallible<SnapshotRequest> {
    let requests = books.pending_requests(now);
    assert_eq!(requests.len(), 1);
    requests
        .into_iter()
        .next()
        .ok_or_else(|| "missing snapshot reservation".into())
}

fn book_facts(facts: &[(Symbol, EventPayload)]) -> Vec<&BookFact> {
    facts
        .iter()
        .filter_map(|(symbol, fact)| match fact {
            EventPayload::Book(book) if *symbol == Symbol::BTC => Some(book),
            _ => None,
        })
        .collect()
}

fn states(facts: &[(Symbol, EventPayload)]) -> Vec<S> {
    facts
        .iter()
        .filter_map(|(symbol, fact)| match fact {
            EventPayload::Capability(cap)
                if *symbol == Symbol::BTC && cap.capability == Capability::OrderbookL2 =>
            {
                Some(cap.state)
            }
            _ => None,
        })
        .collect()
}

/// Pure ready revision 101, awaiting its first publication. Initial reconnect invalidation has
/// already occupied its own cut; census readiness is explicitly supplied by the cut owner.
fn ready_unpublished() -> Fallible<LiveBooks> {
    let mut books = LiveBooks::new(policy())?;
    assert!(books.begin_connection(1, [Symbol::BTC], at(0)));
    books.set_source_state(Symbol::BTC, S::Ready);
    assert_eq!(states(&books.take_facts(at(0))), vec![S::Recovering]);
    let request = one_request(&mut books, at(0))?;
    books.apply_diff(1, &diff(99, 101, 98, 2, "7")?)?;
    books.apply_snapshot(request, &snapshot(100, 1, 20)?)?;
    Ok(books)
}

fn ready_published() -> Fallible<LiveBooks> {
    let mut books = ready_unpublished()?;
    assert_eq!(book_facts(&books.take_facts(at(20)))[0].update_id, 101);
    Ok(books)
}

#[test]
fn first_fact_is_coherent_fixed_point_and_preserves_max_original_receipt() -> Fallible<()> {
    let mut books = ready_unpublished()?;
    assert!(book_facts(&books.take_facts(at(19))).is_empty());
    let facts = books.take_facts(at(20));
    let book = book_facts(&facts)
        .into_iter()
        .next()
        .ok_or("missing L2 fact")?;
    assert_eq!(book.source, BookSource::L2);
    assert_eq!(book.update_id, 101);
    assert_eq!(book.previous_update_id, None);
    assert!(book.baseline);
    assert_eq!(book.sync, S::Ready);
    assert_eq!(book.source_event_time, at(2));
    assert_eq!(book.received_at, at(20));
    assert!(book.book.is_coherent());
    assert_eq!(book.book.bids[0].px, Px(100 * E8));
    assert_eq!(book.book.bids[1].px, Px(99 * E8));
    assert_eq!(book.book.asks[0].px, Px(101 * E8));
    Ok(())
}

#[test]
fn snapshot_coherence_cannot_override_census_missing_or_recovery_hold() -> Fallible<()> {
    let mut books = ready_unpublished()?;
    books.set_source_state(Symbol::BTC, S::Missing);
    assert!(book_facts(&books.take_facts(at(20))).is_empty());
    books.set_source_state(Symbol::BTC, S::Recovering);
    let recovering = books.take_facts(at(21));
    assert_eq!(states(&recovering), vec![S::Recovering]);
    assert!(book_facts(&recovering).is_empty());
    assert!(book_facts(&books.take_facts(at(22))).is_empty());
    books.set_source_state(Symbol::BTC, S::Ready);
    let ready = books.take_facts(at(23));
    assert_eq!(book_facts(&ready)[0].update_id, 101);
    assert!(book_facts(&ready)[0].baseline);
    assert_eq!(book_facts(&ready)[0].received_at, at(20));
    Ok(())
}

#[test]
fn coalesced_revision_links_previous_published_revision_not_latest_raw_pu() -> Fallible<()> {
    let mut books = ready_published()?;
    books.apply_diff(1, &diff(102, 102, 101, 30, "8")?)?;
    books.apply_diff(1, &diff(103, 104, 102, 40, "9")?)?;
    let facts = books.take_facts(at(50));
    let book = book_facts(&facts)
        .into_iter()
        .next()
        .ok_or("missing coalesced fact")?;
    assert_eq!(book.update_id, 104);
    assert_eq!(book.previous_update_id, Some(101));
    assert!(!book.baseline);
    assert_eq!(book.source_event_time, at(40));
    assert_eq!(book.received_at, at(45));
    assert!(book_facts(&books.take_facts(at(60))).is_empty());
    Ok(())
}

#[test]
fn gap_recovered_before_cut_still_invalidates_then_publishes_later_baseline() -> Fallible<()> {
    let mut books = ready_published()?;
    books.apply_diff(1, &diff(105, 105, 104, 30, "8")?)?;
    let request = one_request(&mut books, at(35))?;
    books.apply_diff(1, &diff(199, 201, 198, 40, "9")?)?;
    books.apply_snapshot(request, &snapshot(200, 39, 50)?)?;
    let invalidation = books.take_facts(at(50));
    assert_eq!(states(&invalidation), vec![S::Gapped]);
    assert!(book_facts(&invalidation).is_empty());
    let recovery = books.take_facts(at(51));
    assert_eq!(states(&recovery), vec![S::Ready]);
    let book = book_facts(&recovery)
        .into_iter()
        .next()
        .ok_or("missing recovered baseline")?;
    assert_eq!(book.update_id, 201);
    assert_eq!(book.previous_update_id, Some(101));
    assert!(book.baseline);
    assert_eq!(book.received_at, at(50));
    Ok(())
}

#[test]
fn duplicate_diff_and_later_cut_do_not_refresh_or_republish() -> Fallible<()> {
    let mut books = ready_published()?;
    let mut duplicate = diff(99, 101, 98, 2, "7")?;
    duplicate.received_at = at(100);
    books.apply_diff(1, &duplicate)?;
    assert!(book_facts(&books.take_facts(at(100))).is_empty());
    assert!(book_facts(&books.take_facts(at(1000))).is_empty());
    books.apply_diff(1, &diff(102, 102, 101, 110, "8")?)?;
    let facts = books.take_facts(at(120));
    assert_eq!(book_facts(&facts)[0].received_at, at(115));
    assert_eq!(book_facts(&facts)[0].previous_update_id, Some(101));
    Ok(())
}

#[test]
fn requests_are_core_bounded_cancelable_and_respect_rate_limit_retry_at() -> Fallible<()> {
    let mut books = LiveBooks::new(policy())?;
    assert!(books.pending_requests(at(0)).is_empty());
    assert!(books.begin_connection(1, CORE_SYMBOLS, at(0)));
    let requests = books.pending_requests(at(0));
    assert_eq!(requests.len(), CORE_SYMBOLS.len());
    assert!(books.pending_requests(at(100)).is_empty());
    let original = requests
        .into_iter()
        .find(|request| request.symbol == Symbol::BTC)
        .ok_or("BTC reservation")?;
    books.cancel_request(original);
    let retry = one_request(&mut books, at(100))?;
    assert_eq!(retry.symbol, Symbol::BTC);
    assert!(retry.request_id > original.request_id);
    // A stale canceled result cannot consume the replacement reservation.
    books.apply_snapshot(original, &snapshot(100, 101, 110)?)?;
    assert!(books.pending_requests(at(110)).is_empty());
    // The worker supplies HTTP 429/418 Retry-After as this absolute retry boundary.
    books.snapshot_failed(retry, at(500));
    assert!(books.pending_requests(at(499)).is_empty());
    let after_pause = one_request(&mut books, at(500))?;
    assert!(after_pause.request_id > retry.request_id);
    books.snapshot_failed(retry, at(10_000)); // Obsolete failures cannot postpone current work.
    assert!(books.pending_requests(at(501)).is_empty());
    books.cancel_request(after_pause);
    assert_eq!(one_request(&mut books, at(501))?.symbol, Symbol::BTC);
    Ok(())
}

#[test]
fn connection_and_snapshot_epochs_cannot_resurrect_obsolete_books() -> Fallible<()> {
    let mut books = LiveBooks::new(policy())?;
    assert!(!books.begin_connection(0, [Symbol::BTC], at(0)));
    books.disconnect(2, at(0));
    assert!(!books.begin_connection(1, [Symbol::BTC], at(1)));
    assert!(books.begin_connection(2, [Symbol::BTC], at(2)));
    let old = one_request(&mut books, at(2))?;
    books.disconnect(3, at(3));
    assert!(books.pending_requests(at(3)).is_empty());
    assert!(books.begin_connection(3, [Symbol::BTC], at(4)));
    books.set_source_state(Symbol::BTC, S::Ready);
    let current = one_request(&mut books, at(4))?;
    books.apply_snapshot(old, &snapshot(900, 5, 10)?)?;
    books.apply_diff(2, &diff(899, 901, 898, 6, "7")?)?;
    assert!(books.pending_requests(at(11)).is_empty());
    books.apply_diff(3, &diff(199, 201, 198, 12, "8")?)?;
    books.apply_snapshot(current, &snapshot(200, 11, 20)?)?;
    books.disconnect(2, at(21)); // An old end notification cannot tear down epoch 3.
    assert!(book_facts(&books.take_facts(at(21))).is_empty());
    let facts = books.take_facts(at(22));
    assert_eq!(book_facts(&facts)[0].update_id, 201);
    assert!(book_facts(&facts)[0].baseline);
    Ok(())
}

#[test]
fn repeated_conflict_rotates_request_generation_even_without_state_change() -> Fallible<()> {
    let mut books = LiveBooks::new(policy())?;
    books.begin_connection(1, [Symbol::BTC], at(0));
    books.set_source_state(Symbol::BTC, S::Ready);
    books.take_facts(at(0));
    let first = one_request(&mut books, at(0))?;
    books.apply_diff(1, &diff(99, 101, 98, 2, "7")?)?;
    books.apply_diff(1, &diff(99, 101, 98, 2, "8")?)?;
    let second = one_request(&mut books, at(7))?;
    books.apply_diff(1, &diff(199, 201, 198, 10, "7")?)?;
    books.apply_diff(1, &diff(199, 201, 198, 10, "8")?)?;
    let third = one_request(&mut books, at(15))?;
    assert!(first.request_id < second.request_id && second.request_id < third.request_id);
    books.apply_snapshot(first, &snapshot(100, 1, 20)?)?;
    books.apply_snapshot(second, &snapshot(200, 9, 21)?)?;
    assert!(books.pending_requests(at(21)).is_empty());
    books.apply_diff(1, &diff(299, 301, 298, 22, "9")?)?;
    books.apply_snapshot(third, &snapshot(300, 21, 30)?)?;
    let invalidation = books.take_facts(at(30));
    assert_eq!(states(&invalidation), vec![S::Conflicted]);
    assert!(book_facts(&invalidation).is_empty());
    assert_eq!(book_facts(&books.take_facts(at(31)))[0].update_id, 301);
    Ok(())
}

#[test]
fn discarded_cut_preparation_keeps_original_unconsumed_facts() -> Fallible<()> {
    let mut books = ready_unpublished()?;
    let mut prepared = books.clone();
    let expected = prepared.take_facts(at(20));
    assert_eq!(book_facts(&expected).len(), 1);
    assert!(book_facts(&prepared.take_facts(at(21))).is_empty());
    // The write-ahead owner discards `prepared` after an append failure.
    assert_eq!(books.take_facts(at(21)), expected);
    Ok(())
}

#[test]
fn undecodable_depth_invalidates_current_book_and_can_resync_without_reconnect() -> Fallible<()> {
    let mut books = ready_published()?;
    books.invalidate_current(0, at(21));
    assert!(books.pending_requests(at(21)).is_empty());
    let malformed = serde_json::json!({
        "stream": "btcusdt@depth@100ms",
        "data": {
            "e": "depthUpdate", "s": "BTCUSDT", "E": BASE_MS + 22,
            "T": BASE_MS + 21, "U": 102, "u": 102, "pu": 101,
            "b": [["100", "bad-quantity"]], "a": [],
        },
    })
    .to_string();
    assert!(decode_ws_text(&malformed, at(25)).is_err());
    books.invalidate_current(1, at(25));
    let facts = books.take_facts(at(25));
    assert_eq!(states(&facts), vec![S::Degraded]);
    assert!(book_facts(&facts).is_empty());
    let request = one_request(&mut books, at(25))?;
    assert_eq!(request.epoch, 1);
    books.apply_diff(1, &diff(199, 201, 198, 30, "8")?)?;
    books.apply_snapshot(request, &snapshot(200, 29, 40)?)?;
    let recovered = books.take_facts(at(40));
    assert_eq!(book_facts(&recovered)[0].update_id, 201);
    assert!(book_facts(&recovered)[0].baseline);
    Ok(())
}
