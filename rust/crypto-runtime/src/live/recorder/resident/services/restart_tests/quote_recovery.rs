use super::*;
use crate::kernel::{
    ledger::{LedgerSink, LedgerSinkError},
    position_resume::{CurrentMark, QuoteExecution, QuoteExecutionKind},
};
use crate::replay::kernel_run::TapeStep;
use crypto_domain::{
    num::{Px, Qty},
    step::{BarrierClosed, BarrierClosedFields},
    symbol::Symbol,
    transition::DurableTransitionKind,
};
use crypto_store::ledger::TransitionRecord;

struct InterruptedWriter {
    writer: WriterSink,
    remaining: usize,
}

#[test]
fn handoff_anchor_keeps_flatten_intents_unchanged_until_the_full_checkpoint_exists() -> Fallible<()>
{
    use crypto_domain::authority::{AuthorityState, KillMode};
    let config = config()?;
    let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
    let mut state = kernel_fixture::long_campaign_state(
        &config,
        &kernel_fixture::LongCampaign {
            entry: 100.0,
            qty: 1_00000000,
            e_rt: 80.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    state.package_registry = config.package_registry.clone();
    let mut authority = AuthorityState::genesis(Ts(SYNTH_START)).into_fields();
    authority.mode = KillMode::Flatten;
    state.authority = AuthorityState::try_from(authority)?;
    kernel.restore_state(state, *kernel.chain(), None);
    let before = *kernel.chain();
    let mut anchor = quote_step(Ts(SYNTH_START + Dur::SECOND.0), 70_00000000)?;
    let execution = anchor.execution.as_mut().ok_or("execution")?;
    execution.kind = QuoteExecutionKind::Anchor;
    assert!(
        crate::decision_tape::encode_step(&anchor).is_err(),
        "anchor cannot carry a price effect"
    );
    anchor.execution.as_mut().ok_or("execution")?.marks.clear();
    let encoded = crate::decision_tape::encode_step(&anchor)?;
    let restored = crate::decision_tape::decode_steps(&encoded)?;
    assert!(restored[0].apply(&mut kernel)?.is_empty());
    assert_eq!(*kernel.chain(), before);
    assert!(
        kernel.state().exits.is_empty(),
        "handoff does not evaluate the existing flatten latch"
    );
    assert_eq!(
        kernel
            .state()
            .campaigns
            .values()
            .next()
            .ok_or("campaign")?
            .inventory(),
        Qty(1_00000000)
    );
    assert_eq!(kernel.state().authority.mode, KillMode::Flatten);
    assert!(
        restored[0].apply(&mut kernel).is_err(),
        "handoff must advance the original clock exactly once"
    );
    Ok(())
}
impl LedgerSink for InterruptedWriter {
    fn append(&mut self, rows: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if self.remaining == 0 {
            return Err(LedgerSinkError::Failed(
                "injected process interruption".into(),
            ));
        }
        self.remaining -= 1;
        self.writer.append(rows)
    }
}

fn quote_step(at: Ts, price: i64) -> Fallible<TapeStep> {
    let barrier = BarrierClosed::try_from(BarrierClosedFields {
        boundary: Ts(at.0.div_euclid(MINUTE) * MINUTE),
        present_mask: Default::default(),
        closed_at: at,
    })?;
    Ok(TapeStep {
        batch: crypto_data::barrier::build_step_batch(barrier, Vec::new())?,
        payloads: Default::default(),
        execution: Some(QuoteExecution {
            kind: QuoteExecutionKind::Quotes,
            marks: vec![CurrentMark {
                symbol: Symbol::BTC,
                price: Px(price),
                source_at: at,
                basis: crypto_shadow::protection::JudgeBasis::MarkSampled,
            }],
            trades: Vec::new(),
        }),
    })
}

#[test]
fn current_price_stop_recovers_tape_only_partial_and_complete_ledger_without_duplicates()
-> Fallible<()> {
    for mode in [QuoteCase::Mark, QuoteCase::Analysis, QuoteCase::Flatten] {
        assert_interrupted_quote(mode)?;
    }
    Ok(())
}

#[derive(Clone, Copy)]
enum QuoteCase {
    Mark,
    Analysis,
    Flatten,
}

fn assert_interrupted_quote(mode: QuoteCase) -> Fallible<()> {
    let mut baseline = None;
    // Complete execution supplies the comparison; the other cases stop before P0 or before P1.
    for writes in [usize::MAX, 0, 1] {
        let root = tempfile::Builder::new()
            .prefix("crypto-quote-recovery-")
            .tempdir()?;
        let config = config()?;
        let path = root.path().join("ledger.sqlite3");
        let mut kernel = Kernel::create_owned(
            &config,
            sources()?,
            Some(Box::new(WriterSink {
                writer: kernel_fixture::open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            })),
        )?;
        let mut state = kernel_fixture::long_campaign_state(
            &config,
            &kernel_fixture::LongCampaign {
                entry: 100.0,
                qty: 1_00000000,
                e_rt: 80.0,
                s_close: None,
                first_minute: SYNTH_START,
            },
        )?;
        state.package_registry = config.package_registry.clone();
        state.authority = crypto_domain::authority::AuthorityState::genesis(Ts(SYNTH_START));
        kernel.restore_state(state, *kernel.chain(), None);
        let mut core = RecorderCore::new(
            LivePolicy::initial(),
            RecorderPolicy::initial(),
            Ts(SYNTH_START),
        );
        let mut sink = store(root.path())?;
        core.reserve_input_sequence(1, Ts(SYNTH_START), &mut sink)?;
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
        session.record_store_checkpoint(
            &mut core,
            &sink,
            root.path(),
            "state/position-analysis",
            Ts(SYNTH_START),
            limits(),
        )?;
        drop(session);
        kernel.replace_sink(None);
        let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
        let checkpoint_seq = reader.verify()?.last_seq;
        kernel.replace_sink(Some(Box::new(InterruptedWriter {
            writer: WriterSink {
                writer: kernel_fixture::open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            },
            remaining: writes,
        })));
        let step = recovery_step(mode, &mut core, &mut sink)?;
        let applied = if step.is_analysis() {
            core.execute_decision_cut_staged_observed(
                &mut kernel,
                &mut sink,
                &step,
                &mut |_, _, _, _| {},
            )
        } else {
            core.execute_quote_cut_staged(&mut kernel, &mut sink, &step, &mut |_, _, _, _| {})
        };
        assert_eq!(applied.is_ok(), writes == usize::MAX);
        let before = reader.verify()?;
        if writes == 0 {
            assert_eq!(before.last_seq, checkpoint_seq);
        }
        if writes == 1 {
            assert!(before.last_seq > checkpoint_seq);
        }
        drop(kernel);
        let tape_before = sink.tape_writer().prefix()?;
        drop(sink);
        let policy = ResidentPolicy {
            stream: sources()?[0].limits,
            inputs: input_policy(),
            live: LivePolicy::initial(),
            recorder: RecorderPolicy::initial(),
        };
        let recovery = recover(&config, root.path(), &reader, checkpoint_seq, &policy)?;
        let sink = store(root.path())?;
        let recovery = recovery.apply_write_ahead_guarded(
            sink.tape_writer(),
            WriterSink {
                writer: kernel_fixture::open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            },
            &guard(root.path())?,
        )?;
        let kernel = recovery.kernel();
        assert_eq!(
            kernel
                .state()
                .campaigns
                .values()
                .next()
                .ok_or("campaign")?
                .inventory(),
            Qty(0)
        );
        let authority = if matches!(mode, QuoteCase::Flatten) {
            crypto_domain::authority::KillMode::Flatten
        } else {
            crypto_domain::authority::KillMode::Entries
        };
        assert_eq!(kernel.state().authority.mode, authority);
        assert_eq!(kernel.confirmation().queued_rows, 0);
        assert_eq!(kernel.confirmation().pending_boundaries, 0);
        assert_eq!(
            sink.tape_writer().prefix()?,
            tape_before,
            "recovery never appends another decision"
        );
        let actual = (
            kernel.state().build_summary(),
            *kernel.chain(),
            serde_json::to_value(kernel.state().capture_snapshot(
                &config,
                step.batch.decision_at,
                limits().kernel.campaign,
            )?)?,
        );
        if let Some(expected) = &baseline {
            assert_eq!(&actual, expected);
        } else {
            baseline = Some(actual);
        }
        let tail = reader.verify()?;
        let fills = reader
            .rows_after(checkpoint_seq)
            .collect::<Result<Vec<_>, _>>()?
            .into_iter()
            .filter(|row| row.kind == DurableTransitionKind::FillObserved)
            .count();
        assert_eq!(
            fills, 1,
            "one current-price stop books once across each crash boundary"
        );
        drop(recovery);
        let again = recover(&config, root.path(), &reader, checkpoint_seq, &policy)?;
        let again = again.apply_write_ahead_guarded(
            sink.tape_writer(),
            WriterSink {
                writer: kernel_fixture::open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            },
            &guard(root.path())?,
        )?;
        assert_eq!(
            reader.verify()?,
            tail,
            "second cold restart adds no duplicate effect"
        );
        assert_eq!(
            again
                .kernel()
                .state()
                .campaigns
                .values()
                .next()
                .ok_or("campaign")?
                .inventory(),
            Qty(0)
        );
        sink.seal_for_restart()?;
    }
    Ok(())
}

fn recovery_step(
    mode: QuoteCase,
    core: &mut RecorderCore,
    sink: &mut StoreRollupSink,
) -> Fallible<TapeStep> {
    use crate::kernel::event::{EnvelopeFacts, EventPayload, TradeFact, build_envelope};
    use crypto_domain::{
        authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind},
        capability::CapabilityState,
    };
    let at = Ts(SYNTH_START
        + if matches!(mode, QuoteCase::Analysis) {
            MINUTE
        } else {
            Dur::SECOND.0
        });
    let mut step = quote_step(at, 70_00000000)?;
    let mut bodies = Vec::new();
    if matches!(mode, QuoteCase::Analysis) {
        step.execution.as_mut().ok_or("execution")?.kind = QuoteExecutionKind::Analysis;
        for symbol in CORE_SYMBOLS {
            let mut bar =
                kernel_fixture::minute_bar(SYNTH_START, 100.0, 110.0, 90.0, 100.0)?.into_fields();
            bar.series_id.symbol = symbol;
            bodies.push((
                Some(symbol),
                EventPayload::Bar(crypto_domain::bar::Bar::try_from(bar)?),
            ));
        }
    } else if matches!(mode, QuoteCase::Flatten) {
        bodies.push((
            None,
            EventPayload::Operator(OperatorCommand::try_from(OperatorCommandFields {
                seq: 1,
                nonce: "recorded-flatten".into(),
                command: OperatorCommandKind::KillFlatten,
                reason: "isolated abrupt interruption fixture".into(),
                requested_by: "fixture".into(),
                requested_at_us: at,
            })?),
        ));
        bodies.push((
            Some(Symbol::BTC),
            EventPayload::Trade(TradeFact {
                agg_trade_id: 41,
                price: Px(100_00000000),
                qty: Qty(1_00000000),
                buyer_is_maker: false,
                trade_time: at,
                source_event_time: at,
                received_at: at,
                baseline: false,
                sync: CapabilityState::Ready,
            }),
        ));
        let execution = step.execution.as_mut().ok_or("execution")?;
        execution.marks.clear();
        execution
            .trades
            .push(crate::kernel::position_resume::CurrentTrade {
                symbol: Symbol::BTC,
                price: Px(100_00000000),
                source_at: at,
            });
    }
    let mut events = Vec::new();
    for (symbol, body) in bodies {
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol,
                source_event_time: Some(match &body {
                    EventPayload::Bar(bar) => bar.open_time,
                    _ => at,
                }),
                available_at: at,
                ingest_seq: Some(core.reserve_input_sequence(1, at, sink)?),
                provenance: crypto_domain::envelope::Provenance::ADirect,
            },
            &body,
        )?;
        events.push(crypto_data::barrier::ClassifiedEvent {
            envelope: envelope.clone(),
            class: body.class(),
            tf: body.tf(),
        });
        step.payloads.insert(envelope.event_id, body);
    }
    let barrier = if step.is_analysis() {
        BarrierClosed::try_from(BarrierClosedFields {
            boundary: at,
            present_mask: CORE_SYMBOLS.into_iter().collect(),
            closed_at: at,
        })?
    } else {
        step.batch.barrier.clone()
    };
    step.batch = crypto_data::barrier::build_step_batch(barrier, events)?;
    Ok(step)
}

