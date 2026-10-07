//! Original native writer WAL work preserves chain, physical pointer and pending P0 ownership.
mod kernel_fixture;

use std::cell::Cell;
use std::rc::Rc;

use crypto_domain::authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::Ts;
use crypto_domain::step::StepBatch;
use crypto_domain::symbol::Venue;
use crypto_runtime::kernel::Kernel;
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, build_envelope};
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError, LedgerWalAttempt, WriterSink};
use crypto_runtime::recovery::{build_checkpoint_body, write_checkpoint_file};
use crypto_runtime::replay::kernel_run::TapeStep;
use crypto_store::ledger::{
    CheckpointFile, LedgerHealth, LedgerPolicy, LedgerReader, TransitionRecord, WalCheckpoint,
    Watermark,
};
use kernel_fixture::{
    Fallible, MINUTE, SYNTH_START, bars_step, open_ledger_writer, synthetic_config,
};

fn operator_step(at: Ts, sequence: i64) -> Fallible<TapeStep> {
    let mut step = bars_step(at, &[])?;
    let payload = EventPayload::Operator(OperatorCommand::try_from(OperatorCommandFields {
        seq: sequence,
        nonce: format!("wal-native-{sequence}"),
        command: if sequence == 1 {
            OperatorCommandKind::KillFlatten
        } else {
            OperatorCommandKind::KillEntries
        },
        reason: "isolated original-writer maintenance".into(),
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
    step.batch = StepBatch::try_from(fields)?;
    Ok(step)
}

#[test]
fn original_native_wal_checkpoint_preserves_full_rows_chain_and_genuine_pointer() -> Fallible<()> {
    let directory = tempfile::tempdir()?;
    let path = directory.path().join("ledger.sqlite3");
    let config = synthetic_config()?;
    let mut kernel = Kernel::create(
        &config,
        vec![],
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    let at = Ts(SYNTH_START + MINUTE);
    let step = operator_step(at, 1)?;
    kernel.step(&step.batch, &step.payloads)?;
    let body = build_checkpoint_body(&kernel, config.run_key, 1, at)?;
    let file = write_checkpoint_file(directory.path(), "checkpoints", &body)?;
    kernel.record_checkpoint(file, at)?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = reader.verify()?;
    let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    let pointers = reader.checkpoints()?;
    let state = kernel.state().build_summary();
    let confirmation = kernel.confirmation();
    assert!(before.last_seq > 0 && !pointers.is_empty());
    assert!(kernel.read_ledger_health()?.is_some());
    assert!(matches!(
        kernel.try_ledger_wal_maintenance()?,
        LedgerWalAttempt::Attempted(_)
    ));
    assert_eq!(reader.verify()?, before);
    assert_eq!(reader.rows_after(0).collect::<Result<Vec<_>, _>>()?, rows);
    assert_eq!(reader.checkpoints()?, pointers);
    assert_eq!(kernel.confirmation(), confirmation);
    assert_eq!(kernel.state().build_summary(), state);
    // A subsequent authentic input uses the original writer. No kill release or state injection.
    let step = operator_step(Ts(at.0 + MINUTE), 2)?;
    kernel.step(&step.batch, &step.payloads)?;
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    assert_eq!(
        kernel.state().authority.mode,
        crypto_domain::authority::KillMode::Flatten
    );
    Ok(())
}

struct HeldWriter {
    inner: WriterSink,
    lag: bool,
    fail: bool,
    calls: Rc<Cell<u64>>,
}
impl LedgerSink for HeldWriter {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if self.fail {
            return Err(LedgerSinkError::Failed("isolated append failure".into()));
        }
        if self.lag {
            return Err(LedgerSinkError::Lagging("P0 unavailable".into()));
        }
        self.inner.append(batch)
    }
    fn read_ledger_health(&self) -> Result<Option<LedgerHealth>, LedgerSinkError> {
        self.inner.read_ledger_health()
    }
    fn try_truncate_wal(&mut self) -> Result<Option<WalCheckpoint>, LedgerSinkError> {
        self.calls.set(self.calls.get() + 1);
        self.inner.try_truncate_wal()
    }
}

#[test]
fn native_pending_p0_and_failed_append_owners_are_never_flushed_or_repaired_by_wal() -> Fallible<()>
{
    for fail in [false, true] {
        let directory = tempfile::tempdir()?;
        let path = directory.path().join("ledger.sqlite3");
        let config = synthetic_config()?;
        let calls = Rc::new(Cell::new(0));
        let mut kernel = Kernel::create(
            &config,
            vec![],
            Some(Box::new(HeldWriter {
                inner: WriterSink {
                    writer: open_ledger_writer(&path, config.run_key)?,
                    watermark: Watermark::W0,
                },
                lag: !fail,
                fail,
                calls: Rc::clone(&calls),
            })),
        )?;
        let step = operator_step(Ts(SYNTH_START + MINUTE), 1)?;
        assert_eq!(kernel.step(&step.batch, &step.payloads).is_err(), fail);
        let confirmation = kernel.confirmation();
        let state = kernel.state().build_summary();
        let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
        let tail = reader.verify()?;
        if fail {
            assert!(kernel.try_ledger_wal_maintenance().is_err());
            assert!(kernel.read_ledger_health().is_err());
        } else {
            assert!(matches!(kernel.try_ledger_wal_maintenance()?,
                LedgerWalAttempt::DeferredQueued { queued_rows, queued_p0 } if queued_rows > 0 && queued_p0 > 0));
        }
        assert_eq!(calls.get(), 0);
        assert_eq!(kernel.confirmation(), confirmation);
        assert_eq!(kernel.state().build_summary(), state);
        assert_eq!(reader.verify()?, tail);
    }
    Ok(())
}

#[test]
fn sinkless_native_replay_has_explicit_unsupported_physical_health() -> Fallible<()> {
    let config = synthetic_config()?;
    let mut kernel = Kernel::create(&config, vec![], None)?;
    let confirmation = kernel.confirmation();
    assert!(kernel.read_ledger_health()?.is_none());
    assert_eq!(
        kernel.try_ledger_wal_maintenance()?,
        LedgerWalAttempt::Unsupported
    );
    assert_eq!(kernel.confirmation(), confirmation);
    Ok(())
}

struct InjectedWalWriter {
    inner: WriterSink,
    fault: Rc<Cell<u8>>,
    calls: Rc<Cell<u64>>,
}
impl LedgerSink for InjectedWalWriter {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        self.inner.append(batch)
    }
    fn append_checkpoint(&mut self, file: CheckpointFile, at: Ts) -> Result<(), LedgerSinkError> {
        self.inner.append_checkpoint(file, at)
    }
    fn read_ledger_health(&self) -> Result<Option<LedgerHealth>, LedgerSinkError> {
        if self.fault.get() == 3 {
            Err(LedgerSinkError::Failed(
                "injected original-writer health failure".into(),
            ))
        } else {
            self.inner.read_ledger_health()
        }
    }
    fn try_truncate_wal(&mut self) -> Result<Option<WalCheckpoint>, LedgerSinkError> {
        self.calls.set(self.calls.get() + 1);
        match self.fault.get() {
            1 => Err(LedgerSinkError::Lagging(
                "injected transient SQL error after policy restore".into(),
            )),
            2 => Err(LedgerSinkError::Failed(
                "injected busy_timeout restoration failure".into(),
            )),
            _ => self.inner.try_truncate_wal(),
        }
    }
}

#[test]
fn injected_restored_sql_debt_and_terminal_owner_failures_preserve_native_boundaries()
-> Fallible<()> {
    for fault in [1, 2, 3] {
        let directory = tempfile::tempdir()?;
        let path = directory.path().join("ledger.sqlite3");
        let config = synthetic_config()?;
        let fault_switch = Rc::new(Cell::new(0));
        let calls = Rc::new(Cell::new(0));
        let mut kernel = Kernel::create(
            &config,
            vec![],
            Some(Box::new(InjectedWalWriter {
                inner: WriterSink {
                    writer: open_ledger_writer(&path, config.run_key)?,
                    watermark: Watermark::W0,
                },
                fault: Rc::clone(&fault_switch),
                calls: Rc::clone(&calls),
            })),
        )?;
        let at = Ts(SYNTH_START + MINUTE);
        let step = operator_step(at, 1)?;
        kernel.step(&step.batch, &step.payloads)?;
        let body = build_checkpoint_body(&kernel, config.run_key, 1, at)?;
        let file = write_checkpoint_file(directory.path(), "checkpoints", &body)?;
        kernel.record_checkpoint(file.clone(), at)?;
        let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
        let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
        let tail = reader.verify()?;
        let pointers = reader.checkpoints()?;
        let confirmation = kernel.confirmation();
        let state = kernel.state().build_summary();
        fault_switch.set(fault);
        if fault == 1 {
            assert!(matches!(
                kernel.try_ledger_wal_maintenance()?,
                LedgerWalAttempt::CheckpointFailed(_)
            ));
            assert_eq!(kernel.confirmation(), confirmation);
            assert!(kernel.read_ledger_health()?.is_some());
        } else {
            if fault == 2 {
                assert!(kernel.try_ledger_wal_maintenance().is_err());
            } else {
                // The mutable resident owner seals the physical probe's original error.
                let error = kernel.read_ledger_health().unwrap_err();
                kernel.record_ledger_writer_failure(error.to_string());
            }
            let failed = kernel.confirmation();
            assert!(failed.failed.is_some());
            assert_eq!(failed.chain_seq, confirmation.chain_seq);
            assert_eq!(failed.chain_head, confirmation.chain_head);
            assert_eq!(failed.queued_rows, confirmation.queued_rows);
            fault_switch.set(0);
            assert!(
                kernel.read_ledger_health().is_err(),
                "healthy file sizes cannot clear a failed owner"
            );
            assert!(kernel.try_ledger_wal_maintenance().is_err());
            assert!(kernel.record_checkpoint(file, at).is_err());
            let next = operator_step(Ts(at.0 + MINUTE), 2)?;
            assert!(kernel.step(&next.batch, &next.payloads).is_err());
        }
        assert_eq!(reader.verify()?, tail);
        assert_eq!(reader.rows_after(0).collect::<Result<Vec<_>, _>>()?, rows);
        assert_eq!(reader.checkpoints()?, pointers);
        assert_eq!(kernel.state().build_summary(), state);
        assert_eq!(calls.get(), u64::from(fault != 3));
    }
    Ok(())
}
