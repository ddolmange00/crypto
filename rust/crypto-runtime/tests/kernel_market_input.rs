#[allow(dead_code)]
mod book_partial_fixture;
#[allow(dead_code)]
mod first_trade_fixture;
mod kernel_fixture;
use book_partial_fixture::{add, book, trade};
use crypto_domain::capability::{Capability as C, CapabilityState as S};
use crypto_domain::num::{Qty, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::{
    Kernel, SymbolSource,
    event::{BookSource, EventPayload},
    ledger::WriterSink,
};
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, Watermark};
use kernel_fixture::*;

#[test]
fn book_and_trade_source_identity_quality_and_overflow_are_recorded_without_step_errors()
-> Fallible<()> {
    for is_book in [true, false] {
        let mut config = synthetic_config()?;
        config.policies.market_input.max_window_trades = 2;
        let bars = synthetic_book(&[])?;
        let dir = tempfile::Builder::new().prefix("i43f2_inputs_").tempdir()?;
        let path = dir.path().join("ledger.sqlite3");
        let mut kernel = Kernel::create(
            &config,
            vec![SymbolSource {
                symbol: Symbol::BTC,
                book: &bars,
                history_start: Ts(SYNTH_START),
                last_close: Ts(SYNTH_START + 20 * MINUTE),
                context: &EMPTY_CONTEXT,
            }],
            Some(Box::new(WriterSink {
                writer: open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            })),
        )?;
        let cap = if is_book { C::OrderbookL2 } else { C::Trade };
        for (index, expected) in [
            S::Ready,
            S::Conflicted,
            S::OutOfOrder,
            S::Gapped,
            S::Recovering,
            S::Ready,
            S::Stale,
            S::Degraded,
            S::Degraded,
        ]
        .into_iter()
        .enumerate()
        {
            let at = Ts(SYNTH_START + (index as i64 + 1) * MINUTE);
            let mut step = bars_step(at, &[])?;
            let (id, previous, baseline) = match index {
                0 => (10, None, true),
                1 => (10, None, true),
                2 => (9, Some(8), false),
                3 => (12, Some(11), false),
                4 => (13, Some(12), false),
                5 => (14, None, true),
                6 => (15, None, true),
                _ => (16 + index as u64, None, true),
            };
            let mut b = book(id, at, baseline);
            b.source = BookSource::L2;
            b.previous_update_id = previous;
            let mut t = trade(id, at, Qty(1), true, baseline);
            let received = if index == 0 { Ts(at.0 - 1) } else { at };
            if index == 0 {
                b.source_event_time = received;
                b.received_at = received;
                t.source_event_time = received;
                t.trade_time = received;
                t.received_at = received;
            }
            if index == 1 {
                b.book.bids[0].qty = Qty(2);
                t.qty = Qty(2);
            }
            if index == 7 {
                b.source_event_time = Ts(at.0 + 1);
                t.trade_time = Ts(at.0 + 1);
            }
            if index == 8 && is_book {
                b.book.bids = vec![b.book.bids[0]; 21];
            }
            let mut payload = if is_book {
                EventPayload::Book(b)
            } else {
                EventPayload::Trade(t)
            };
            // Case 6 is a silent source at a later barrier, independent of revision ordering.
            if index != 6 {
                add(&mut step, payload.clone(), received, 1)?;
            }
            if index == 0 {
                match &mut payload {
                    EventPayload::Book(b) => b.received_at = at,
                    EventPayload::Trade(t) => t.received_at = at,
                    _ => return Err("market fixture kind".into()),
                }
                add(&mut step, payload, at, 2)?; // same source content, new receipt and ingest id = no-op
            }
            if index == 8 && !is_book {
                for i in 1..=2 {
                    let next = trade(id + i, at, Qty(1), true, false);
                    add(&mut step, EventPayload::Trade(next), at, i + 2)?;
                }
            }
            let rows = kernel.step(&step.batch, &step.payloads)?;
            restore_inputs(&mut kernel, at)?;
            assert_eq!(
                kernel.state().capabilities.get(&(Some(Symbol::BTC), cap)),
                Some(&expected),
                "book={is_book} case={index}"
            );
            assert!(
                rows.iter()
                    .all(|r| !matches!(r.kind, K::FillObserved | K::ShadowOrderCreated))
            );
            if index == 0 {
                assert_eq!(
                    rows.iter()
                        .filter(|r| r.kind == K::CapabilityRecovered)
                        .count(),
                    1
                );
            }
            assert!(kernel.state().orders.is_empty());
        }
        let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
        let states = reader
            .rows_after(0)
            .collect::<Result<Vec<_>, _>>()?
            .into_iter()
            .filter(|r| matches!(r.kind, K::CapabilityRecovered | K::CapabilityDegraded))
            .map(|r| r.payload_value().map(|p| p["state"].clone()))
            .collect::<Result<Vec<_>, _>>()?;
        for s in [
            "READY",
            "CONFLICTED",
            "OUT_OF_ORDER",
            "GAPPED",
            "RECOVERING",
            "STALE",
            "DEGRADED",
        ] {
            assert!(states.iter().any(|p| p == s), "recorded {s}");
        }
    }
    Ok(())
}

fn restore_inputs(kernel: &mut Kernel<'_>, at: Ts) -> Fallible<()> {
    let limits = crypto_domain::snapshot::SnapshotLimits {
        max_entries: 65536,
        max_string_bytes: 65536,
    };
    let snapshot = kernel.capture_input_snapshot(at)?;
    let bytes = serde_json::to_vec(&snapshot)?;
    let chain = *kernel.chain();
    let summary = kernel.state().build_summary();
    let mut malformed = snapshot.clone();
    malformed.symbols[0].market.consumed_through = Some(Ts(at.0 + 1));
    assert!(
        kernel
            .restore_input_snapshot_checked(malformed, at, limits)
            .is_err()
    );
    assert_eq!(
        serde_json::to_vec(&kernel.capture_input_snapshot(at)?)?,
        bytes
    );
    kernel.restore_input_snapshot_checked(serde_json::from_slice(&bytes)?, at, limits)?;
    assert_eq!(
        serde_json::to_vec(&kernel.capture_input_snapshot(at)?)?,
        bytes
    );
    assert_eq!(*kernel.chain(), chain);
    assert_eq!(kernel.state().build_summary(), summary);
    Ok(())
}
