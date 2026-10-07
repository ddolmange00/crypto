//! Original R4/R12 observations reach the existing book and pinned management provider reader.
mod kernel_fixture;
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Rate, Ts};
use crypto_domain::symbol::{Side, Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_runtime::decision_tape::{decode_steps, encode_step};
use crypto_runtime::kernel::event::{
    EnvelopeFacts, EventPayload, FundingFact, PositioningFact, build_envelope,
};
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::{context::ContextSeries, kernel_run::TapeStep};
use crypto_scenario::evidence::{EvidenceProvider, EvidenceVerdict};
use kernel_fixture::*;

fn append(
    step: &mut TapeStep,
    body: EventPayload,
    source: Ts,
    receipt: Ts,
    seq: u64,
) -> Fallible<()> {
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: Some(source),
            available_at: receipt,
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
fn native_join_and_rate_drive_current_management_rf6_with_finite_empty_seed() -> Fallible<()> {
    let mut config = synthetic_config()?;
    config.policies.context.funding = true;
    config.policies.context.providers = true;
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
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: bars[2].close_time()?,
            context: &context,
        }],
        None,
    )?;
    let before = bar_step(&bars[0])?;
    kernel.step(&before.batch, &before.payloads)?;
    let at = bars[1].close_time()?;
    let receipt = Ts(at.0 - Dur::SECOND.0);
    let fact = PositioningFact {
        snapshot_at: Ts(at.0 - 5 * MINUTE),
        crowd: Rate(300_000_000),
        top: Rate(100_000_000),
        received_at: receipt,
    };
    let mut current = bar_step(&bars[1])?;
    append(
        &mut current,
        EventPayload::Positioning(fact),
        fact.snapshot_at,
        receipt,
        1,
    )?;
    append(
        &mut current,
        EventPayload::Funding(FundingFact {
            funding_time: Ts(SYNTH_START),
            rate: Rate(0),
            interval: Dur(8 * HOUR),
            received_at: receipt,
        }),
        Ts(SYNTH_START),
        receipt,
        2,
    )?;
    let decoded = decode_steps(&encode_step(&current)?)?;
    kernel.step(&decoded[0].batch, &decoded[0].payloads)?;
    let saved = kernel.capture_aux_snapshot(at)?;
    let owner = &saved.symbols[0];
    assert_eq!(owner.live_positioning.rows.len(), 1);
    assert_eq!(owner.live_positioning.rows[0].admitted_cut, at);
    assert_eq!(
        owner.live_positioning.rows[0].event.fact.received_at,
        receipt
    );
    let providers = owner
        .management_providers
        .iter()
        .find(|p| p.stf == Tf::H1)
        .ok_or("H1 providers")?;
    assert_eq!(providers.assessed_at, at);
    for (side, expected) in [
        (Side::Long, EvidenceVerdict::Conflicting),
        (Side::Short, EvidenceVerdict::Supporting),
    ] {
        let row = providers
            .records
            .iter()
            .find(|p| p.provider == EvidenceProvider::Rf6 && p.card_side == side)
            .ok_or("current RF6 record")?;
        assert_eq!(row.verdict, expected);
    }
    let mut repeated = bar_step(&bars[2])?;
    let later_receipt = Ts(at.0 + MINUTE - Dur::SECOND.0);
    append(
        &mut repeated,
        EventPayload::Positioning(PositioningFact {
            received_at: later_receipt,
            ..fact
        }),
        fact.snapshot_at,
        later_receipt,
        3,
    )?;
    kernel.step(&repeated.batch, &repeated.payloads)?;
    assert_eq!(
        kernel
            .capture_aux_snapshot(repeated.batch.decision_at)?
            .symbols[0]
            .live_positioning
            .rows,
        owner.live_positioning.rows
    );
    Ok(())
}
