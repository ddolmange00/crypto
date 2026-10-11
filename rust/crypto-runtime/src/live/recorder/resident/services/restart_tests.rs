//! Physical Tape admission survives a crash without a duplicate whole-state checkpoint.
use super::*;
#[path = "../../../../../tests/kernel_fixture/mod.rs"]
mod kernel_fixture;
use crate::kernel::{KernelConfig, OwnedSymbolSource, ledger::WriterSink};
use crate::live::recorder::{
    RecorderPolicy, inputs::DecisionInputPolicy, resident::ResidentPolicy,
};
use crate::live::{
    endpoint::{PublicRestRequest, RestEndpoint},
    ingest::{ClosedMinutePollCommand, IngestInput},
    policy::LivePolicy,
};
use crypto_domain::{
    snapshot::SnapshotLimits,
    symbol::{CORE_SYMBOLS, Venue},
};
use crypto_store::{
    checkpoint::CheckpointReadControl,
    lake::{PublicationBudget, PublicationHistory, PublicationRequest, StagingWindow, ZoneCap},
    ledger::{LedgerPolicy, LedgerReader, LockOwner},
    readmodel::{ReadModelPolicy, ReadModelWriter},
    retention::{ByteSize, DecimalMilli, FreeSpaceProbe, Preflight},
    tape::{TapeOptions, TapePolicy, TapeReader},
};
use kernel_fixture::{Fallible, MINUTE, SYNTH_START};

mod fixture;
mod quote_recovery;
use fixture::*;

#[test]
fn durable_admission_without_extra_snapshot_restores_position_and_exact_range() -> Fallible<()> {
    assert_restart_cycle(false)
}

#[test]
fn stop_while_market_reconciles_preserves_position_and_pending_range() -> Fallible<()> {
    assert_restart_cycle(true)
}

#[test]
fn positions_sql_restart_protects_from_current_price_without_history() -> Fallible<()> {
    for flatten in [false, true] {
        assert_current_position_cycle(flatten)?;
    }
    Ok(())
}

