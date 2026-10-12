//! Existing positions run before analysis history; all effects stay in the common kernel.
use super::*;
use crate::kernel::position_resume::{read_current_positions, read_legacy_positions};
use crate::kernel::{Kernel, KernelError};
use crate::live::recorder::resident::ResidentOrigin;
use crate::live::recorder::{core::RecorderTick, inputs::FrameObserver};
use crate::live::{endpoint::WsRoute, ingest::IngestInput, normalize::SequencedFrame};
use crypto_domain::symbol::Symbol;
use std::collections::BTreeMap;
mod checkpoint;

#[derive(Default)]
struct Quotes {
    inputs: Option<crate::live::recorder::inputs::DecisionInputs>,
    bar_floor: Option<(Symbol, Ts)>,
    official_mark_floor: Option<(Symbol, Ts)>,
}
impl FrameObserver for Quotes {
    fn observe_closed_minute_page(
        &mut self,
        endpoint: crate::live::endpoint::RestEndpoint,
        symbol: Symbol,
        plan: crate::live::ingest::ClosedMinutePlan,
        at: Ts,
    ) -> Result<(), LiveError> {
        if let Some(inputs) = &mut self.inputs {
            inputs.observe_closed_minute_page(endpoint, symbol, plan, at)?;
        }
        Ok(())
    }
    fn observe_trade_minute(
        &mut self,
        symbol: Symbol,
        minute: &crate::live::rollup::TradeMinute,
        sequence: u64,
    ) -> Result<(), LiveError> {
        if let Some(inputs) = &mut self.inputs {
            inputs.observe_trade_minute(symbol, minute, sequence)?;
        }
        Ok(())
    }
    fn observe_context_row(
        &mut self,
        row: &crate::live::recorder::context::ContextRow,
        receipt: Ts,
        sequence: u64,
    ) -> Result<(), LiveError> {
        if let Some(inputs) = &mut self.inputs {
            inputs.observe_context_row(row, receipt, sequence)?;
        }
        Ok(())
    }
    fn observe_liquidation_fact(
        &mut self,
        symbol: Symbol,
        fact: crate::kernel::event::LiquidationFact,
        sequence: u64,
    ) -> Result<(), LiveError> {
        if let Some(inputs) = &mut self.inputs {
            inputs.observe_liquidation_fact(symbol, fact, sequence)?;
        }
        Ok(())
    }
    fn observe_frame(&mut self, frame: &SequencedFrame) -> Result<(), LiveError> {
        // Core already wrote the original raw frame to Tape. Its native R1/R3
        // owners select each minute once; a later REST overlap is not a new
        // decision input or authority to revise that selected historical row.
        if let Some(inputs) = &mut self.inputs {
            inputs.bind_selected_minutes(self.bar_floor, self.official_mark_floor);
            inputs.observe_frame(frame)?;
        }
        Ok(())
    }
}
struct PositionDriver<'k, 'a> {
    kernel: &'k mut Kernel<'a>,
    core: RecorderCore,
    sink: &'k mut StoreRollupSink,
    services: &'k mut ResidentServices,
    quotes: Quotes,
    marks_consumed: u64,
    max_quote_age: Dur,
    analysis_cuts: u64,
    completed_cuts: u64,
}
impl RecorderLoopDriver for PositionDriver<'_, '_> {
    fn prepare_closed_minute_poll(
        &mut self,
        at: Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        self.prepare_analysis_poll(at)
    }
    fn read_closed_minute_confirmed_through(&self) -> Result<Option<Ts>, LiveError> {
        self.quotes
            .inputs
            .as_ref()
            .map(|inputs| inputs.read_catchup_confirmed_through())
            .transpose()
            .map(Option::flatten)
    }
    fn observe_ledger_wal(&mut self, at: Ts, admitted: bool) -> bool {
        self.services
            .observe_position_ledger(self.kernel, at, admitted)
    }
    fn read_tape_seal_watermark(&self) -> Option<watch::Receiver<Watermark>> {
        Some(self.services.watermark.clone())
    }
    fn prepare_tape_seal(
        &mut self,
        at: Ts,
    ) -> Result<Option<crate::live::recorder::run::driver::TapeSealDispatch>, LiveError> {
        self.sink.prepare_hourly_tape_seal(at)
    }
    fn accept_tape_seal(
        &mut self,
        event: crate::live::recorder::run::seal::SealWorkerEvent,
    ) -> Result<(), LiveError> {
        self.sink.accept_hourly_tape_seal(event)
    }
    fn record_tape_seal_status(
        &mut self,
        status: crate::live::recorder::run::seal::SealSupervisorStatus,
        error: Option<String>,
    ) {
        self.services.record_tape_maintenance(status, error);
    }
    fn read_stop_requested(&self) -> Result<bool, LiveError> {
        self.services.read_stop_requested()
    }
    fn read_core(&self) -> Result<&RecorderCore, LiveError> {
        Ok(&self.core)
    }
    fn read_core_mut(&mut self) -> Result<&mut RecorderCore, LiveError> {
        Ok(&mut self.core)
    }
    fn prepare_transport(&mut self, at: Ts) -> Result<BTreeMap<WsRoute, u64>, LiveError> {
        self.core.prepare_transport_restart(at)
    }
    fn apply_input(&mut self, input: IngestInput) -> Result<(), LiveError> {
        self.sink.set_watermark(*self.services.watermark.borrow());
        self.quotes.bar_floor = self.core.read_native_bar_floor(&input)?;
        self.quotes.official_mark_floor = self.core.read_native_mark_floor(&input)?;
        self.core
            .apply_input_observed(input, self.sink, &mut self.quotes)
            .and_then(|_| {
                if self.core.counters().tape_failures != 0 {
                    return Err(fail("position source write-ahead failed"));
                }
                Ok(())
            })
    }
    fn evaluate(&mut self, at: Ts) -> Result<RecorderTick, LiveError> {
        self.core.evaluate_observed(at, self.sink, &mut self.quotes)
    }
    fn advance(&mut self, at: Ts) -> Result<(), LiveError> {
        if self.services.read_stop_requested()? {
            return Ok(());
        }
        if self
            .kernel
            .state()
            .last_decision_at
            .is_some_and(|last| at <= last)
        {
            return Ok(());
        }
        self.kernel
            .set_storage_watermark(*self.services.watermark.borrow());
        self.services.probe_position_ledger(self.kernel, at)?;
        self.services
            .publisher
            .set_watermark(*self.services.watermark.borrow());
        let inputs = self
            .quotes
            .inputs
            .as_mut()
            .ok_or_else(|| fail("analysis input owner missing"))?;
        let (marks, trade_facts) = inputs.take_current_quotes(at, self.max_quote_age);
        self.marks_consumed = self
            .marks_consumed
            .checked_add(marks.len() as u64)
            .ok_or_else(|| fail("position mark count exhausted"))?;
        let marks: Vec<_> =
            marks
                .into_iter()
                .filter(|mark| {
                    self.kernel.state().campaigns.values().any(|campaign| {
                        campaign.symbol == mark.symbol && campaign.inventory().0 > 0
                    })
                })
                .collect();
        inputs.close_due_marks(at, || self.core.reserve_input_sequence(1, at, self.sink))?;
        let analysis = inputs.prepare(at)?;
        let full_step = analysis.is_some();
        let (controls, current_trades) =
            self.prepare_controls(at, trade_facts, analysis, &marks)?;
        if full_step {
            let step = controls
                .as_ref()
                .ok_or_else(|| fail("analysis cut missing"))?;
            self.core.execute_decision_cut_with_current_quotes(
                self.kernel,
                self.sink,
                step,
                &marks,
                &current_trades,
            )?;
            self.quotes
                .inputs
                .as_mut()
                .ok_or_else(|| fail("analysis input owner missing"))?
                .commit(step)?;
            self.analysis_cuts = self
                .analysis_cuts
                .checked_add(1)
                .ok_or_else(|| fail("analysis cut count exhausted"))?;
        } else if let Some(step) = &controls {
            let (_, position) = self.core.execute_quote_cut_staged(
                self.kernel,
                self.sink,
                step,
                &mut |_, _, _, _| {},
            )?;
            self.core.last_decision_position = Some(position);
        }
        if controls.is_some() {
            self.completed_cuts = self
                .completed_cuts
                .checked_add(1)
                .ok_or_else(|| fail("physical decision cut count exhausted"))?;
            self.record_periodic_checkpoint(at)?;
        }
        self.services.publish_health(self.kernel, &self.core, at);
        Ok(())
    }
}

