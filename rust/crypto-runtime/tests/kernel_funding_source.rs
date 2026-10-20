//! Original funding selections through the actual common ledger and genesis recovery.
mod kernel_fixture;

use crypto_domain::funding::FundingBasis;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::ledger::WriterSink;
use crypto_runtime::kernel::payload::FundingSettledPayload;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::recovery::{build_checkpoint_body, recover_kernel, write_checkpoint_file};
use crypto_runtime::replay::context::{ContextSeries, EMPTY_CONTEXT, FundingPoint};
use crypto_runtime::replay::kernel_run::Tape;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, Watermark};
use kernel_fixture::*;

const SETTLEMENT: i64 = SYNTH_START + 8 * HOUR;
const FIRST_OPEN: i64 = SETTLEMENT - 5 * MINUTE;

#[test]
fn zero_exposure_sources_persist_after_latest_projection_replacement_and_recover() -> Fallible<()> {
    let config = synthetic_config()?;
    let bars = (0..490)
        .map(|i| minute_bar(FIRST_OPEN + i * MINUTE, 100.2, 100.4, 100.1, 100.2))
        .collect::<Fallible<Vec<_>>>()?;
    let book = synthetic_book(&bars)?;
    let steps = bars.iter().map(bar_step).collect::<Fallible<Vec<_>>>()?;
    let last_close = bars.last().ok_or("bars")?.close_time()?;
    let source = || SymbolSource {
        symbol: Symbol::BTC,
        book: &book,
        history_start: Ts(FIRST_OPEN),
        last_close,
        context: &EMPTY_CONTEXT,
    };
    let dir = tempfile::Builder::new()
        .prefix("crypto_i43_funding_")
        .tempdir()?;
    let ledger = dir.path().join("ledger.sqlite3");
    let (summary, head);
    {
        let sink = WriterSink {
            writer: open_ledger_writer(&ledger, config.run_key)?,
            watermark: Watermark::W0,
        };
        let mut kernel = Kernel::create(&config, vec![source()], Some(Box::new(sink)))?;
        for step in &steps {
            kernel.step(&step.batch, &step.payloads)?;
        }
        assert_eq!(kernel.state().funding_sources.len(), 1);
        assert_eq!(
            kernel.state().funding_sources[&Symbol::BTC].settlement_at,
            Ts(SETTLEMENT + 8 * HOUR)
        );
        let at = steps.last().ok_or("steps")?.batch.decision_at;
        let body = build_checkpoint_body(&kernel, config.run_key, steps.len() as u64, at)?;
        let file = write_checkpoint_file(dir.path(), "checkpoints", &body)?;
        kernel.record_checkpoint(file, at)?;
        summary = kernel.state().build_summary();
        head = kernel.chain().head();
    }
    let reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
    reader.verify()?;
    let mut selections = Vec::new();
    for row in reader.rows_after(0) {
        let row = row?;
        if row.kind == K::FundingSettled {
            selections.push(serde_json::from_str::<FundingSettledPayload>(&row.payload)?);
        }
    }
    assert_eq!(selections.len(), 2);
    assert_eq!(selections[0].source.settlement_at, Ts(SETTLEMENT));
    assert_eq!(selections[0].source.mark.ok_or("mark")?.px, px(100.2));
    assert!(selections.iter().all(|p| p.postings.is_empty()));
    assert_ne!(
        selections[0].source.source_id,
        selections[1].source.source_id
    );
    let tape = Tape {
        steps,
        tape_hash: Digest32([7; 32]),
    };
    let recovered = recover_kernel(&config, vec![source()], &tape, &ledger, dir.path())?;
    assert_eq!(recovered.next_step, tape.steps.len());
    assert_eq!(recovered.kernel.state().build_summary(), summary);
    assert_eq!(recovered.kernel.chain().head(), head);
    Ok(())
}

#[test]
fn late_observation_does_not_replace_the_first_assumed_selection() -> Fallible<()> {
    let config = synthetic_config()?;
    // The fallback books at 08:11 (M-7 wait); the row admitted at 08:12 is late.
    let bars = (0..18)
        .map(|i| minute_bar(FIRST_OPEN + i * MINUTE, 100.2, 100.4, 100.1, 100.2))
        .collect::<Fallible<Vec<_>>>()?;
    let book = synthetic_book(&bars)?;
    let context = ContextSeries {
        funding: vec![FundingPoint {
            funding_time: Ts(SETTLEMENT),
            admitted_at: Ts(SETTLEMENT + 12 * MINUTE),
            interval: crypto_domain::num::Dur(8 * HOUR),
            rate: crypto_domain::num::Rate(-100_000),
        }],
        ..ContextSeries::default()
    };
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(FIRST_OPEN),
            last_close: bars.last().ok_or("bars")?.close_time()?,
            context: &context,
        }],
        None,
    )?;
    let mut original = None;
    let mut records = Vec::new();
    for bar in &bars {
        let step = bar_step(bar)?;
        records.extend(
            kernel
                .step(&step.batch, &step.payloads)?
                .into_iter()
                .filter(|r| r.kind == K::FundingSettled),
        );
        if original.is_none() {
            original = kernel.state().funding_sources.get(&Symbol::BTC).cloned();
        }
    }
    let original = original.ok_or("selection")?;
    assert_eq!(original.basis, FundingBasis::FallbackAssumed);
    assert_eq!(original.rate, config.policies.scenario.funding_fallback);
    assert_eq!(original.decided_at, Ts(SETTLEMENT + 11 * MINUTE));
    assert_eq!(records.len(), 1);
    assert_eq!(kernel.state().funding_sources[&Symbol::BTC], original);
    Ok(())
}

