//! Native state is written/fsynced as a typed columnar artifact, authenticated against its
//! physical ledger pointer, then restored into a fresh owned kernel with the original seed.
mod kernel_fixture;
use crypto_domain::authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind};
use crypto_domain::bar::Bar;
use crypto_domain::envelope::Provenance;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::producers::StreamLimits;
use crypto_runtime::decision_tape::{decode_positioned_steps, encode_step};
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, build_envelope};
use crypto_runtime::kernel::ledger::WriterSink;
use crypto_runtime::kernel::snapshot::artifact::read_kernel_checkpoint;
use crypto_runtime::kernel::snapshot::{CapturedKernelState, KernelSnapshotLimits};
use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
use crypto_runtime::kernel::{Kernel, OwnedSymbolSource};
use crypto_runtime::recovery::full_state::{
    CheckpointRecovery, recover_owned_kernel_from_checkpoint,
};
use crypto_runtime::replay::context::{ContextSeries, EMPTY_CONTEXT};
use crypto_shadow::protection::ProtectionSnapshotLimits;
use crypto_store::checkpoint::CheckpointLimits;
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, LockOwner, Watermark};
use crypto_store::tape::{TapeOptions, TapePolicy, TapeReader, TapeWriter};
use kernel_fixture::{Fallible, MINUTE, SYNTH_START};