#[test]
fn current_positions_and_original_analysis_resume_together() -> Fallible<()> {
    let root = tempfile::Builder::new()
        .prefix("crypto-analysis-resume-")
        .tempdir()?;
    let config = config()?;
    let path = root.path().join("ledger.sqlite3");
    let writer = kernel_fixture::open_ledger_writer(&path, config.run_key)?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(WriterSink {
            writer,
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
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    let audit = resume_audit();
    session.append_control(
        &mut core,
        &mut sink,
        crate::kernel::event::EventPayload::RetentionAudit(audit.clone()),
        Ts(SYNTH_START),
    )?;
    session.record_store_checkpoint(
        &mut core,
        &sink,
        root.path(),
        "state",
        Ts(SYNTH_START),
        limits(),
    )?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let checkpoint_seq = reader.verify()?.last_seq;
    drop(session);
    let now = Ts(SYNTH_START + 2 * MINUTE);
    let mut second = audit.clone();
    second.previous = audit.next_cursor(now)?;
    second.record.prev_sha256 = second.previous.sha256.to_hex();
    second.record.job_id.push_str("-next");
    second.record.at_ms += 1;
    let mut events = Vec::new();
    let mut payloads = crate::kernel::event::StepPayloads::new();
    for (index, fact) in [audit.clone(), second].into_iter().enumerate() {
        let source_at = fact.source_time()?;
        let body = crate::kernel::event::EventPayload::RetentionAudit(fact);
        let envelope = crate::kernel::event::build_envelope(
            crate::kernel::event::EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: None,
                source_event_time: Some(source_at),
                available_at: now,
                ingest_seq: Some(index as u64 + 1),
                provenance: crypto_domain::envelope::Provenance::ADirect,
            },
            &body,
        )?;
        events.push(crypto_data::barrier::ClassifiedEvent {
            envelope: envelope.clone(),
            class: body.class(),
            tf: None,
        });
        payloads.insert(envelope.event_id, body);
    }
    // The position row diverges from the analysis lanes in a market capability only, as the
    // 2026-10-10 boundary taken during catch-up did (all RECOVERING vs analysis READY).
    let recovering = crate::kernel::event::EventPayload::Capability(
        crate::kernel::event::CapabilityFact {
            capability: crypto_domain::capability::Capability::OrderbookL2,
            state: crypto_domain::capability::CapabilityState::Recovering,
        },
    );
    let envelope = crate::kernel::event::build_envelope(
        crate::kernel::event::EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(crypto_domain::symbol::Symbol::BTC),
            source_event_time: Some(now),
            available_at: now,
            ingest_seq: Some(3),
            provenance: crypto_domain::envelope::Provenance::ADirect,
        },
        &recovering,
    )?;
    events.push(crypto_data::barrier::ClassifiedEvent {
        envelope: envelope.clone(),
        class: recovering.class(),
        tf: None,
    });
    payloads.insert(envelope.event_id, recovering);
    let orderbook = (
        Some(crypto_domain::symbol::Symbol::BTC),
        crypto_domain::capability::Capability::OrderbookL2,
    );
    let batch = crypto_data::barrier::build_step_batch(
        kernel_fixture::bars_step(now, &[])?.batch.barrier.clone(),
        events,
    )?;
    kernel.apply_position_step(
        now,
        Some((&batch, &payloads)),
        &[crate::kernel::position_resume::CurrentMark {
            symbol: crypto_domain::symbol::Symbol::BTC,
            price: crypto_domain::num::Px(70_00000000),
            source_at: now,
            basis: crypto_shadow::protection::JudgeBasis::MarkSampled,
        }],
        &[],
    )?;
    assert_eq!(kernel.state().retention_audit.line, 2);
    assert_eq!(
        kernel.state().capabilities.get(&orderbook),
        Some(&crypto_domain::capability::CapabilityState::Recovering),
        "the staged position row carries the diverging capability"
    );
    assert_eq!(
        kernel
            .state()
            .campaigns
            .values()
            .next()
            .ok_or("campaign")?
            .inventory(),
        crypto_domain::num::Qty(0)
    );
    let expected = kernel.state().build_summary();
    drop(kernel);
    let loaded = crate::kernel::snapshot::artifact::read_kernel_checkpoint_with_companion_bounded_controlled::<crate::live::recorder::checkpoint::RecorderCompanion>(
        root.path(), &reader, checkpoint_seq, config.run_key, limits().artifact, limits().kernel.owner, &Default::default(),
    )?;
    let (checkpoint, companion) = loaded.into_parts();
    let policy = ResidentPolicy {
        stream: sources()?[0].limits,
        inputs: input_policy(),
        live: LivePolicy::initial(),
        recorder: RecorderPolicy::initial(),
    };
    let (mut restored_core, prepared_inputs, _) =
        crate::live::recorder::checkpoint::prepare_owners(
            &checkpoint,
            companion,
            Ts(SYNTH_START),
            &policy,
            limits().live,
        )?;
    let mut inputs = prepared_inputs.into_checkpoint_inputs();
    assert_eq!(
        inputs.pending_count(),
        1,
        "the analysis checkpoint still owns the old audit"
    );
    assert_eq!(inputs.read_recovered_cursor()?.1, Ts(SYNTH_START + MINUTE));
    let mut restarted = Kernel::restore_captured_owned_state_controlled(
        &config,
        sources()?,
        checkpoint.into_captured(),
        &reader,
        checkpoint_seq,
        limits().kernel,
        &Default::default(),
    )?;
    assert_eq!(
        restarted
            .state()
            .campaigns
            .values()
            .next()
            .ok_or("original campaign")?
            .inventory(),
        crypto_domain::num::Qty(1_00000000)
    );
    let analysis_capabilities = restarted.state().capabilities.clone();
    assert_ne!(
        analysis_capabilities.get(&orderbook),
        Some(&crypto_domain::capability::CapabilityState::Recovering)
    );
    assert!(restarted.restore_current_positions(&reader, root.path(), limits().artifact)?);
    assert_eq!(restarted.state().retention_audit.line, 2);
    assert_eq!(
        restarted.state().capabilities,
        analysis_capabilities,
        "market capabilities stay paired with the analysis lanes, not the older position row"
    );
    let cursor = inputs.read_recovered_cursor()?;
    let mut changed =
        crate::live::recorder::inputs::DecisionInputs::new(Ts(SYNTH_START), input_policy())?;
    let mut forged = audit;
    forged.record.job_id.push_str("-changed");
    changed.append_control(
        crate::kernel::event::EventPayload::RetentionAudit(forged),
        now,
        1,
    )?;
    assert!(
        changed
            .reconcile_confirmed_retention(&reader, restarted.state().retention_audit, now)
            .is_err()
    );
    assert_eq!(
        changed.pending_count(),
        1,
        "unproven facts are never discarded"
    );
    inputs.reconcile_confirmed_retention(&reader, restarted.state().retention_audit, now)?;
    assert_eq!(inputs.pending_count(), 0);
    assert_eq!(
        inputs.read_recovered_cursor()?,
        cursor,
        "economic ACK cannot fast-forward market analysis"
    );
    assert_eq!(
        restarted.state().build_summary(),
        expected,
        "analysis restoration cannot resurrect a closed position"
    );
    restarted.replace_sink(Some(Box::new(WriterSink {
        writer: kernel_fixture::open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    })));
    let bar = kernel_fixture::minute_bar(SYNTH_START, 100.0, 110.0, 90.0, 100.0)?;
    let mut fields = bar.into_fields();
    fields.late = true;
    let step = kernel_fixture::bars_step(
        Ts(SYNTH_START + 3 * MINUTE),
        &[crypto_domain::bar::Bar::try_from(fields)?],
    )?;
    let marks = [crate::kernel::position_resume::CurrentMark {
        symbol: crypto_domain::symbol::Symbol::BTC,
        price: crypto_domain::num::Px(60_00000000),
        source_at: step.batch.decision_at,
        basis: crypto_shadow::protection::JudgeBasis::MarkSampled,
    }];
    let rows = restored_core.execute_decision_cut_with_current_quotes(
        &mut restarted,
        &mut sink,
        &step,
        &marks,
        &[],
    )?;
    assert_eq!(
        restarted
            .read_native_minute_tails()
            .get(&crypto_domain::symbol::Symbol::BTC),
        Some(&Some(Ts(SYNTH_START + MINUTE))),
        "the ordinary analysis path consumes the next native minute"
    );
    assert_eq!(
        restarted
            .state()
            .campaigns
            .values()
            .next()
            .ok_or("closed campaign")?
            .inventory(),
        crypto_domain::num::Qty(0)
    );
    assert_eq!(
        restarted.state().authority.mode,
        crypto_domain::authority::KillMode::Entries
    );
    assert!(
        !rows
            .iter()
            .any(|row| row.kind == crypto_domain::transition::DurableTransitionKind::FillObserved),
        "the old stop cannot fill twice while analysis resumes"
    );
    assert_current_quote_cut_preserves_stop_fact()?;
    Ok(())
}

