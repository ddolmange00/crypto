//! Current H1 geometry closes on its grid; native R9 decision/evidence keeps actual receipt cut.
mod kernel_fixture;
use crypto_domain::bar::Bar;
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Rate, Ts, Vol};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch};
use crypto_domain::symbol::{Side, Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_runtime::kernel::event::{
    EnvelopeFacts, EventPayload, TradeMinuteFact, TradeMinuteIds, TradeMinuteStatsFact,
    build_envelope,
};
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::replay::context::{ContextSeries, PositioningPoint};
use crypto_runtime::replay::kernel_run::TapeStep;
use crypto_scenario::evidence::{EvidenceProvider, EvidenceVerdict};
use kernel_fixture::*;

fn delayed_bar(bar: &Bar, receipt: Ts, late: bool) -> Fallible<TapeStep> {
    let mut step = bar_step(bar)?;
    let mut raw = bar.clone().into_fields();
    raw.late = late;
    let body = EventPayload::Bar(Bar::try_from(raw)?);
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: Some(bar.open_time),
            available_at: receipt,
            ingest_seq: Some(1),
            provenance: Provenance::ADirect,
        },
        &body,
    )?;
    let mut fields = step.batch.into_fields();
    fields.decision_at = receipt;
    fields.barrier = BarrierClosed::try_from(BarrierClosedFields {
        boundary: fields.boundary,
        present_mask: fields.barrier.present_mask.clone(),
        closed_at: receipt,
    })?;
    fields.events = vec![envelope.clone()];
    step.batch = StepBatch::try_from(fields)?;
    step.payloads.clear();
    step.payloads.insert(envelope.event_id, body);
    Ok(step)
}

fn add_native_flow(step: &mut TapeStep, close: Ts, publication: Ts) -> Fallible<()> {
    let mut fields = step.batch.clone().into_fields();
    for i in 0..750 {
        let open_time = Ts(close.0 - (750 - i) * MINUTE);
        let (buy, sell) = if i >= 735 {
            (0, 100_000)
        } else {
            (1000 * (1 + (i / 15) % 7), 0)
        };
        let body = EventPayload::TradeMinute(TradeMinuteFact {
            open_time,
            available_at: publication,
            stats: Some(TradeMinuteStatsFact {
                taker_buy: Vol(i128::from(buy)),
                taker_sell: Vol(i128::from(sell)),
                agg_ids: Some(TradeMinuteIds {
                    first: i as u64 + 1,
                    last: i as u64 + 1,
                }),
            }),
        });
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: Some(Symbol::BTC),
                source_event_time: Some(open_time),
                available_at: publication,
                ingest_seq: Some(i as u64 + 2),
                provenance: Provenance::ADirect,
            },
            &body,
        )?;
        fields.events.push(envelope.clone());
        step.payloads.insert(envelope.event_id, body);
    }
    step.batch = StepBatch::try_from(fields)?;
    Ok(())
}