impl PositionDriver<'_, '_> {
    fn prepare_analysis_poll(
        &mut self,
        at: Ts,
    ) -> Result<crate::live::ingest::ClosedMinutePollCommand, LiveError> {
        use crate::live::ingest::ClosedMinutePollCommand;
        let inputs = self
            .quotes
            .inputs
            .as_mut()
            .ok_or_else(|| fail("analysis input owner missing"))?;
        if !inputs.is_catchup_active() {
            return Ok(ClosedMinutePollCommand::Ordinary);
        }
        inputs.refresh_catchup_late_fence(at)?;
        let plan = inputs.prepare_catchup_plan(
            &self.services.closed_minute_guard,
            self.services.closed_minute_maximum_rows,
            at,
        )?;
        let command = if let Some(plan) = plan {
            if inputs.read_catchup_window() != Some(plan) {
                let proof = inputs.validate_catchup_window(plan, at)?;
                let prepared = self.core.prepare_backfill_window(plan, at)?;
                self.core.apply_backfill(prepared);
                inputs.apply_catchup_window(proof, at);
            }
            ClosedMinutePollCommand::Range(plan)
        } else {
            let proof = inputs.validate_catchup_finish(at)?;
            let prepared = self.core.prepare_backfill_finish(proof.through, at)?;
            self.core.apply_backfill(prepared);
            inputs.apply_catchup_finish(proof);
            ClosedMinutePollCommand::Ordinary
        };
        if inputs
            .read_catchup_proof()
            .is_some_and(|proof| proof.admission.is_none())
        {
            let through = inputs
                .read_catchup_confirmed_through()?
                .ok_or_else(|| fail("analysis confirmed cursor missing"))?;
            let receipt = super::super::minute_admission::append_closed_minute_admission(
                &mut self.core,
                self.sink,
                self.kernel,
                &self.services.closed_minute_guard,
                command,
                through,
                at,
            )?;
            let proof = inputs.validate_catchup_acknowledgement(command, receipt)?;
            let prepared = self
                .core
                .prepare_backfill_acknowledgement(command, receipt)?;
            self.core.apply_backfill(prepared);
            inputs.apply_catchup_acknowledgement(proof);
        }
        Ok(command)
    }
    fn prepare_controls(
        &mut self,
        at: Ts,
        trade_facts: Vec<(Symbol, crate::replay::market_input::TradeFact)>,
        analysis: Option<crate::replay::kernel_run::TapeStep>,
        marks: &[crate::kernel::position_resume::CurrentMark],
    ) -> Result<
        (
            Option<crate::replay::kernel_run::TapeStep>,
            Vec<crate::kernel::position_resume::CurrentTrade>,
        ),
        LiveError,
    > {
        use crate::kernel::event::{EnvelopeFacts, EventPayload, StepPayloads, build_envelope};
        use crypto_data::barrier::{ClassifiedEvent, build_step_batch};
        use crypto_domain::envelope::Provenance;
        use crypto_domain::step::{BarrierClosed, BarrierClosedFields};
        let mut bodies = self.services.read_control(self.kernel, at)?;
        let flatten = self.kernel.state().authority.mode == crypto_domain::authority::KillMode::Flatten
            || bodies.iter().any(|body| matches!(body, EventPayload::Operator(command) if command.command == crypto_domain::authority::OperatorCommandKind::KillFlatten));
        let mut current_trades = Vec::new();
        for (symbol, fact) in trade_facts {
            // Only an active reduce request consumes a raw print. Keep its actual
            // R9 evidence in the original Tape cut before the ledger effect.
            let active = self
                .kernel
                .state()
                .exits
                .iter()
                .any(|exit| exit.symbol == symbol)
                || (flatten
                    && self
                        .kernel
                        .state()
                        .campaigns
                        .values()
                        .any(|c| c.symbol == symbol && c.inventory().0 > 0));
            if !active
                || fact.received_at > at
                || fact.source_event_time > fact.received_at
                || fact.trade_time > fact.source_event_time
            {
                continue;
            }
            let body = EventPayload::Trade(fact);
            let sequence = self.core.reserve_input_sequence(1, at, self.sink)?;
            let envelope = build_envelope(
                EnvelopeFacts {
                    venue: crypto_domain::symbol::Venue::BinanceUm,
                    symbol: Some(symbol),
                    source_event_time: Some(fact.source_event_time),
                    available_at: fact.received_at,
                    ingest_seq: Some(sequence),
                    provenance: Provenance::ADirect,
                },
                &body,
            )
            .map_err(fail)?;
            current_trades.push((
                envelope,
                body,
                crate::kernel::position_resume::CurrentTrade {
                    symbol,
                    price: fact.price,
                    source_at: fact.trade_time,
                },
            ));
        }
        let full_step = analysis.is_some();
        if bodies.is_empty() && current_trades.is_empty() && marks.is_empty() && !full_step {
            return Ok((None, Vec::new()));
        }
        let mut events = Vec::with_capacity(bodies.len() + current_trades.len());
        let mut payloads = StepPayloads::new();
        let mut barrier = None;
        if let Some(step) = analysis {
            barrier = Some(step.batch.barrier.clone());
            for envelope in &step.batch.events {
                let body = step
                    .payloads
                    .get(&envelope.event_id)
                    .ok_or_else(|| fail("analysis payload missing"))?
                    .clone();
                events.push(ClassifiedEvent {
                    envelope: envelope.clone(),
                    class: body.class(),
                    tf: body.tf(),
                });
                payloads.insert(envelope.event_id, body);
            }
        }
        let mut admitted_trades = Vec::with_capacity(current_trades.len());
        for (envelope, body, trade) in current_trades {
            events.push(ClassifiedEvent {
                envelope: envelope.clone(),
                class: body.class(),
                tf: None,
            });
            payloads.insert(envelope.event_id, body);
            admitted_trades.push(trade);
        }
        for body in bodies.drain(..) {
            let source = match &body {
                EventPayload::Operator(command) => command.requested_at_us,
                EventPayload::PackageActivation(request) => request.requested_at,
                EventPayload::RetentionAudit(fact) => fact.source_time().map_err(fail)?,
                _ => at,
            };
            let sequence = self.core.reserve_input_sequence(1, at, self.sink)?;
            let envelope = build_envelope(
                EnvelopeFacts {
                    venue: crypto_domain::symbol::Venue::BinanceUm,
                    symbol: None,
                    source_event_time: Some(source),
                    available_at: at,
                    ingest_seq: Some(sequence),
                    provenance: Provenance::ADirect,
                },
                &body,
            )
            .map_err(fail)?;
            events.push(ClassifiedEvent {
                envelope: envelope.clone(),
                class: body.class(),
                tf: None,
            });
            payloads.insert(envelope.event_id, body);
        }
        let barrier = match barrier {
            Some(barrier) => barrier,
            None => BarrierClosed::try_from(BarrierClosedFields {
                boundary: Ts(at.0.div_euclid(Dur::MINUTE.0) * Dur::MINUTE.0),
                present_mask: Default::default(),
                closed_at: at,
            })
            .map_err(fail)?,
        };
        let batch = build_step_batch(barrier, events).map_err(fail)?;
        let mut step = crate::replay::kernel_run::TapeStep {
            batch,
            payloads,
            execution: Some(crate::kernel::position_resume::QuoteExecution {
                kind: if full_step {
                    crate::kernel::position_resume::QuoteExecutionKind::Analysis
                } else {
                    crate::kernel::position_resume::QuoteExecutionKind::Quotes
                },
                marks: marks.to_vec(),
                trades: admitted_trades.clone(),
            }),
        };
        if full_step {
            crate::live::recorder::session::append_bar_capabilities(
                &mut self.core,
                self.sink,
                &mut step,
            )?;
            return Ok((Some(step), admitted_trades));
        }
        Ok((Some(step), admitted_trades))
    }
}

