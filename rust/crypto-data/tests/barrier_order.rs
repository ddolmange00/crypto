//! Barrier state machine and Tape total order (ARCHITECTURE §5-5; PLAN I24 C40-06, T92c).
use std::collections::BTreeSet;
use std::error::Error;

use crypto_data::barrier::{
    Admission, BarrierError, BarrierPolicy, BarrierState, ClassifiedEvent, build_step_batch,
    tape_order_key,
};
use crypto_domain::capability::CapabilityState;
use crypto_domain::envelope::{EventClass, EventEnvelope, Provenance, StreamId};
use crypto_domain::ids::{Digest32, EventId, canonical_digest};
use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue};
use crypto_domain::time::Tf;

type TestResult = Result<(), Box<dyn Error>>;

/// 2026-09-18T08:00:00Z, a 1m grid boundary.
const B0: Ts = Ts(1_789_718_400_000_000);
const ONE_MINUTE: Dur = Dur(60_000_000);

fn boundary(n: i64) -> Ts {
    Ts(B0.0 + n * ONE_MINUTE.0)
}

/// Confirmed 1m bar envelope of `symbol` for `boundary` on `stream_id` ("R1" native 1m, "R2"
/// derived), available right after close.
fn bar_envelope(
    symbol: Symbol,
    boundary: Ts,
    stream_id: &str,
    venue_seq: Option<u64>,
    ingest_seq: Option<u64>,
) -> Result<EventEnvelope, Box<dyn Error>> {
    let available_at = Ts(boundary.0 + ONE_MINUTE.0);
    let stream =
        StreamId::from_registry(stream_id).ok_or_else(|| format!("{stream_id} not registered"))?;
    Ok(EventEnvelope {
        event_id: EventId(Digest32([0u8; 32])),
        venue: Venue::BinanceUm,
        symbol: Some(symbol),
        stream,
        source_event_time: Some(boundary),
        received_at: available_at,
        available_at,
        venue_seq,
        ingest_seq,
        schema_version: 1,
        source_revision: 0,
        payload_hash: Digest32([0u8; 32]),
        provenance: Provenance::ADirect,
        quality: CapabilityState::Ready,
        capability_id: None,
    })
}

fn classified_event(
    symbol: Symbol,
    boundary: Ts,
    stream_id: &str,
    tf: Tf,
    ingest_seq: u64,
) -> Result<ClassifiedEvent, Box<dyn Error>> {
    Ok(ClassifiedEvent {
        envelope: bar_envelope(symbol, boundary, stream_id, None, Some(ingest_seq))?,
        class: EventClass::Bar,
        tf: Some(tf),
    })
}

fn classified_bar(
    symbol: Symbol,
    boundary: Ts,
    ingest_seq: u64,
) -> Result<ClassifiedEvent, Box<dyn Error>> {
    classified_event(symbol, boundary, "R1", Tf::M1, ingest_seq)
}

fn full_batch(boundary: Ts) -> Result<Vec<ClassifiedEvent>, Box<dyn Error>> {
    CORE_SYMBOLS
        .into_iter()
        .enumerate()
        .map(|(index, symbol)| classified_bar(symbol, boundary, index as u64))
        .collect()
}

fn policy(timeout: Dur) -> BarrierPolicy {
    BarrierPolicy {
        barrier_timeout: timeout,
    }
}

/// T92c: every permutation of one available_at batch produces the identical `StepBatch`, and the
/// same `canonical_digest`.
#[test]
fn t92c_step_batch_is_order_independent() -> TestResult {
    let events = full_batch(boundary(0))?;
    let permutations: [[usize; 5]; 4] = [
        [0, 1, 2, 3, 4],
        [4, 3, 2, 1, 0],
        [2, 0, 4, 1, 3],
        [1, 4, 0, 3, 2],
    ];
    let mut digests = Vec::new();
    let mut first_batch = None;
    for order in permutations {
        let mut state = BarrierState::open(boundary(0));
        let mut shuffled = Vec::new();
        for index in order {
            let event = events[index].clone();
            let symbol = event.envelope.symbol.expect("bar has a symbol");
            let admitted = state.admit(boundary(0), symbol, event.envelope.available_at)?;
            assert_eq!(admitted, Admission::Counted);
            shuffled.push(event);
        }
        let barrier = state
            .try_close(boundary(0), &policy(ONE_MINUTE))?
            .expect("complete barrier closes immediately");
        let batch = build_step_batch(barrier, shuffled)?;
        digests.push(canonical_digest("crypto.v3.test.StepBatch.v1", &batch)?);
        match &first_batch {
            None => first_batch = Some(batch),
            Some(expected) => assert_eq!(expected, &batch, "permutation {order:?}"),
        }
    }
    for later in &digests[1..] {
        assert_eq!(&digests[0], later);
    }
    Ok(())
}

