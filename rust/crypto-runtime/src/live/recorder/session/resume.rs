//! Authenticated recovery moves the original session inputs into the native decision path.
use super::*;
use crate::decision_tape::DecisionTapePosition;

struct State {
    inputs: DecisionInputs,
    cuts: u64,
    position: Option<DecisionTapePosition>,
}

pub(in crate::live::recorder) struct RecoveredDecisionSession {
    state: Option<State>,
    failed: Option<String>,
}

impl RecoveredDecisionSession {
    pub(in crate::live::recorder) fn bind_selected_minutes(
        &mut self,
        bar: Option<(crypto_domain::symbol::Symbol, Ts)>,
        mark: Option<(crypto_domain::symbol::Symbol, Ts)>,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        let Some(state) = &mut self.state else {
            return self.missing_state();
        };
        state.inputs.bind_selected_minutes(bar, mark);
        Ok(())
    }

    pub(in crate::live::recorder) fn arm_closed_minute_catchup(
        &mut self,
        kernel: &mut Kernel<'_>,
        core: &mut RecorderCore,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.with_session(kernel, |session| {
            session.arm_closed_minute_catchup(core, at)
        })
    }

    pub(in crate::live::recorder) fn prepare_closed_minute_command(
        &mut self,
        kernel: &mut Kernel<'_>,
        core: &mut RecorderCore,
        guard: &crypto_store::holdout::HoldoutLedger,
        maximum_rows: u16,
        now: Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        self.with_session(kernel, |session| {
            session.prepare_closed_minute_command(core, guard, maximum_rows, now)
        })
    }

    pub(in crate::live::recorder) fn read_closed_minute_confirmed_through(
        &self,
    ) -> Result<Option<Ts>, LiveError> {
        self.read_state()?.inputs.read_catchup_confirmed_through()
    }
    pub(in crate::live::recorder) fn read_pending_closed_minute_admission(
        &self,
    ) -> Result<Option<crate::live::ingest::ClosedMinutePollCommand>, LiveError> {
        Ok(self
            .read_state()?
            .inputs
            .read_catchup_proof()
            .filter(|proof| proof.admission.is_none())
            .and_then(|proof| proof.read_command()))
    }
    pub(in crate::live::recorder) fn acknowledge_closed_minute_admission(
        &mut self,
        kernel: &mut Kernel<'_>,
        core: &mut RecorderCore,
        command: crate::live::ingest::ClosedMinutePollCommand,
        receipt: crate::live::ingest::MinuteAdmissionReceipt,
    ) -> Result<(), LiveError> {
        self.with_session(kernel, |session| {
            session.acknowledge_closed_minute_admission(core, command, receipt)
        })
    }
    pub(in crate::live::recorder) fn append_control(
        &mut self,
        kernel: &mut Kernel<'_>,
        core: &mut RecorderCore,
        sink: &mut dyn DecisionCutSink,
        body: EventPayload,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.with_session(kernel, |session| {
            session.append_control(core, sink, body, at)
        })
    }
    pub(in crate::live::recorder) fn append_package_activation(
        &mut self,
        kernel: &mut Kernel<'_>,
        core: &mut RecorderCore,
        sink: &mut dyn DecisionCutSink,
        request: crypto_domain::strategy_activation::PackageActivation,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.with_session(kernel, |session| {
            session.append_package_activation(core, sink, request, at)
        })
    }

