//! Actual P1 funding/fence commit plus queued P3 in one native cut; no operating stores.
use super::*;
use crypto_domain::num::Rate;
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError};
use crypto_runtime::live::recorder::checkpoint::recovery::recover_recorder_from_checkpoint;
use crypto_runtime::recovery::full_state::CheckpointRecovery;
use crypto_runtime::replay::context::{ContextSeries, EMPTY_CONTEXT, FundingPoint};
use crypto_store::ledger::{LedgerLane, TransitionRecord, lane_of};
use std::cell::Cell;
use std::rc::Rc;

struct LagP3 {
    inner: WriterSink,
    lag: Rc<Cell<bool>>,
}
impl LedgerSink for LagP3 {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if self.lag.get() && batch.iter().any(|row| lane_of(row.kind) == LedgerLane::P3) {
            return Err(LedgerSinkError::Lagging("isolated P3 lag".into()));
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
fn funding_sources<'a>(context: &'a ContextSeries) -> Fallible<Vec<OwnedSymbolSource<'a>>> {
    Ok(sources()?
        .into_iter()
        .map(|source| OwnedSymbolSource {
            context: if source.symbol == Symbol::BTC {
                context
            } else {
                &EMPTY_CONTEXT
            },
            symbol: source.symbol,
            book: source.book,
            history_start: source.history_start,
            last_close: source.last_close,
            limits: source.limits,
        })
        .collect())
}