fn authenticate_analysis_prefix(
    sink: &StoreRollupSink,
    core: &mut RecorderCore,
    saved_steps: u64,
    saved_cut: Option<&crate::decision_tape::DecisionTapePosition>,
    at: Ts,
    control: &crypto_store::checkpoint::CheckpointReadControl,
) -> Result<u64, LiveError> {
    use crate::decision_tape::{PositionedTapeItem, PositionedTapeReader};
    let prefix = sink.tape_writer().prefix().map_err(fail)?;
    if prefix.first_seq != 1 || saved_cut.is_some_and(|cut| cut.prefix_first_seq != 1) {
        return Err(fail(
            "analysis checkpoint requires the original Tape origin",
        ));
    }
    let end = sink
        .tape_writer()
        .next_seq()
        .checked_sub(1)
        .ok_or_else(|| fail("Tape sequence exhausted"))?;
    let (last, count) = sink
        .tape_writer()
        .with_locked_reader_controlled(control, |reader| {
            let mut cuts = PositionedTapeReader::for_checkpoint_anchor(
                reader.records(),
                (end > 0).then_some((1, end)),
                saved_cut.map_or(0, |cut| cut.last_seq),
            )
            .map_err(fail)?;
            let mut count = 0u64;
            let mut anchored = saved_steps == 0 && saved_cut.is_none();
            let mut last = None;
            while let Some(item) = cuts.next_item() {
                control.check().map_err(fail)?;
                match item.map_err(fail)? {
                    PositionedTapeItem::Step(cut) => {
                        count = count
                            .checked_add(1)
                            .ok_or_else(|| fail("Tape cut count exhausted"))?;
                        if count == saved_steps {
                            if saved_cut != Some(&cut.position) {
                                return Err(fail("analysis checkpoint Tape cut differs"));
                            }
                            anchored = true;
                        }
                        if cut.position.decision_at > at {
                            return Err(fail("Tape cut is after restart observation"));
                        }
                        last = Some(cut.position);
                    }
                    PositionedTapeItem::Admission(marker) => {
                        if marker.admission.last_cut != last || marker.admission.observed_at > at {
                            return Err(fail("minute admission preceding Tape cut differs"));
                        }
                    }
                    PositionedTapeItem::Capture(_) => {}
                }
            }
            if !anchored || cuts.verified_prefix() != Some(prefix) {
                return Err(fail("analysis checkpoint Tape prefix is not authenticated"));
            }
            Ok((last, count))
        })
        .map_err(fail)??;
    core.last_decision_position = last;
    core.record_observation_time(at);
    Ok(count)
}