#[test]
fn full_checkpoint_after_between_minute_quote_preserves_analysis_cursor_and_protection()
-> Fallible<()> {
    let root = tempfile::Builder::new()
        .prefix("crypto-quote-checkpoint-")
        .tempdir()?;
    let config = config()?;
    let path = root.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(WriterSink {
            writer: kernel_fixture::open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    let mut state = kernel_fixture::long_campaign_state(
        &config,
        &kernel_fixture::LongCampaign {
            entry: 100.0,
            qty: 1_00000000,
            e_rt: 80.0,
            s_close: None,
            first_minute: SYNTH_START,
        },
    )?;
    state.package_registry = config.package_registry.clone();
    state.authority = crypto_domain::authority::AuthorityState::genesis(Ts(SYNTH_START));
    kernel.restore_state(state, *kernel.chain(), None);
    let mut core = RecorderCore::new(
        LivePolicy::initial(),
        RecorderPolicy::initial(),
        Ts(SYNTH_START),
    );
    let mut sink = store(root.path())?;
    core.reserve_input_sequence(1, Ts(SYNTH_START), &mut sink)?;
    let step = quote_step(Ts(SYNTH_START + Dur::SECOND.0), 70_00000000)?;
    let (_, position) =
        core.execute_quote_cut_staged(&mut kernel, &mut sink, &step, &mut |_, _, _, _| {})?;
    core.last_decision_position = Some(position);
    let inputs =
        crate::live::recorder::inputs::DecisionInputs::new(Ts(SYNTH_START), input_policy())?;
    let cursor = inputs.read_recovered_cursor()?;
    let captured = crate::live::recorder::checkpoint::CapturedRecorderCheckpoint::capture_current(
        &kernel,
        &core,
        &inputs,
        1,
        &sink,
        step.batch.decision_at,
        limits(),
    )?;
    let file = captured.write_file(root.path(), "state/position-analysis", limits().artifact)?;
    kernel.record_checkpoint(file.clone(), captured.reference_at())?;
    let expected = kernel.state().build_summary();
    let chain = *kernel.chain();
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let seq = reader.verify()?.last_seq;
    drop(kernel);
    drop(sink);
    let policy = ResidentPolicy {
        stream: sources()?[0].limits,
        inputs: input_policy(),
        live: LivePolicy::initial(),
        recorder: RecorderPolicy::initial(),
    };
    let recovery = recover(&config, root.path(), &reader, seq, &policy)?;
    assert_eq!(recovery.kernel().state().build_summary(), expected);
    assert_eq!(*recovery.kernel().chain(), chain);
    let restored = recovery.durable_pending_snapshot(step.batch.decision_at, limits().live)?;
    assert_eq!(
        (restored.seed_at, restored.boundary, restored.last_decision),
        cursor
    );
    assert_eq!(recovery.completed_steps(), 1);
    assert!(file.bytes < limits().artifact.max_file_bytes);
    eprintln!(
        "quote checkpoint bytes={} restore_cut_count=1 analysis_minutes=0",
        file.bytes
    );
    Ok(())
}

#[test]
fn recorded_quote_price_changes_identity_and_future_quote_is_refused() -> Fallible<()> {
    let at = Ts(SYNTH_START + Dur::SECOND.0);
    let a = quote_step(at, 70_00000000)?;
    let b = quote_step(at, 71_00000000)?;
    assert_ne!(
        crate::replay::kernel_run::compute_tape_hash(std::slice::from_ref(&a))?,
        crate::replay::kernel_run::compute_tape_hash(&[b])?
    );
    let records = crate::decision_tape::encode_step(&a)?;
    let decoded = crate::decision_tape::decode_steps(&records)?;
    assert_eq!(
        crate::replay::kernel_run::compute_tape_hash(&[a])?,
        crate::replay::kernel_run::compute_tape_hash(&decoded)?
    );
    let mut future = quote_step(at, 70_00000000)?;
    future.execution.as_mut().ok_or("quote metadata")?.marks[0].source_at =
        at.checked_add(Dur::SECOND)?;
    assert!(crate::decision_tape::encode_step(&future).is_err());
    Ok(())
}

#[test]
fn ordinary_session_admits_fresh_current_stop_but_rejects_stale_and_future_samples() -> Fallible<()>
{
    use crate::live::{
        endpoint::{WsRoute, WsStreamKind},
        transport::ws::WsDelivery,
    };
    let receipt = Ts(SYNTH_START + Dur::SECOND.0);
    for (source, expected_cuts) in [
        (Ts(receipt.0 - 20 * Dur::SECOND.0), 0),
        (Ts(receipt.0 + 1000), 0),
        (receipt, 1),
    ] {
        let root = tempfile::Builder::new()
            .prefix("crypto-current-session-")
            .tempdir()?;
        let config = config()?;
        let mut kernel = Kernel::create_owned(&config, sources()?, None)?;
        let mut state = kernel_fixture::long_campaign_state(
            &config,
            &kernel_fixture::LongCampaign {
                entry: 100.0,
                qty: 1_00000000,
                e_rt: 80.0,
                s_close: None,
                first_minute: SYNTH_START,
            },
        )?;
        state.package_registry = config.package_registry.clone();
        state.authority = crypto_domain::authority::AuthorityState::genesis(Ts(SYNTH_START));
        kernel.restore_state(state, *kernel.chain(), None);
        let mut core = RecorderCore::new(
            LivePolicy::initial(),
            RecorderPolicy::initial(),
            Ts(SYNTH_START),
        );
        let mut sink = store(root.path())?;
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
        core.apply_input_observed(
            IngestInput::WsConnected {
                route: WsRoute::Market,
                epoch: 1,
                pairs: [(Symbol::BTC, WsStreamKind::MarkPrice1s)]
                    .into_iter()
                    .collect(),
                at: Ts(SYNTH_START),
            },
            &mut sink,
            &mut session,
        )?;
        let observed = core.apply_input_observed(IngestInput::WsFrame { route: WsRoute::Market, epoch: 1,
            delivery: WsDelivery { received_at: receipt, text: serde_json::json!({
                "stream":"btcusdt@markPrice@1s", "data":{"e":"markPriceUpdate", "s":"BTCUSDT",
                    "E":source.0/1000,"p":"70","i":"100","r":"0.0001","T":(receipt.0 + 8 * Dur::HOUR.0)/1000}
            }).to_string() },
        }, &mut sink, &mut session);
        let at = receipt.checked_add(Dur(2000))?;
        if source > receipt {
            assert!(
                observed.is_err(),
                "future source is refused by the original input validator"
            );
            assert!(session.execute_ready(&mut core, &mut sink, at).is_err());
        } else {
            observed?;
            assert_eq!(
                session.execute_ready(&mut core, &mut sink, at)?,
                expected_cuts == 1
            );
            assert!(!session.execute_ready(&mut core, &mut sink, at.checked_add(Dur::SECOND)?)?);
        }
        assert_eq!(session.committed_cuts(), expected_cuts);
        let inventory = session
            .kernel()
            .state()
            .campaigns
            .values()
            .next()
            .ok_or("held campaign")?
            .inventory();
        assert_eq!(
            inventory,
            Qty(if expected_cuts == 1 { 0 } else { 1_00000000 })
        );
        assert_eq!(
            session.kernel().state().authority.mode,
            crypto_domain::authority::KillMode::Entries
        );
    }
    Ok(())
}