#[test]
fn zero_exposure_with_no_historical_quote_preserves_explicit_absence() -> Fallible<()> {
    let config = synthetic_config()?;
    // The fallback books once its 08:11 wait has passed (M-7 `FALLBACK_WAIT`).
    let bars = [minute_bar(SETTLEMENT + 11 * MINUTE, 200.0, 200.0, 200.0, 200.0)?];
    let book = synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: bars[0].open_time,
            last_close: bars[0].close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    let step = bar_step(&bars[0])?;
    let rows = kernel.step(&step.batch, &step.payloads)?;
    let row = rows
        .iter()
        .find(|r| r.kind == K::FundingSettled)
        .ok_or("selection record")?;
    let payload: FundingSettledPayload = serde_json::from_value(row.payload.clone())?;
    assert!(payload.source.mark.is_none());
    assert!(payload.postings.is_empty());
    let next = bars_step(Ts(SETTLEMENT + 13 * MINUTE), &[])?;
    kernel.step(&next.batch, &next.payloads)?;
    assert_eq!(kernel.state().funding_sources[&Symbol::BTC], payload.source);
    Ok(())
}

#[test]
fn actual_held_funding_record_keeps_original_pin_exposure_and_cash_posting() -> Fallible<()> {
    let config = synthetic_config()?;
    // Through the 08:11 fallback wait (M-7): the last bar closes at 08:12.
    let bars = (0..17)
        .map(|i| minute_bar(FIRST_OPEN + i * MINUTE, 100.2, 100.4, 100.1, 100.2))
        .collect::<Fallible<Vec<_>>>()?;
    let book = synthetic_book(&bars)?;
    let state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: 100_000_000,
            e_rt: 98.0,
            s_close: None,
            first_minute: FIRST_OPEN,
        },
    )?;
    let pin = state.campaigns[&CAMPAIGN].pin.clone();
    let dir = tempfile::Builder::new()
        .prefix("crypto_i43_funding_")
        .tempdir()?;
    let ledger = dir.path().join("ledger.sqlite3");
    let sink = WriterSink {
        writer: open_ledger_writer(&ledger, config.run_key)?,
        watermark: Watermark::W0,
    };
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(FIRST_OPEN),
            last_close: bars.last().ok_or("bars")?.close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        Some(Box::new(sink)),
    )?;
    kernel.restore_state(
        state,
        crypto_runtime::chain::HashChain::genesis(&config.run_key),
        None,
    );
    for bar in &bars {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    let entry = kernel.state().campaigns[&CAMPAIGN].ledger.funding_entries()[0];
    let reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
    reader.verify()?;
    let mut selections = Vec::new();
    for row in reader.rows_after(0) {
        let row = row?;
        if row.kind == K::FundingSettled {
            selections.push(serde_json::from_str::<FundingSettledPayload>(&row.payload)?);
        }
    }
    assert_eq!(selections.len(), 1);
    let payload = &selections[0];
    assert_eq!(entry.source_id, Some(payload.source.source_id));
    assert_eq!(payload.postings.len(), 1);
    assert_eq!(payload.postings[0].pin, pin);
    assert_eq!(payload.postings[0].inventory_e8, 100_000_000);
    assert_eq!(
        payload.postings[0].notional_e16,
        entry.notional.0.to_string()
    );
    assert_eq!(payload.postings[0].amount_e16, "100200000000000");
    assert_eq!(
        crypto_store::ledger::lane_of(K::FundingSettled),
        crypto_store::ledger::LedgerLane::P1
    );
    Ok(())
}

#[test]
fn funding_writer_failure_does_not_advance_selection_and_failed_instance_stays_latched()
-> Fallible<()> {
    use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError};
    struct FailFunding;
    impl LedgerSink for FailFunding {
        fn append(
            &mut self,
            batch: &[crypto_store::ledger::TransitionRecord],
        ) -> Result<(), LedgerSinkError> {
            if batch.iter().any(|r| r.kind == K::FundingSettled) {
                Err(LedgerSinkError::Failed(
                    "funding test writer failure".into(),
                ))
            } else {
                Ok(())
            }
        }
    }
    let config = synthetic_config()?;
    // The fallback books once its 08:11 wait has passed (M-7 `FALLBACK_WAIT`).
    let bars = [minute_bar(SETTLEMENT + 11 * MINUTE, 200.0, 200.0, 200.0, 200.0)?];
    let book = synthetic_book(&bars)?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: bars[0].open_time,
            last_close: bars[0].close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        Some(Box::new(FailFunding)),
    )?;
    let before = kernel.state().build_summary();
    let head = kernel.chain().head();
    let step = bar_step(&bars[0])?;
    let error = kernel
        .step(&step.batch, &step.payloads)
        .err()
        .ok_or("expected funding writer failure")?;
    assert!(error.to_string().contains("funding test writer failure"));
    assert_eq!(kernel.state().build_summary(), before);
    assert_eq!(kernel.chain().head(), head);
    kernel.replace_sink(None);
    assert!(kernel.step(&step.batch, &step.payloads).is_err());
    assert_eq!(kernel.state().build_summary(), before);
    Ok(())
}

