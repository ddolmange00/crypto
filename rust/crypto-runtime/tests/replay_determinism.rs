//! Replay determinism and the ledger's chain (PLAN I32 C80-06 · C80-05; ARCHITECTURE §5-7 · §5-9
//! · §6-2; T38 T92 T117): two runs of one Tape in parallel threads (each run single-threaded) give
//! one DecisionHash; shuffling the events inside each barrier changes nothing; the ledger's
//! `chain_head` equals the in-memory chain; a lagging ledger commits P0 rows first and flags
//! protection only while a P0 row waits.
mod kernel_fixture;

use std::cell::RefCell;
use std::rc::Rc;

use crypto_domain::symbol::Symbol;
use crypto_runtime::kernel::Kernel;
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError, WriterSink};
use crypto_runtime::replay::kernel_run::{
    Tape, execute_kernel_run, execute_kernel_run_observed, load_kernel_run,
};
use crypto_store::ledger::{
    LedgerLane, LedgerPolicy, LedgerReader, TransitionRecord, Watermark, lane_of,
};
use kernel_fixture::*;

#[test]
fn t38_t92_two_parallel_runs_of_one_tape_give_one_decision_hash() -> Fallible<()> {
    let spec = lake_spec("determinism", AUG_20_2026, 7, true);
    let handles: Vec<_> = (0..2)
        .map(|_| {
            let spec = spec.clone();
            std::thread::spawn(move || execute_kernel_run(&spec, None).map_err(|e| e.to_string()))
        })
        .collect();
    let outcomes = handles
        .into_iter()
        .map(|h| h.join().map_err(|_| "run thread panicked")?)
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(outcomes[0].run_key, outcomes[1].run_key);
    assert_eq!(outcomes[0].decision_hash, outcomes[1].decision_hash);
    assert!(outcomes[0].transitions > 0);
    Ok(())
}

#[test]
fn t92_shuffled_events_inside_each_barrier_give_the_same_decision_hash() -> Fallible<()> {
    let mut spec = lake_spec("shuffle", AUG_20_2026, 1, true);
    spec.symbols = vec![Symbol::BTC, Symbol::ETH];
    let plain = execute_kernel_run(&spec, None)?;
    let reverse = |tape: Tape| {
        let mut tape = tape;
        for step in &mut tape.steps {
            let mut fields = step.batch.clone().into_fields();
            fields.events.reverse();
            if let Ok(batch) = crypto_domain::step::StepBatch::try_from(fields) {
                step.batch = batch;
            }
        }
        tape
    };
    let shuffled = execute_kernel_run_observed(&spec, None, Some(&reverse), &mut |_, _| {})?;
    assert_eq!(plain.tape_hash, shuffled.tape_hash);
    assert_eq!(plain.decision_hash, shuffled.decision_hash);
    Ok(())
}

#[test]
fn c80_05_the_ledger_chain_head_is_the_in_memory_decision_hash() -> Fallible<()> {
    let spec = lake_spec("ledger", AUG_20_2026, 7, true);
    let loaded = load_kernel_run(&spec, None)?;
    let dir = tempfile::TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let sink = WriterSink {
        writer: open_ledger_writer(&path, loaded.config.run_key)?,
        watermark: Watermark::W0,
    };
    let mut kernel = Kernel::create(
        &loaded.config,
        loaded.build_sources()?,
        Some(Box::new(sink)),
    )?;
    for step in &loaded.tape.steps {
        kernel.step(&step.batch, &step.payloads)?;
    }
    let (head, count) = (kernel.chain().head(), kernel.chain().count());
    drop(kernel);
    let tail = LedgerReader::open(&path, &LedgerPolicy::default())?.verify()?;
    assert_eq!(tail.chain.head, head);
    assert_eq!(tail.chain.last_seq, count);
    let plain = execute_kernel_run(&spec, None)?;
    assert_eq!(
        plain.decision_hash,
        head.to_hex(),
        "ledger or not, one DecisionHash"
    );
    Ok(())
}

/// A sink that refuses every batch with a non-P0 row while `blocked` holds, and every batch at
/// all while `frozen` holds; it records what it accepted.
struct LaggingSink {
    blocked: Rc<RefCell<bool>>,
    frozen: Rc<RefCell<bool>>,
    accepted: Rc<RefCell<Vec<Vec<LedgerLane>>>>,
}

impl LedgerSink for LaggingSink {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        let lanes: Vec<LedgerLane> = batch.iter().map(|r| lane_of(r.kind)).collect();
        if *self.frozen.borrow()
            || (*self.blocked.borrow() && lanes.iter().any(|l| *l != LedgerLane::P0))
        {
            return Err(LedgerSinkError::Lagging(
                "bulk write in progress".to_string(),
            ));
        }
        self.accepted.borrow_mut().push(lanes);
        Ok(())
    }
}

