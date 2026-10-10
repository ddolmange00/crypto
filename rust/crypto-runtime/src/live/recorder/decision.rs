//! Existing dequeue owner's coherent book -> exact decision Tape -> shared Kernel::step.
//! Caller supplies the recorded bar/authority barrier; this module never invents a clock cut.
use super::core::RecorderCore;
use super::decision_sink::DecisionCutSink;
use crate::chain::DurableTransition;
use crate::kernel::{
    Kernel,
    event::{EnvelopeFacts, build_envelope},
};
use crate::live::error::LiveError;
use crate::replay::kernel_run::TapeStep;
use crypto_data::barrier::{ClassifiedEvent, build_step_batch};
use crypto_domain::envelope::Provenance;
use crypto_domain::symbol::Venue;

type NativeCutObservation<'a> = dyn FnMut(&TapeStep, &[DurableTransition], &crate::decision_tape::DecisionTapePosition, &Kernel<'_>)
    + 'a;

impl RecorderCore {
    /// Quote/control cuts use the same Tape writer and kernel; no minute is invented.
    pub(in crate::live::recorder) fn execute_quote_cut_staged(
        &mut self,
        kernel: &mut Kernel<'_>,
        tape: &mut dyn DecisionCutSink,
        step: &TapeStep,
        observe: &mut NativeCutObservation<'_>,
    ) -> Result<
        (
            Vec<DurableTransition>,
            crate::decision_tape::DecisionTapePosition,
        ),
        LiveError,
    > {
        self.last_decision_position_checked()?;
        let result = (|| {
            if step.is_analysis() {
                return Err(LiveError::frame("quote cut has analysis execution"));
            }
            let records = crate::decision_tape::encode_step(step)
                .map_err(|error| LiveError::frame(error.to_string()))?;
            let receipt = tape.write_decision_cut(&records)?;
            let position = crate::decision_tape::position_for_receipt(
                &records,
                receipt,
                step.batch.decision_at,
            )
            .map_err(|error| LiveError::frame(error.to_string()))?;
            let output = step
                .apply(kernel)
                .map_err(|error| LiveError::frame(error.to_string()))?;
            self.record_observation_time(step.batch.decision_at);
            observe(step, &output, &position, kernel);
            Ok((output, position))
        })();
        if let Err(error) = &result {
            self.decision_failure = Some(error.to_string());
        }
        result
    }

    /// A Tape failure cannot consume the book or reach the kernel. Any partial append/kernel
    /// error latches this host until reconstruction from the durable prefix; no blind retry.
    /// The caller owns the Kernel ledger sink, recovery, scheduling and normal bar inputs.
    pub fn execute_decision_cut(
        &mut self,
        kernel: &mut Kernel<'_>,
        tape: &mut dyn DecisionCutSink,
        base: &TapeStep,
    ) -> Result<Vec<DurableTransition>, LiveError> {
        let (output, position) = self.execute_decision_cut_staged(kernel, tape, base)?;
        self.last_decision_position = Some(position);
        Ok(output)
    }

    /// Last successfully applied enriched cut; a failed host cannot hand off a checkpoint.
    pub fn last_decision_position_checked(
        &self,
    ) -> Result<Option<&crate::decision_tape::DecisionTapePosition>, LiveError> {
        if let Some(detail) = &self.decision_failure {
            return Err(LiveError::Sink {
                detail: detail.clone(),
            });
        }
        Ok(self.last_decision_position.as_ref())
    }

    pub(super) fn execute_decision_cut_staged(
        &mut self,
        kernel: &mut Kernel<'_>,
        tape: &mut dyn DecisionCutSink,
        base: &TapeStep,
    ) -> Result<
        (
            Vec<DurableTransition>,
            crate::decision_tape::DecisionTapePosition,
        ),
        LiveError,
    > {
        self.execute_decision_cut_staged_observed(kernel, tape, base, &mut |_, _, _, _| {})
    }

    pub(super) fn execute_decision_cut_staged_observed(
        &mut self,
        kernel: &mut Kernel<'_>,
        tape: &mut dyn DecisionCutSink,
        base: &TapeStep,
        observe: &mut NativeCutObservation<'_>,
    ) -> Result<
        (
            Vec<DurableTransition>,
            crate::decision_tape::DecisionTapePosition,
        ),
        LiveError,
    > {
        if let Some(detail) = &self.decision_failure {
            return Err(LiveError::Sink {
                detail: detail.clone(),
            });
        }
        let result = self.prepare_and_apply_cut(kernel, tape, base, &[], &[], observe);
        if let Err(error) = &result {
            self.decision_failure = Some(error.to_string());
        }
        result
    }

    /// Resume uses the same coherent book, Tape and deterministic kernel cut.
    pub(in crate::live::recorder) fn execute_decision_cut_with_current_quotes(
        &mut self,
        kernel: &mut Kernel<'_>,
        tape: &mut dyn DecisionCutSink,
        base: &TapeStep,
        marks: &[crate::kernel::position_resume::CurrentMark],
        trades: &[crate::kernel::position_resume::CurrentTrade],
    ) -> Result<Vec<DurableTransition>, LiveError> {
        self.last_decision_position_checked()?;
        let result =
            self.prepare_and_apply_cut(kernel, tape, base, marks, trades, &mut |_, _, _, _| {});
        match result {
            Ok((output, position)) => {
                self.last_decision_position = Some(position);
                Ok(output)
            }
            Err(error) => {
                self.decision_failure = Some(error.to_string());
                Err(error)
            }
        }
    }

