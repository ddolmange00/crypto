//! Dequeue -> bounded CORE5 barrier -> one existing Tape owner -> the common Kernel.
//! Bootstrap/recovery and command authority are caller-owned; this never releases the kill latch.
#[cfg(test)]
mod activation_tests;
mod catchup;
mod checkpoint;
mod control;
#[cfg(test)]
mod operator_tests;
mod resume;
mod snapshot;
use crypto_data::barrier::{ClassifiedEvent, build_step_batch};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol, Venue};
pub(in crate::live::recorder) use resume::RecoveredDecisionSession;
pub use snapshot::{DecisionSessionSnapshot, PreparedDecisionSession};

use super::core::{RecorderCore, RollupSink};
use super::decision_sink::DecisionCutSink;
use super::inputs::{DecisionInputPolicy, DecisionInputs, FrameObserver};
use crate::kernel::Kernel;
use crate::kernel::event::{CapabilityFact, EnvelopeFacts, EventPayload, build_envelope};
use crate::live::census::{CensusKey, CensusSource};
use crate::live::endpoint::{RestEndpoint, WsStreamKind};
use crate::live::error::LiveError;
use crate::live::normalize::SequencedFrame;
use crate::replay::kernel_run::TapeStep;

/// The loop invokes the same interface in capture and decision modes; transport ownership is shared.
pub trait RecorderConsumer<S: RollupSink>: FrameObserver {
    fn prepare_closed_minute_poll(
        &mut self,
        _: &mut RecorderCore,
        _: Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        Ok(crate::live::ingest::ClosedMinutePollCommand::Ordinary)
    }
    fn read_closed_minute_confirmed_through(&self) -> Result<Option<Ts>, LiveError> {
        Ok(None)
    }
    fn prepare_restart(
        &mut self,
        core: &mut RecorderCore,
        at: Ts,
    ) -> Result<std::collections::BTreeMap<crate::live::endpoint::WsRoute, u64>, LiveError> {
        core.prepare_transport_restart(at)
    }

    fn advance(&mut self, core: &mut RecorderCore, sink: &mut S, now: Ts) -> Result<(), LiveError>;
}

impl<S: RollupSink> RecorderConsumer<S> for () {
    fn advance(&mut self, _: &mut RecorderCore, _: &mut S, _: Ts) -> Result<(), LiveError> {
        Ok(())
    }
}

pub struct DecisionSession<'k, 'a> {
    kernel: &'k mut Kernel<'a>,
    inputs: DecisionInputs,
    failed: Option<String>,
    cuts: u64,
    last_position: Option<crate::decision_tape::DecisionTapePosition>,
}

impl<'k, 'a> DecisionSession<'k, 'a> {
    pub fn new(
        kernel: &'k mut Kernel<'a>,
        seed_at: Ts,
        policy: DecisionInputPolicy,
    ) -> Result<Self, LiveError> {
        Ok(Self {
            kernel,
            inputs: DecisionInputs::new(seed_at, policy)?,
            failed: None,
            cuts: 0,
            last_position: None,
        })
    }

    pub fn committed_cuts(&self) -> u64 {
        self.cuts
    }
    pub fn pending_count(&self) -> usize {
        self.inputs.pending_count()
    }