fn resume_audit() -> crypto_store::retention::RetentionAuditFact {
    use crypto_store::retention::*;
    crypto_store::retention::RetentionAuditFact {
        previous: RetentionAuditCursor::default(),
        record: RetentionAppliedRecord {
            action: RetentionAction::Archived,
            policy_id: "isolated-restart-audit".into(),
            class: RetentionClass::SorPermanent,
            source_role: SourceRole::Original,
            job_id: "original-pending-audit".into(),
            src_paths: vec!["original.arrows".into()],
            src_bytes: 100,
            logical_hash: Digest32([1; 32]).to_hex(),
            dst_path: "archive.parquet".into(),
            dst_sha256: Digest32([2; 32]).to_hex(),
            bytes_before: 100,
            bytes_after: 200,
            tier: "WARM".into(),
            prev_sha256: Digest32([0; 32]).to_hex(),
            at_ms: SYNTH_START / 1000 - 10,
            checkpoint_retirement: None,
        },
    }
}

fn assert_current_quote_cut_preserves_stop_fact() -> Fallible<()> {
    let root = tempfile::Builder::new()
        .prefix("crypto-current-stop-cut-")
        .tempdir()?;
    let config = config()?;
    let path = root.path().join("ledger.sqlite3");
    let writer = kernel_fixture::open_ledger_writer(&path, config.run_key)?;
    let mut kernel = Kernel::create_owned(
        &config,
        sources()?,
        Some(Box::new(WriterSink {
            writer,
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
    let at = Ts(SYNTH_START + MINUTE);
    let bar = kernel_fixture::minute_bar(SYNTH_START, 100.0, 110.0, 90.0, 100.0)?;
    let step = kernel_fixture::bars_step(at, &[bar])?;
    let marks = [crate::kernel::position_resume::CurrentMark {
        symbol: crypto_domain::symbol::Symbol::BTC,
        price: crypto_domain::num::Px(70_00000000),
        source_at: at,
        basis: crypto_shadow::protection::JudgeBasis::MarkSampled,
    }];
    let mut core = RecorderCore::new(
        LivePolicy::initial(),
        RecorderPolicy::initial(),
        Ts(SYNTH_START),
    );
    let mut sink = store(root.path())?;
    let rows =
        core.execute_decision_cut_with_current_quotes(&mut kernel, &mut sink, &step, &marks, &[])?;
    let campaign = kernel.state().campaigns.values().next().ok_or("campaign")?;
    assert_eq!(campaign.inventory(), crypto_domain::num::Qty(0));
    assert!(
        campaign.step_facts.realtime_stop_filled,
        "minute initialization cannot erase the current stop fact"
    );
    assert_eq!(rows.iter().filter(|row| row.kind == crypto_domain::transition::DurableTransitionKind::FillObserved).count(), 1);
    assert_eq!(
        rows.iter()
            .filter(|row| row.kind
                == crypto_domain::transition::DurableTransitionKind::AccountingBoundary)
            .count(),
        1
    );
    assert!(kernel.confirmation().failed.is_none());
    assert_eq!(kernel.confirmation().pending_boundaries, 0);
    Ok(())
}

fn assert_current_position_cycle(flatten: bool) -> Fallible<()> {
    let root = tempfile::Builder::new()
        .prefix("crypto-position-resume-")
        .tempdir()?;
    let config = config()?;
    let path = root.path().join("ledger.sqlite3");
    let mut writer = kernel_fixture::open_ledger_writer(&path, config.run_key)?;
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
    let snapshot = state.capture_snapshot(
        &config,
        Ts(SYNTH_START),
        crate::kernel::position_resume::limits(),
    )?;
    let file = crypto_store::checkpoint::write_checkpoint(
        root.path(),
        "state/positions",
        &snapshot,
        limits().artifact,
    )?;
    writer.append_position_checkpoint(
        file,
        Ts(SYNTH_START),
        serde_json::to_vec(&snapshot)?,
        Watermark::W0,
    )?;
    drop(writer);
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let mut kernel = Kernel::create(&config, Vec::new(), None)?;
    assert!(kernel.restore_current_positions(&reader, root.path(), limits().artifact)?);
    assert_eq!(
        kernel
            .state()
            .campaigns
            .values()
            .next()
            .ok_or("held campaign")?
            .inventory(),
        crypto_domain::num::Qty(1_00000000)
    );
    let writer = kernel_fixture::open_ledger_writer(&path, config.run_key)?;
    kernel.replace_sink(Some(Box::new(WriterSink {
        writer,
        watermark: Watermark::W0,
    })));
    let now = Ts(SYNTH_START + 2 * MINUTE + Dur::SECOND.0);
    assert!(
        kernel
            .protect_current_mark(
                crypto_domain::symbol::Symbol::BTC,
                crypto_domain::num::Px(100_00000000),
                now,
                now,
                crypto_shadow::protection::JudgeBasis::MarkSampled
            )?
            .is_empty()
    );
    let held_tail = reader.verify()?;
    let rows = if flatten {
        let body = crate::kernel::event::EventPayload::Operator(
            crypto_domain::authority::OperatorCommand::try_from(
                crypto_domain::authority::OperatorCommandFields {
                    seq: 1,
                    nonce: "resume-flatten".into(),
                    command: crypto_domain::authority::OperatorCommandKind::KillFlatten,
                    reason: "isolated restart contract".into(),
                    requested_by: "fixture".into(),
                    requested_at_us: now,
                },
            )?,
        );
        let envelope = crate::kernel::event::build_envelope(
            crate::kernel::event::EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: None,
                source_event_time: Some(now),
                available_at: now,
                ingest_seq: Some(1),
                provenance: crypto_domain::envelope::Provenance::ADirect,
            },
            &body,
        )?;
        let barrier = crypto_domain::step::BarrierClosed::try_from(
            crypto_domain::step::BarrierClosedFields {
                boundary: Ts(now.0.div_euclid(MINUTE) * MINUTE),
                present_mask: Default::default(),
                closed_at: now,
            },
        )?;
        let batch = crypto_data::barrier::build_step_batch(
            barrier,
            vec![crypto_data::barrier::ClassifiedEvent {
                envelope: envelope.clone(),
                class: body.class(),
                tf: None,
            }],
        )?;
        let payloads = std::collections::BTreeMap::from([(envelope.event_id, body)]);
        let rows = kernel.apply_position_step(
            now,
            Some((&batch, &payloads)),
            &[],
            &[crate::kernel::position_resume::CurrentTrade {
                symbol: crypto_domain::symbol::Symbol::BTC,
                price: crypto_domain::num::Px(100_00000000),
                source_at: now,
            }],
        )?;
        assert_eq!(
            kernel.state().authority.mode,
            crypto_domain::authority::KillMode::Flatten
        );
        assert!(kernel.state().exits.is_empty());
        rows
    } else {
        kernel.protect_current_mark(
            crypto_domain::symbol::Symbol::BTC,
            crypto_domain::num::Px(70_00000000),
            now,
            now,
            crypto_shadow::protection::JudgeBasis::MarkSampled,
        )?
    };
    assert!(
        rows.iter()
            .any(|row| row.kind == crypto_domain::transition::DurableTransitionKind::FillObserved)
    );
    assert_eq!(
        kernel
            .state()
            .campaigns
            .values()
            .next()
            .ok_or("closed campaign")?
            .inventory(),
        crypto_domain::num::Qty(0)
    );
    assert!(reader.verify()?.last_seq > held_tail.last_seq);
    let expected = kernel.state().build_summary();
    let tail = reader.verify()?;
    drop(kernel);
    let mut restarted = Kernel::create(&config, Vec::new(), None)?;
    assert!(restarted.restore_current_positions(&reader, root.path(), limits().artifact)?);
    assert_eq!(restarted.state().build_summary(), expected);
    let writer = kernel_fixture::open_ledger_writer(&path, config.run_key)?;
    restarted.replace_sink(Some(Box::new(WriterSink {
        writer,
        watermark: Watermark::W0,
    })));
    assert!(
        restarted
            .protect_current_mark(
                crypto_domain::symbol::Symbol::BTC,
                crypto_domain::num::Px(60_00000000),
                Ts(now.0 + Dur::SECOND.0),
                Ts(now.0 + Dur::SECOND.0),
                crypto_shadow::protection::JudgeBasis::MarkSampled
            )?
            .is_empty()
    );
    assert_eq!(
        reader.verify()?,
        tail,
        "second restart cannot book the same stop again"
    );
    Ok(())
}

fn recover<'a>(
    config: &'a KernelConfig,
    root: &std::path::Path,
    ledger: &LedgerReader,
    checkpoint_seq: u64,
    policy: &ResidentPolicy,
) -> Fallible<crate::live::recorder::checkpoint::recovery::RecorderRecovery<'a>> {
    let tape = TapeReader::open(&root.join("tape"))?;
    let end = tape
        .records()
        .try_fold(0, |_, row| row.map(|row| row.tape_seq))?;
    Ok(crate::live::recorder::checkpoint::recovery::recover_recorder_from_checkpoint_guarded_observed(
        config, sources()?, &crate::recovery::full_state::CheckpointRecovery {
            read_control: Default::default(), ledger, checkpoint_root: root, checkpoint_seq,
            tape: &tape, tape_range: Some((1,end)), artifact_limits: limits().artifact, kernel_limits: limits().kernel,
        }, Ts(SYNTH_START), policy, limits().live, &guard(root)?,
        super::super::command::read_resident_inbox_limits(),
    )?)
}

fn assert_restart_cycle(stop_in_market: bool) -> Fallible<()> {
    let root = tempfile::Builder::new()
        .prefix("crypto-restart-")
        .tempdir()?;
    std::fs::create_dir(root.path().join("lake"))?;
    let config = config()?;
    let path = root.path().join("ledger.sqlite3");
    let writer = WriterSink {
        writer: kernel_fixture::open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    };
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(Box::new(writer)))?;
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
    let original = serde_json::to_vec(&state.capture_snapshot(
        &config,
        Ts(SYNTH_START),
        limits().kernel.campaign,
    )?)?;
    kernel.restore_state(state, *kernel.chain(), None);
    let mut core = RecorderCore::new(
        LivePolicy::initial(),
        RecorderPolicy::initial(),
        Ts(SYNTH_START),
    );
    let mut sink = store(root.path())?;
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    let arm = Ts(SYNTH_START + Dur::SECOND.0);
    session.arm_closed_minute_catchup(&mut core, arm)?;
    let pointer =
        session.record_store_checkpoint(&mut core, &sink, root.path(), "state", arm, limits())?;
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let checkpoint_seq = ledger.verify()?.last_seq;
    let before = ledger.checkpoints()?;
    let mut services = services(root.path())?;
    let now = Ts(SYNTH_START + 2 * MINUTE + Dur::SECOND.0);
    services.bind_checkpoint_basis(&pointer, now, &CheckpointReadControl::default())?;
    assert!(!services.checkpoint_due(now));
    assert!(!services.checkpoint_due(Ts(now.0 + Dur::HOUR.0 - 1)));
    assert!(services.checkpoint_due(Ts(now.0 + Dur::HOUR.0)));
    assert_eq!(services.checkpoint_writes, 0);
    assert_eq!(
        services.last_checkpoint, None,
        "boot scheduling cannot fabricate a checkpoint time"
    );
    assert!(services.last_checkpoint_file.is_none());
    let mut consumer = FreshResidentSession {
        session: &mut session,
        services: &mut services,
    };
    let command = consumer.prepare_closed_minute_command(&mut core, &mut sink, now)?;
    let ClosedMinutePollCommand::Range(range) = command else {
        return Err("bounded Range required".into());
    };
    assert_eq!(range.start, Ts(SYNTH_START));
    assert_eq!(range.end, Ts(SYNTH_START + MINUTE));
    let pending = consumer
        .session
        .read_closed_minute_catchup_proof()?
        .ok_or("active startup proof")?;
    assert!(pending.admission.is_some());
    let end = sink.tape_writer().next_seq() - 1;
    assert_eq!(
        consumer.prepare_closed_minute_command(&mut core, &mut sink, now)?,
        command
    );
    assert_eq!(
        sink.tape_writer().next_seq() - 1,
        end,
        "retry reuses the original durable marker"
    );
    assert_eq!(ledger.checkpoints()?, before);
    assert_eq!(consumer.services.checkpoint_writes, 0);
    drop(consumer);
    drop(session);
    drop(kernel);
    drop(core);
    sink.seal_for_restart()?;
    let policy = ResidentPolicy {
        stream: sources()?[0].limits,
        inputs: input_policy(),
        live: LivePolicy::initial(),
        recorder: RecorderPolicy::initial(),
    };
    let recovered = recover(&config, root.path(), &ledger, checkpoint_seq, &policy)?;
    assert!(
        recovered
            .required_publication_start()
            .is_some_and(|start| start <= pending.start),
        "publication history must cover the reused startup proof from its start"
    );
    assert_eq!(
        serde_json::to_vec(&recovered.kernel().state().capture_snapshot(
            &config,
            Ts(SYNTH_START),
            limits().kernel.campaign
        )?)?,
        original
    );
    let pending_after = recovered.durable_pending_snapshot(now, limits().live)?;
    assert_eq!(
        pending_after
            .catchup
            .as_ref()
            .and_then(|proof| proof.read_command()),
        Some(command)
    );
    assert_eq!(
        pending_after.catchup.and_then(|proof| proof.admission),
        pending.admission
    );
    assert_eq!(ledger.checkpoints()?, before);
    // Recovered active proof does not require a second startup checkpoint before HTTP.
    let history = PublicationHistory::load(
        &PublicationRequest {
            lake_root: &root.path().join("lake"),
            window: StagingWindow {
                t0_us: SYNTH_START,
                t1_us: now.0.div_euclid(MINUTE) * MINUTE,
            },
            cutoff_us: now.0,
            budget: PublicationBudget {
                max_rows: 1000,
                max_files: 100,
                max_jobs: 100,
                max_bytes: 64 << 20,
            },
        },
        &Allow,
    )?;
    let market =
        recovered.begin_market_reconciliation(store(root.path())?, history, now, limits().live)?;
    let writer = WriterSink {
        writer: kernel_fixture::open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    };
    let mut run = RecoveryDecisionRun::new(market, writer)?;
    if stop_in_market {
        let tail = ledger.verify()?;
        run.seal_for_restart(now)?;
        assert_eq!(
            run.phase(),
            crate::live::recorder::checkpoint::recovery::RecoveryRunPhase::Closed
        );
        drop(run);
        let second = recover(&config, root.path(), &ledger, checkpoint_seq, &policy)?;
        assert_eq!(
            second.kernel().state().campaigns[&kernel_fixture::CAMPAIGN]
                .inventory()
                .0,
            1_00000000
        );
        assert_eq!(
            second
                .durable_pending_snapshot(now, limits().live)?
                .catchup
                .and_then(|proof| proof.admission),
            pending.admission
        );
        assert_eq!(ledger.verify()?, tail);
        assert_eq!(ledger.checkpoints()?, before);
        return Ok(());
    }
    let covered = Ts(now.0 + 65 * Dur::SECOND.0);
    for symbol in CORE_SYMBOLS {
        let request = PublicRestRequest::agg_trades(
            symbol,
            None,
            LivePolicy::initial().rest_poll.agg_trades_limit,
        )?;
        let frames = crate::live::normalize::rest::decode_rest_body(&request, b"[]", covered)?;
        run.apply_input(IngestInput::RestPolled {
            endpoint: RestEndpoint::AggTrades,
            symbol,
            frames,
            at: covered,
            trade_poll: Some(crate::live::ingest::AggTradePollReceipt {
                limit: LivePolicy::initial().rest_poll.agg_trades_limit,
                pages: vec![crate::live::ingest::AggTradePageReceipt {
                    from_id: None,
                    first_id: None,
                    last_id: None,
                    row_count: 0,
                    requested_at: covered,
                    received_at: covered,
                }],
            }),
        })?;
    }
    run.evaluate(covered)?;
    assert!(run.prepare_resident_catchup(covered)?);
    assert!(!run.requires_resident_catchup_checkpoint());
    assert_eq!(ledger.checkpoints()?, before);
    let received = Ts(covered.0 + Dur::SECOND.0);
    {
        let mut driver = ResidentRecovery {
            recovery: &mut run,
            services: &mut services,
        };
        assert_eq!(driver.prepare_closed_minute_poll(covered)?, command);
        for endpoint in [RestEndpoint::Klines1m, RestEndpoint::MarkPriceKlines1m] {
            for symbol in CORE_SYMBOLS {
                let request = PublicRestRequest::closed_minutes(endpoint, symbol, range)?;
                let body = serde_json::json!([[
                    range.start.0 / 1000,
                    "100",
                    "100",
                    "60",
                    "70",
                    "1",
                    range.end.0 / 1000 - 1,
                    "70",
                    1,
                    "0.5",
                    "35",
                    "0"
                ]]);
                driver.apply_input(IngestInput::RestPolled {
                    endpoint,
                    symbol,
                    at: received,
                    trade_poll: None,
                    frames: crate::live::normalize::rest::decode_rest_body(
                        &request,
                        body.to_string().as_bytes(),
                        received,
                    )?,
                })?;
            }
        }
        let after = Ts(received.0 + 3 * Dur::SECOND.0);
        driver.evaluate(after)?;
        driver.advance(after)?;
    }
    assert_eq!(
        run.kernel()?.state().campaigns[&kernel_fixture::CAMPAIGN]
            .inventory()
            .0,
        0,
        "the restored stop must reduce the existing position before analysis readiness"
    );
    assert_eq!(
        ledger.checkpoints()?,
        before,
        "protective execution needs no admission snapshot"
    );
    let expected = run.kernel()?.read_economic_report()?;
    let committed = ledger.verify()?;
    let after = Ts(received.0 + 3 * Dur::SECOND.0);
    let mut bounded = limits();
    bounded.artifact.max_file_bytes = 8192;
    bounded.artifact.max_frame_bytes = 8192;
    bounded.artifact.frame_rows = 64;
    bounded.artifact.frame_text_bytes = 1024;
    bounded.artifact.max_scalar_bytes = 1024;
    let refused = run.record_store_checkpoint(root.path(), "refused", after, bounded);
    assert!(
        matches!(&refused, Err(LiveError::CheckpointBudget)),
        "{refused:?}"
    );
    services.acknowledge_periodic_checkpoint(after, refused)?;
    assert_eq!(services.checkpoint_deferred_at, Some(after));
    assert_eq!(services.checkpoint_writes, 0);
    assert_eq!(services.last_checkpoint, None);
    assert!(!services.checkpoint_due(after));
    assert_eq!(ledger.verify()?, committed);
    assert_eq!(std::fs::read_dir(root.path().join("refused"))?.count(), 0);
    run.seal_for_restart(after)?;
    assert_eq!(
        run.phase(),
        crate::live::recorder::checkpoint::recovery::RecoveryRunPhase::Closed
    );
    assert_eq!(
        ledger.checkpoints()?,
        before,
        "stop must not require another full snapshot"
    );
    drop(run);
    let second = recover(&config, root.path(), &ledger, checkpoint_seq, &policy)?;
    assert_eq!(second.kernel().read_economic_report()?, expected);
    assert_eq!(
        second.kernel().state().campaigns[&kernel_fixture::CAMPAIGN]
            .inventory()
            .0,
        0
    );
    assert_eq!(
        ledger.verify()?,
        committed,
        "another restart cannot repeat the protective fill"
    );
    Ok(())
}

