//! Native observations move the actual runner cursor even with no immutable map seed.
mod kernel_fixture;
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Ts, Vol};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, LiquidationFact, build_envelope};
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::ContextSeries;
use crypto_runtime::replay::kernel_run::TapeStep;
use kernel_fixture::*;
fn append(step: &mut TapeStep, fact: LiquidationFact, seq: u64) -> Fallible<()> {
    let body = EventPayload::Liquidation(fact);
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: fact.venue(),
            symbol: Some(Symbol::BTC),
            source_event_time: Some(fact.source_time()),
            available_at: fact.availability()?,
            ingest_seq: Some(seq),
            provenance: Provenance::ADirect,
        },
        &body,
    )?;
    let mut fields = step.batch.clone().into_fields();
    fields.events.push(envelope.clone());
    step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
    step.payloads.insert(envelope.event_id, body);
    Ok(())
}
#[test]
fn actual_native_map_owner_consumes_original_sources_and_restores_same_cut() -> Fallible<()> {
    let config = synthetic_config()?;
    let bars = (0..3)
        .map(|i| {
            minute_bar(
                SYNTH_START + HOUR - 2 * MINUTE + i * MINUTE,
                100.0,
                101.0,
                99.0,
                100.0,
            )
        })
        .collect::<Fallible<Vec<_>>>()?;
    let book = synthetic_book(&bars)?;
    let context = ContextSeries::default();
    let last_close = bars[2].close_time()?;
    let source = || {
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close,
            context: &context,
        }]
    };
    let mut native = Kernel::create(&config, source(), None)?;
    let mut fresh = Kernel::create(&config, source(), None)?;
    let before = bar_step(&bars[0])?;
    native.step(&before.batch, &before.payloads)?;
    fresh.step(&before.batch, &before.payloads)?;
    let at = bars[1].close_time()?;
    let receipt = Ts(at.0 - Dur::SECOND.0);
    let mut current = bar_step(&bars[1])?;
    for (seq, snapshot, oi) in [(1, SYNTH_START, 1000), (2, SYNTH_START + 5 * MINUTE, 1010)] {
        append(
            &mut current,
            LiquidationFact::OpenInterest {
                snapshot_at: Ts(snapshot),
                open_interest: Vol(oi * 100_000_000),
                received_at: receipt,
            },
            seq,
        )?;
    }
    append(
        &mut current,
        LiquidationFact::Minute {
            open_time: Ts(SYNTH_START),
            high: px(101.0),
            low: px(99.0),
            volume: Vol(100_000_000),
            quote_volume: Vol(100 * 100_000_000),
            taker_buy_quote: Vol(70 * 100_000_000),
            received_at: receipt,
        },
        3,
    )?;
    append(
        &mut current,
        LiquidationFact::Hyperliquid {
            open_time: Ts(SYNTH_START - MINUTE),
            sample_time: Ts(SYNTH_START - Dur::SECOND.0),
            open_interest: Vol(100 * 100_000_000),
            max_leverage: 40,
            available_at: receipt,
        },
        4,
    )?;
    append(
        &mut current,
        LiquidationFact::Hyperliquid {
            open_time: Ts(SYNTH_START + 4 * MINUTE),
            sample_time: Ts(SYNTH_START + 5 * MINUTE - Dur::SECOND.0),
            open_interest: Vol(110 * 100_000_000),
            max_leverage: 40,
            available_at: receipt,
        },
        5,
    )?;
    let decoded = crypto_runtime::decision_tape::decode_steps(
        &crypto_runtime::decision_tape::encode_step(&current)?,
    )?;
    native.step(&decoded[0].batch, &decoded[0].payloads)?;
    fresh.step(&decoded[0].batch, &decoded[0].payloads)?;
    let saved = native.capture_aux_snapshot(at)?;
    let owner = &saved.symbols[0];
    assert_eq!(owner.live_liquidation.rows.len(), 5);
    assert!(
        owner
            .live_liquidation
            .rows
            .iter()
            .all(|row| row.admitted_cut == at)
    );
    let map = owner.liquidation.as_ref().ok_or("native map owner")?;
    assert_eq!(map.next_start, Ts(SYNTH_START + 5 * MINUTE));
    assert_eq!(map.last_read, Some(at));
    assert!(
        map.accumulators.is_empty(),
        "canonical epoch warm-up remains explicit"
    );
    fresh.restore_aux_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&saved)?)?,
        at,
        SnapshotLimits {
            max_entries: 10_000,
            max_string_bytes: 100_000,
        },
    )?;
    let after = bar_step(&bars[2])?;
    native.step(&after.batch, &after.payloads)?;
    fresh.step(&after.batch, &after.payloads)?;
    assert_eq!(
        serde_json::to_vec(&native.capture_aux_snapshot(bars[2].close_time()?)?)?,
        serde_json::to_vec(&fresh.capture_aux_snapshot(bars[2].close_time()?)?)?
    );
    Ok(())
}