#[allow(clippy::too_many_arguments)]
/// Restart the analysis input owner and its closed-minute catchup. A startup proof that is still
/// active in the restored checkpoint (the genesis initial checkpoint, or any capture taken during
/// catch-up) already binds its sources and the recorder core's backfill; it is reused exactly as
/// the common recovery owner does (`RecoveryDecisionRun::new`). Arming a second proof refused
/// every such restart ("consumed seed cannot reconstruct its original tail again", 2026-10-10
/// 17:45 restart from the genesis initial checkpoint).
pub(in crate::live::recorder) fn arm_restart_catchup(
    kernel: &Kernel<'_>,
    core: &mut crate::live::recorder::core::RecorderCore,
    inputs: &mut crate::live::recorder::inputs::DecisionInputs,
    started: Ts,
) -> Result<(), LiveError> {
    let restart = inputs.prepare_restart(started)?;
    if inputs.is_catchup_active() {
        inputs.apply_restart(restart);
        return Ok(());
    }
    let (seed, boundary, last) = inputs.read_recovered_cursor()?;
    let confirmed = boundary.checked_sub(Dur::MINUTE)?;
    let reconstruction =
        last.is_none() && confirmed == seed && kernel.read_seed_tail_reconstruction_ready();
    let start = if reconstruction {
        seed.checked_sub(Dur::MINUTE)?
    } else {
        confirmed
    };
    let tails = kernel.read_native_minute_tails();
    if !inputs.accepts_native_tails(&tails, start, reconstruction, started)? {
        return Err(fail(
            "analysis history differs from its confirmed input cursor",
        ));
    }
    inputs.apply_restart(restart);
    let prefixes = core.read_backfill_source_prefixes(start)?;
    let arm = inputs.prepare_catchup_arm(start, reconstruction, started, &prefixes)?;
    let source = core.prepare_backfill_arm(&arm.sources, started)?;
    core.apply_backfill(source);
    inputs.apply_catchup_arm(arm);
    Ok(())
}