/// The genesis initial checkpoint (and any capture taken during catch-up) holds an active startup
/// proof. Position resume must reuse it like the common recovery owner; arming a second proof
/// refused the 2026-10-10 17:45 restart ("consumed seed cannot reconstruct its original tail").
#[test]
fn position_restart_reuses_the_active_startup_proof_of_its_checkpoint() -> Fallible<()> {
    let root = tempfile::Builder::new()
        .prefix("crypto-restart-")
        .tempdir()?;
    std::fs::create_dir(root.path().join("lake"))?;
    let config = config()?;
    let path = root.path().join("ledger.sqlite3");
    let writer = WriterSink {
        writer: kernel_fixture::open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    };
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(Box::new(writer)))?;
    let mut core = RecorderCore::new(
        LivePolicy::initial(),
        RecorderPolicy::initial(),
        Ts(SYNTH_START),
    );
    let sink = store(root.path())?;
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    let arm = Ts(SYNTH_START + Dur::SECOND.0);
    session.arm_closed_minute_catchup(&mut core, arm)?;
    let armed = session
        .read_closed_minute_catchup_proof()?
        .ok_or("armed startup proof")?;
    session.record_store_checkpoint(&mut core, &sink, root.path(), "state", arm, limits())?;
    drop(session);
    drop(kernel);
    drop(core);
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let seq = ledger.verify()?.last_seq;
    let control = CheckpointReadControl::default();
    let loaded = crate::kernel::snapshot::artifact::read_kernel_checkpoint_with_companion_bounded_controlled::<
        crate::live::recorder::checkpoint::RecorderCompanion,
    >(
        root.path(),
        &ledger,
        seq,
        config.run_key,
        limits().artifact,
        limits().kernel.owner,
        &control,
    )?;
    let (checkpoint, companion) = loaded.into_parts();
    let policy = ResidentPolicy {
        stream: sources()?[0].limits,
        inputs: input_policy(),
        live: LivePolicy::initial(),
        recorder: RecorderPolicy::initial(),
    };
    let (mut core, session, _) = crate::live::recorder::checkpoint::prepare_owners(
        &checkpoint,
        companion,
        Ts(SYNTH_START),
        &policy,
        limits().live,
    )?;
    let mut inputs = session.into_checkpoint_inputs();
    let kernel = Kernel::restore_captured_owned_state_controlled(
        &config,
        sources()?,
        checkpoint.into_captured(),
        &ledger,
        seq,
        limits().kernel,
        &control,
    )?;
    let started = Ts(SYNTH_START + 2 * MINUTE);
    super::super::command::arm_restart_catchup(&kernel, &mut core, &mut inputs, started)?;
    assert!(inputs.is_catchup_active());
    assert_eq!(inputs.read_catchup_proof(), Some(&armed));
    Ok(())
}

