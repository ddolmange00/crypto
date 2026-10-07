#![allow(clippy::unwrap_used)]

use crypto_domain::capability::{Capability, CapabilityState as S};
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Px, Qty, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, build_envelope};
use crypto_runtime::replay::market_input::{
    BookFact, BookSource, MarketEvent, MarketFact, MarketInputPolicy, MarketInputSnapshot,
    MarketInputState, TradeFact,
};
use crypto_shadow::arms::{BookLevel, BookSnapshot};

const POLICY: MarketInputPolicy = MarketInputPolicy::INITIAL;

fn event(fact: MarketFact) -> MarketEvent {
    let payload = match &fact {
        MarketFact::Book(book) => EventPayload::Book(book.clone()),
        MarketFact::Trade(trade) => EventPayload::Trade(*trade),
    };
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: None,
            available_at: fact.received_at(),
            ingest_seq: Some(fact.id()),
            provenance: Provenance::ADirect,
        },
        &payload,
    )
    .unwrap();
    assert_eq!(envelope.payload_hash, payload.digest().unwrap());
    MarketEvent {
        envelope,
        fact,
        valid: true,
    }
}

fn print(id: u64, second: i64, baseline: bool) -> MarketEvent {
    let at = Ts(second * Dur::SECOND.0);
    event(MarketFact::Trade(TradeFact {
        agg_trade_id: id,
        price: Px(100),
        qty: Qty(10),
        buyer_is_maker: false,
        trade_time: at,
        source_event_time: at,
        received_at: at,
        baseline,
        sync: S::Ready,
    }))
}

fn book(id: u64, second: i64, previous: Option<u64>, baseline: bool) -> MarketEvent {
    let at = Ts(second * Dur::SECOND.0);
    event(MarketFact::Book(BookFact {
        source: BookSource::L2,
        update_id: id,
        previous_update_id: previous,
        baseline,
        sync: S::Ready,
        source_event_time: at,
        received_at: at,
        book: BookSnapshot {
            bids: vec![BookLevel {
                px: Px(99),
                qty: Qty(100),
            }],
            asks: vec![BookLevel {
                px: Px(101),
                qty: Qty(100),
            }],
        },
    }))
}

fn snapshot(state: &MarketInputState, second: i64) -> MarketInputSnapshot {
    state.capture_snapshot(
        Venue::BinanceUm,
        Symbol::BTC,
        Ts(second * Dur::SECOND.0),
        POLICY,
    )
}

fn restore(s: MarketInputSnapshot) -> MarketInputState {
    let at = s.captured_at;
    let wire = serde_json::to_vec(&s).unwrap();
    MarketInputState::restore_snapshot_checked(
        serde_json::from_slice(&wire).unwrap(),
        Venue::BinanceUm,
        Symbol::BTC,
        at,
        &POLICY,
        10_000,
    )
    .unwrap()
}

fn seeded() -> MarketInputState {
    let mut state = MarketInputState::default();
    for e in [
        book(10, 1, None, true),
        print(20, 1, true),
        print(21, 2, false),
    ] {
        state.apply(&e, e.fact.received_at(), &POLICY);
    }
    state.consume_through(Ts(2 * Dur::SECOND.0));
    state
}

#[test]
fn json_checkpoint_preserves_unconsumed_print_consume_cursor_and_dedup() {
    let mut original = seeded();
    let cut = snapshot(&original, 2);
    assert_eq!(cut.trades.len(), 1);
    assert_eq!(cut.trades[0].fact.id(), 21);
    assert_eq!(cut.consumed_through, Some(Ts(2 * Dur::SECOND.0)));
    let mut restored = restore(cut.clone());
    assert_eq!(snapshot(&restored, 2), cut);
    let mut duplicate = match print(21, 2, false).fact {
        MarketFact::Trade(t) => t,
        _ => unreachable!(),
    };
    duplicate.received_at = Ts(3 * Dur::SECOND.0);
    let duplicate = event(MarketFact::Trade(duplicate));
    for state in [&mut original, &mut restored] {
        state.apply(&duplicate, Ts(3 * Dur::SECOND.0), &POLICY);
    }
    let after = snapshot(&restored, 3);
    assert_eq!(
        after.cursors, cut.cursors,
        "duplicate receipt cannot refresh cursor"
    );
    assert_eq!(after.trades, cut.trades);
    assert_eq!(after, snapshot(&original, 3));
    for state in [&mut original, &mut restored] {
        state.consume_through(Ts(3 * Dur::SECOND.0));
        state.apply(&print(22, 3, false), Ts(3 * Dur::SECOND.0), &POLICY);
    }
    assert_eq!(snapshot(&restored, 3), snapshot(&original, 3));
    assert_eq!(snapshot(&restored, 3).trades.len(), 1);
}

