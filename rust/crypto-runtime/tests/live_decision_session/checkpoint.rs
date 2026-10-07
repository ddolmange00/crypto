//! Joint physical checkpoint replaces all owners, including post-decision pending observations.
#[path = "checkpoint/market_recovery.rs"]
mod market_recovery;
#[path = "checkpoint/partial.rs"]
mod partial;
#[path = "checkpoint/recovery.rs"]
mod recovery;
#[path = "checkpoint/refusal.rs"]
mod refusal;
#[path = "checkpoint/restart.rs"]
mod restart;
#[path = "checkpoint/sink_buffers.rs"]
mod sink_buffers;

use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::kernel::snapshot::KernelSnapshotLimits;
use crypto_runtime::kernel::snapshot::artifact::read_kernel_checkpoint;
use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
use crypto_runtime::live::recorder::checkpoint::{
    RecorderCheckpointLimits, read_recorder_checkpoint,
};
use crypto_runtime::live::recorder::inputs::DecisionInputsSnapshot;
use crypto_runtime::live::recorder::resident::ResidentPolicy;
use crypto_shadow::protection::ProtectionSnapshotLimits;
use crypto_store::checkpoint::CheckpointLimits;

fn limits() -> RecorderCheckpointLimits {
    RecorderCheckpointLimits {
        artifact: CheckpointLimits {
            max_file_bytes: 64 << 20,
            max_frame_bytes: 4 << 20,
            max_frame_uncompressed_bytes: 4 << 20,
            max_tokens: 1_000_000,
            max_text_bytes: 32 << 20,
            max_scalar_bytes: 65536,
            max_depth: 128,
            frame_rows: 4096,
            frame_text_bytes: 65536,
        },
        kernel: KernelSnapshotLimits {
            owner: SnapshotLimits {
                max_entries: 100_000,
                max_string_bytes: 100_000,
            },
            campaign: CampaignSnapshotLimits {
                max_entries: 100_000,
                max_string_bytes: 100_000,
                protection: ProtectionSnapshotLimits {
                    max_pending_minutes: 1000,
                    max_line_history: 1000,
                    max_filled_versions: 1000,
                },
            },
        },
        live: SnapshotLimits {
            max_entries: 100_000,
            max_string_bytes: 100_000,
        },
    }
}

fn resident_policy() -> ResidentPolicy {
    ResidentPolicy {
        stream: StreamLimits {
            max_bars_per_tf: 1024,
            max_zones: 4096,
            max_revisions: 16384,
            max_live_members: 4096,
        },
        inputs: policy(),
        live: LivePolicy::initial(),
        recorder: RecorderPolicy::initial(),
    }
}

fn assert_pending_bar_sources(
    inputs: &DecisionInputsSnapshot,
    symbol: Symbol,
    open: Ts,
    receipt: Ts,
) -> Fallible<()> {
    let bar = inputs
        .pending
        .iter()
        .find(|pending| {
            pending.envelope.symbol == Some(symbol)
                && matches!(&pending.body, EventPayload::Bar(bar) if bar.open_time == open)
        })
        .ok_or("original pending R1 bar")?;
    let minute = inputs.pending.iter().find(|pending| {
        pending.envelope.symbol == Some(symbol)
            && matches!(&pending.body, EventPayload::Liquidation(
                crypto_runtime::kernel::event::LiquidationFact::Minute { open_time, received_at, .. }
            ) if *open_time == open && *received_at == receipt)
    }).ok_or("original pending R1 liquidation source")?;
    for pending in [bar, minute] {
        assert_eq!(pending.close, Ts(open.0 + MINUTE));
        assert_eq!(pending.envelope.source_event_time, Some(open));
        assert_eq!(pending.envelope.received_at, receipt);
        assert_eq!(pending.envelope.available_at, receipt);
        assert_eq!(pending.envelope.stream.as_str(), "R1");
    }
    assert!(
        bar.envelope.ingest_seq.ok_or("bar sequence")?
            < minute.envelope.ingest_seq.ok_or("minute sequence")?
    );
    assert_ne!(bar.envelope.event_id, minute.envelope.event_id);
    Ok(())
}

fn pending_sequences(inputs: &DecisionInputsSnapshot) -> Fallible<Vec<u64>> {
    inputs
        .pending
        .iter()
        .map(|pending| {
            pending
                .envelope
                .ingest_seq
                .ok_or_else(|| "original pending sequence".into())
        })
        .collect()
}