    fn prepare_and_apply_cut(
        &mut self,
        kernel: &mut Kernel<'_>,
        tape: &mut dyn DecisionCutSink,
        base: &TapeStep,
        marks: &[crate::kernel::position_resume::CurrentMark],
        trades: &[crate::kernel::position_resume::CurrentTrade],
        observe: &mut NativeCutObservation<'_>,
    ) -> Result<
        (
            Vec<DurableTransition>,
            crate::decision_tape::DecisionTapePosition,
        ),
        LiveError,
    > {
        let at = base.batch.decision_at;
        let mut staged_health = self.worker_health.clone();
        if let Some(book) = &mut staged_health {
            book.refresh(self.census(), at)?;
        }
        let mut staged_books = self.books.clone();
        for symbol in crypto_domain::symbol::CORE_SYMBOLS {
            let state = self.census().state(crate::live::census::CensusKey {
                symbol,
                source: crate::live::census::CensusSource::Ws(
                    crate::live::endpoint::WsStreamKind::Depth100ms,
                ),
            });
            staged_books.set_source_state(symbol, state);
        }
        let mut payloads = base.payloads.clone();
        let mut events = Vec::with_capacity(base.batch.events.len());
        for envelope in &base.batch.events {
            let body = payloads
                .get(&envelope.event_id)
                .ok_or_else(|| LiveError::frame("decision input missing typed body"))?;
            let class = body.class();
            events.push(ClassifiedEvent {
                envelope: envelope.clone(),
                class,
                tf: match body {
                    crate::kernel::event::EventPayload::Bar(bar) => Some(bar.tf),
                    _ => None,
                },
            });
        }
        let minimum = match base.batch.events.iter().filter_map(|e| e.ingest_seq).max() {
            Some(n) => n
                .checked_add(1)
                .ok_or_else(|| LiveError::frame("decision input sequence exhausted"))?,
            None => 0,
        };
        for (symbol, body) in staged_books.take_facts(at) {
            if let Some(book) = &mut staged_health
                && let crate::kernel::event::EventPayload::Book(fact) = &body
            {
                book.record_coherent_depth(symbol, fact.received_at, at)?;
            }
            let available_at = match &body {
                crate::kernel::event::EventPayload::Book(book) => book.received_at,
                _ => at,
            };
            let envelope = build_envelope(
                EnvelopeFacts {
                    venue: Venue::BinanceUm,
                    symbol: Some(symbol),
                    source_event_time: None,
                    available_at,
                    ingest_seq: Some(self.reserve_input_sequence(minimum, at, tape)?),
                    provenance: Provenance::ADirect,
                },
                &body,
            )?;
            events.push(ClassifiedEvent {
                envelope: envelope.clone(),
                class: body.class(),
                tf: None,
            });
            payloads.insert(envelope.event_id, body);
        }
        if let Some(book) = &mut staged_health
            && let Some((state, observed_at)) = book.read_cut_state(at)?
        {
            let body = crate::kernel::event::EventPayload::Capability(
                crate::kernel::event::CapabilityFact {
                    capability: crypto_domain::capability::Capability::Ohlcv1m,
                    state,
                },
            );
            let envelope = build_envelope(
                EnvelopeFacts {
                    venue: Venue::BinanceUm,
                    symbol: None,
                    source_event_time: None,
                    available_at: observed_at,
                    ingest_seq: Some(self.reserve_input_sequence(minimum, at, tape)?),
                    provenance: Provenance::ADirect,
                },
                &body,
            )?;
            events.push(ClassifiedEvent {
                envelope: envelope.clone(),
                class: body.class(),
                tf: None,
            });
            payloads.insert(envelope.event_id, body);
            book.commit_cut(state);
        }
        let batch = build_step_batch(base.batch.barrier.clone(), events)
            .map_err(|e| LiveError::frame(e.to_string()))?;
        let execution = if marks.is_empty() && trades.is_empty() {
            base.execution.clone()
        } else {
            Some(crate::kernel::position_resume::QuoteExecution {
                kind: crate::kernel::position_resume::QuoteExecutionKind::Analysis,
                marks: marks.to_vec(),
                trades: trades.to_vec(),
            })
        };
        let step = TapeStep {
            batch,
            payloads,
            execution,
        };
        let records = crate::decision_tape::encode_step(&step)
            .map_err(|e| LiveError::frame(e.to_string()))?;
        let receipt = tape.write_decision_cut(&records)?;
        let position =
            crate::decision_tape::position_for_receipt(&records, receipt, step.batch.decision_at)
                .map_err(|e| LiveError::frame(e.to_string()))?;
        let output = step.apply(kernel).map_err(|e| LiveError::Sink {
            detail: e.to_string(),
        })?;
        self.books = staged_books;
        self.worker_health = staged_health;
        self.record_observation_time(at);
        observe(&step, &output, &position, kernel);
        Ok((output, position))
    }
}
