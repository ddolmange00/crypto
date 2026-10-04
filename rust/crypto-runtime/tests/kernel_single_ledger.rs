//! I43 E: real isolated SQLite, genesis replay, lane lag and interrupted multi-batch commits.
mod kernel_fixture;

use std::cell::Cell;
use std::rc::Rc;

use crypto_domain::authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind};
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::{Dur, Rate, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::boundary::AccountingBoundary;
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, build_envelope};
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError, WriterSink};
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::recovery::{DECISION_SUMMARY_TAG, build_checkpoint_body, recover_kernel};
use crypto_runtime::replay::context::{ContextSeries, FundingPoint};
use crypto_runtime::replay::kernel_run::{Tape, TapeStep};
use crypto_store::ledger::{
    LedgerLane, LedgerPolicy, LedgerReader, TransitionRecord, Watermark, lane_of,
};
use kernel_fixture::*;

struct ControlledWriter {
    inner: WriterSink,
    lag: Rc<Cell<bool>>,
    fail_boundary: bool,
}

impl LedgerSink for ControlledWriter {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if self.fail_boundary && batch.iter().any(|r| r.kind == K::AccountingBoundary) {
            return Err(LedgerSinkError::Failed("interrupted P1 commit".into()));
        }
        if self.lag.get() && batch.iter().any(|r| lane_of(r.kind) != LedgerLane::P0) {
            return Err(LedgerSinkError::Lagging("delayed P1".into()));
        }
        self.inner.append(batch)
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

fn context(count: usize, admitted_at: Ts) -> ContextSeries {
    ContextSeries {
        funding: (1..=count)
            .map(|i| FundingPoint {
                funding_time: Ts(SYNTH_START + i as i64 * 3 * MINUTE),
                admitted_at,
                interval: Dur::HOUR,
                rate: Rate(10_000),
            })
            .collect(),
        ..Default::default()
    }
}

#[test]
fn lagged_source_boundary_roundtrips_and_genesis_rebuilds_the_confirmed_order() -> Fallible<()> {
    let config = synthetic_config()?;
    let at = Ts(SYNTH_START + 5 * MINUTE);
    let bars = [minute_bar(SYNTH_START, 100.0, 101.0, 99.0, 100.0)?];
    let book = synthetic_book(&bars)?;
    let context = context(1, at);
    let source = || SymbolSource {
        symbol: Symbol::BTC,
        book: &book,
        history_start: Ts(SYNTH_START),
        last_close: Ts(at.0 + 2 * MINUTE),
        context: &context,
    };
    let tape = Tape {
        steps: vec![
            operator_step(at, 1)?,
            operator_step(Ts(at.0 + MINUTE), 2)?,
            bars_step(Ts(at.0 + 2 * MINUTE), &[])?,
        ],
        tape_hash: Digest32([7; 32]),
    };
    let dir = tempfile::Builder::new().prefix("i43e_lag_").tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let lag = Rc::new(Cell::new(true));
    let mut kernel = Kernel::create(
        &config,
        vec![source()],
        Some(Box::new(ControlledWriter {
            inner: WriterSink {
                writer: open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            },
            lag,
            fail_boundary: false,
        })),
    )?;
    let mut snapshots = Vec::new();
    for step in &tape.steps[..2] {
        kernel.step(&step.batch, &step.payloads)?;
        snapshots.push(canonical_digest(
            DECISION_SUMMARY_TAG,
            &kernel.state().build_summary(),
        )?);
    }
    let pending = kernel.confirmation();
    assert!(pending.accounting.is_none());
    assert_eq!(pending.pending_boundaries, 2);
    assert_eq!(pending.first_pending_at, Some(at));
    assert_eq!(pending.last_pending_at, Some(Ts(at.0 + MINUTE)));
    assert_eq!(
        kernel.state().funding_sources.len(),
        1,
        "working projection is explicit speculation"
    );
    assert!(build_checkpoint_body(&kernel, config.run_key, 2, Ts(at.0 + MINUTE)).is_err());
    let before = kernel.state().build_summary();
    let chain = *kernel.chain();
    // Duplicate and older barriers cannot generate or append a second effect group.
    for step in &tape.steps[..2] {
        assert!(kernel.step(&step.batch, &step.payloads).is_err());
        assert_eq!(kernel.state().build_summary(), before);
        assert_eq!(*kernel.chain(), chain);
    }
    drop(kernel);
    let recovered = recover_kernel(&config, vec![source()], &tape, &path, dir.path())?;
    assert_eq!(recovered.next_step, 2);
    assert_eq!(recovered.kernel.confirmation(), pending);
    assert_eq!(recovered.kernel.state().build_summary(), before);
    let mut kernel = recovered.kernel;
    kernel.replace_sink(Some(Box::new(WriterSink {
        writer: open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    })));
    kernel.step(&tape.steps[2].batch, &tape.steps[2].payloads)?;
    assert_eq!(kernel.confirmation().queued_rows, 0);
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        rows.iter().filter(|r| r.kind == K::FundingSettled).count(),
        1
    );
    assert_eq!(
        rows.iter()
            .filter(|r| r.kind == K::AuthorityChanged)
            .count(),
        2
    );
    let fences: Vec<_> = rows
        .iter()
        .filter(|r| r.kind == K::AccountingBoundary)
        .collect();
    assert_eq!(fences.len(), 2);
    for (i, row) in fences.iter().enumerate() {
        let (body, confirmed) = AccountingBoundary::read_at(&reader, row.seq, config.run_key)?;
        assert_eq!(body.decision_digest, snapshots[i]);
        assert_eq!(
            body.registry_digest,
            kernel.state().package_registry.state_hash()?
        );
        if i == 1 {
            assert_eq!(Some(confirmed), kernel.confirmation().accounting);
        }
    }
    assert!(AccountingBoundary::read_at(&reader, rows[0].seq, config.run_key).is_err());
    assert!(
        AccountingBoundary::read_at(
            &reader,
            fences[0].seq,
            crypto_domain::fingerprint::RunKey(Digest32([8; 32]))
        )
        .is_err()
    );
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    build_checkpoint_body(&kernel, config.run_key, 3, tape.steps[2].batch.decision_at)?;
    Ok(())
}