#[test]
fn conflict_gap_recovery_and_expiry_match_uninterrupted_owner() {
    let mut original = seeded();
    let mut restored = restore(snapshot(&original, 2));
    let mut conflict = match print(21, 2, false).fact {
        MarketFact::Trade(t) => t,
        _ => unreachable!(),
    };
    conflict.price = Px(102);
    conflict.received_at = Ts(3 * Dur::SECOND.0);
    let events = [
        (
            event(MarketFact::Trade(conflict)),
            Capability::Trade,
            S::Conflicted,
        ),
        (
            book(12, 4, Some(11), false),
            Capability::OrderbookL2,
            S::Gapped,
        ),
        (print(22, 5, true), Capability::Trade, S::Ready),
        (book(13, 6, None, true), Capability::OrderbookL2, S::Ready),
    ];
    for (e, cap, expected) in events {
        let at = e.fact.received_at();
        for state in [&mut original, &mut restored] {
            state.apply(&e, at, &POLICY);
        }
        assert!(restored.states().contains(&(cap, expected)));
        let second = at.0 / Dur::SECOND.0;
        assert_eq!(snapshot(&restored, second), snapshot(&original, second));
        restored = restore(snapshot(&restored, second));
    }
    let at = Ts(30 * Dur::SECOND.0);
    for state in [&mut original, &mut restored] {
        state.expire_at(at, &POLICY);
    }
    assert!(restored.states().contains(&(Capability::Trade, S::Stale)));
    assert!(
        restored
            .states()
            .contains(&(Capability::OrderbookL2, S::Stale))
    );
    assert_eq!(snapshot(&restored, 30), snapshot(&original, 30));
    restored = restore(snapshot(&restored, 30));
    let at = Ts(200 * Dur::SECOND.0);
    for state in [&mut original, &mut restored] {
        state.retain_at(at, &POLICY);
    }
    assert_eq!(snapshot(&restored, 200), snapshot(&original, 200));
    assert!(snapshot(&restored, 200).trades.is_empty());
}

#[test]
fn rejects_corrupt_scope_policy_future_dedup_byte_accounting_and_bounds() {
    let cut = snapshot(&seeded(), 2);
    let rejects = |s: MarketInputSnapshot| {
        assert!(
            MarketInputState::restore_snapshot_checked(
                s,
                Venue::BinanceUm,
                Symbol::BTC,
                cut.captured_at,
                &POLICY,
                10_000,
            )
            .is_err()
        );
    };
    let mut s = cut.clone();
    s.symbol = Symbol::ETH;
    rejects(s);
    let mut s = cut.clone();
    s.policy.max_window_trades += 1;
    rejects(s);
    let mut s = cut.clone();
    s.cursors[0].receipt = Ts(cut.captured_at.0 + 1);
    rejects(s);
    let mut s = cut.clone();
    let trade = s
        .cursors
        .iter_mut()
        .find(|c| c.capability == Capability::Trade)
        .unwrap();
    trade.seen.last_mut().unwrap().1 = Digest32([255; 32]);
    rejects(s);
    let mut s = cut.clone();
    s.trade_bytes += 1;
    rejects(s);
    let mut s = cut.clone();
    s.consumed_through = Some(Ts(cut.captured_at.0 + 1));
    rejects(s);
    assert!(
        MarketInputState::restore_snapshot_checked(
            cut.clone(),
            Venue::BinanceUm,
            Symbol::BTC,
            cut.captured_at,
            &POLICY,
            1,
        )
        .is_err()
    );
}