fn prefix(
    core: &mut RecorderCore,
    session: &mut DecisionSession<'_, '_>,
    sink: &mut AcceptCut,
) -> Fallible<()> {
    feed(
        core,
        session,
        IngestInput::WsConnected {
            route: WsRoute::Market,
            epoch: 1,
            pairs: BTreeSet::from([(Symbol::BTC, WsStreamKind::MarkPrice1s)]),
            at: Ts(SYNTH_START - MINUTE),
        },
    )?;
    for offset in [-50, 10] {
        feed(
            core,
            session,
            ws_sample(Ts(SYNTH_START + offset * Dur::SECOND.0), "101"),
        )?;
    }
    for (index, symbol) in CORE_SYMBOLS.into_iter().enumerate() {
        feed(
            core,
            session,
            rest_bar(
                symbol,
                Ts(SYNTH_START),
                Ts(SYNTH_START + MINUTE + 1000 * (index as i64 + 1)),
                "101",
            )?,
        )?;
    }
    assert!(session.execute_ready(core, sink, Ts(SYNTH_START + MINUTE + 3 * Dur::SECOND.0))?);
    assert_eq!(session.committed_cuts(), 1);
    // This closes the prior observed mark after its decision and opens the next mark minute.
    feed(
        core,
        session,
        ws_sample(Ts(SYNTH_START + MINUTE + 10 * Dur::SECOND.0), "105"),
    )?;
    feed(
        core,
        session,
        rest_bar(
            Symbol::BTC,
            Ts(SYNTH_START + MINUTE),
            Ts(SYNTH_START + 2 * MINUTE + Dur::SECOND.0),
            "102",
        )?,
    )?;
    let pending = session
        .capture_snapshot_checked(
            core,
            Ts(SYNTH_START + 2 * MINUTE + Dur::SECOND.0),
            limits().live,
        )?
        .inputs;
    assert_eq!(pending.pending.len(), 3);
    assert_eq!(
        pending
            .pending
            .iter()
            .filter(|p| matches!(p.body, EventPayload::Mark(_)))
            .count(),
        1
    );
    assert_pending_bar_sources(
        &pending,
        Symbol::BTC,
        Ts(SYNTH_START + MINUTE),
        Ts(SYNTH_START + 2 * MINUTE + Dur::SECOND.0),
    )?;
    Ok(())
}

fn suffix(
    core: &mut RecorderCore,
    session: &mut DecisionSession<'_, '_>,
    sink: &mut AcceptCut,
    cutoff: Ts,
) -> Fallible<()> {
    let mut next = ws_sample(Ts(SYNTH_START + MINUTE + 40 * Dur::SECOND.0), "108");
    if let IngestInput::WsFrame { delivery, .. } = &mut next {
        delivery.received_at = Ts(cutoff.0 + 500_000);
    }
    feed(core, session, next)?;
    core.evaluate(Ts(cutoff.0 + 500_000), &mut Capture)?;
    assert!(session.execute_ready(core, sink, Ts(SYNTH_START + 2 * MINUTE + 3 * Dur::SECOND.0))?);
    for (index, symbol) in CORE_SYMBOLS.into_iter().enumerate() {
        feed(
            core,
            session,
            rest_bar(
                symbol,
                Ts(SYNTH_START + 2 * MINUTE),
                Ts(SYNTH_START + 3 * MINUTE + 1000 * (index as i64 + 1)),
                "103",
            )?,
        )?;
    }
    let final_at = Ts(SYNTH_START + 3 * MINUTE + 3 * Dur::SECOND.0);
    core.evaluate(final_at, &mut Capture)?;
    assert!(session.execute_ready(core, sink, final_at)?);
    assert_eq!(session.committed_cuts(), 3);
    assert_eq!(session.pending_count(), 0);
    Ok(())
}

pub(super) fn writer(path: &Path, config: &KernelConfig) -> Fallible<Box<WriterSink>> {
    Ok(Box::new(WriterSink {
        writer: open_ledger_writer(path, config.run_key)?,
        watermark: Watermark::W0,
    }))
}