/// Committed checkpoints rotate: the basis, the restored checkpoint until it is superseded and
/// the latest two stay; every other resident checkpoint file is journaled and removed.
#[test]
fn committed_checkpoints_keep_the_latest_two_and_their_basis() -> Fallible<()> {
    let root = tempfile::Builder::new()
        .prefix("crypto-retire-")
        .tempdir()?;
    let config = config()?;
    let path = root.path().join("ledger.sqlite3");
    let writer = WriterSink {
        writer: kernel_fixture::open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    };
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(Box::new(writer)))?;
    let mut core = RecorderCore::new(
        LivePolicy::initial(),
        RecorderPolicy::initial(),
        Ts(SYNTH_START),
    );
    let sink = store(root.path())?;
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), input_policy())?;
    let arm = Ts(SYNTH_START + Dur::SECOND.0);
    session.arm_closed_minute_catchup(&mut core, arm)?;
    let basis =
        session.record_store_checkpoint(&mut core, &sink, root.path(), "state", arm, limits())?;
    let mut services = services(root.path())?;
    services.bind_checkpoint_basis(&basis, arm, &CheckpointReadControl::default())?;
    let stale = |name: char, dir: &str| -> Fallible<crypto_store::ledger::CheckpointFile> {
        let relative = format!("{dir}/{}.cpipc", name.to_string().repeat(64));
        let file = root.path().join(&relative);
        std::fs::create_dir_all(file.parent().ok_or("parent")?)?;
        std::fs::write(&file, b"old")?;
        Ok(crypto_store::ledger::CheckpointFile {
            sha256: Digest32([9; 32]),
            path: relative,
            bytes: 3,
        })
    };
    // Each committed file is written immediately before its acknowledgement, as in operation.
    let leftover = stale('1', "state")?;
    let original = stale('5', "state/original")?;
    let at = |minutes: i64| Ts(SYNTH_START + minutes * MINUTE);
    let first = stale('2', "state/position-analysis")?;
    services.acknowledge_checkpoint(at(10), first.clone())?;
    let exists = |file: &crypto_store::ledger::CheckpointFile| root.path().join(&file.path).exists();
    assert!(!exists(&leftover), "an unretained earlier file is retired");
    assert!(exists(&basis) && exists(&first));
    let second = stale('3', "state")?;
    services.acknowledge_checkpoint(at(20), second.clone())?;
    assert!(exists(&basis), "basis {}", basis.path);
    assert!(exists(&first), "first {}", first.path);
    assert!(exists(&second), "second {}", second.path);
    let third = stale('4', "state")?;
    services.acknowledge_checkpoint(at(30), third.clone())?;
    assert!(!exists(&first), "the third commit supersedes the first");
    assert!(exists(&basis) && exists(&second) && exists(&third) && exists(&original));
    let report = services.read_checkpoint_report();
    assert_eq!(report["retained"], 2);
    assert_eq!(report["retired"], 2);
    assert_eq!(report["retirement_error"], serde_json::Value::Null);
    let journal = crypto_store::checkpoint::read_retired_checkpoints(root.path(), "state")?;
    assert_eq!(
        journal,
        [leftover.path, first.path].into_iter().collect::<std::collections::BTreeSet<_>>()
    );
    Ok(())
}