#[test]
fn joint_partial_native_cut_preserves_uncommitted_queue_and_consumes_checkpoint_pending_once()
-> Fallible<()> {
    use crypto_domain::transition::DurableTransitionKind as K;
    let config = kernel_config()?;
    let cutoff = Ts(SYNTH_START + 2 * MINUTE + 2 * Dur::SECOND.0);
    // Real dequeue latency can close boundary 2 at minute 3. This also places the
    // observed settlement beyond the unchanged native two-minute funding grace.
    let suffix_at = Ts(SYNTH_START + 3 * MINUTE + 3 * Dur::SECOND.0);
    let context = ContextSeries {
        funding: vec![FundingPoint {
            funding_time: Ts(SYNTH_START + 3 * MINUTE),
            admitted_at: suffix_at,
            interval: Dur::HOUR,
            rate: Rate(10_000),
        }],
        ..Default::default()
    };
    let dir = tempfile::Builder::new()
        .prefix("joint_partial_native_")
        .tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let lag = Rc::new(Cell::new(false));
    let mut native = Kernel::create_owned(
        &config,
        funding_sources(&context)?,
        Some(Box::new(LagP3 {
            inner: WriterSink {
                writer: open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            },
            lag: lag.clone(),
        })),
    )?;
    let mut original_core = core();
    let mut tape = AcceptCut::new()?;
    let mut session = DecisionSession::new(&mut native, Ts(SYNTH_START), policy())?;
    prefix(&mut original_core, &mut session, &mut tape)?;
    session.record_recorder_checkpoint(
        &mut original_core,
        dir.path(),
        "state",
        cutoff,
        limits(),
    )?;
    let ledger = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let checkpoint_seq = ledger.verify()?.last_seq;
    lag.set(true);
    original_core.evaluate(suffix_at, &mut Capture)?;
    assert!(session.execute_ready(&mut original_core, &mut tape, suffix_at)?);
    assert_eq!(session.committed_cuts(), 2);
    assert_eq!(session.pending_count(), 0);
    let expected_position = session.checkpoint_position_checked(suffix_at)?.clone();
    drop(session);
    let pending = native.confirmation();
    assert!(
        pending.queued_rows > 0,
        "fixture must actually leave native P3 queued"
    );
    assert_eq!(pending.first_pending_at, Some(suffix_at));
    let expected_chain = *native.chain();
    let expected_summary = native.state().build_summary();
    assert_eq!(native.state().funding_sources.len(), 1);
    let suffix = ledger
        .rows_after(checkpoint_seq)
        .collect::<Result<Vec<_>, _>>()?;
    assert!(suffix.iter().any(|row| row.kind == K::FundingSettled));
    assert!(suffix.iter().any(|row| row.kind == K::AccountingBoundary));
    assert!(suffix.iter().all(|row| lane_of(row.kind) != LedgerLane::P3));
    assert!(
        native.capture_ledger_snapshot(suffix_at).is_err(),
        "partial owner is not a healthy checkpoint"
    );
    // An independent native session produces the next exact cut. Its economic sink is
    // isolated; only that cut's original encoding is appended to the original Tape as WAL.
    let wal_at = Ts(SYNTH_START + 4 * MINUTE + 3 * Dur::SECOND.0);
    let mut twin = Kernel::create_owned(&config, funding_sources(&context)?, None)?;
    let mut twin_core = core();
    let mut twin_tape = AcceptCut::new()?;
    {
        let mut twin_session = DecisionSession::new(&mut twin, Ts(SYNTH_START), policy())?;
        prefix(&mut twin_core, &mut twin_session, &mut twin_tape)?;
        twin_core.evaluate(suffix_at, &mut Capture)?;
        assert!(twin_session.execute_ready(&mut twin_core, &mut twin_tape, suffix_at)?);
        assert_eq!(
            twin_tape.records, tape.records,
            "same native B1/B2 input cuts"
        );
        assert!(twin_session.execute_ready(&mut twin_core, &mut twin_tape, wal_at)?);
    }
    let wal_records = &twin_tape.records[tape.records.len()..];
    let wal_steps = crypto_runtime::decision_tape::decode_steps(wal_records)?;
    assert_eq!(wal_steps.len(), 1);
    let wal = &wal_steps[0];
    assert_eq!(wal.batch.boundary, Ts(SYNTH_START + 3 * MINUTE));
    tape.write_decision_cut(wal_records)?;
    // Continue the actual partial native owner without touching SQL: native lane scheduling
    // combines its old queue with B3. This is the expected state, rather than replaying B2.
    native.replace_sink(None);
    native.step(&wal.batch, &wal.payloads)?;
    assert_eq!(native.confirmation().queued_rows, 0);
    let final_chain = *native.chain();
    let final_summary = native.state().build_summary();
    let final_sections = serde_json::to_vec(
        native
            .capture_full_state(wal_at, limits().kernel.campaign)?
            .sections(),
    )?;
    drop(native);
    drop(original_core);
    let tape_reader = TapeReader::open(tape._root.path())?;
    let original_tape_rows = tape_reader.records().collect::<Result<Vec<_>, _>>()?;
    let end = original_tape_rows.last().ok_or("Tape end")?.tape_seq;
    let before = ledger.verify()?;
    let input = CheckpointRecovery {
        read_control: Default::default(),
        ledger: &ledger,
        checkpoint_root: dir.path(),
        checkpoint_seq,
        tape: &tape_reader,
        tape_range: Some((1, end)),
        artifact_limits: limits().artifact,
        kernel_limits: limits().kernel,
    };
    let recovered = recover_recorder_from_checkpoint(
        &config,
        funding_sources(&context)?,
        &input,
        Ts(SYNTH_START),
        &resident_policy(),
        limits().live,
    )?;
    assert_eq!(recovered.completed_steps(), 2);
    assert_eq!(recovered.last_cut(), Some(&expected_position));
    assert_eq!(recovered.matched_suffix_rows(), suffix.len() as u64);
    assert_eq!(recovered.kernel().confirmation(), pending);
    assert_eq!(recovered.kernel().chain(), &expected_chain);
    assert_eq!(recovered.kernel().state().build_summary(), expected_summary);
    assert!(
        recovered
            .kernel()
            .capture_ledger_snapshot(suffix_at)
            .is_err()
    );
    assert_eq!(recovered.inputs().checkpoint_pending_count(), 3);
    assert_eq!(recovered.inputs().consumed_pending_count(), 3);
    assert!(recovered.inputs().remaining_pending_sequences().is_empty());
    assert_eq!(recovered.inputs().applied_cuts(), 1);
    assert_eq!(recovered.inputs().write_ahead_cuts(), 1);
    let adopted = recovered.durable_pending_snapshot(suffix_at, limits().live)?;
    assert!(adopted.pending.is_empty());
    assert_eq!(adopted.boundary, Ts(SYNTH_START + 3 * MINUTE));
    assert_eq!(adopted.last_decision, Some(suffix_at));
    assert!(recovered.awaiting_market_reconciliation());
    assert_eq!(
        ledger.verify()?,
        before,
        "joint recovery is read-only even with partial native queue"
    );
    let original_ledger_rows = ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    let applied = recovered.apply_write_ahead(
        &tape.writer,
        WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        },
    )?;
    assert_eq!(applied.completed_steps(), 3);
    assert_eq!(applied.last_cut().map(|cut| cut.decision_at), Some(wal_at));
    assert_eq!(applied.kernel().confirmation().queued_rows, 0);
    assert_eq!(applied.kernel().state().funding_sources.len(), 1);
    assert_eq!(applied.kernel().chain(), &final_chain);
    assert_eq!(applied.kernel().state().build_summary(), final_summary);
    assert_eq!(
        serde_json::to_vec(
            applied
                .kernel()
                .capture_full_state(wal_at, limits().kernel.campaign)?
                .sections()
        )?,
        final_sections
    );
    assert!(applied.awaiting_market_reconciliation());
    let final_rows = ledger.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        &final_rows[..original_ledger_rows.len()],
        original_ledger_rows.as_slice()
    );
    assert_eq!(
        final_rows
            .iter()
            .filter(|row| row.kind == K::FundingSettled)
            .count(),
        1
    );
    assert_eq!(
        TapeReader::open(tape._root.path())?
            .records()
            .collect::<Result<Vec<_>, _>>()?,
        original_tape_rows,
        "existing WAL is never appended again"
    );
    Ok(())
}