#[test]
fn actual_official_quote_preserves_receipt_time_and_rejects_future_publication() -> Fallible<()> {
    use crypto_runtime::kernel::event::{
        EnvelopeFacts, EventPayload, MarkFact, MarkOhlc, build_envelope,
    };
    let config = synthetic_config()?;
    let bars = (0..6)
        .map(|i| minute_bar(FIRST_OPEN + i * MINUTE, 100.2, 100.4, 100.1, 100.2))
        .collect::<Fallible<Vec<_>>>()?;
    let book = synthetic_book(&bars)?;
    let at = Ts(SETTLEMENT + MINUTE);
    let context = ContextSeries {
        funding: vec![FundingPoint {
            funding_time: Ts(SETTLEMENT),
            admitted_at: at,
            interval: crypto_domain::num::Dur(8 * HOUR),
            rate: crypto_domain::num::Rate(10_000),
        }],
        ..ContextSeries::default()
    };
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(FIRST_OPEN),
            last_close: at,
            context: &context,
        }],
        None,
    )?;
    for bar in &bars[..5] {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    let make_step = |received_at| -> Fallible<crypto_runtime::replay::kernel_run::TapeStep> {
        let mut step = bar_step(&bars[5])?;
        let payload = EventPayload::Mark(MarkFact {
            open_time: Ts(SETTLEMENT - MINUTE),
            ws: None,
            sampled: None,
            last: None,
            official: Some((
                MarkOhlc {
                    open: px(110.0),
                    high: px(112.0),
                    low: px(109.0),
                    close: px(111.0),
                },
                received_at,
            )),
        });
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: crypto_domain::symbol::Venue::BinanceUm,
                symbol: Some(Symbol::BTC),
                source_event_time: None,
                available_at: at,
                ingest_seq: Some(9),
                provenance: crypto_domain::envelope::Provenance::ADirect,
            },
            &payload,
        )?;
        step.payloads.insert(envelope.event_id, payload);
        let mut fields = step.batch.into_fields();
        fields.events.push(envelope);
        step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
        Ok(step)
    };
    let before = kernel.state().build_summary();
    let future = make_step(Ts(at.0 + 1))?;
    assert!(kernel.step(&future.batch, &future.payloads).is_err());
    assert_eq!(kernel.state().build_summary(), before);
    let valid = make_step(at)?;
    let rows = kernel.step(&valid.batch, &valid.payloads)?;
    let record = rows
        .iter()
        .find(|r| r.kind == K::FundingSettled)
        .ok_or("funding record")?;
    let payload: FundingSettledPayload = serde_json::from_value(record.payload.clone())?;
    assert_eq!(payload.source.basis, FundingBasis::Observed);
    assert_eq!(payload.source.rate_available_at, Some(at));
    let mark = payload.source.mark.ok_or("official quote")?;
    assert_eq!(mark.source, crypto_domain::shadow::MarkSource::MarkOfficial);
    assert_eq!(mark.minute_open, Ts(SETTLEMENT - MINUTE));
    assert_eq!(mark.official_received_at, Some(at));
    assert_eq!(
        (mark.open, mark.high, mark.low, mark.px),
        (px(110.0), px(112.0), px(109.0), px(111.0))
    );
    Ok(())
}

#[test]
fn missing_historical_price_with_positive_exposure_refuses_without_a_selection_commit()
-> Fallible<()> {
    let config = synthetic_config()?;
    // The fallback books once its 08:11 wait has passed (M-7 `FALLBACK_WAIT`).
    let bars = [minute_bar(SETTLEMENT + 11 * MINUTE, 200.0, 200.0, 200.0, 200.0)?];
    let book = synthetic_book(&bars)?;
    let state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: 100_000_000,
            e_rt: 98.0,
            s_close: None,
            first_minute: FIRST_OPEN,
        },
    )?;
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: bars[0].open_time,
            last_close: bars[0].close_time()?,
            context: &EMPTY_CONTEXT,
        }],
        None,
    )?;
    kernel.restore_state(
        state,
        crypto_runtime::chain::HashChain::genesis(&config.run_key),
        None,
    );
    let before = kernel.state().build_summary();
    let head = kernel.chain().head();
    let step = bar_step(&bars[0])?;
    let error = kernel
        .step(&step.batch, &step.payloads)
        .err()
        .ok_or("expected missing historical price")?;
    assert!(error.to_string().contains("no mark"));
    assert_eq!(kernel.state().build_summary(), before);
    assert_eq!(kernel.chain().head(), head);
    assert!(kernel.state().funding_sources.is_empty());
    Ok(())
}