/// Barrier closes as soon as every `CORE_SYMBOLS` bar has arrived.
#[test]
fn barrier_closes_on_full_arrival() -> TestResult {
    let mut state = BarrierState::open(boundary(0));
    for symbol in CORE_SYMBOLS {
        assert!(state.try_close(boundary(0), &policy(ONE_MINUTE))?.is_none());
        let admitted = state.admit(boundary(0), symbol, Ts(boundary(0).0 + ONE_MINUTE.0))?;
        assert_eq!(admitted, Admission::Counted);
    }
    let closed = state
        .try_close(boundary(0), &policy(ONE_MINUTE))?
        .expect("closes once complete");
    assert_eq!(closed.present_mask, CORE_SYMBOLS.into_iter().collect());
    assert_eq!(closed.boundary, boundary(0));
    Ok(())
}

/// Barrier closes on timeout with the missing symbol absent from `present_mask`.
#[test]
fn barrier_closes_on_timeout_with_missing_symbol() -> TestResult {
    let mut state = BarrierState::open(boundary(0));
    for symbol in [Symbol::BTC, Symbol::ETH, Symbol::SOL, Symbol::XRP] {
        state.admit(boundary(0), symbol, Ts(boundary(0).0 + ONE_MINUTE.0))?;
    }
    let timeout = Dur(2_000_000);
    let before_timeout = Ts(boundary(0).0 + timeout.0 - 1);
    assert!(state.try_close(before_timeout, &policy(timeout))?.is_none());
    let at_timeout = Ts(boundary(0).0 + timeout.0);
    let closed = state
        .try_close(at_timeout, &policy(timeout))?
        .expect("timeout closes the barrier");
    let expected: BTreeSet<Symbol> = [Symbol::BTC, Symbol::ETH, Symbol::SOL, Symbol::XRP]
        .into_iter()
        .collect();
    assert_eq!(closed.present_mask, expected);
    assert!(!closed.present_mask.contains(&Symbol::BNB));
    assert_eq!(closed.closed_at, at_timeout);
    Ok(())
}

/// A bar arriving after its own barrier closed is late (`Admission::Late`) and does not
/// retroactively complete the closed barrier's `present_mask`; the caller folds it into the
/// `StepBatch` of the barrier that is open now.
#[test]
fn late_bar_routes_to_the_next_barrier() -> TestResult {
    let mut first = BarrierState::open(boundary(0));
    for symbol in [Symbol::BTC, Symbol::ETH, Symbol::SOL, Symbol::XRP] {
        first.admit(boundary(0), symbol, Ts(boundary(0).0 + ONE_MINUTE.0))?;
    }
    let timeout = Dur(2_000_000);
    let closed_first = first
        .try_close(Ts(boundary(0).0 + timeout.0), &policy(timeout))?
        .expect("timeout closes barrier 0 with BNB missing");
    assert!(!closed_first.present_mask.contains(&Symbol::BNB));

    // BNB's boundary-0 bar arrives late, once barrier 1 is already open.
    let mut second = BarrierState::open(boundary(1));
    let late_available_at = Ts(boundary(1).0 + ONE_MINUTE.0);
    let admitted = second.admit(boundary(0), Symbol::BNB, late_available_at)?;
    assert_eq!(admitted, Admission::Late);
    assert!(!closed_first.present_mask.contains(&Symbol::BNB));

    // Barrier 1's own 5 bars still close it normally; the caller (not this module) folds the late
    // BNB event into barrier 1's StepBatch.
    for symbol in CORE_SYMBOLS {
        second.admit(boundary(1), symbol, Ts(boundary(1).0 + ONE_MINUTE.0))?;
    }
    let closed_second = second
        .try_close(boundary(1), &policy(timeout))?
        .expect("barrier 1 completes on its own 5 arrivals");
    assert_eq!(
        closed_second.present_mask,
        CORE_SYMBOLS.into_iter().collect()
    );

    let late_event = classified_event(Symbol::BNB, boundary(0), "R1", Tf::M1, 99)?;
    let mut events = full_batch(boundary(1))?;
    events.push(late_event);
    let batch = build_step_batch(closed_second, events)?;
    assert_eq!(batch.events.len(), 6);
    Ok(())
}