#[test]
fn joint_artifact_fresh_owners_preserve_pending_mark_and_native_tape_hash_summary() -> Fallible<()>
{
    let config = kernel_config()?;
    let dir = tempfile::Builder::new()
        .prefix("live_joint_checkpoint_")
        .tempdir()?;
    let native_root = dir.path().join("native");
    let restored_root = dir.path().join("restored");
    std::fs::create_dir_all(&native_root)?;
    std::fs::create_dir_all(&restored_root)?;
    let native_ledger = native_root.join("ledger.sqlite3");
    let restored_ledger = restored_root.join("ledger.sqlite3");
    let mut native =
        Kernel::create_owned(&config, sources()?, Some(writer(&native_ledger, &config)?))?;
    let mut abandoned = Kernel::create_owned(
        &config,
        sources()?,
        Some(writer(&restored_ledger, &config)?),
    )?;
    let mut native_core = core();
    let mut abandoned_core = core();
    let mut native_sink = AcceptCut::new()?;
    let mut restored_sink = AcceptCut::new()?;
    let cutoff = Ts(SYNTH_START + 2 * MINUTE + 2 * Dur::SECOND.0);
    let mut native_session = DecisionSession::new(&mut native, Ts(SYNTH_START), policy())?;
    prefix(&mut native_core, &mut native_session, &mut native_sink)?;
    native_session.record_recorder_checkpoint(
        &mut native_core,
        &native_root,
        "state",
        cutoff,
        limits(),
    )?;
    {
        let mut session = DecisionSession::new(&mut abandoned, Ts(SYNTH_START), policy())?;
        prefix(&mut abandoned_core, &mut session, &mut restored_sink)?;
        let capture = session.capture_recorder_checkpoint(&abandoned_core, cutoff, limits())?;
        assert_eq!(capture.observation_at(), cutoff);
        assert!(capture.decision_at().is_some_and(|at| at < cutoff));
        drop(capture);
        session.record_recorder_checkpoint(
            &mut abandoned_core,
            &restored_root,
            "state",
            cutoff,
            limits(),
        )?;
    }
    // All restored-branch native owners are destroyed before any artifact load.
    drop(abandoned_core);
    drop(abandoned);
    let reader = LedgerReader::open(&restored_ledger, &LedgerPolicy::default())?;
    let pointer_seq = reader.verify()?.last_seq;
    let pointers = reader.checkpoints()?;
    let pointer = pointers
        .last()
        .ok_or("checkpoint pointer")?
        .1
        .state
        .as_ref()
        .ok_or("state file")?;
    let artifact_path = restored_root.join(&pointer.path);
    let policy = resident_policy();
    assert!(
        read_kernel_checkpoint(
            &restored_root,
            &reader,
            pointer_seq,
            config.run_key,
            limits().artifact
        )
        .is_err(),
        "kernel-only reader must reject the new companion envelope"
    );
    for damage in 0..4 {
        let mut changed = policy.clone();
        let mut bounds = limits();
        match damage {
            0 => changed.inputs.max_pending_events += 1,
            1 => changed.live.census.recover_hold.0 += 1,
            2 => bounds.live.max_entries = 1,
            _ => {
                bounds.artifact.max_tokens = 1;
                bounds.artifact.frame_rows = 1;
            }
        }
        assert!(
            read_recorder_checkpoint(
                &restored_root,
                &reader,
                pointer_seq,
                config.run_key,
                Ts(SYNTH_START),
                &changed,
                bounds
            )
            .is_err(),
            "policy/budget damage {damage}"
        );
    }
    let original_bytes = std::fs::read(&artifact_path)?;
    assert_eq!(original_bytes.len() as u64, pointer.bytes);
    let mut tampered = original_bytes.clone();
    let last = tampered.last_mut().ok_or("empty artifact")?;
    *last ^= 1;
    std::fs::write(&artifact_path, &tampered)?;
    assert!(
        read_recorder_checkpoint(
            &restored_root,
            &reader,
            pointer_seq,
            config.run_key,
            Ts(SYNTH_START),
            &policy,
            limits()
        )
        .is_err()
    );
    std::fs::write(&artifact_path, &original_bytes[..original_bytes.len() / 2])?;
    assert!(
        read_recorder_checkpoint(
            &restored_root,
            &reader,
            pointer_seq,
            config.run_key,
            Ts(SYNTH_START),
            &policy,
            limits()
        )
        .is_err()
    );
    std::fs::write(&artifact_path, &original_bytes)?;
    assert_eq!(
        reader.verify()?.last_seq,
        pointer_seq,
        "refused reads cannot mutate the ledger"
    );
    let loaded = read_recorder_checkpoint(
        &restored_root,
        &reader,
        pointer_seq,
        config.run_key,
        Ts(SYNTH_START),
        &policy,
        limits(),
    )?;
    assert_eq!(loaded.kernel().completed_steps(), 1);
    assert!(loaded.kernel().captured().sections().captured_at < cutoff);
    let mut tiny_kernel = limits().kernel;
    tiny_kernel.owner.max_entries = 1;
    assert!(
        Kernel::restore_captured_owned_state(
            &config,
            sources()?,
            loaded.kernel().captured().clone(),
            &reader,
            pointer_seq,
            tiny_kernel,
        )
        .is_err()
    );
    {
        // A quiet policy change can produce the same ledger cut; chain equality alone cannot
        // prove that this independently advanced kernel is the artifact's original owner.
        let loaded_again = read_recorder_checkpoint(
            &restored_root,
            &reader,
            pointer_seq,
            config.run_key,
            Ts(SYNTH_START),
            &policy,
            limits(),
        )?;
        let (anchor, checked_core, checked_session, buffers) = loaded_again.into_parts();
        assert!(buffers.is_none());
        let mut wrong_config = config.clone();
        wrong_config.policies.risk.r_fraction.0 += 1;
        let wrong_ledger = dir.path().join("wrong_policy.sqlite3");
        let mut wrong_kernel = Kernel::create_owned(
            &wrong_config,
            sources()?,
            Some(writer(&wrong_ledger, &wrong_config)?),
        )?;
        let mut wrong_core = core();
        let mut wrong_sink = AcceptCut::new()?;
        {
            let mut wrong_session =
                DecisionSession::new(&mut wrong_kernel, Ts(SYNTH_START), super::policy())?;
            prefix(&mut wrong_core, &mut wrong_session, &mut wrong_sink)?;
        }
        assert_eq!(
            wrong_kernel.capture_ledger_snapshot(anchor.captured().sections().captured_at)?,
            anchor.captured().sections().ledger,
            "fixture must reach the same authentic ledger section under its quiet policy change",
        );
        let error = checked_session
            .bind(&mut wrong_kernel, &checked_core)
            .err()
            .ok_or("foreign quiet kernel unexpectedly bound")?;
        assert!(
            error
                .to_string()
                .contains("immutable kernel snapshot binding differs"),
            "{error}"
        );
    }
    let (kernel_state, mut restored_core, prepared, buffers) = loaded.into_parts();
    assert!(buffers.is_none());
    let mut restored = Kernel::restore_captured_owned_state(
        &config,
        sources()?,
        kernel_state.into_captured(),
        &reader,
        pointer_seq,
        limits().kernel,
    )?;
    // There is no ledger suffix beyond the checked physical pointer in this isolated fixture.
    restored.replace_sink(Some(writer(&restored_ledger, &config)?));
    let mut restored_session = prepared.bind(&mut restored, &restored_core)?;
    assert_eq!(restored_session.pending_count(), 3);
    assert_pending_bar_sources(
        &restored_session
            .capture_snapshot_checked(&restored_core, cutoff, limits().live)?
            .inputs,
        Symbol::BTC,
        Ts(SYNTH_START + MINUTE),
        Ts(SYNTH_START + 2 * MINUTE + Dur::SECOND.0),
    )?;
    suffix(
        &mut native_core,
        &mut native_session,
        &mut native_sink,
        cutoff,
    )?;
    suffix(
        &mut restored_core,
        &mut restored_session,
        &mut restored_sink,
        cutoff,
    )?;
    let final_at = Ts(SYNTH_START + 3 * MINUTE + 3 * Dur::SECOND.0);
    assert_eq!(
        native_session.checkpoint_position_checked(final_at)?,
        restored_session.checkpoint_position_checked(final_at)?
    );
    assert_eq!(
        serde_json::to_vec(&native_session.capture_snapshot_checked(
            &native_core,
            final_at,
            limits().live
        )?)?,
        serde_json::to_vec(&restored_session.capture_snapshot_checked(
            &restored_core,
            final_at,
            limits().live
        )?)?
    );
    assert_eq!(
        serde_json::to_vec(&native_core.capture_snapshot_checked(final_at, limits().live)?)?,
        serde_json::to_vec(&restored_core.capture_snapshot_checked(final_at, limits().live)?)?
    );
    drop(native_session);
    drop(restored_session);
    assert_eq!(native.chain(), restored.chain());
    assert_eq!(
        native.state().build_summary(),
        restored.state().build_summary()
    );
    assert_eq!(native_sink.records, restored_sink.records);
    let native_tape = TapeReader::open(native_sink._root.path())?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    let restored_tape = TapeReader::open(restored_sink._root.path())?
        .records()
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        native_tape, restored_tape,
        "original physical Tape rows must match"
    );
    drop(native);
    drop(restored);
    assert_eq!(
        LedgerReader::open(&native_ledger, &LedgerPolicy::default())?
            .verify()?
            .chain,
        reader.verify()?.chain
    );
    Ok(())
}
