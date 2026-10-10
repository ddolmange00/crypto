//! F22 normal native inventory -> actual worker terminal fact -> the same Tape and protection.
//! Two rich source lanes only; this is not the separate five-eligible-market I46 acceptance.
use super::*;
#[allow(dead_code)]
#[path = "../../first_trade_fixture/mod.rs"]
mod first_trade_fixture;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::live::recorder::core::RecorderCore;
use crypto_runtime::replay::kernel_run::TapeStep;
use crypto_store::ledger::{LedgerPolicy, LedgerReader};
use first_trade_fixture as first;
use kernel_fixture::verify_accounting_boundary;

#[test]
fn f22_quiet_optional_sources_preserve_original_cut_and_required_package_selection() -> Fallible<()>
{
    use crypto_domain::scenario::{CardKind, CardVariant};
    use crypto_domain::time::Tf;
    // Input-policy evidence only: empty owned seeds do not claim native map eligibility.
    let config = first::config()?;
    let make_sources = || -> Fallible<Vec<OwnedSymbolSource<'static>>> {
        Ok(sources()?
            .into_iter()
            .filter(|source| matches!(source.symbol, Symbol::BTC | Symbol::ETH))
            .collect())
    };
    let mut original = Kernel::create_owned(&config, make_sources()?, None)?;
    let mut supervised = Kernel::create_owned(&config, make_sources()?, None)?;
    let seed = Ts(SYNTH_START);
    let at = Ts(seed.0 + MINUTE + 3 * Dur::SECOND.0);
    let base = DecisionInputs::new(seed, policy())?
        .prepare(at)?
        .ok_or("original quiet timeout cut")?;
    let mut baseline = core();
    let mut monitored = core();
    monitored.arm_worker_supervision(seed)?;
    baseline.evaluate(at, &mut Capture)?;
    monitored.evaluate(at, &mut Capture)?;
    assert!(
        !monitored
            .read_worker_health()
            .ok_or("unobserved workers")?
            .is_ready()
    );
    assert!(
        monitored
            .read_worker_health()
            .ok_or("book")?
            .rows
            .iter()
            .all(|row| { row.state == WorkerHealthState::AwaitingData && !row.fault_pending })
    );
    let mut original_tape = AcceptCut::new()?;
    let mut tape = AcceptCut::new()?;
    // Both owners perform the original book enrichment. Missing optional L2 remains an
    // actual native fact; supervision must add no new mandatory source or health pulse.
    let expected = baseline.execute_decision_cut(&mut original, &mut original_tape, &base)?;
    let actual = monitored.execute_decision_cut(&mut supervised, &mut tape, &base)?;
    assert_eq!(actual, expected);
    assert_eq!(tape.records, original_tape.records);
    assert_eq!(
        expected
            .iter()
            .filter(|row| row.kind == K::CapabilityDegraded
                && row.payload["capability"] == "ORDERBOOK_L2"
                && row.payload["state"] == "MISSING")
            .count(),
        CORE_SYMBOLS.len(),
    );
    assert_eq!(
        supervised.state().build_summary(),
        original.state().build_summary()
    );
    assert_eq!(supervised.chain(), original.chain());
    let selected = |kernel: &Kernel<'_>| {
        kernel.state().package_registry.select_pins(
            Symbol::BTC,
            Tf::H1,
            CardVariant::SbR,
            CardKind::SB,
            &kernel.state().capabilities,
        )
    };
    let expected = selected(&original)?;
    assert!(
        !expected.is_empty(),
        "original required inputs permit this package"
    );
    assert_eq!(selected(&supervised)?, expected);
    for pin in expected {
        assert!(supervised.state().package_registry.can_increase(
            &pin,
            Symbol::BTC,
            Tf::H1,
            &supervised.state().capabilities,
        ));
    }
    Ok(())
}

#[allow(clippy::panic, reason = "fixture requires the actual receive task to panic and JoinError to identify its termination")]
fn original_terminal_fact(worker: TransportWorker, panics: bool, at: Ts) -> Fallible<IngestInput> {
    let runtime = tokio::runtime::Builder::new_current_thread().build()?;
    let cause = runtime.block_on(async {
        let mut tasks = tokio::task::JoinSet::new();
        let original = tasks
            .spawn(async move {
                if panics {
                    panic!("actual isolated original receive-worker panic");
                }
            })
            .id();
        let result = tasks
            .join_next_with_id()
            .await
            .ok_or("original task handle")?;
        Ok::<_, Box<dyn std::error::Error>>(match result {
            Ok((id, ())) => {
                assert_eq!(id, original);
                WorkerTermination::UnexpectedReturn
            }
            Err(error) => {
                assert_eq!(error.id(), original);
                assert!(error.is_panic());
                WorkerTermination::Panicked
            }
        })
    })?;
    Ok(IngestInput::WorkerTerminated { worker, cause, at })
}

