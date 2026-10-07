//! Artifact write refusal is retryable; pointer publication failure poisons the live owners.
use super::*;
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError};
use crypto_store::ledger::{CheckpointFile, TransitionRecord};
use std::{cell::Cell, rc::Rc};
#[test]
fn file_budget_refuses_before_pointer_publication_and_healthy_retry_succeeds() -> Fallible<()> {
    let config = kernel_config()?;
    let dir = tempfile::tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create_owned(&config, sources()?, Some(writer(&path, &config)?))?;
    let mut core = core();
    let mut sink = AcceptCut::new()?;
    let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
    prefix(&mut core, &mut session, &mut sink)?;
    let cutoff = Ts(SYNTH_START + 2 * MINUTE + 2 * Dur::SECOND.0);
    let before_core = serde_json::to_vec(&core.capture_snapshot_checked(cutoff, limits().live)?)?;
    let before_session =
        serde_json::to_vec(&session.capture_snapshot_checked(&core, cutoff, limits().live)?)?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let before = reader.checkpoints()?;
    let mut tiny = limits();
    tiny.artifact.max_file_bytes = 1;
    tiny.artifact.max_frame_bytes = 1;
    let error = session
        .record_recorder_checkpoint(&mut core, dir.path(), "state", cutoff, tiny)
        .err()
        .ok_or("tiny artifact accepted")?;
    assert!(error.to_string().contains("file bytes"), "{error}");
    assert_eq!(reader.checkpoints()?, before);
    assert_eq!(
        serde_json::to_vec(&core.capture_snapshot_checked(cutoff, limits().live)?)?,
        before_core
    );
    assert_eq!(
        serde_json::to_vec(&session.capture_snapshot_checked(&core, cutoff, limits().live)?)?,
        before_session
    );
    session.record_recorder_checkpoint(&mut core, dir.path(), "state", cutoff, limits())?;
    assert_eq!(reader.checkpoints()?.len(), before.len() + 1);
    session.capture_recorder_checkpoint(&core, cutoff, limits())?;
    Ok(())
}
struct PointerFailure {
    inner: Box<WriterSink>,
    attempts: Rc<Cell<usize>>,
}
impl LedgerSink for PointerFailure {
    fn append(&mut self, rows: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        self.inner.append(rows)
    }
    fn append_checkpoint(&mut self, _: CheckpointFile, _: Ts) -> Result<(), LedgerSinkError> {
        self.attempts.set(self.attempts.get() + 1);
        Err(LedgerSinkError::Failed(
            "fixture pointer publication failed".into(),
        ))
    }
}
#[test]
fn successful_file_then_missing_or_failed_pointer_latches_both_owners() -> Fallible<()> {
    for failing in [false, true] {
        let config = kernel_config()?;
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("ledger.sqlite3");
        let attempts = Rc::new(Cell::new(0));
        let ledger_sink: Option<Box<dyn LedgerSink>> = if failing {
            Some(Box::new(PointerFailure {
                inner: writer(&path, &config)?,
                attempts: attempts.clone(),
            }))
        } else {
            None
        };
        let mut kernel = Kernel::create_owned(&config, sources()?, ledger_sink)?;
        let mut core = core();
        let mut sink = AcceptCut::new()?;
        let mut session = DecisionSession::new(&mut kernel, Ts(SYNTH_START), policy())?;
        prefix(&mut core, &mut session, &mut sink)?;
        let cutoff = Ts(SYNTH_START + 2 * MINUTE + 2 * Dur::SECOND.0);
        let rows = sink.records.len();
        let error = session
            .record_recorder_checkpoint(&mut core, dir.path(), "state", cutoff, limits())
            .err()
            .ok_or("pointer failure accepted")?;
        assert!(
            error.to_string().contains(if failing {
                "fixture pointer publication failed"
            } else {
                "no ledger sink"
            }),
            "{error}"
        );
        assert!(
            std::fs::read_dir(dir.path().join("state"))?
                .filter_map(Result::ok)
                .any(|entry| entry.path().extension().is_some_and(|e| e == "cpipc")),
            "file must precede failed pointer attempt"
        );
        assert_eq!(attempts.get(), usize::from(failing));
        if failing {
            assert!(
                LedgerReader::open(&path, &LedgerPolicy::default())?
                    .checkpoints()?
                    .is_empty()
            );
        }
        assert!(
            session
                .execute_ready(&mut core, &mut sink, Ts(cutoff.0 + MINUTE))
                .is_err()
        );
        assert_eq!(sink.records.len(), rows);
        assert!(
            core.capture_snapshot_checked(cutoff, limits().live)
                .is_err()
        );
        assert!(
            session
                .capture_snapshot_checked(&core, cutoff, limits().live)
                .is_err()
        );
        assert!(
            session
                .capture_recorder_checkpoint(&core, cutoff, limits())
                .is_err()
        );
        assert!(
            session
                .record_recorder_checkpoint(&mut core, dir.path(), "state", cutoff, limits())
                .is_err()
        );
        assert_eq!(attempts.get(), usize::from(failing));
    }
    Ok(())
}