#[allow(clippy::too_many_arguments)]
pub(super) async fn try_resume_positions(
    command: &ResidentRunCommand,
    config: &ResidentConfig,
    original: &ResidentOrigin,
    storage: &StoragePolicy,
    root: &Path,
    started: Ts,
    first: crate::live::recorder::start::WatermarkSample,
    clock: &Arc<dyn WallClock>,
    read_control: &crypto_store::checkpoint::CheckpointReadControl,
) -> Result<Option<ResidentRunReport>, LiveError> {
    let reader = LedgerReader::open(&config.ledger_path, &LedgerPolicy::default()).map_err(fail)?;
    if reader.verify().map_err(fail)?.last_seq == 0 {
        return Ok(None);
    }
    // The migrated full checkpoint already binds current positions, analysis and Tape.
    // Restore its exact suffix through the common recovery owner, including WAL-only cuts.
    if reader.checkpoints().map_err(fail)?.iter().any(|(_, cp)| {
        cp.state
            .as_ref()
            .is_some_and(|file| file.path.contains("/position-analysis/"))
    }) {
        return Ok(None);
    }
    let native = super::position_config::read_position_config(config, original, read_control)?;
    let limits = config.checkpoint_limits();
    let loaded =
        match read_current_positions(&reader, &native, &config.checkpoint_root, limits.artifact) {
            Ok(Some(current)) => current,
            Ok(None) => {
                let (snapshot, chain, confirmed) = match read_legacy_positions(
                    &reader,
                    &native,
                    &config.checkpoint_root,
                    limits.artifact,
                    read_control,
                ) {
                    Ok(value) => value,
                    Err(KernelError::PositionResumeSuffix) => return Ok(None),
                    Err(error) => return Err(fail(error)),
                };
                let at = snapshot.captured_at;
                let state = crate::kernel::state::DecisionState::restore_snapshot_checked(
                    snapshot,
                    &native,
                    at,
                    crate::kernel::position_resume::limits(),
                    Some(&reader),
                )
                .map_err(fail)?;
                (state, chain, confirmed)
            }
            Err(KernelError::PositionResumeSuffix) => return Ok(None),
            Err(error) => return Err(fail(error)),
        };
    // Economic ownership remains current while the original analysis checkpoint
    // and its bounded minute coordinator resume in this same kernel.
    read_control.check().map_err(fail)?;
    let capture_id = build_capture_id(original.genesis());
    let mut writer = open_writer(
        config,
        original.genesis(),
        storage,
        &capture_id,
        first.watermark,
    )?;
    let mut primed = None;
    if reader
        .read_position_resume(LedgerPolicy::default().max_bytes_per_commit)
        .map_err(fail)?
        .is_none()
    {
        let at = loaded.0.last_decision_at.unwrap_or(native.genesis_at);
        let snapshot = loaded
            .0
            .capture_snapshot(&native, at, crate::kernel::position_resume::limits())
            .map_err(fail)?;
        let mut artifact = limits.artifact;
        artifact.max_file_bytes = super::super::checkpoint_budget::bound_publication(
            storage,
            &config.architecture,
            root,
            artifact,
            &SystemFreeSpaceProbe,
        )?
        .max_file_bytes
        .min(LedgerPolicy::default().max_bytes_per_commit);
        artifact.max_frame_bytes = artifact.max_frame_bytes.min(artifact.max_file_bytes);
        let file = crypto_store::checkpoint::write_checkpoint(
            &config.checkpoint_root,
            &format!("{}/positions", config.checkpoint_directory),
            &snapshot,
            artifact,
        )
        .map_err(fail)?;
        writer
            .writer
            .append_position_checkpoint(
                file.clone(),
                at,
                serde_json::to_vec(&snapshot).map_err(fail)?,
                first.watermark,
            )
            .map_err(fail)?;
        primed = Some(file);
    }
    let mut prepared = prepare(config, Some(original), read_control)?;
    let (analysis_seq, analysis_pointer) = reader
        .checkpoints()
        .map_err(fail)?
        .into_iter()
        .rev()
        .find(|(_, cp)| {
            cp.state
                .as_ref()
                .is_some_and(|file| !file.path.contains("/positions/"))
        })
        .ok_or_else(|| fail("original analysis checkpoint missing"))?;
    let analysis_file = analysis_pointer
        .state
        .ok_or_else(|| fail("analysis file missing"))?;
    let (mut kernel, mut core, mut inputs, saved_steps, saved_cut) = prepared
        .restore_analysis_with_positions(
            &reader,
            &config.checkpoint_root,
            analysis_seq,
            limits,
            read_control,
        )
        .map_err(fail)?;
    let sink_config = build_store_sink_config(storage, root, &capture_id)?;
    let archive = build_resident_archive_tape_owner(storage, root, &sink_config)?;
    let mut sink = StoreRollupSink::open_with_archive_controlled(
        sink_config,
        &config.policy().recorder,
        Box::new(SystemFreeSpaceProbe),
        archive,
        read_control,
    )?;
    let completed_cuts = authenticate_analysis_prefix(
        &sink,
        &mut core,
        saved_steps,
        saved_cut.as_ref(),
        started,
        read_control,
    )?;
    kernel.replace_sink(Some(Box::new(writer)));
    let publisher = ProjectionPublisher::new(
        ReadModelWriter::open(
            &config.readmodel_root,
            ReadModelPolicy::default(),
            storage.preflight.clone(),
            Box::new(SystemFreeSpaceProbe),
            LockOwner::current(&capture_id),
        )
        .map_err(fail)?,
        original.genesis().fingerprint().digest().map_err(fail)?,
        ProjectionPolicy::default(),
    )
    .map_err(fail)?;
    let (tx, rx) = watch::channel(first.watermark);
    let mut services = ResidentServices::new(
        publisher,
        ControlReader::new(config.control_inbox.clone(), read_resident_inbox_limits()),
        rx,
        config.checkpoint_root.clone(),
        config.checkpoint_directory.clone(),
        limits,
        Dur(config.checkpoint_every_us),
        storage.clone(),
        config.architecture.clone(),
        root.to_owned(),
        HoldoutLedger::load(&config.holdout_ledger).map_err(fail)?,
        config.policy().live.rest_poll.one_minute_catchup_limit,
    )?;
    services.bind_stop_file(command.stop_file.clone());
    services.bind_checkpoint_basis(&analysis_file, started, read_control)?;
    if let Some(file) = primed {
        services.acknowledge_checkpoint(started, file)?;
    }
    let conditions = StopConditions {
        duration: command.duration,
        stop_file: command.stop_file.clone(),
        census_every: Dur(storage.census.zone_bytes_interval.0).checked_mul(Dur::MILLISECOND.0)?,
        stop_file_poll: STOP_FILE_POLL,
    };
    let storage_watch = build_storage_watch(
        storage.clone(),
        config.architecture.clone(),
        root.to_owned(),
    )?;
    let (observations, observer) = watch::channel(
        crate::live::recorder::start::StorageObservation::from_startup(
            first.clone(),
            conditions.census_every,
            storage_watch.free_space_every,
        ),
    );
    services.observe_storage(observer);
    let mut latest = first;
    arm_restart_catchup(&kernel, &mut core, &mut inputs, started)?;
    let (result, reason, marks, cuts, pending, catchup) = {
        let mut driver = PositionDriver {
            kernel: &mut kernel,
            core,
            sink: &mut sink,
            services: &mut services,
            quotes: Quotes {
                inputs: Some(inputs),
                ..Quotes::default()
            },
            marks_consumed: 0,
            max_quote_age: config.policy().live.transport.rest_timeout,
            analysis_cuts: 0,
            completed_cuts,
        };
        driver.seal_legacy_handoff(clock.read_now())?;
        let (result, reason) = drive(
            &mut driver,
            &config.policy(),
            &conditions,
            storage_watch,
            clock,
            StorageChannels {
                watermark: &tx,
                observations: &observations,
            },
            &mut latest,
        )
        .await;
        let inputs = driver
            .quotes
            .inputs
            .as_ref()
            .ok_or_else(|| fail("analysis owner lost"))?;
        (
            result,
            reason,
            driver.marks_consumed,
            driver.analysis_cuts,
            inputs.pending_count(),
            inputs.is_catchup_active(),
        )
    };
    let mut error = result.err();
    if error.is_none() {
        let confirmation = kernel.confirmation();
        if confirmation.failed.is_some()
            || confirmation.queued_rows != 0
            || confirmation.pending_boundaries != 0
        {
            error = Some(fail("position stop has unconfirmed effects"));
        } else {
            error = sink.seal_for_restart().err();
        }
    }
    let view = super::super::services::FreshConfirmedReport {
        decision_at: kernel.state().last_decision_at,
        committed_cuts: cuts,
        pending_events: pending,
        decision_hash: kernel.chain().head(),
        authority: kernel.state().authority.clone(),
        economics: kernel.read_economic_report().map_err(fail)?,
    };
    let mut report = build_report(
        &capture_id,
        original.genesis(),
        started,
        clock.read_now(),
        reason,
        if error.is_some() { "FAILED" } else { "CLOSED" },
        &view,
        &services,
        error,
    );
    report.confirmed_phase = if catchup {
        "ANALYSIS_CATCHUP"
    } else {
        "DECISION"
    }
    .into();
    report.checkpoint_observation = services.read_checkpoint_report();
    if let Some(report) = report.checkpoint_observation.as_object_mut() {
        report.insert("position_marks_consumed".into(), marks.into());
        report.insert("position_resume".into(), "DURABLE_CURRENT_STATE".into());
        report.insert("analysis_cuts".into(), cuts.into());
        report.insert(
            "analysis".into(),
            if catchup { "CATCHUP" } else { "READY" }.into(),
        );
    }
    Ok(Some(report))
}