fn original_trade_poll(id: Option<u64>, from: u64, minute: i64, at: Ts) -> Fallible<IngestInput> {
    use crypto_runtime::live::ingest::{AggTradePageReceipt, AggTradePollReceipt};
    let limit = LivePolicy::initial().rest_poll.agg_trades_limit;
    let request = PublicRestRequest::agg_trades(Symbol::BTC, Some(from), limit)?;
    let body = match id {
        Some(id) => json!([{"a":id,"p":"100","q":"1", "m":false,
            "T":(SYNTH_START + minute * MINUTE + 10 * Dur::SECOND.0)/1000}]),
        None => json!([]),
    };
    Ok(IngestInput::RestPolled {
        endpoint: RestEndpoint::AggTrades,
        symbol: Symbol::BTC,
        frames: decode_rest_body(&request, body.to_string().as_bytes(), at)?,
        trade_poll: Some(AggTradePollReceipt {
            limit,
            pages: vec![AggTradePageReceipt {
                from_id: Some(from),
                first_id: id,
                last_id: id,
                row_count: usize::from(id.is_some()),
                requested_at: at.checked_sub(Dur::SECOND)?,
                received_at: at,
            }],
        }),
        at,
    })
}

/// Bind freshly constructed fixture source events to the one real Tape allocator before
/// publication. The historical producer's per-cut ordinal is not a durable ingest identity.
fn reserve_original_source_step(step: TapeStep, sink: &mut StoreRollupSink) -> Fallible<TapeStep> {
    use crypto_data::barrier::{ClassifiedEvent, build_step_batch};
    use crypto_runtime::kernel::event::{EnvelopeFacts, StepPayloads, build_envelope};
    use crypto_runtime::live::recorder::decision_sink::IngestSequenceSink;
    let mut payloads = StepPayloads::new();
    let mut events = Vec::with_capacity(step.batch.events.len());
    for original in &step.batch.events {
        let body = step
            .payloads
            .get(&original.event_id)
            .ok_or("original source body")?;
        assert_eq!(original.received_at, original.available_at);
        assert!(original.venue_seq.is_none());
        let sequence = sink.allocate_ingest_sequence(0, original.received_at)?;
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: original.venue,
                symbol: original.symbol,
                source_event_time: original.source_event_time,
                available_at: original.available_at,
                ingest_seq: Some(sequence),
                provenance: original.provenance,
            },
            body,
        )?;
        assert_eq!(envelope.payload_hash, original.payload_hash);
        assert_eq!(envelope.received_at, original.received_at);
        events.push(ClassifiedEvent {
            envelope: envelope.clone(),
            class: body.class(),
            tf: match body {
                EventPayload::Bar(bar) => Some(bar.tf),
                _ => None,
            },
        });
        payloads.insert(envelope.event_id, body.clone());
    }
    let batch = build_step_batch(step.batch.barrier.clone(), events)?;
    assert_eq!(batch.decision_at, step.batch.decision_at);
    assert_eq!(batch.boundary, step.batch.boundary);
    Ok(TapeStep { batch, payloads, execution: None })
}