#[test]
fn delayed_current_h1_uses_actual_native_cut_and_rejects_early_or_backfilled_consumption()
-> Fallible<()> {
    let mut config = synthetic_config()?;
    config.policies.context.providers = true;
    config.policies.context.micro = true;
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
    let close = bars[1].close_time()?;
    let at = Ts(close.0 + 2 * Dur::SECOND.0);
    let context = ContextSeries {
        positioning_coverage: vec![(Ts(close.0 - 2 * HOUR), Ts(close.0 + HOUR))],
        positioning: (0..21)
            .map(|i| PositioningPoint {
                snapshot_at: Ts(close.0 - (21 - i) * 5 * MINUTE),
                admitted_at: Ts(close.0 - (21 - i) * 5 * MINUTE + MINUTE),
                crowd: Rate(if i == 20 {
                    400_000_000
                } else {
                    100_000_000 + i * 1_000_000
                }),
                top: Rate(100_000_000),
            })
            .collect(),
        ..ContextSeries::default()
    };
    let create = || {
        Kernel::create(
            &config,
            vec![SymbolSource {
                symbol: Symbol::BTC,
                book: &book,
                history_start: Ts(SYNTH_START),
                last_close: bars[2].close_time()?,
                context: &context,
            }],
            None,
        )
    };
    let mut native = create()?;
    let mut cold = create()?;
    let mut late = create()?;
    let mut queued = create()?;
    let mut unlabeled_past = create()?;
    let before = bar_step(&bars[0])?;
    for kernel in [
        &mut native,
        &mut cold,
        &mut late,
        &mut queued,
        &mut unlabeled_past,
    ] {
        kernel.step(&before.batch, &before.payloads)?;
    }
    let before_aux = native.capture_aux_snapshot(before.batch.decision_at)?;
    let mut current = delayed_bar(&bars[1], at, false)?;
    add_native_flow(&mut current, close, at)?;
    let mut fields = current.batch.clone().into_fields();
    fields.decision_at = Ts(at.0 - 1);
    fields.barrier = BarrierClosed::try_from(BarrierClosedFields {
        boundary: fields.boundary,
        present_mask: fields.barrier.present_mask.clone(),
        closed_at: fields.decision_at,
    })?;
    assert!(
        StepBatch::try_from(fields).is_err(),
        "an earlier cut cannot admit the original later receipt"
    );
    assert_eq!(
        serde_json::to_vec(&native.capture_aux_snapshot(before.batch.decision_at)?)?,
        serde_json::to_vec(&before_aux)?
    );
    native.step(&current.batch, &current.payloads)?;
    let decoded = crypto_runtime::decision_tape::decode_steps(
        &crypto_runtime::decision_tape::encode_step(&current)?,
    )?;
    cold.step(&decoded[0].batch, &decoded[0].payloads)?;
    let saved = native.capture_aux_snapshot(at)?;
    let owner = &saved.symbols[0];
    assert_eq!(owner.live_trades.rows.len(), 750);
    assert!(
        owner
            .live_trades
            .rows
            .iter()
            .all(|row| row.admitted_cut == at && row.event.envelope.received_at == at)
    );
    let provider = owner
        .management_providers
        .iter()
        .find(|p| p.stf == Tf::H1)
        .ok_or("actual H1 providers")?;
    assert_eq!(provider.assessed_at, at);
    for (side, expected) in [
        (Side::Short, EvidenceVerdict::Supporting),
        (Side::Long, EvidenceVerdict::Conflicting),
    ] {
        assert_eq!(
            provider
                .records
                .iter()
                .find(|r| r.provider == EvidenceProvider::Rf3 && r.card_side == side)
                .ok_or("actual H1 RF3")?
                .verdict,
            expected
        );
    }
    assert!(
        owner
            .five
            .aggregator
            .minutes
            .iter()
            .all(|bar| bar.open_time.0 < close.0),
        "native decision cut must not shift economic bars"
    );
    cold.restore_aux_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&saved)?)?,
        at,
        SnapshotLimits {
            max_entries: 20_000,
            max_string_bytes: 200_000,
        },
    )?;
    let mut backfill = delayed_bar(&bars[1], at, true)?;
    add_native_flow(&mut backfill, close, at)?;
    late.step(&backfill.batch, &backfill.payloads)?;
    let past = late.capture_aux_snapshot(at)?;
    let past_provider = past.symbols[0]
        .management_providers
        .iter()
        .find(|p| p.stf == Tf::H1)
        .ok_or("backfill H1 provider")?;
    assert_eq!(past_provider.assessed_at, close);
    assert!(
        past_provider
            .records
            .iter()
            .filter(|r| r.provider == EvidenceProvider::Rf3)
            .all(|r| r.verdict == EvidenceVerdict::Unknown)
    );
    // A current native boundary remains current after a long dequeue delay. Its older R9
    // minute does not become fresh for a later wall minute merely by having a new publication.
    let queued_at = Ts(close.0 + MINUTE + Dur::SECOND.0);
    let mut queued_step = delayed_bar(&bars[1], queued_at, false)?;
    add_native_flow(&mut queued_step, close, queued_at)?;
    queued.step(&queued_step.batch, &queued_step.payloads)?;
    let queued_aux = queued.capture_aux_snapshot(queued_at)?;
    let queued_provider = queued_aux.symbols[0]
        .management_providers
        .iter()
        .find(|p| p.stf == Tf::H1)
        .ok_or("queued current H1 provider")?;
    assert_eq!(queued_provider.assessed_at, queued_at);
    assert!(
        queued_provider
            .records
            .iter()
            .filter(|r| r.provider == EvidenceProvider::Rf3)
            .all(|r| r.verdict == EvidenceVerdict::Unknown),
        "actual publication cannot refresh an older economic flow minute"
    );
    assert!(
        queued_aux.symbols[0]
            .five
            .aggregator
            .minutes
            .iter()
            .all(|bar| bar.open_time.0 < close.0)
    );
    // The barrier owns current/old classification even if an archive/backfill payload did not
    // mark its older bar LATE. Its delayed native R9 facts cannot leak into the closed past cut.
    let mut past_step = delayed_bar(&bars[1], queued_at, false)?;
    let mut fields = past_step.batch.into_fields();
    fields.boundary = Ts(close.0 + MINUTE);
    fields.barrier = BarrierClosed::try_from(BarrierClosedFields {
        boundary: fields.boundary,
        present_mask: fields.barrier.present_mask.clone(),
        closed_at: queued_at,
    })?;
    past_step.batch = StepBatch::try_from(fields)?;
    add_native_flow(&mut past_step, close, queued_at)?;
    unlabeled_past.step(&past_step.batch, &past_step.payloads)?;
    let unlabeled_aux = unlabeled_past.capture_aux_snapshot(queued_at)?;
    let unlabeled_provider = unlabeled_aux.symbols[0]
        .management_providers
        .iter()
        .find(|p| p.stf == Tf::H1)
        .ok_or("older unlabeled H1 provider")?;
    assert_eq!(unlabeled_provider.assessed_at, close);
    assert!(
        unlabeled_provider
            .records
            .iter()
            .filter(|r| r.provider == EvidenceProvider::Rf3)
            .all(|r| r.verdict == EvidenceVerdict::Unknown)
    );
    let next_at = Ts(bars[2].close_time()?.0 + Dur::SECOND.0);
    let next = delayed_bar(&bars[2], next_at, false)?;
    native.step(&next.batch, &next.payloads)?;
    cold.step(&next.batch, &next.payloads)?;
    assert_eq!(
        serde_json::to_vec(&native.capture_aux_snapshot(next_at)?)?,
        serde_json::to_vec(&cold.capture_aux_snapshot(next_at)?)?
    );
    assert_eq!(
        native.capture_aux_snapshot(next_at)?.symbols[0].management_providers[0].assessed_at,
        at
    );
    Ok(())
}
