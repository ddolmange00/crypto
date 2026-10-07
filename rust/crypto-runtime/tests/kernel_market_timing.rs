//! Known-at and resting-generation exclusion on a real newly approved order.
#[allow(dead_code)]
mod book_partial_fixture;
#[allow(dead_code)]
mod first_trade_fixture;
mod kernel_fixture;
use book_partial_fixture as market;
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::num::{Qty, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::{Kernel, event::EventPayload, ledger::WriterSink};
use crypto_shadow::arms::QueueStatus;
use crypto_store::ledger::Watermark;
use first_trade_fixture as first;
use kernel_fixture::*;

#[test]
fn pre_resting_liquidity_and_future_print_never_enter_new_order_consumption() -> Fallible<()> {
    let config = first::config()?;
    let (book, eth, bars) = first::history(4566)?;
    let last = bars.last().ok_or("bars")?[0].close_time()?;
    for future in [false, true] {
        let dir = tempfile::Builder::new().prefix("i43f2_pit_").tempdir()?;
        let path = dir.path().join("ledger.sqlite3");
        let mut kernel = Kernel::create(
            &config,
            vec![
                first::source(&book, last, Symbol::BTC),
                first::source(&eth, last, Symbol::ETH),
            ],
            Some(Box::new(WriterSink {
                writer: open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            })),
        )?;
        let mut original = None;
        for (index, bars) in bars.iter().enumerate() {
            let mut step = first::step(bars)?;
            if index == 0 {
                first::clear(&mut step)?;
            }
            if index >= 4561 {
                // This print is known BEFORE the order is created at the posting barrier.
                market::market(
                    &mut step,
                    index,
                    (index == 4563).then_some(Qty(100_000 * crypto_domain::num::E8)),
                )?;
            }
            if future && index == 4564 {
                let at = step.batch.decision_at;
                let mut print = market::trade(
                    100_000,
                    Ts(at.0 + MINUTE),
                    Qty(100_000 * crypto_domain::num::E8),
                    true,
                    false,
                );
                print.received_at = Ts(at.0 - 1);
                market::add(&mut step, EventPayload::Trade(print), Ts(at.0 - 1), 100_000)?;
            }
            if !future && index == 4564 {
                first::add_symbol_payload(
                    &mut step,
                    EventPayload::Capability(crypto_runtime::kernel::event::CapabilityFact {
                        capability: Capability::OrderbookL2,
                        state: CapabilityState::Missing,
                    }),
                    Some(Symbol::BTC),
                )?;
            }
            let rows = kernel.step(&step.batch, &step.payloads)?;
            if index == 4563 {
                let order = kernel
                    .state()
                    .orders
                    .values()
                    .find(|o| o.symbol == Symbol::BTC)
                    .ok_or("NEW order")?;
                assert_eq!(order.order.booked(), Qty(0));
                original = Some(order.order.intent_hash());
            }
            if let Some(id) = original {
                assert!(
                    !rows
                        .iter()
                        .any(|r| r.kind == K::FillObserved
                            && r.payload["intent_hash"] == id.to_hex())
                );
                let order = kernel
                    .state()
                    .orders
                    .get(&id)
                    .ok_or("unfilled normal order")?;
                assert_eq!(order.order.booked(), Qty(0));
                assert_eq!(order.consumed_fills, 0);
                let source = order.order.capture_source(step.batch.decision_at)?;
                let queue = source.fields().arms.queue.ok_or("queue")?;
                assert_eq!(
                    queue.ahead,
                    Qty(100_000_000),
                    "pre-resting liquidity cannot consume ahead"
                );
                if future && index == 4564 {
                    assert_eq!(queue.status, QueueStatus::Broken);
                    assert_eq!(
                        kernel
                            .state()
                            .capabilities
                            .get(&(Some(Symbol::BTC), Capability::Trade)),
                        Some(&CapabilityState::Degraded)
                    );
                    break;
                }
                if index == 4565 {
                    assert_eq!(
                        queue.status,
                        QueueStatus::Active,
                        "unused L2 does not invalidate the selected top-only reading"
                    );
                    assert!(
                        source.fields().through_at_rest,
                        "through at rest with no eligible print still books zero"
                    );
                    assert_eq!(queue.filled, Qty(0));
                }
            }
        }
        assert!(original.is_some());
    }
    Ok(())
}