#[test]
fn f22_r9_terminal_preserves_consumed_cursor_and_fences_timer_until_original_page_coverage()
-> Fallible<()> {
    let mut original = core();
    original.arm_worker_supervision(Ts(SYNTH_START))?;
    for minute in 0..2 {
        let at = Ts(SYNTH_START + minute * MINUTE + 12 * Dur::SECOND.0);
        original.apply_input(
            original_trade_poll(Some(minute as u64 + 1), minute as u64 + 1, minute, at)?,
            &mut Capture,
        )?;
    }
    assert_eq!(original.read_trade_cursors().get(&Symbol::BTC), Some(&2));
    let fault = Ts(SYNTH_START + MINUTE + 20 * Dur::SECOND.0);
    original.apply_input(
        original_terminal_fact(TransportWorker::Rest(RestEndpoint::AggTrades), true, fault)?,
        &mut Capture,
    )?;
    let snapshot = original.capture_snapshot_checked(fault, limits())?;
    let saved = &snapshot
        .trades
        .first()
        .ok_or("original bounded R9 owner")?
        .1;
    assert_eq!(saved.catchup_until, Some(fault));
    assert_eq!(saved.last_id, Some(2));
    assert!(saved.open.is_some(), "interrupted owned minute is retained");
    let before = original.counters().trade_minutes;
    let maximum = snapshot.sequencer.next.checked_sub(1);
    let mut cold = RecorderCore::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&snapshot)?)?,
        fault,
        &LivePolicy::initial(),
        &RecorderPolicy::initial(),
        None,
        maximum,
        limits(),
    )?;
    let now = Ts(SYNTH_START + 3 * MINUTE + 5 * Dur::SECOND.0);
    for core in [&mut original, &mut cold] {
        core.evaluate(now, &mut Capture)?;
        assert_eq!(
            core.counters().trade_minutes,
            before,
            "unconfirmed outage cannot close R9"
        );
        assert_eq!(core.read_trade_cursors().get(&Symbol::BTC), Some(&2));
        let received = now.checked_add(Dur::SECOND)?;
        core.apply_input(original_trade_poll(None, 3, 0, received)?, &mut Capture)?;
        core.evaluate(received, &mut Capture)?;
        assert_eq!(core.counters().trade_minutes, before + 1);
        assert_eq!(core.read_trade_cursors().get(&Symbol::BTC), Some(&2));
    }
    let at = now.checked_add(Dur::SECOND)?;
    assert_eq!(
        serde_json::to_vec(&original.capture_snapshot_checked(at, limits())?)?,
        serde_json::to_vec(&cold.capture_snapshot_checked(at, limits())?)?,
    );
    Ok(())
}