    #[allow(clippy::too_many_arguments)] // Forward the native joint-checkpoint owner contract.
    pub(in crate::live::recorder) fn record_store_checkpoint<'a>(
        &mut self,
        kernel: &mut Kernel<'_>,
        core: &mut RecorderCore,
        sink: &crate::live::recorder::sink::StoreRollupSink,
        root: &std::path::Path,
        relative_dir: &str,
        observation_at: Ts,
        publication: impl Into<crate::live::recorder::checkpoint::RecorderCheckpointPublication<'a>>,
    ) -> Result<crypto_store::ledger::CheckpointFile, LiveError> {
        let publication = publication.into();
        self.with_session(kernel, |session| {
            session.record_store_checkpoint(
                core,
                sink,
                root,
                relative_dir,
                observation_at,
                publication,
            )
        })
    }

    pub(in crate::live::recorder) fn prepare(
        inputs: DecisionInputs,
        cuts: u64,
        position: Option<DecisionTapePosition>,
        kernel: &Kernel<'_>,
        core: &RecorderCore,
    ) -> Result<Self, LiveError> {
        let (seed, boundary, last) = inputs.read_recovered_cursor()?;
        super::snapshot::validate_cut_cursor(seed, boundary, last, cuts, position.as_ref(), false)?;
        let confirmation = kernel.confirmation();
        let policy = inputs.read_policy();
        let recorder = core.read_policy();
        let next = core.read_next_input_sequence();
        if (cuts == 0) != position.is_none()
            || (position.is_none() && seed != kernel.genesis_at())
            || kernel.state().last_decision_at != position.as_ref().map(|p| p.decision_at)
            || core.last_decision_position_checked()? != position.as_ref()
            || confirmation.queued_rows != 0
            || confirmation.failed.is_some()
            || next == u64::MAX
            || inputs
                .maximum_pending_sequence()
                .is_some_and(|seq| seq >= next)
            || policy.official_mark_window != recorder.mark_official_window
            || policy.mark_close_grace != recorder.rollup_close_grace
        {
            return Err(LiveError::frame("recovered session native binding differs"));
        }
        core.validate_backfill_binding(inputs.read_backfill_proofs())?;
        Ok(Self {
            state: Some(State {
                inputs,
                cuts,
                position,
            }),
            failed: None,
        })
    }

    pub(in crate::live::recorder) fn execute_ready(
        &mut self,
        kernel: &mut Kernel<'_>,
        core: &mut RecorderCore,
        sink: &mut dyn DecisionCutSink,
        now: Ts,
    ) -> Result<bool, LiveError> {
        self.with_session(kernel, |session| session.execute_ready(core, sink, now))
    }

    pub(in crate::live::recorder) fn execute_ready_observed<
        R: crate::projection::command_receipts::NativeCutReceiptObserver,
    >(
        &mut self,
        kernel: &mut Kernel<'_>,
        core: &mut RecorderCore,
        sink: &mut dyn DecisionCutSink,
        now: Ts,
        receipts: &mut R,
    ) -> Result<bool, LiveError> {
        self.with_session(kernel, |session| {
            session.execute_ready_observed(core, sink, now, receipts)
        })
    }

    pub(in crate::live::recorder) fn committed_cuts(&self) -> Result<u64, LiveError> {
        Ok(self.read_state()?.cuts)
    }

    pub(in crate::live::recorder) fn pending_count(&self) -> Result<usize, LiveError> {
        Ok(self.read_state()?.inputs.pending_count())
    }

    fn with_session<T>(
        &mut self,
        kernel: &mut Kernel<'_>,
        execute: impl FnOnce(&mut DecisionSession<'_, '_>) -> Result<T, LiveError>,
    ) -> Result<T, LiveError> {
        self.check_health()?;
        let Some(state) = self.state.take() else {
            return self.missing_state();
        };
        let mut session = DecisionSession {
            kernel,
            inputs: state.inputs,
            failed: self.failed.take(),
            cuts: state.cuts,
            last_position: state.position,
        };
        let result = execute(&mut session);
        self.failed = session.failed;
        self.state = Some(State {
            inputs: session.inputs,
            cuts: session.cuts,
            position: session.last_position,
        });
        result
    }

    fn read_state(&self) -> Result<&State, LiveError> {
        if let Some(error) = &self.failed {
            return Err(LiveError::frame(format!(
                "recovered session refused earlier: {error}"
            )));
        }
        self.state
            .as_ref()
            .ok_or_else(|| LiveError::frame("recovered session state missing"))
    }

    fn check_health(&mut self) -> Result<(), LiveError> {
        if let Some(error) = &self.failed {
            return Err(LiveError::frame(format!(
                "recovered session refused earlier: {error}"
            )));
        }
        if self.state.is_none() {
            return self.missing_state();
        }
        Ok(())
    }

    fn missing_state<T>(&mut self) -> Result<T, LiveError> {
        let detail = "recovered session state missing";
        self.failed = Some(detail.into());
        Err(LiveError::frame(detail))
    }
}

impl FrameObserver for RecoveredDecisionSession {
    fn observe_closed_minute_page(
        &mut self,
        endpoint: RestEndpoint,
        symbol: Symbol,
        plan: crate::live::ingest::ClosedMinutePlan,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        let Some(state) = &mut self.state else {
            return self.missing_state();
        };
        let result = state
            .inputs
            .observe_closed_minute_page(endpoint, symbol, plan, at);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }
    fn observe_trade_minute(
        &mut self,
        symbol: crypto_domain::symbol::Symbol,
        minute: &crate::live::rollup::TradeMinute,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        let Some(state) = &mut self.state else {
            return self.missing_state();
        };
        let result = state.inputs.observe_trade_minute(symbol, minute, sequence);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }

    fn observe_liquidation_fact(
        &mut self,
        symbol: crypto_domain::symbol::Symbol,
        fact: crate::kernel::event::LiquidationFact,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        let Some(state) = &mut self.state else {
            return self.missing_state();
        };
        let result = state
            .inputs
            .observe_liquidation_fact(symbol, fact, sequence);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }

    fn observe_context_row(
        &mut self,
        row: &super::super::context::ContextRow,
        receipt: Ts,
        sequence: u64,
    ) -> Result<(), LiveError> {
        self.check_health()?;
        let Some(state) = &mut self.state else {
            return self.missing_state();
        };
        let result = state.inputs.observe_context_row(row, receipt, sequence);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }

    fn observe_frame(&mut self, frame: &SequencedFrame) -> Result<(), LiveError> {
        self.check_health()?;
        let Some(state) = &mut self.state else {
            return self.missing_state();
        };
        let result = state.inputs.observe_frame(frame);
        if let Err(error) = &result {
            self.failed = Some(error.to_string());
        }
        result
    }
}
