//! Exact existing WAL only: exclusive physical Tape source and checked native ledger writer.
use super::*;
use crate::decision_tape::{PositionedTapeItem, PositionedTapeReader};
use crate::kernel::ledger::{LedgerSink, LedgerSinkError, WriterSink};
use crate::recovery::full_state::TapeRecoveryCursor;
use crypto_store::ledger::{LedgerPolicy, TransitionRecord};
use crypto_store::tape::{TapeReader, TapeWriter};
use std::cell::RefCell;
use std::rc::Rc;

struct RecoveryWriter(Rc<RefCell<WriterSink>>);

impl LedgerSink for RecoveryWriter {
    fn append(&mut self, rows: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        self.0.borrow_mut().append(rows)
    }
}

impl RecorderRecovery<'_> {
    /// Applies already-authenticated original decisions without writing another Tape row or
    /// allocating input sequences. Takes the recovery owner by value: an error can have durable
    /// partial progress and requires cold recovery, never a retry of this economic instance.
    /// The writer is released on return; market owners remain quarantined and no session is
    /// issued. Caller must separately authorize opening a production writer / operational use.
    pub fn apply_write_ahead(
        self,
        tape: &TapeWriter,
        writer: WriterSink,
    ) -> Result<Self, RecoveryError> {
        self.apply_write_ahead_with_guard(tape, writer, None)
    }

    /// Replay original pre-row minute permission, complete original raw pages and exact
    /// native WAL cuts in physical order. Mere active flags and later cuts grant no Range.
    pub fn apply_write_ahead_guarded(
        self,
        tape: &TapeWriter,
        writer: WriterSink,
        guard: &HoldoutLedger,
    ) -> Result<Self, RecoveryError> {
        self.apply_write_ahead_with_guard(tape, writer, Some(guard))
    }

    fn apply_write_ahead_with_guard(
        mut self,
        tape: &TapeWriter,
        writer: WriterSink,
        guard: Option<&HoldoutLedger>,
    ) -> Result<Self, RecoveryError> {
        self.recovered.read_control.check().map_err(lineage)?;
        self.validate_writers(tape, &writer)?;
        let writer = Rc::new(RefCell::new(writer));
        self.recovered
            .kernel
            .replace_sink(Some(Box::new(RecoveryWriter(writer.clone()))));
        tape.with_locked_reader(|reader| self.apply_locked_wal(reader, guard))
            .map_err(lineage)??;
        // With the entire original Tape consumed there is no following recorded P0 cut
        // to reorder this queue. Complete the partial final cut without another execution.
        self.recovered.kernel.flush_recovered_ledger()?;
        let tail = writer.borrow().writer.tail();
        let confirmation = self.recovered.kernel.confirmation();
        if confirmation.queued_rows != 0
            || confirmation.failed.is_some()
            || self.recovered.kernel.chain().count() != tail.chain.last_seq
            || self.recovered.kernel.chain().head() != tail.chain.head
        {
            return Err(lineage(
                "WAL ledger is not fully confirmed; cold recovery required",
            ));
        }
        self.recovered.ledger_tail = tail;
        self.recovered.kernel.replace_sink(None);
        if let Some(cache) = &mut self.activation_receipts {
            // Same locked physical pass and confirmed original writer; an error above
            // consumes this recovery owner and cannot export partial receipt history.
            cache.confirm_complete_history();
        }
        Ok(self)
    }

    fn validate_writers(
        &self,
        tape: &TapeWriter,
        writer: &WriterSink,
    ) -> Result<(), RecoveryError> {
        let expected_next = self
            .recovered
            .tape_range
            .map_or(Some(1), |(_, last)| last.checked_add(1));
        if writer.writer.meta().genesis != self.run_key
            || writer.writer.tail() != self.recovered.ledger_tail
            || tape.prefix().map_err(lineage)? != self.recovered.tape_prefix
            || Some(tape.next_seq()) != expected_next
        {
            return Err(lineage(
                "writer run, ledger tail or complete Tape prefix changed",
            ));
        }
        let reader = LedgerReader::open(writer.writer.path(), &LedgerPolicy::default())?;
        if reader.read_row(self.checkpoint_pointer.seq)?.as_ref() != Some(&self.checkpoint_pointer)
        {
            return Err(lineage("writer checkpoint pointer differs"));
        }
        Ok(())
    }

    fn apply_locked_wal(
        &mut self,
        reader: &TapeReader,
        guard: Option<&HoldoutLedger>,
    ) -> Result<(), RecoveryError> {
        let original_steps = self.recovered.completed_steps;
        let mut minute = MinuteRestoration::new(
            self.minute_origin,
            self.run_key,
            self.seed_at,
            self.live_limits,
        )?;
        minute.skip_applied_prefix(self.recovered.last_cut.as_ref());
        let mut observed = 0u64;
        let mut previous_physical_cut = None;
        let mut cuts = if self.recovered.quote_capture {
            PositionedTapeReader::for_checkpoint_anchor(
                reader.records(),
                self.recovered.tape_range,
                0,
            )
        } else {
            PositionedTapeReader::new(reader.records(), self.recovered.tape_range, true)
        }
        .map_err(lineage)?;
        while let Some(item) = cuts.next_item() {
            // Completed cuts remain durable. No new economic step starts after an observed stop.
            self.recovered.read_control.check().map_err(lineage)?;
            let item = item.map_err(lineage)?;
            minute.observe(
                &mut self.checkpoint_core,
                &mut self.durable_pending,
                &mut self.inputs,
                guard,
                TapeRecoveryCursor {
                    kernel: &self.recovered.kernel,
                    completed_steps: self.recovered.completed_steps,
                    last_cut: self.recovered.last_cut.as_ref(),
                    observed_steps: observed,
                    previous_physical_cut: previous_physical_cut.as_ref(),
                    apply: observed >= original_steps,
                },
                &item,
            )?;
            let PositionedTapeItem::Step(cut) = item else {
                continue;
            };
            observed = observed
                .checked_add(1)
                .ok_or_else(|| lineage("WAL step count overflow"))?;
            previous_physical_cut = Some(cut.position.clone());
            if observed <= original_steps {
                if observed == original_steps
                    && self.recovered.last_cut.as_ref() != Some(&cut.position)
                {
                    return Err(lineage("WAL applied prefix anchor differs"));
                }
                if let Some(cache) = &mut self.activation_receipts {
                    cache.observe_consumed_step(&cut.step).map_err(lineage)?;
                }
                continue;
            }
            let prepared = self
                .inputs
                .prepare_wal_adoption(&self.durable_pending, &cut)
                .map_err(lineage)?;
            let sources = cut
                .step
                .is_analysis()
                .then(|| {
                    self.durable_pending
                        .prepare_recorded_sources(&cut.step)
                        .map_err(lineage)
                })
                .transpose()?;
            let core = guard
                .filter(|_| cut.step.is_analysis())
                .map(|_| {
                    self.checkpoint_core
                        .prepare_recorded_closed_minute_sources(&cut.step)
                })
                .transpose()
                .map_err(lineage)?;
            let buffers = core
                .as_ref()
                .map(|core| {
                    prepare_recorded_buffers(
                        self.checkpoint_buffers.as_ref(),
                        core,
                        cut.step.batch.decision_at,
                        self.live_limits,
                    )
                })
                .transpose()?
                .flatten();
            // Keep the old partial-cut queue: the native next step performs P0/P1/P2/P3
            // scheduling. Flushing that queue separately would change durable chain order.
            let before = self.operator_receipts.as_ref().map(|_| {
                crate::projection::operator::OperatorCutBefore::capture(&self.recovered.kernel)
            });
            let activation_before = self
                .activation_receipts
                .as_ref()
                .map(|_| ActivationCutBefore::capture(&self.recovered.kernel));
            let rows = cut.step.apply(&mut self.recovered.kernel)?;
            self.inputs
                .commit_wal_adoption(&mut self.durable_pending, prepared);
            if let Some(sources) = sources {
                self.durable_pending.apply_recorded_sources(sources);
            }
            if let Some(core) = core {
                self.checkpoint_core
                    .apply_recorded_closed_minute_sources(core);
            }
            if let Some(buffers) = buffers {
                self.checkpoint_buffers = Some(buffers);
            }
            self.recovered.completed_steps = observed;
            self.recovered.last_cut = Some(cut.position.clone());
            if let Some(cache) = &mut self.activation_receipts {
                cache.observe_consumed_step(&cut.step).map_err(lineage)?;
            }
            match (
                &mut self.operator_receipts,
                before,
                &mut self.activation_receipts,
                activation_before,
            ) {
                (Some(operator), Some(before), Some(activation), Some(activation_before)) => {
                    let mut receipts = CombinedCommandReceipts {
                        operator,
                        activation,
                    };
                    receipts.stage(
                        &(before, activation_before),
                        &cut.step,
                        &rows,
                        &cut.position,
                        &self.recovered.kernel,
                    );
                    receipts.commit(&cut.position, &self.recovered.kernel);
                }
                (Some(cache), Some(before), None, _) => {
                    cache.stage(
                        &before,
                        &cut.step,
                        &rows,
                        &cut.position,
                        &self.recovered.kernel,
                    );
                    cache.commit(&cut.position, &self.recovered.kernel);
                }
                (None, _, Some(cache), Some(before)) => {
                    cache.stage(
                        &before,
                        &cut.step,
                        &rows,
                        &cut.position,
                        &self.recovered.kernel,
                    );
                    cache.commit(&cut.position, &self.recovered.kernel);
                }
                _ => {}
            }
        }
        minute.finish()?;
        if cuts.verified_prefix() != Some(self.recovered.tape_prefix)
            || observed != self.recovered.completed_steps
            || self.inputs.write_ahead_cuts() != 0
        {
            return Err(lineage("WAL physical range or remaining cut proof differs"));
        }
        self.recovered.read_control.check().map_err(lineage)?;
        Ok(())
    }
}