    /// Read-only native facts for projection; the Desk has no mutable kernel authority.
    pub fn kernel(&self) -> &Kernel<'a> {
        self.kernel
    }

    /// Completed bars observed on startup are backfill, even when their close equals the next
    /// sequential catch-up boundary. Validate both owners before changing either one.
    /// This does not reconcile an unknown market suffix or grant writer/transport authority.
    pub fn prepare_transport_restart(
        &mut self,
        core: &mut RecorderCore,
        at: Ts,
    ) -> Result<std::collections::BTreeMap<crate::live::endpoint::WsRoute, u64>, LiveError> {
        self.validate_recorder_binding(core)?;
        let prepared = self.inputs.prepare_restart(at)?;
        let epochs = core.prepare_transport_restart(at)?;
        self.inputs.apply_restart(prepared);
        Ok(epochs)
    }

    /// Startup must use the same restored cut and input owner; a fresh session cannot silently
    /// replace the coordinator of an already advanced kernel.
    pub fn validate_recorder_binding(&self, core: &RecorderCore) -> Result<(), LiveError> {
        self.check_failure()?;
        let inputs = self.inputs.read_policy();
        let recorder = core.read_policy();
        if core.last_decision_position_checked()? != self.last_position.as_ref()
            || self.kernel.state().last_decision_at
                != self.last_position.as_ref().map(|p| p.decision_at)
            || inputs.official_mark_window != recorder.mark_official_window
            || inputs.mark_close_grace != recorder.rollup_close_grace
            || self
                .inputs
                .maximum_pending_sequence()
                .is_some_and(|n| n >= core.read_next_input_sequence())
        {
            return Err(LiveError::frame(
                "decision session/core startup binding differs",
            ));
        }
        core.validate_backfill_binding(self.inputs.read_backfill_proofs())?;
        Ok(())
    }

    /// Exact original enriched cut after Tape, Kernel and pending-input commit all succeeded.
    /// committed_cuts includes the original session count after checked owner restoration.
    pub fn checkpoint_position_checked(
        &self,
        at: Ts,
    ) -> Result<&crate::decision_tape::DecisionTapePosition, LiveError> {
        self.check_failure()?;
        let position = self
            .last_position
            .as_ref()
            .ok_or_else(|| LiveError::frame("session has no committed decision cut"))?;
        if position.decision_at != at {
            return Err(LiveError::frame("session checkpoint cut differs"));
        }
        Ok(position)
    }

    fn check_failure(&self) -> Result<(), LiveError> {
        match &self.failed {
            Some(error) => Err(LiveError::frame(format!(
                "decision session refused earlier: {error}"
            ))),
            None => Ok(()),
        }
    }

    /// Called after every received input and census tick. A failed append/Kernel never consumes inputs.
    pub fn execute_ready(
        &mut self,
        core: &mut RecorderCore,
        sink: &mut dyn DecisionCutSink,
        now: Ts,
    ) -> Result<bool, LiveError> {
        self.execute_ready_with_receipts::<crate::projection::operator::OperatorReceiptCache>(
            core, sink, now, None,
        )
    }

    pub fn execute_ready_observed<
        R: crate::projection::command_receipts::NativeCutReceiptObserver,
    >(
        &mut self,
        core: &mut RecorderCore,
        sink: &mut dyn DecisionCutSink,
        now: Ts,
        receipts: &mut R,
    ) -> Result<bool, LiveError> {
        self.execute_ready_with_receipts(core, sink, now, Some(receipts))
    }

    fn execute_ready_with_receipts<
        R: crate::projection::command_receipts::NativeCutReceiptObserver,
    >(
        &mut self,
        core: &mut RecorderCore,
        sink: &mut dyn DecisionCutSink,
        now: Ts,
        mut receipts: Option<&mut R>,
    ) -> Result<bool, LiveError> {
        let result = self
            .check_failure()
            .and_then(|()| self.apply_ready(core, sink, now, receipts.as_deref_mut()));
        if let Err(error) = &result {
            if let Some(receipts) = receipts {
                receipts.abort(&error.to_string());
            }
            self.failed = Some(error.to_string());
            core.decision_failure = Some(error.to_string());
        }
        result
    }

    fn apply_ready<R: crate::projection::command_receipts::NativeCutReceiptObserver>(
        &mut self,
        core: &mut RecorderCore,
        sink: &mut dyn DecisionCutSink,
        now: Ts,
        mut receipts: Option<&mut R>,
    ) -> Result<bool, LiveError> {
        self.inputs
            .close_due_marks(now, || core.reserve_input_sequence(1, now, sink))?;
        let Some(mut step) =
            self.inputs
                .prepare_with_current_quotes(self.kernel, core, sink, now)?
        else {
            return Ok(false);
        };
        let next_cuts = self
            .cuts
            .checked_add(1)
            .ok_or_else(|| LiveError::frame("decision count exhausted"))?;
        if step.is_analysis() {
            append_bar_capabilities(core, sink, &mut step)?;
        }
        let before = receipts
            .as_ref()
            .map(|receipts| receipts.capture_before(self.kernel));
        let mut observe = |step: &TapeStep,
                           rows: &[crate::chain::DurableTransition],
                           position: &crate::decision_tape::DecisionTapePosition,
                           kernel: &Kernel<'_>| {
            if let (Some(receipts), Some(before)) = (receipts.as_deref_mut(), before.as_ref()) {
                receipts.stage(before, step, rows, position, kernel);
            }
        };
        let (_, position) = if step.is_analysis() {
            core.execute_decision_cut_staged_observed(self.kernel, sink, &step, &mut observe)?
        } else {
            core.execute_quote_cut_staged(self.kernel, sink, &step, &mut observe)?
        };
        if step.is_analysis() {
            self.inputs.commit(&step)?;
        } else {
            self.inputs.commit_current_controls(&step);
        }
        core.last_decision_position = Some(position.clone());
        self.last_position = Some(position.clone());
        self.cuts = next_cuts;
        if let Some(receipts) = receipts {
            receipts.commit(&position, self.kernel);
        }
        Ok(true)
    }
}

impl FrameObserver for DecisionSession<'_, '_> {
    fn observe_closed_minute_page(
        &mut self,
        endpoint: RestEndpoint,
        symbol: Symbol,
        plan: crate::live::ingest::ClosedMinutePlan,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        let result = self
            .inputs
            .observe_closed_minute_page(endpoint, symbol, plan, at);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }
    fn observe_trade_minute(
        &mut self,
        symbol: Symbol,
        minute: &crate::live::rollup::TradeMinute,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        let result = self.inputs.observe_trade_minute(symbol, minute, sequence);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }
    fn observe_liquidation_fact(
        &mut self,
        symbol: Symbol,
        fact: crate::kernel::event::LiquidationFact,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        let result = self.inputs.observe_liquidation_fact(symbol, fact, sequence);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }
    fn observe_context_row(
        &mut self,
        row: &super::context::ContextRow,
        receipt: Ts,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        let result = self.inputs.observe_context_row(row, receipt, sequence);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }

    fn observe_frame(&mut self, frame: &SequencedFrame) -> Result<(), LiveError> {
        self.check_failure()?;
        let result = self.inputs.observe_frame(frame);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }
}

impl<S: RollupSink + DecisionCutSink> RecorderConsumer<S> for DecisionSession<'_, '_> {
    fn prepare_closed_minute_poll(
        &mut self,
        _: &mut RecorderCore,
        _: Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        self.check_failure()?;
        Ok(self.inputs.read_catchup_proof().map_or(
            crate::live::ingest::ClosedMinutePollCommand::Ordinary,
            |proof| {
                if proof.admission.is_none() {
                    crate::live::ingest::ClosedMinutePollCommand::Waiting
                } else {
                    proof
                        .read_command()
                        .unwrap_or(crate::live::ingest::ClosedMinutePollCommand::Waiting)
                }
            },
        ))
    }
    fn read_closed_minute_confirmed_through(&self) -> Result<Option<Ts>, LiveError> {
        DecisionSession::read_closed_minute_confirmed_through(self)
    }
    fn prepare_restart(
        &mut self,
        core: &mut RecorderCore,
        at: Ts,
    ) -> Result<std::collections::BTreeMap<crate::live::endpoint::WsRoute, u64>, LiveError> {
        self.prepare_transport_restart(core, at)
    }

    fn advance(&mut self, core: &mut RecorderCore, sink: &mut S, now: Ts) -> Result<(), LiveError> {
        self.execute_ready(core, sink, now)?;
        Ok(())
    }
}

pub(in crate::live::recorder) fn append_bar_capabilities(
    core: &mut RecorderCore,
    sink: &mut dyn DecisionCutSink,
    step: &mut TapeStep,
) -> Result<(), LiveError> {
    let minimum = step
        .batch
        .events
        .iter()
        .filter_map(|event| event.ingest_seq)
        .max()
        .map_or(Ok(0), |seq| {
            seq.checked_add(1)
                .ok_or_else(|| LiveError::frame("decision sequence exhausted"))
        })?;
    let mut events: Vec<_> = step
        .batch
        .events
        .iter()
        .map(|envelope| {
            let body = &step.payloads[&envelope.event_id];
            ClassifiedEvent {
                envelope: envelope.clone(),
                class: body.class(),
                tf: match body {
                    EventPayload::Bar(bar) => Some(bar.tf),
                    _ => None,
                },
            }
        })
        .collect();
    for symbol in CORE_SYMBOLS {
        // Readiness describes the source actually consumed, never WS health without WS bars.
        let state = if step.batch.barrier.present_mask.contains(&symbol) {
            core.census().state(CensusKey {
                symbol,
                source: CensusSource::Rest(RestEndpoint::Klines1m),
            })
        } else {
            CapabilityState::Missing
        };
        let mark = mark_state(core, step, symbol, state)?;
        for (capability, state) in [(Capability::Ohlcv1m, state), (Capability::Mark, mark)] {
            let body = EventPayload::Capability(CapabilityFact { capability, state });
            let envelope = build_envelope(
                EnvelopeFacts {
                    venue: Venue::BinanceUm,
                    symbol: Some(symbol),
                    source_event_time: None,
                    available_at: step.batch.decision_at,
                    ingest_seq: Some(core.reserve_input_sequence(
                        minimum,
                        step.batch.decision_at,
                        sink,
                    )?),
                    provenance: Provenance::ADirect,
                },
                &body,
            )?;
            events.push(ClassifiedEvent {
                envelope: envelope.clone(),
                class: body.class(),
                tf: None,
            });
            step.payloads.insert(envelope.event_id, body);
        }
    }
    step.batch = build_step_batch(step.batch.barrier.clone(), events)
        .map_err(|e| LiveError::frame(e.to_string()))?;
    Ok(())
}

fn mark_state(
    core: &RecorderCore,
    step: &TapeStep,
    symbol: Symbol,
    bar_state: CapabilityState,
) -> Result<CapabilityState, LiveError> {
    let open = step.batch.boundary.checked_sub(Dur::MINUTE)?;
    let mark = step
        .batch
        .events
        .iter()
        .filter(|event| event.symbol == Some(symbol))
        .filter_map(|event| match step.payloads.get(&event.event_id) {
            Some(EventPayload::Mark(mark)) if mark.open_time == open => {
                Some((event.ingest_seq, mark))
            }
            _ => None,
        })
        .max_by_key(|(sequence, _)| *sequence);
    let source = match mark.map(|(_, mark)| mark) {
        Some(mark) if mark.official.is_some() => {
            CensusSource::Rest(RestEndpoint::MarkPriceKlines1m)
        }
        Some(mark) if mark.ws.is_some() => CensusSource::Ws(WsStreamKind::MarkPrice1s),
        Some(mark) if mark.sampled.is_some() => CensusSource::Rest(RestEndpoint::PremiumIndex),
        _ => return Ok(bar_state), // S4 is derived from the actual native bar in this cut.
    };
    Ok(core.census().state(CensusKey { symbol, source }))
}