#[test]
fn t117_p0_rows_commit_ahead_of_a_lagging_bulk_and_protection_is_flagged_only_while_p0_waits()
-> Fallible<()> {
    let spec = lake_spec("t117", AUG_20_2026, 7, true);
    let loaded = load_kernel_run(&spec, None)?;
    // The barriers that produce a P0 row, from an unlagged run.
    let mut p0_steps = std::collections::BTreeSet::new();
    let mut reference = Kernel::create(&loaded.config, loaded.build_sources()?, None)?;
    for (index, step) in loaded.tape.steps.iter().enumerate() {
        let chained = reference.step(&step.batch, &step.payloads)?;
        if chained.iter().any(|t| lane_of(t.kind) == LedgerLane::P0) {
            p0_steps.insert(index);
        }
    }
    let (first_p0, last_p0) = (
        *p0_steps.first().ok_or("a P0 row")?,
        *p0_steps.last().ok_or("a P0 row")?,
    );
    let (blocked, frozen) = (Rc::new(RefCell::new(true)), Rc::new(RefCell::new(false)));
    let accepted = Rc::new(RefCell::new(Vec::new()));
    let sink = LaggingSink {
        blocked: blocked.clone(),
        frozen: frozen.clone(),
        accepted: accepted.clone(),
    };
    let mut kernel = Kernel::create(
        &loaded.config,
        loaded.build_sources()?,
        Some(Box::new(sink)),
    )?;
    let steps = &loaded.tape.steps;
    for (index, step) in steps.iter().enumerate() {
        // The bulk write blocks every non-P0 batch until the last P0 barrier; the ledger is
        // frozen outright at the first P0 barrier.
        *blocked.borrow_mut() = index <= last_p0;
        *frozen.borrow_mut() = index == first_p0;
        let chained = kernel.step(&step.batch, &step.payloads)?;
        let report = kernel.ledger_report();
        assert_eq!(report.protection_degraded, report.queued_p0 > 0);
        if index == first_p0 {
            assert!(
                report.protection_degraded,
                "a P0 row waits: protection flagged"
            );
            assert!(chained.is_empty());
        } else if index <= last_p0 {
            assert_eq!(report.queued_p0, 0, "P0 rows commit in their own step");
            assert!(chained.iter().all(|t| lane_of(t.kind) == LedgerLane::P0));
        }
    }
    let report = kernel.ledger_report();
    assert_eq!(
        report.queued, 0,
        "the backlog drains once the bulk write ends"
    );
    assert_eq!(kernel.chain().count(), reference.chain().count());
    assert_ne!(
        kernel.chain().head(),
        reference.chain().head(),
        "lag reorders lanes (module docs)"
    );
    let batches = accepted.borrow();
    let first_mixed = batches
        .iter()
        .position(|b| b.iter().any(|l| *l != LedgerLane::P0))
        .ok_or("non-P0 rows committed at the end")?;
    assert!(
        batches[..first_mixed]
            .iter()
            .all(|b| b.iter().all(|l| *l == LedgerLane::P0))
    );
    Ok(())
}

/// The ledger writer behind a sink that lags every non-P0 batch while `blocked` holds.
struct LaggingWriter {
    inner: WriterSink,
    blocked: Rc<RefCell<bool>>,
}

impl LedgerSink for LaggingWriter {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if *self.blocked.borrow() && batch.iter().any(|r| lane_of(r.kind) != LedgerLane::P0) {
            return Err(LedgerSinkError::Lagging(
                "bulk write in progress".to_string(),
            ));
        }
        self.inner.append(batch)
    }
}

/// Index of the first barrier of `tape` after its first three hours (past the operator clear row
/// of the first barrier) that chains a P0 row, and the unlagged kernel's end.
fn run_reference<'a>(
    loaded: &'a crypto_runtime::replay::kernel_run::LoadedRun,
    tape: &Tape,
) -> Fallible<(usize, Kernel<'a>)> {
    let mut reference = Kernel::create(&loaded.config, loaded.build_sources()?, None)?;
    let mut first_p0 = None;
    for (index, step) in tape.steps.iter().enumerate() {
        let chained = reference.step(&step.batch, &step.payloads)?;
        if first_p0.is_none()
            && index >= 180
            && chained.iter().any(|t| lane_of(t.kind) == LedgerLane::P0)
        {
            first_p0 = Some(index);
        }
    }
    Ok((first_p0.ok_or("a P0 row")?, reference))
}