#[test]
fn f22_native_inventory_keeps_reduce_protection_and_original_tape_after_worker_loss() -> Fallible<()>
{
    let config = first::config()?;
    assert!(config.injections.is_empty() && config.recipes.is_empty());
    let (btc, eth, bars) = first::history(6200)?;
    let last = bars.last().ok_or("normal source bars")?[0].close_time()?;
    for panics in [false, true] {
        let root = tempfile::Builder::new()
            .prefix("f22_native_worker_")
            .tempdir()?;
        let path = root.path().join("ledger.sqlite3");
        let mut kernel = Kernel::create(
            &config,
            vec![
                first::source(&btc, last, Symbol::BTC),
                first::source(&eth, last, Symbol::ETH),
            ],
            Some(Box::new(WriterSink {
                writer: open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            })),
        )?;
        let tape_root = root.path().join("tape");
        let mut writer = StoreRollupSink::open(
            store_config(root.path()),
            &RecorderPolicy::initial(),
            Box::new(PlentyOfSpace),
        )?;
        let mut core = RecorderCore::new(
            LivePolicy::initial(),
            RecorderPolicy::initial(),
            Ts(SYNTH_START),
        );
        let mut original = None;
        let mut fault_at = None;
        let mut previous_stop = None;
        let mut reduced = false;
        let mut retained_body = false;
        let mut native_approval = false;
        let mut first_fault_cut = None;
        let mut fault_identity = None;
        for (index, bars) in bars.iter().enumerate() {
            let mut step = first::step(bars)?;
            if index == 0 {
                first::clear(&mut step)?;
            } // Original baseline permission, never worker recovery.
            if fault_at.is_some() {
                // Real symbol Ready cannot mask the common process DATA_GAP.
                first::capability(&mut step, CapabilityState::Ready, Symbol::BTC)?;
            }
            let step = reserve_original_source_step(step, &mut writer)?;
            let rows = core.execute_decision_cut(&mut kernel, &mut writer, &step)?;
            if fault_at.is_none() {
                native_approval |= rows.iter().any(|row| row.kind == K::CapitalReserved);
                if let Some(campaign) = kernel
                    .state()
                    .campaigns
                    .values()
                    .find(|campaign| {
                        campaign.symbol == Symbol::BTC
                            && campaign.inventory().0 > 0
                            && campaign.closed.is_none()
                    })
                    .cloned()
                {
                    assert!(
                        native_approval,
                        "normal source inventory requires real common approval"
                    );
                    let held = campaign
                        .protection
                        .ok_or("native filled inventory protection")?;
                    assert!(held.reduce_only);
                    previous_stop = Some(held.realtime_stop.px);
                    let at = step.batch.decision_at.checked_add(Dur(1))?;
                    core.arm_worker_supervision(at)?;
                    core.apply_input(
                        original_terminal_fact(
                            TransportWorker::Rest(RestEndpoint::OpenInterest),
                            panics,
                            at,
                        )?,
                        &mut writer,
                    )?;
                    let saved = core.capture_snapshot_checked(at, limits())?;
                    let position = saved
                        .last_decision_position
                        .clone()
                        .ok_or("original native R11 position")?;
                    assert_eq!(position.decision_at, step.batch.decision_at);
                    assert_eq!(position.prefix_first_seq, 1);
                    assert_eq!(core.last_decision_position_checked()?, Some(&position));
                    let sequence = saved
                        .worker_health
                        .as_ref()
                        .ok_or("original supervised owner")?
                        .rows
                        .iter()
                        .find(|row| row.worker == TransportWorker::Rest(RestEndpoint::OpenInterest))
                        .and_then(|row| row.termination_ingest_seq)
                        .ok_or("original fault grant")?;
                    assert_eq!(saved.sequencer.next, sequence.checked_add(1).ok_or("next")?);
                    assert!(
                        step.batch.events.iter().all(|event| {
                            event.ingest_seq.is_some_and(|input| input < sequence)
                        }),
                        "actual fault grant follows every original caller-owned source input",
                    );
                    writer.tape_writer().validate_ingest_origin()?;
                    let restored = RecorderCore::restore_snapshot_checked(
                        serde_json::from_slice(&serde_json::to_vec(&saved)?)?,
                        at,
                        &LivePolicy::initial(),
                        &RecorderPolicy::initial(),
                        Some(&position),
                        Some(sequence),
                        limits(),
                    )?;
                    assert_eq!(restored.read_worker_health(), core.read_worker_health());
                    assert_eq!(restored.last_decision_position_checked()?, Some(&position));
                    // This checks the actual post-fault Core snapshot. No intermediate
                    // source-only Core checkpoint or full RecorderRecovery is claimed.
                    fault_identity = Some((sequence, position));
                    fault_at = Some(at);
                    original = Some(campaign);
                }
                continue;
            }
            first_fault_cut.get_or_insert(step.batch.decision_at);
            assert!(
                !rows.iter().any(|row| row.kind == K::CapitalReserved),
                "no new shared capital after worker loss"
            );
            assert!(
                !rows
                    .iter()
                    .any(|row| row.kind == K::OrderIntent && row.payload["reduce_only"] == false),
                "no new increasing order after worker loss"
            );
            assert_eq!(
                kernel
                    .state()
                    .capabilities
                    .get(&(None, Capability::Ohlcv1m)),
                Some(&CapabilityState::Degraded)
            );
            let owner = original.as_ref().ok_or("original native inventory")?;
            let held = kernel
                .state()
                .campaigns
                .get(&owner.campaign_id)
                .ok_or("retained native campaign")?;
            assert_eq!(held.pin, owner.pin);
            if held.inventory().0 > 0 {
                let protection = held
                    .protection
                    .ok_or("worker failure cannot remove held protection")?;
                assert!(protection.reduce_only);
                assert!(previous_stop.is_none_or(|stop| match owner.side {
                    crypto_domain::symbol::Side::Long => protection.realtime_stop.px >= stop,
                    crypto_domain::symbol::Side::Short => protection.realtime_stop.px <= stop,
                }));
                previous_stop = Some(protection.realtime_stop.px);
            }
            if let Some(pin) = owner.pin.package.as_ref() {
                let registry = &kernel.state().package_registry;
                assert!(
                    registry.fetch_pinned(pin).is_ok(),
                    "original body still serves protection/reduction"
                );
                assert!(
                    !registry
                        .assess_increase_inputs(
                            pin,
                            owner.symbol,
                            owner.stf,
                            &kernel.state().capabilities
                        )
                        .passed()
                );
                assert!(!registry.can_increase(
                    pin,
                    owner.symbol,
                    owner.stf,
                    &kernel.state().capabilities
                ));
                retained_body = true;
            }
            let campaign_id = serde_json::to_value(owner.campaign_id)?;
            reduced |= rows.iter().any(|row| {
                row.kind == K::FillObserved
                    && row.payload["campaign_id"] == campaign_id
                    && row.payload["reduce"] == true
            });
            if reduced {
                break;
            }
        }
        assert!(native_approval && original.is_some() && retained_body);
        assert!(
            reduced,
            "original real protection/reduction must still execute within the normal source window"
        );
        verify_accounting_boundary(&kernel, &path)?;
        let end = writer
            .tape_writer()
            .next_seq()
            .checked_sub(1)
            .ok_or("physical Tape end")?;
        writer.close(kernel.state().last_decision_at.ok_or("last native cut")?)?;
        let reader = TapeReader::open(&tape_root)?;
        let stored = reader.records().collect::<Result<Vec<_>, _>>()?;
        assert_eq!(stored.first().ok_or("seq1")?.tape_seq, 1);
        assert_eq!(stored.last().ok_or("EOF")?.tape_seq, end);
        assert!(
            crypto_store::tape::decode_ingest_lease(
                &stored.first().ok_or("original reserved origin")?.record
            )?
            .is_some_and(|lease| lease.first == 0)
        );
        let items =
            crypto_runtime::decision_tape::decode_positioned_items(&stored, Some((1, end)), true)?;
        let marker = items
            .iter()
            .find_map(|item| {
                let crypto_runtime::decision_tape::PositionedTapeItem::Capture(row) = item else {
                    return None;
                };
                match crypto_runtime::decision_tape::decode_worker_fault(&row.record) {
                    Ok(Some(fault)) => Some(Ok(fault)),
                    Err(error) => Some(Err(error)),
                    Ok(None) => None,
                }
            })
            .ok_or("original fault Capture before native R11 cut")??;
        assert_eq!(marker.observed_at, fault_at.ok_or("actual join")?);
        let (fault_sequence, previous_position) = fault_identity.ok_or("checked original owner")?;
        assert_eq!(marker.ingest_seq, fault_sequence);
        let mut reserved_end = 0;
        for row in &stored {
            if let Some(lease) = crypto_store::tape::decode_ingest_lease(&row.record)? {
                assert_eq!(lease.first, reserved_end);
                reserved_end = lease.end_exclusive;
            } else {
                assert!(reserved_end > 0, "no unreserved physical prefix");
                if let Some(sequence) = row.record.envelope.ingest_seq {
                    assert!(sequence < reserved_end);
                }
            }
        }
        assert!(marker.ingest_seq < reserved_end);
        assert_eq!(
            marker.cause,
            if panics {
                WorkerTermination::Panicked
            } else {
                WorkerTermination::UnexpectedReturn
            }
        );
        assert!(items.iter().any(|item| {
            matches!(item, crypto_runtime::decision_tape::PositionedTapeItem::Step(cut)
                if cut.position == previous_position)
        }));
        let mut reserved_end = 0;
        let mut issued = std::collections::BTreeSet::new();
        for item in &items {
            match item {
                crypto_runtime::decision_tape::PositionedTapeItem::Capture(row) => {
                    if let Some(lease) = crypto_store::tape::decode_ingest_lease(&row.record)? {
                        assert_eq!(lease.first, reserved_end);
                        reserved_end = lease.end_exclusive;
                    } else if let Some(sequence) = row.record.envelope.ingest_seq {
                        assert!(sequence < reserved_end && issued.insert(sequence));
                    }
                }
                crypto_runtime::decision_tape::PositionedTapeItem::Step(cut) => {
                    for envelope in &cut.step.batch.events {
                        let sequence = envelope.ingest_seq.ok_or("original leased native input")?;
                        assert!(sequence < reserved_end && issued.insert(sequence));
                    }
                }
                crypto_runtime::decision_tape::PositionedTapeItem::Admission(_) => {
                    return Err("ordinary fixture has no minute admission".into());
                }
            }
        }
        let cuts: Vec<_> = items
            .into_iter()
            .filter_map(|item| match item {
                crypto_runtime::decision_tape::PositionedTapeItem::Step(cut) => Some(cut.step),
                _ => None,
            })
            .collect();
        let first = cuts
            .iter()
            .find(|cut| Some(cut.batch.decision_at) == first_fault_cut)
            .ok_or("original first protection cut")?;
        let fact = first.batch.events.iter().find(|envelope| envelope.symbol.is_none()
            && matches!(first.payloads.get(&envelope.event_id), Some(EventPayload::Capability(fact))
                if fact.capability == Capability::Ohlcv1m && fact.state == CapabilityState::Degraded))
            .ok_or("typed original R11 worker DATA_GAP")?;
        assert_eq!(
            fact.available_at,
            fault_at.ok_or("actual original join observation")?
        );
        let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
        assert_eq!(ledger.verify()?.chain.head, kernel.chain().head());
        assert_eq!(kernel.confirmation().queued_rows, 0);
    }
    Ok(())
}