#[cfg(test)]
mod minute_overlap_tests {
    use super::*;
    use crate::live::recorder::inputs::{DecisionInputPolicy, DecisionInputs};
    use crate::live::{endpoint::PublicRestRequest, normalize::IngestSequencer};

    #[test]
    fn selected_rest_minutes_survive_overlap_and_admit_next_minute()
    -> Result<(), Box<dyn std::error::Error>> {
        let policy = DecisionInputPolicy {
            barrier: crypto_data::barrier::BarrierPolicy::INITIAL,
            max_pending_events: 32,
            max_pending_bytes: 65536,
            retained_minutes: 16,
            official_mark_window: Dur::MINUTE,
            mark_close_grace: Dur::SECOND,
        };
        let mut quotes = Quotes {
            inputs: Some(DecisionInputs::new(Ts(1_700_000_100_000_000), policy)?),
            ..Default::default()
        };
        let mut sequence = IngestSequencer::new();
        let mut frame = |mark: bool,
                         open_ms: i64,
                         close: &str|
         -> Result<SequencedFrame, Box<dyn std::error::Error>> {
            let open_ms = 1_700_000_040_000 + open_ms;
            let request = if mark {
                PublicRestRequest::mark_price_klines_1m(Symbol::BTC, 2)?
            } else {
                PublicRestRequest::klines_1m(Symbol::BTC, 2)?
            };
            let body = serde_json::json!([[
                open_ms,
                "100",
                "110",
                "90",
                close,
                "1",
                open_ms + 59_999,
                "100",
                1,
                "1",
                "100",
                "0"
            ]]);
            let decoded = crate::live::normalize::rest::decode_rest_body(
                &request,
                &serde_json::to_vec(&body)?,
                Ts((open_ms + 61_000) * 1000),
            )?
            .remove(0);
            Ok(sequence.assign(decoded, crypto_domain::capability::CapabilityState::Ready))
        };
        quotes.observe_frame(&frame(false, 60_000, "100")?)?;
        quotes.observe_frame(&frame(true, 60_000, "100")?)?;
        let before = quotes
            .inputs
            .as_ref()
            .ok_or("inputs")?
            .capture_snapshot_checked(
                Ts(1_700_000_161_000_000),
                crypto_domain::snapshot::SnapshotLimits {
                    max_entries: 1024,
                    max_string_bytes: 65536,
                },
            )?;
        quotes.bar_floor = Some((Symbol::BTC, Ts(1_700_000_160_000_000)));
        quotes.official_mark_floor = Some((Symbol::BTC, Ts(1_700_000_160_000_000)));
        quotes.observe_frame(&frame(false, 60_000, "105")?)?;
        quotes.observe_frame(&frame(true, 60_000, "105")?)?;
        assert_eq!(
            serde_json::to_value(
                quotes
                    .inputs
                    .as_ref()
                    .ok_or("inputs")?
                    .capture_snapshot_checked(
                        Ts(1_700_000_161_000_000),
                        crypto_domain::snapshot::SnapshotLimits {
                            max_entries: 1024,
                            max_string_bytes: 65536
                        }
                    )?
            )?,
            serde_json::to_value(before)?,
            "overlap cannot rewrite selected input or advance its cursor"
        );
        quotes.observe_frame(&frame(false, 120_000, "105")?)?;
        quotes.observe_frame(&frame(true, 120_000, "105")?)?;
        assert_eq!(quotes.inputs.as_ref().ok_or("inputs")?.pending_count(), 4);
        quotes.bar_floor = None;
        assert!(
            quotes
                .observe_frame(&frame(false, 120_000, "106")?)
                .is_err(),
            "unselected changed pending input must still fail"
        );
        Ok(())
    }
}