#[test]
fn s0_t117_a_crash_with_a_lagging_queue_recovers_to_the_ledger_head_and_the_queue_commits_after()
-> Fallible<()> {
    use crypto_domain::ids::canonical_digest;
    use crypto_runtime::recovery::{DECISION_SUMMARY_TAG, recover_kernel};
    let spec = lake_spec("crash_queue", AUG_20_2026, 7, true);
    let loaded = load_kernel_run(&spec, None)?;
    let (config, steps) = (&loaded.config, &loaded.tape.steps);
    let (first_p0, reference) = run_reference(&loaded, &loaded.tape)?;
    // The bulk lags from two hours before the first P0 row (which commits ahead of it) and the
    // process dies half an hour after it, with the bulk rows still queued.
    let (lag_from, crash) = (first_p0.saturating_sub(120), first_p0 + 30);
    let dir = tempfile::TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let blocked = Rc::new(RefCell::new(false));
    {
        let inner = WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        };
        let sink = LaggingWriter {
            inner,
            blocked: blocked.clone(),
        };
        let mut kernel = Kernel::create(config, loaded.build_sources()?, Some(Box::new(sink)))?;
        for (index, step) in steps[..=crash].iter().enumerate() {
            *blocked.borrow_mut() = index >= lag_from;
            kernel.step(&step.batch, &step.payloads)?;
        }
        assert!(kernel.ledger_report().queued > 0, "the crash drops a queue");
    }
    let recovered = recover_kernel(
        config,
        loaded.build_sources()?,
        &loaded.tape,
        &path,
        dir.path(),
    )?;
    let tail = LedgerReader::open(&path, &LedgerPolicy::default())?.verify()?;
    assert_eq!(recovered.kernel.chain().head(), tail.chain.head);
    let next_step = recovered.next_step;
    let mut kernel = recovered.kernel;
    assert!(
        kernel.ledger_report().queued > 0,
        "the rows the ledger never received are queued again"
    );
    kernel.replace_sink(Some(Box::new(WriterSink {
        writer: open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    })));
    for step in &steps[next_step..] {
        kernel.step(&step.batch, &step.payloads)?;
    }
    assert_eq!(kernel.ledger_report().queued, 0);
    let tail = LedgerReader::open(&path, &LedgerPolicy::default())?.verify()?;
    assert_eq!(tail.chain.head, kernel.chain().head());
    assert_eq!(
        kernel.chain().count(),
        reference.chain().count(),
        "every transition committed exactly once"
    );
    let summary =
        |k: &Kernel<'_>| canonical_digest(DECISION_SUMMARY_TAG, &k.state().build_summary());
    assert_eq!(
        summary(&kernel)?,
        summary(&reference)?,
        "decisions unchanged"
    );
    Ok(())
}

#[test]
fn s2_the_ledger_queue_is_bounded_flags_degraded_near_the_bound_and_refuses_the_next_step_at_it()
-> Fallible<()> {
    use crypto_runtime::kernel::{KernelError, LedgerQueuePolicy};
    let spec = lake_spec("bound", AUG_20_2026, 1, true);
    let mut loaded = load_kernel_run(&spec, None)?;
    let bound = LedgerQueuePolicy {
        max_queued_rows: 40,
        warn_permille: 500,
    };
    loaded.config.policies.ledger_queue = bound;
    let sink = LaggingSink {
        blocked: Rc::new(RefCell::new(true)),
        frozen: Rc::new(RefCell::new(true)),
        accepted: Rc::new(RefCell::new(Vec::new())),
    };
    let mut kernel = Kernel::create(
        &loaded.config,
        loaded.build_sources()?,
        Some(Box::new(sink)),
    )?;
    let (mut degraded_seen, mut refused) = (false, None);
    for (index, step) in loaded.tape.steps.iter().enumerate() {
        match kernel.step(&step.batch, &step.payloads) {
            Ok(_) => {
                let report = kernel.ledger_report();
                let near = report.queued * 1000 >= bound.max_queued_rows * 500;
                assert_eq!(report.queue_degraded, near, "{report:?}");
                degraded_seen |= near;
            }
            Err(KernelError::Ledger(_)) => {
                refused = Some(index);
                break;
            }
            Err(error) => return Err(error.into()),
        }
    }
    assert!(degraded_seen, "degraded before the bound");
    refused.ok_or("the bound is reached within the day")?;
    assert!(kernel.ledger_report().queued >= bound.max_queued_rows);
    assert_eq!(
        kernel.chain().count(),
        0,
        "a frozen ledger committed nothing"
    );
    Ok(())
}