fn limits() -> KernelSnapshotLimits {
    KernelSnapshotLimits {
        owner: SnapshotLimits {
            max_entries: 30_000,
            max_string_bytes: 30_000,
        },
        campaign: CampaignSnapshotLimits {
            max_entries: 30_000,
            max_string_bytes: 30_000,
            protection: ProtectionSnapshotLimits {
                max_pending_minutes: 1000,
                max_line_history: 1000,
                max_filled_versions: 1000,
            },
        },
    }
}
fn file_limits() -> CheckpointLimits {
    CheckpointLimits {
        max_file_bytes: 64 << 20,
        max_frame_bytes: 4 << 20,
        max_frame_uncompressed_bytes: 4 << 20,
        max_tokens: 1_000_000,
        max_text_bytes: 32 << 20,
        max_scalar_bytes: 65536,
        max_depth: 128,
        frame_rows: 4096,
        frame_text_bytes: 65536,
    }
}
fn candle(minute: i64) -> Fallible<Bar> {
    let open = 10_000.0 + (minute % 23) as f64;
    kernel_fixture::minute_bar(
        SYNTH_START + minute * MINUTE,
        open,
        open + 3.0,
        open - 2.0,
        open + 1.0,
    )
}
fn source<'a>(seed: &[Bar], context: &'a ContextSeries) -> Fallible<OwnedSymbolSource<'a>> {
    Ok(OwnedSymbolSource {
        symbol: Symbol::BTC,
        book: kernel_fixture::synthetic_book(seed)?,
        history_start: Ts(SYNTH_START + 15 * MINUTE),
        last_close: Ts(SYNTH_START + 30 * MINUTE),
        context,
        limits: StreamLimits {
            max_bars_per_tf: 32,
            max_zones: 128,
            max_revisions: 1024,
            max_live_members: 128,
        },
    })
}
fn assert_source_refused(
    config: &crypto_runtime::kernel::KernelConfig,
    seed: &[Bar],
    context: &ContextSeries,
    captured: &CapturedKernelState,
    reader: &LedgerReader,
    seq: u64,
) -> Fallible<()> {
    assert!(
        Kernel::restore_captured_owned_state(
            config,
            vec![source(seed, context)?],
            captured.clone(),
            reader,
            seq,
            limits()
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn fresh_owned_kernel_binds_partial_seed_context_and_policy_then_matches_native_suffix()
-> Fallible<()> {
    let mut config = kernel_fixture::synthetic_config()?;
    config.stfs = vec![Tf::H4];
    config.genesis_at = Ts(SYNTH_START + 30 * MINUTE);
    let seed = (0..30).map(candle).collect::<Fallible<Vec<_>>>()?;
    let dir = tempfile::Builder::new()
        .prefix("kernel_sections_")
        .tempdir()?;
    let ledger = dir.path().join("ledger.sqlite3");
    let tape_root = dir.path().join("tape");
    let mut tape_writer = TapeWriter::open(
        &tape_root,
        TapeOptions {
            owner: LockOwner::current("kernel-checkpoint-test"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?;
    let mut original = Kernel::create_owned(
        &config,
        vec![source(&seed, &EMPTY_CONTEXT)?],
        Some(Box::new(WriterSink {
            writer: kernel_fixture::open_ledger_writer(&ledger, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    for minute in (30..131).filter(|m| *m != 91) {
        let step = kernel_fixture::bar_step(&candle(minute)?)?;
        tape_writer.append(&encode_step(&step)?)?;
        original.step(&step.batch, &step.payloads)?;
    }
    let at = Ts(SYNTH_START + 131 * MINUTE);
    let captured = original.capture_full_state(at, limits().campaign)?;
    let tape_reader = TapeReader::open(&tape_root)?;
    let records = tape_reader.records().collect::<Result<Vec<_>, _>>()?;
    let physical_end = records.last().ok_or("last Tape row")?.tape_seq;
    let cuts = decode_positioned_steps(&records, Some((1, physical_end)), false)?;
    let position = &cuts.last().ok_or("last complete cut")?.position;
    let file = captured.write_file(
        dir.path(),
        "state",
        cuts.len() as u64,
        Some(position),
        file_limits(),
    )?;
    eprintln!("native full checkpoint bytes: {}", file.bytes);
    original.record_checkpoint(file, at)?;
    let reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
    let before = reader.verify()?;
    let seq = before.last_seq;
    let loaded = read_kernel_checkpoint(dir.path(), &reader, seq, config.run_key, file_limits())?;
    assert_eq!(loaded.last_cut(), Some(position));
    assert_eq!(loaded.completed_steps(), 100);
    let captured = loaded.into_captured();
    assert_source_refused(&config, &seed, &EMPTY_CONTEXT, &captured, &reader, 0)?;
    let mut changed = config.clone();
    changed.policies.risk.r_fraction.0 += 1;
    assert_eq!(changed.config_hash, config.config_hash);
    assert_source_refused(&changed, &seed, &EMPTY_CONTEXT, &captured, &reader, seq)?;
    let mut wrong_seed = seed.clone();
    let last = wrong_seed.last_mut().ok_or("seed tail")?;
    let mut fields = last.clone().into_fields();
    fields.high.0 += 1;
    *last = Bar::try_from(fields)?;
    // Both seeds have no closed H1 bars; the still-open native minute must bind independently.
    assert_source_refused(
        &config,
        &wrong_seed,
        &EMPTY_CONTEXT,
        &captured,
        &reader,
        seq,
    )?;
    let mut changed_context = ContextSeries::default();
    changed_context
        .trade_coverage
        .push((Ts(at.0 + MINUTE), Ts(at.0 + 2 * MINUTE)));
    assert_source_refused(&config, &seed, &changed_context, &captured, &reader, seq)?;
    assert_eq!(reader.verify()?.last_seq, before.last_seq);
    assert_eq!(original.chain().head(), before.chain.head);
    let mut restored = Kernel::restore_captured_owned_state(
        &config,
        vec![source(&seed, &EMPTY_CONTEXT)?],
        captured,
        &reader,
        seq,
        limits(),
    )?;
    assert_eq!(*original.chain(), *restored.chain());
    assert_eq!(
        original.state().build_summary(),
        restored.state().build_summary()
    );
    for minute in 131..481 {
        let mut step = kernel_fixture::bar_step(&candle(minute)?)?;
        if minute == 480 {
            // Quiet H4 cuts produce no durable effects. A native authority command at the
            // final suffix cut supplies actual committed evidence for its decision time.
            let at = step.batch.decision_at;
            let payload =
                EventPayload::Operator(OperatorCommand::try_from(OperatorCommandFields {
                    seq: 1,
                    nonce: "checkpoint-suffix-final".into(),
                    command: OperatorCommandKind::KillClear,
                    reason: "isolated suffix cut anchor".into(),
                    requested_by: "fixture".into(),
                    requested_at_us: at,
                })?);
            let envelope = build_envelope(
                EnvelopeFacts {
                    venue: Venue::BinanceUm,
                    symbol: None,
                    source_event_time: None,
                    available_at: at,
                    ingest_seq: None,
                    provenance: Provenance::ADirect,
                },
                &payload,
            )?;
            step.payloads.insert(envelope.event_id, payload);
            let mut fields = step.batch.into_fields();
            fields.events.push(envelope);
            step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
        }
        tape_writer.append(&encode_step(&step)?)?;
        assert_eq!(
            original.step(&step.batch, &step.payloads)?,
            restored.step(&step.batch, &step.payloads)?
        );
        assert_eq!(*original.chain(), *restored.chain());
    }
    assert_eq!(
        original.state().build_summary(),
        restored.state().build_summary()
    );
    // An extra write-ahead cut has no ledger effects. Recovery checks its framing, but does
    // not silently execute it as a new historical entry or count it as a committed decision.
    tape_writer.append(&encode_step(&kernel_fixture::bar_step(&candle(481)?)?)?)?;
    let tape_end = tape_writer.next_seq() - 1;
    let complete_tape = TapeReader::open(&tape_root)?;
    let tail_before = reader.verify()?;
    assert!(tail_before.chain.last_seq > before.chain.last_seq);
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &reader,
        checkpoint_root: dir.path(),
        checkpoint_seq: seq,
        tape: &complete_tape,
        tape_range: Some((1, tape_end)),
        artifact_limits: file_limits(),
        kernel_limits: limits(),
    };
    let recovered = recover_owned_kernel_from_checkpoint(
        &config,
        vec![source(&seed, &EMPTY_CONTEXT)?],
        &input,
    )?;
    assert_eq!(recovered.completed_steps, 450);
    assert_eq!(
        recovered
            .last_cut
            .as_ref()
            .ok_or("recovered cut")?
            .decision_at,
        Ts(SYNTH_START + 481 * MINUTE)
    );
    assert_eq!(*recovered.kernel.chain(), *original.chain());
    assert_eq!(
        recovered.kernel.state().build_summary(),
        original.state().build_summary()
    );
    assert_eq!(
        reader.verify()?,
        tail_before,
        "read-only suffix reconciliation"
    );
    // Different legitimate earlier evidence, identical last checkpoint cut: prefix identity
    // must refuse it even though the last-cut content digest still matches.
    let wrong_root = dir.path().join("wrong_tape");
    let mut wrong = TapeWriter::open(
        &wrong_root,
        TapeOptions {
            owner: LockOwner::current("wrong-tape-test"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?;
    let mut changed_bar = candle(30)?.into_fields();
    changed_bar.high.0 += 1;
    wrong.append(&encode_step(&kernel_fixture::bar_step(&Bar::try_from(
        changed_bar,
    )?)?)?)?;
    for row in records.iter().skip(1) {
        wrong.append(std::slice::from_ref(&row.record))?;
    }
    let wrong_tape = TapeReader::open(&wrong_root)?;
    let wrong_input = CheckpointRecovery {
        read_control: input.read_control.clone(),
        tape: &wrong_tape,
        tape_range: Some((1, physical_end)),
        ..input
    };
    let refusal = recover_owned_kernel_from_checkpoint(
        &config,
        vec![source(&seed, &EMPTY_CONTEXT)?],
        &wrong_input,
    );
    let Err(error) = refusal else {
        return Err("changed original Tape was accepted".into());
    };
    assert!(
        error
            .to_string()
            .contains("original Tape prefix/cut differs"),
        "{error}"
    );
    assert_eq!(reader.verify()?, tail_before);
    Ok(())
}