/// An arrival naming a boundary ahead of the barrier that is open is a caller error.
#[test]
fn admit_refuses_a_future_boundary() -> TestResult {
    let mut state = BarrierState::open(boundary(0));
    let error = state
        .admit(boundary(1), Symbol::BTC, Ts(boundary(1).0 + ONE_MINUTE.0))
        .unwrap_err();
    assert!(matches!(
        error,
        BarrierError::FutureBoundary { open, offered } if open == boundary(0) && offered == boundary(1)
    ));
    Ok(())
}

/// Two events sharing a Tape order key (here: both `venue_seq` and `ingest_seq` null, so nothing
/// distinguishes them) are refused, not silently deduplicated (§5-5 "유일하지 않으면 적재 거부").
#[test]
fn duplicate_order_key_is_refused() -> TestResult {
    let mut state = BarrierState::open(boundary(0));
    for symbol in CORE_SYMBOLS {
        state.admit(boundary(0), symbol, Ts(boundary(0).0 + ONE_MINUTE.0))?;
    }
    let closed = state
        .try_close(boundary(0), &policy(ONE_MINUTE))?
        .expect("complete");
    let mut events: Vec<ClassifiedEvent> = full_batch(boundary(0))?
        .into_iter()
        .map(|mut event| {
            event.envelope.venue_seq = None;
            event.envelope.ingest_seq = None;
            event
        })
        .collect();
    // A second BTC bar with the same null-seq key as the first (a re-delivered duplicate).
    let duplicate = events[0].clone();
    events.push(duplicate);
    let error = build_step_batch(closed, events).unwrap_err();
    assert!(matches!(error, BarrierError::DuplicateOrderKey(_)));
    Ok(())
}

/// §5-5 class/tf/symbol ordering: D1 bar before 1m bar at the same instant; BTC before ETH at the
/// same class/tf.
#[test]
fn total_order_follows_section_5_5() -> TestResult {
    let mut state = BarrierState::open(boundary(0));
    for symbol in CORE_SYMBOLS {
        state.admit(boundary(0), symbol, Ts(boundary(0).0 + ONE_MINUTE.0))?;
    }
    let closed = state
        .try_close(boundary(0), &policy(ONE_MINUTE))?
        .expect("complete");

    let events = vec![
        classified_event(Symbol::ETH, boundary(0), "R1", Tf::M1, 1)?,
        classified_event(Symbol::ETH, boundary(0), "R2", Tf::D1, 1)?,
        classified_event(Symbol::BTC, boundary(0), "R1", Tf::M1, 1)?,
        classified_event(Symbol::BTC, boundary(0), "R2", Tf::D1, 1)?,
    ];
    let batch = build_step_batch(closed, events)?;
    let order: Vec<Symbol> = batch
        .events
        .iter()
        .map(|event| event.symbol.expect("core symbol"))
        .collect();
    // D1 (tf_rank 2) sorts before M1 (tf_rank 7, §5-5 Bar order); within one tf, BTC (symbol_rank
    // 0) sorts before ETH (symbol_rank 1).
    assert_eq!(order, [Symbol::BTC, Symbol::ETH, Symbol::BTC, Symbol::ETH]);
    assert_eq!(batch.events[0].stream.as_str(), "R2");
    assert_eq!(batch.events[1].stream.as_str(), "R2");
    assert_eq!(batch.events[2].stream.as_str(), "R1");
    assert_eq!(batch.events[3].stream.as_str(), "R1");
    Ok(())
}

/// `tape_order_key` derives the envelope-carried fields; class/tf are the classification input
/// (module doc "Gap found"), matching `TapeOrderKey::new` directly.
#[test]
fn tape_order_key_uses_envelope_fields_and_classification() -> TestResult {
    let event = classified_bar(Symbol::BTC, boundary(0), 7)?;
    let key = tape_order_key(&event);
    assert_eq!(key.available_at, event.envelope.available_at);
    assert_eq!(key.symbol_rank, Some(0));
    assert_eq!(key.venue_rank, Some(0));
    assert_eq!(key.venue_seq, None);
    assert_eq!(key.ingest_seq, Some(7));
    assert_eq!(key.tf_rank, Some(7));
    Ok(())
}
