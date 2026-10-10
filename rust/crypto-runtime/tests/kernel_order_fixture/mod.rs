//! Frozen F-1 history shared by the kill/recovery tests; operational registry remains untouched.
use std::collections::BTreeMap;
use std::sync::OnceLock;

use crypto_domain::bar::Bar;
use crypto_domain::capability::CapabilityState;
use crypto_domain::envelope::Provenance;
use crypto_domain::num::Ts;
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, StepPayloads, build_envelope};
use crypto_runtime::kernel::{KernelConfig, SymbolSource};
use crypto_runtime::replay::kernel_run::{Tape, TapeStep, compute_tape_hash};

use super::{first_trade_fixture, kernel_fixture::Fallible};

pub struct NormalTradeFixture {
    pub config: KernelConfig,
    btc: BarBook,
    eth: BarBook,
    steps: Vec<TapeStep>,
    last: Ts,
}

/// Cache the two immutable books so parallel tests do not regenerate/copy the warmup history.
pub fn normal_trade() -> Fallible<&'static NormalTradeFixture> {
    static FIXTURE: OnceLock<Result<NormalTradeFixture, String>> = OnceLock::new();
    FIXTURE
        .get_or_init(|| build_normal_trade().map_err(|error| error.to_string()))
        .as_ref()
        .map_err(|message| std::io::Error::other(message.clone()).into())
}

fn build_normal_trade() -> Fallible<NormalTradeFixture> {
    let config = first_trade_fixture::config()?;
    assert!(!config.package_registry.snapshot().active.is_empty());
    assert!(config.injections.is_empty() && config.recipes.is_empty());
    // Keep F-1's existing monthly warmup and 6,200-minute trigger/management suffix.
    let (btc, eth, bars) = first_trade_fixture::history(6200)?;
    let last = bars.last().ok_or("fixture bars")?[0].close_time()?;
    let mut steps = Vec::with_capacity(bars.len());
    for (index, bars) in bars.iter().enumerate() {
        let mut step = first_trade_fixture::step(bars)?;
        // Reuse F-1's actual input suspension/recovery around the H4 trigger; no injected card.
        if index == 4799 || index == 4800 {
            let state = if index == 4799 {
                CapabilityState::Missing
            } else {
                CapabilityState::Ready
            };
            for symbol in [Symbol::BTC, Symbol::ETH] {
                first_trade_fixture::capability(&mut step, state, symbol)?;
            }
        }
        steps.push(step);
    }
    Ok(NormalTradeFixture {
        config,
        btc,
        eth,
        steps,
        last,
    })
}

impl NormalTradeFixture {
    pub fn sources(&self) -> Vec<SymbolSource<'_>> {
        vec![
            first_trade_fixture::source(&self.btc, self.last, Symbol::BTC),
            first_trade_fixture::source(&self.eth, self.last, Symbol::ETH),
        ]
    }

    pub fn tape(&self, clear: bool) -> Fallible<Tape> {
        let mut steps = self.steps.clone();
        if clear {
            first_trade_fixture::clear(steps.first_mut().ok_or("fixture steps")?)?;
        }
        let tape_hash = compute_tape_hash(&steps)?;
        Ok(Tape { steps, tape_hash })
    }
}

/// Downtime bars share the restart arrival boundary but preserve each native source symbol.
pub fn late_step(at: Ts, bars: &[Bar]) -> Fallible<TapeStep> {
    let mut payloads = StepPayloads::new();
    let mut events = Vec::new();
    let present_mask = bars.iter().map(|bar| bar.series_id.symbol).collect();
    for (index, bar) in bars.iter().enumerate() {
        let payload = EventPayload::Bar(bar.clone());
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: Some(bar.series_id.symbol),
                source_event_time: None,
                available_at: at,
                ingest_seq: Some(index as u64),
                provenance: Provenance::ADirect,
            },
            &payload,
        )?;
        payloads.insert(envelope.event_id, payload);
        events.push(envelope);
    }
    let batch = StepBatch::try_from(StepBatchFields {
        decision_at: at,
        boundary: at,
        events,
        barrier: BarrierClosed::try_from(BarrierClosedFields {
            boundary: at,
            present_mask,
            closed_at: at,
        })?,
    })?;
    Ok(TapeStep { batch, payloads, execution: None })
}

/// Re-admit the actual latest capability receipts from the missed Tape, at restart arrival.
/// The positive recovery case must not remain blocked by the pre-crash input suspension.
pub fn append_downtime_inputs(restart: &mut TapeStep, missed: &[TapeStep]) -> Fallible<()> {
    let mut latest = BTreeMap::new();
    for step in missed {
        for envelope in &step.batch.events {
            if let Some(EventPayload::Capability(fact)) = step.payloads.get(&envelope.event_id) {
                let symbol = envelope.symbol.ok_or("fixture capability symbol")?;
                latest.insert((symbol, fact.capability), *fact);
            }
        }
    }
    for ((symbol, _), fact) in latest {
        first_trade_fixture::add_symbol_payload(
            restart,
            EventPayload::Capability(fact),
            Some(symbol),
        )?;
    }
    Ok(())
}
