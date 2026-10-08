//! Actual temporary Tape/SQLite partial suffix recovery; no operational stores.
#[path = "kernel_checkpoint_recovery/compact_artifact.rs"]
mod compact_artifact;
mod kernel_fixture;
use crypto_domain::authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Rate, Ts};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::decision_tape::{decode_positioned_steps, encode_step};
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, build_envelope};
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError, WriterSink};
use crypto_runtime::kernel::snapshot::KernelSnapshotLimits;
use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::recovery::full_state::{CheckpointRecovery, recover_kernel_from_checkpoint};
use crypto_runtime::replay::context::{ContextSeries, FundingPoint};
use crypto_runtime::replay::kernel_run::TapeStep;
use crypto_shadow::protection::ProtectionSnapshotLimits;
use crypto_store::checkpoint::CheckpointLimits;
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::{
    LedgerLane, LedgerPolicy, LedgerReader, LockOwner, TransitionRecord, Watermark, lane_of,
};
use crypto_store::tape::{TapeOptions, TapePolicy, TapeReader, TapeWriter};
use kernel_fixture::*;
use std::cell::Cell;
use std::rc::Rc;

struct ControlledWriter {
    inner: WriterSink,
    lag: Rc<Cell<bool>>,
}

impl LedgerSink for ControlledWriter {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if self.lag.get() && batch.iter().any(|r| lane_of(r.kind) != LedgerLane::P0) {
            return Err(LedgerSinkError::Lagging("delayed P1".into()));
        }
        self.inner.append(batch)
    }

    fn append_checkpoint(
        &mut self,
        file: crypto_store::ledger::CheckpointFile,
        at: Ts,
    ) -> Result<(), LedgerSinkError> {
        self.inner.append_checkpoint(file, at)
    }
}