#[test]
fn hard_failure_after_committed_p1_prefix_replays_without_reexecuting_confirmed_sources()
-> Fallible<()> {
    let config = synthetic_config()?;
    // Concrete split-commit case: more actual settlements than the writer's single-batch cap.
    let count = LedgerPolicy::default().max_rows_per_commit + 4;
    let at = Ts(SYNTH_START + (count as i64 * 3 + 2) * MINUTE);
    let context = context(count, at);
    let bars = [minute_bar(SYNTH_START, 100.0, 101.0, 99.0, 100.0)?];
    let book = synthetic_book(&bars)?;
    let source = || SymbolSource {
        symbol: Symbol::BTC,
        book: &book,
        history_start: Ts(SYNTH_START),
        last_close: Ts(at.0 + MINUTE),
        context: &context,
    };
    let tape = Tape {
        steps: vec![operator_step(at, 1)?, bars_step(Ts(at.0 + MINUTE), &[])?],
        tape_hash: Digest32([7; 32]),
    };
    let dir = tempfile::Builder::new().prefix("i43e_partial_").tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let mut kernel = Kernel::create(
        &config,
        vec![source()],
        Some(Box::new(ControlledWriter {
            inner: WriterSink {
                writer: open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            },
            lag: Rc::new(Cell::new(false)),
            fail_boundary: true,
        })),
    )?;
    let before = kernel.state().build_summary();
    assert!(
        kernel
            .step(&tape.steps[0].batch, &tape.steps[0].payloads)
            .is_err()
    );
    assert_eq!(
        kernel.state().build_summary(),
        before,
        "failed step advances no state/cost"
    );
    let confirmation = kernel.confirmation();
    assert!(confirmation.failed.is_some());
    assert!(confirmation.accounting.is_none());
    assert_eq!(
        confirmation.chain_seq,
        1 + LedgerPolicy::default().max_rows_per_commit as u64
    );
    assert_eq!(confirmation.pending_boundaries, 1);
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    let original = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        original
            .iter()
            .filter(|r| r.kind == K::FundingSettled)
            .count(),
        count - 4
    );
    assert!(build_checkpoint_body(&kernel, config.run_key, 1, at).is_err());
    kernel.replace_sink(None);
    assert!(
        kernel
            .step(&tape.steps[0].batch, &tape.steps[0].payloads)
            .is_err()
    );
    assert_eq!(kernel.confirmation(), confirmation);
    drop(kernel);
    let recovered = recover_kernel(&config, vec![source()], &tape, &path, dir.path())?;
    assert_eq!(recovered.next_step, 1);
    assert_eq!(recovered.kernel.chain().head(), confirmation.chain_head);
    assert_eq!(
        recovered.kernel.confirmation().queued_rows,
        confirmation.queued_rows
    );
    assert!(recovered.kernel.confirmation().accounting.is_none());
    let mut kernel = recovered.kernel;
    kernel.replace_sink(Some(Box::new(WriterSink {
        writer: open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    })));
    kernel.step(&tape.steps[1].batch, &tape.steps[1].payloads)?;
    let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert_eq!(
        rows.iter().filter(|r| r.kind == K::FundingSettled).count(),
        count
    );
    for prior in original {
        assert_eq!(
            reader.read_row(prior.seq)?.ok_or("row")?.payload,
            prior.payload
        );
    }
    let fence = rows
        .iter()
        .find(|r| r.kind == K::AccountingBoundary)
        .ok_or("fence")?;
    let (_, confirmed) = AccountingBoundary::read_at(&reader, fence.seq, config.run_key)?;
    assert_eq!(Some(confirmed), kernel.confirmation().accounting);
    let mut reference = Kernel::create(&config, vec![source()], None)?;
    for step in &tape.steps {
        reference.step(&step.batch, &step.payloads)?;
    }
    assert_eq!(
        kernel.state().build_summary(),
        reference.state().build_summary()
    );
    assert_eq!(kernel.chain(), reference.chain());
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    Ok(())
}