fn operator_step(at: Ts, seq: i64) -> Fallible<TapeStep> {
    let mut step = bars_step(at, &[])?;
    let payload = EventPayload::Operator(OperatorCommand::try_from(OperatorCommandFields {
        seq,
        nonce: format!("i43e-{seq}"),
        command: if seq == 1 {
            OperatorCommandKind::KillClear
        } else {
            OperatorCommandKind::KillEntries
        },
        reason: "isolated boundary test".into(),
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
    Ok(step)
}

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

#[test]
fn checkpoint_then_committed_p0_and_queued_funding_recovers_and_flushes_once() -> Fallible<()> {
    let config = synthetic_config()?;
    let initial_at = Ts(SYNTH_START + MINUTE);
    let suffix_at = Ts(SYNTH_START + 5 * MINUTE);
    let next_at = Ts(suffix_at.0 + MINUTE);
    let book = synthetic_book(&[minute_bar(SYNTH_START, 100.0, 101.0, 99.0, 100.0)?])?;
    let context = ContextSeries {
        funding: vec![FundingPoint {
            funding_time: Ts(SYNTH_START + 3 * MINUTE),
            admitted_at: suffix_at,
            interval: Dur::HOUR,
            rate: Rate(10_000),
        }],
        ..Default::default()
    };
    let source = || SymbolSource {
        symbol: Symbol::BTC,
        book: &book,
        history_start: Ts(SYNTH_START),
        last_close: next_at,
        context: &context,
    };
    let steps = [
        bars_step(initial_at, &[])?,
        operator_step(suffix_at, 1)?,
        bars_step(next_at, &[])?,
    ];
    let dir = tempfile::Builder::new()
        .prefix("checkpoint_partial_suffix_")
        .tempdir()?;
    let ledger_path = dir.path().join("ledger.sqlite3");
    let tape_root = dir.path().join("tape");
    let mut tape_writer = TapeWriter::open(
        &tape_root,
        TapeOptions {
            owner: LockOwner::current("checkpoint-partial-suffix-test"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?;
    let lag = Rc::new(Cell::new(false));
    let mut original = Kernel::create(
        &config,
        vec![source()],
        Some(Box::new(ControlledWriter {
            inner: WriterSink {
                writer: open_ledger_writer(&ledger_path, config.run_key)?,
                watermark: Watermark::W0,
            },
            lag: lag.clone(),
        })),
    )?;
    tape_writer.append(&encode_step(&steps[0])?)?;
    original.step(&steps[0].batch, &steps[0].payloads)?;
    let captured = original.capture_full_state(initial_at, limits().campaign)?;
    let tape_reader = TapeReader::open(&tape_root)?;
    let records = tape_reader.records().collect::<Result<Vec<_>, _>>()?;
    let first_end = records.last().ok_or("checkpoint Tape row")?.tape_seq;
    let position = decode_positioned_steps(&records, Some((1, first_end)), false)?
        .pop()
        .ok_or("checkpoint cut")?
        .position;
    let file = captured.write_file(dir.path(), "state", 1, Some(&position), file_limits())?;
    original.record_checkpoint(file, initial_at)?;
    let reader = LedgerReader::open(&ledger_path, &LedgerPolicy::default())?;
    let checkpoint_seq = reader.verify()?.last_seq;
    lag.set(true);
    tape_writer.append(&encode_step(&steps[1])?)?;
    original.step(&steps[1].batch, &steps[1].payloads)?;
    let pending = original.confirmation();
    assert!(pending.queued_rows > 0);
    assert_eq!(pending.pending_boundaries, 1);
    assert_eq!(pending.first_pending_at, Some(suffix_at));
    assert_eq!(original.state().funding_sources.len(), 1);
    let suffix = reader
        .rows_after(checkpoint_seq)
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        suffix
            .iter()
            .filter(|r| r.kind == K::AuthorityChanged)
            .count(),
        1
    );
    assert!(suffix.iter().all(|r| lane_of(r.kind) == LedgerLane::P0));
    assert_eq!(
        suffix
            .iter()
            .filter(|r| r.kind == K::FundingSettled)
            .count(),
        0
    );
    let expected_state = original.state().build_summary();
    let expected_chain = *original.chain();
    drop(original);
    // A later write-ahead cut is present but has no committed suffix rows. Recovery must
    // validate it without advancing speculative state beyond the partially committed cut.
    tape_writer.append(&encode_step(&steps[2])?)?;
    drop(tape_writer);
    let tape_reader = TapeReader::open(&tape_root)?;
    let end = tape_reader
        .records()
        .collect::<Result<Vec<_>, _>>()?
        .last()
        .ok_or("Tape end")?
        .tape_seq;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &reader,
        checkpoint_root: dir.path(),
        checkpoint_seq,
        tape: &tape_reader,
        tape_range: Some((1, end)),
        artifact_limits: file_limits(),
        kernel_limits: limits(),
    };
    let before = reader.verify()?;
    let recovered = recover_kernel_from_checkpoint(&config, vec![source()], &input)?;
    assert_eq!(reader.verify()?, before, "recovery remains read-only");
    assert_eq!(recovered.completed_steps, 2);
    assert_eq!(recovered.matched_suffix_rows, suffix.len() as u64);
    assert_eq!(recovered.kernel.confirmation(), pending);
    assert_eq!(recovered.kernel.state().build_summary(), expected_state);
    assert_eq!(*recovered.kernel.chain(), expected_chain);
    let wrong_root = dir.path().join("wrong-tape");
    let mut wrong_writer = TapeWriter::open(
        &wrong_root,
        TapeOptions {
            owner: LockOwner::current("checkpoint-wrong-prefix-test"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?;
    let changed_first = bars_step(Ts(initial_at.0 + MINUTE), &[])?;
    for step in [&changed_first, &steps[1], &steps[2]] {
        wrong_writer.append(&encode_step(step)?)?;
    }
    drop(wrong_writer);
    let wrong_tape = TapeReader::open(&wrong_root)?;
    let wrong_input = CheckpointRecovery {
        read_control: input.read_control.clone(),
        tape: &wrong_tape,
        ..input
    };
    assert!(recover_kernel_from_checkpoint(&config, vec![source()], &wrong_input).is_err());
    assert_eq!(
        reader.verify()?,
        before,
        "wrong original prefix cannot mutate durable evidence"
    );
    let missing_input = CheckpointRecovery {
        read_control: input.read_control.clone(),
        tape_range: Some((1, end + 1)),
        ..input
    };
    assert!(recover_kernel_from_checkpoint(&config, vec![source()], &missing_input).is_err());
    assert_eq!(
        reader.verify()?,
        before,
        "missing complete physical range remains read-only"
    );
    let mut recovered = recovered.kernel;
    recovered.replace_sink(Some(Box::new(WriterSink {
        writer: open_ledger_writer(&ledger_path, config.run_key)?,
        watermark: Watermark::W0,
    })));
    recovered.step(&steps[2].batch, &steps[2].payloads)?;
    assert_eq!(recovered.confirmation().queued_rows, 0);
    let mut reference = Kernel::create(&config, vec![source()], None)?;
    for step in &steps {
        reference.step(&step.batch, &step.payloads)?;
    }
    assert_eq!(
        recovered.state().build_summary(),
        reference.state().build_summary()
    );
    assert_eq!(recovered.chain(), reference.chain());
    assert_eq!(reader.verify()?.chain.head, recovered.chain().head());
    let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        rows.iter().filter(|r| r.kind == K::FundingSettled).count(),
        1
    );
    assert_eq!(
        rows.iter()
            .filter(|r| r.kind == K::AuthorityChanged)
            .count(),
        1
    );
    for prior in suffix {
        assert_eq!(
            reader
                .read_row(prior.seq)?
                .ok_or("confirmed prior row")?
                .payload,
            prior.payload
        );
    }
    Ok(())
}
