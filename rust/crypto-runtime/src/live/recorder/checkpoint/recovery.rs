//! Cold recovery authenticates the native suffix; explicit WAL adoption can finish existing cuts.
//! A decision Tape does not contain every market observation. These owners stay quarantined
//! until market recurrence, transport and dequeue-cursor reconciliation can be proved.
use super::*;
use crate::decision_tape::DecisionTapePosition;
use crate::kernel::{Kernel, KernelConfig, OwnedSymbolSource};
pub use crate::live::recorder::inputs::reconcile::CheckpointInputReconciliation;
use crate::live::recorder::inputs::{DecisionInputs, DecisionInputsSnapshot};
use crate::projection::activation::{ActivationCutBefore, ActivationReceiptCache};
use crate::projection::command_receipts::{CombinedCommandReceipts, NativeCutReceiptObserver};
use crate::recovery::RecoveryError;
use crate::recovery::full_state::{
    CheckpointRecovery, FullRecovered, recover_owned_kernel_from_checkpoint_items_native_observed,
};
use crypto_store::control_inbox::InboxReadLimits;
use crypto_store::control_inbox::activation::ActivationReadLimits;
use crypto_store::holdout::HoldoutLedger;
mod market;
mod minute_admission;
mod wal;
pub use market::{
    RecorderMarketRecovery, RecoveredDecisionRecorder, RecoveryDecisionRun, RecoveryRunPhase,
    RecoveryRunReport,
};
use minute_admission::{MinuteRestoration, MinuteRestorationOrigin};

fn prepare_recorded_buffers(
    buffers: Option<&PreparedStoreBuffers>,
    core: &crate::live::recorder::core::PreparedRecordedCoreSources,
    at: Ts,
    limits: SnapshotLimits,
) -> Result<Option<PreparedStoreBuffers>, RecoveryError> {
    if core.marks.is_empty() {
        return Ok(None);
    }
    buffers
        .ok_or_else(|| lineage("recorded mark selection requires original Store buffers"))?
        .prepare_recorded_marks(&core.marks, at, limits)
        .map(Some)
        .map_err(lineage)
}

struct CheckpointOwners {
    core: RecorderCore,
    pending: DecisionInputs,
    checkpoint_cut_count: u64,
    inputs: CheckpointInputReconciliation,
    sink: Option<PreparedStoreBuffers>,
    minute: MinuteRestoration,
    operator_receipts: crate::projection::operator::OperatorReceiptCache,
    operator_before: Option<crate::projection::operator::OperatorCutBefore>,
    activation_receipts: Option<ActivationReceiptCache>,
    activation_before: Option<ActivationCutBefore>,
}

/// Economic state has matched the durable ledger. Applied closed input identities are retained,
/// while raw market recurrence still derives from the checkpoint. No mutable kernel, writer,
/// session binder or runnable core is exported.
/// Reconciliation wait is explicit even with an empty suffix; unrecorded observations may
/// have arrived between the last durable cut and the crash.
pub struct RecorderRecovery<'a> {
    recovered: FullRecovered<'a>,
    checkpoint_core: RecorderCore,
    checkpoint_cut_count: u64,
    inputs: CheckpointInputReconciliation,
    durable_pending: DecisionInputs,
    run_key: RunKey,
    checkpoint_pointer: crypto_store::ledger::LedgerRow,
    checkpoint_buffers: Option<PreparedStoreBuffers>,
    minute_origin: Option<MinuteRestorationOrigin>,
    seed_at: Ts,
    live_limits: SnapshotLimits,
    operator_receipts: Option<crate::projection::operator::OperatorReceiptCache>,
    activation_receipts: Option<ActivationReceiptCache>,
}

impl RecorderRecovery<'_> {
    /// Move only the bounded evidence observed by the original verified physical reader.
    /// Pre-checkpoint consumption hashes do not manufacture historical application receipts.
    pub fn take_recovered_activation_receipts(&mut self) -> Option<ActivationReceiptCache> {
        self.activation_receipts.take()
    }

    #[cfg(test)]
    pub(crate) fn read_operator_receipts(
        &self,
        at: Ts,
    ) -> Vec<serde_json::Map<String, serde_json::Value>> {
        self.operator_receipts
            .as_ref()
            .map(|cache| cache.read_rows(self.kernel().state().last_inbox_seq, at))
            .unwrap_or_default()
    }
    /// Earliest authenticated buffer/proof. The current file proof must include this origin;
    /// retention or a later pending cursor cannot silently shorten historical reconciliation.
    pub fn required_publication_start(&self) -> Option<Ts> {
        let buffers = self
            .checkpoint_buffers
            .as_ref()
            .and_then(PreparedStoreBuffers::required_publication_start);
        // An active startup proof is reused, not re-armed, and admits its rows again from its
        // `start`; a genesis proof starts at the seed-tail reconstruction minute, one minute
        // before the seed (2026-10-10 22:13: mark_1m 08:59 published at genesis was refused as
        // "historical publication evidence unavailable" against a history window from 09:00).
        let catchup = self
            .durable_pending
            .read_catchup_proof()
            .filter(|proof| !proof.finished)
            .map(|proof| proof.start);
        match (buffers, catchup) {
            (Some(buffers), Some(catchup)) => Some(buffers.min(catchup)),
            (buffers, catchup) => buffers.or(catchup),
        }
    }

    /// Retained authenticated store state; legacy artifacts cannot attest output continuity.
    pub fn has_sink_buffer_checkpoint(&self) -> bool {
        self.checkpoint_buffers.is_some()
    }

    pub fn kernel(&self) -> &Kernel<'_> {
        &self.recovered.kernel
    }

    pub fn completed_steps(&self) -> u64 {
        self.recovered.completed_steps
    }

    pub fn last_cut(&self) -> Option<&DecisionTapePosition> {
        self.recovered.last_cut.as_ref()
    }

    pub fn matched_suffix_rows(&self) -> u64 {
        self.recovered.matched_suffix_rows
    }

    pub fn inputs(&self) -> &CheckpointInputReconciliation {
        &self.inputs
    }

    pub fn checkpoint_core(&self) -> &RecorderCore {
        &self.checkpoint_core
    }

    pub fn checkpoint_cut_count(&self) -> u64 {
        self.checkpoint_cut_count
    }

    /// Original authenticated checkpoint pointer; its physical seq is not a chain ordinal.
    pub fn read_checkpoint_pointer(&self) -> &crypto_store::ledger::LedgerRow {
        &self.checkpoint_pointer
    }

    pub fn read_checkpoint_cut(&self) -> Option<&DecisionTapePosition> {
        self.checkpoint_core.last_decision_position.as_ref()
    }

    pub fn verified_ledger_tail(&self) -> crypto_store::ledger::LedgerTail {
        self.recovered.verified_ledger_tail()
    }

    pub fn verified_tape_prefix(&self) -> crypto_store::tape::TapePrefix {
        self.recovered.verified_tape_prefix()
    }

    pub fn verified_tape_range(&self) -> Option<(u64, u64)> {
        self.recovered.verified_tape_range()
    }

    /// Diagnostic snapshot after applied consumption, retention and closed-identity folding.
    /// Unapplied WAL inputs remain. Raw samples are not reconstructed from closed OHLC; this
    /// is not an attestation of all market observations or permission to resume a session.
    pub fn durable_pending_snapshot(
        &self,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<DecisionInputsSnapshot, LiveError> {
        self.durable_pending.capture_snapshot_checked(at, limits)
    }

    pub fn awaiting_market_reconciliation(&self) -> bool {
        true
    }
}

fn lineage(detail: impl std::fmt::Display) -> RecoveryError {
    RecoveryError::Lineage(format!("recorder suffix reconciliation: {detail}"))
}

/// Original immutable config/seed, same authenticated artifact and one physical Tape pass.
/// Only cuts actually applied by native ledger recovery consume checkpoint pending inputs.
/// Later write-ahead cuts are validated without promoting their effects or dequeue cursor.
pub fn recover_recorder_from_checkpoint<'a>(
    config: &'a KernelConfig,
    sources: Vec<OwnedSymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
    seed_at: Ts,
    policy: &ResidentPolicy,
    live_limits: SnapshotLimits,
) -> Result<RecorderRecovery<'a>, RecoveryError> {
    recover_recorder_with_guard(
        config,
        sources,
        input,
        seed_at,
        policy,
        live_limits,
        None,
        None,
        None,
    )
}

/// The original typed admission marker is the only authority for post-checkpoint closed
/// minute pages. Every original Range is rechecked against the supplied holdout ledger.
/// Raw pages without a native cut remain quarantined; derived input allocations are never
/// reconstructed from raw row order or a guessed sequence.
pub fn recover_recorder_from_checkpoint_guarded<'a>(
    config: &'a KernelConfig,
    sources: Vec<OwnedSymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
    seed_at: Ts,
    policy: &ResidentPolicy,
    live_limits: SnapshotLimits,
    guard: &HoldoutLedger,
) -> Result<RecorderRecovery<'a>, RecoveryError> {
    recover_recorder_with_guard(
        config,
        sources,
        input,
        seed_at,
        policy,
        live_limits,
        Some(guard),
        None,
        None,
    )
}

/// Observe activation receipts and positive consumption in the same authenticated Tape pass.
/// Budgets come from the original registry and inbox owners; legacy wrappers do not claim
/// complete activation history without an explicitly supplied observation budget.
#[allow(clippy::too_many_arguments)]
pub fn recover_recorder_from_checkpoint_guarded_observed<'a>(
    config: &'a KernelConfig,
    sources: Vec<OwnedSymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
    seed_at: Ts,
    policy: &ResidentPolicy,
    live_limits: SnapshotLimits,
    guard: &HoldoutLedger,
    inbox_limits: InboxReadLimits,
) -> Result<RecorderRecovery<'a>, RecoveryError> {
    recover_recorder_observed_with_locations(
        config,
        sources,
        input,
        seed_at,
        policy,
        live_limits,
        guard,
        inbox_limits,
        None,
    )
}

/// Explicit cold origin proof changes only filesystem lookup, not native owner identities.
#[allow(clippy::too_many_arguments)]
pub fn recover_recorder_from_checkpoint_guarded_observed_with_cold_replica<'a>(
    config: &'a KernelConfig,
    sources: Vec<OwnedSymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
    seed_at: Ts,
    policy: &ResidentPolicy,
    live_limits: SnapshotLimits,
    guard: &HoldoutLedger,
    inbox_limits: InboxReadLimits,
    replica: &crypto_store::retention::CheckedColdReplica,
) -> Result<RecorderRecovery<'a>, RecoveryError> {
    recover_recorder_observed_with_locations(
        config,
        sources,
        input,
        seed_at,
        policy,
        live_limits,
        guard,
        inbox_limits,
        Some(replica),
    )
}

#[allow(clippy::too_many_arguments)]
fn recover_recorder_observed_with_locations<'a>(
    config: &'a KernelConfig,
    sources: Vec<OwnedSymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
    seed_at: Ts,
    policy: &ResidentPolicy,
    live_limits: SnapshotLimits,
    guard: &HoldoutLedger,
    inbox_limits: InboxReadLimits,
    replica: Option<&crypto_store::retention::CheckedColdReplica>,
) -> Result<RecorderRecovery<'a>, RecoveryError> {
    if inbox_limits.max_file_bytes == 0
        || inbox_limits.max_rows == 0
        || inbox_limits.max_rows >= i64::MAX as usize
        || inbox_limits.max_text_bytes == 0
        || inbox_limits.max_single_text_bytes == 0
        || inbox_limits.busy_timeout.is_zero()
    {
        return Err(lineage("invalid original activation observation budget"));
    }
    let registry = config
        .package_registry
        .read_limits()
        .ok_or_else(|| lineage("original activation registry budget unavailable"))?;
    recover_recorder_with_guard(
        config,
        sources,
        input,
        seed_at,
        policy,
        live_limits,
        Some(guard),
        Some(ActivationReadLimits {
            inbox: inbox_limits,
            max_request_bytes: registry.max_request_bytes,
            max_command_receipts: registry.max_command_receipts,
        }),
        replica,
    )
}

#[allow(clippy::too_many_arguments)]
fn recover_recorder_with_guard<'a>(
    config: &'a KernelConfig,
    sources: Vec<OwnedSymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
    seed_at: Ts,
    policy: &ResidentPolicy,
    live_limits: SnapshotLimits,
    guard: Option<&HoldoutLedger>,
    activation_limits: Option<ActivationReadLimits>,
    replica: Option<&crypto_store::retention::CheckedColdReplica>,
) -> Result<RecorderRecovery<'a>, RecoveryError> {
    let checkpoint_pointer = input
        .ledger
        .read_row(input.checkpoint_seq)?
        .ok_or_else(|| lineage("checkpoint pointer missing"))?;
    let (recovered, owners) = recover_owned_kernel_from_checkpoint_items_native_observed(
        config,
        sources,
        input,
        |kernel, companion: RecorderCompanion| {
            let origin = companion
                .sink
                .as_ref()
                .map(MinuteRestorationOrigin::from_sink);
            let (core, session, sink) = prepare_owners_with_locations(
                kernel,
                companion,
                seed_at,
                policy,
                live_limits,
                replica,
            )
            .map_err(lineage)?;
            let inputs = session
                .pending_reconciliation(live_limits)
                .map_err(lineage)?;
            Ok(CheckpointOwners {
                core,
                checkpoint_cut_count: session.checkpoint_cut_count(),
                pending: session.into_checkpoint_inputs(),
                inputs,
                sink,
                minute: MinuteRestoration::new(origin, config.run_key, seed_at, live_limits)?,
                operator_receipts:
                    crate::projection::operator::OperatorReceiptCache::from_native_budget(
                        policy
                            .inputs
                            .max_pending_events
                            .min(live_limits.max_entries),
                        policy
                            .inputs
                            .max_pending_bytes
                            .min(live_limits.max_string_bytes),
                        live_limits.max_string_bytes,
                    ),
                operator_before: None,
                activation_receipts: activation_limits.map(ActivationReceiptCache::new),
                activation_before: None,
            })
        },
        |owners, cursor, item| {
            let apply = cursor.apply;
            owners.operator_before = apply
                .then(|| crate::projection::operator::OperatorCutBefore::capture(cursor.kernel));
            owners.activation_before = (apply && owners.activation_receipts.is_some())
                .then(|| ActivationCutBefore::capture(cursor.kernel));
            let checkpoint_covered = cursor.observed_steps < owners.checkpoint_cut_count;
            owners.minute.observe(
                &mut owners.core,
                &mut owners.pending,
                &mut owners.inputs,
                guard,
                cursor,
                item,
            )?;
            if checkpoint_covered
                && let crate::decision_tape::PositionedTapeItem::Step(cut) = item
                && let Some(cache) = &mut owners.activation_receipts
            {
                // The checkpoint authenticates consumption, not the missing original P0
                // application cut. Return this evidence only after complete prefix checks.
                cache.observe_consumed_step(&cut.step).map_err(lineage)?;
            }
            if apply
                && let crate::decision_tape::PositionedTapeItem::Step(cut) = item
                && cut.step.is_analysis()
            {
                // Both source owners preflight before any native step. The post-step callback
                // prepares the same unchanged owners again and performs infallible assignments.
                owners
                    .pending
                    .prepare_recorded_sources(&cut.step)
                    .map_err(lineage)?;
                if guard.is_some() {
                    let core = owners
                        .core
                        .prepare_recorded_closed_minute_sources(&cut.step)
                        .map_err(lineage)?;
                    prepare_recorded_buffers(
                        owners.sink.as_ref(),
                        &core,
                        cut.step.batch.decision_at,
                        live_limits,
                    )?;
                }
            }
            Ok(())
        },
        |owners, cut, applied| {
            owners.inputs.observe_cut(cut, applied).map_err(lineage)?;
            if applied {
                if cut.step.is_analysis() {
                    let sources = owners
                        .pending
                        .prepare_recorded_sources(&cut.step)
                        .map_err(lineage)?;
                    let core = guard
                        .map(|_| {
                            owners
                                .core
                                .prepare_recorded_closed_minute_sources(&cut.step)
                        })
                        .transpose()
                        .map_err(lineage)?;
                    let buffers = core
                        .as_ref()
                        .map(|core| {
                            prepare_recorded_buffers(
                                owners.sink.as_ref(),
                                core,
                                cut.step.batch.decision_at,
                                live_limits,
                            )
                        })
                        .transpose()?
                        .flatten();
                    owners.pending.apply_recorded_sources(sources);
                    if let Some(core) = core {
                        owners.core.apply_recorded_closed_minute_sources(core);
                    }
                    if let Some(buffers) = buffers {
                        owners.sink = Some(buffers);
                    }
                }
                if let Some(cache) = &mut owners.activation_receipts {
                    cache.observe_consumed_step(&cut.step).map_err(lineage)?;
                }
            }
            Ok(())
        },
        |owners, cut, rows, kernel| {
            if let Some(before) = owners.operator_before.take() {
                if let (Some(activation), Some(activation_before)) = (
                    &mut owners.activation_receipts,
                    owners.activation_before.take(),
                ) {
                    let mut receipts = CombinedCommandReceipts {
                        operator: &mut owners.operator_receipts,
                        activation,
                    };
                    receipts.stage(
                        &(before, activation_before),
                        &cut.step,
                        rows,
                        &cut.position,
                        kernel,
                    );
                    receipts.commit(&cut.position, kernel);
                } else {
                    owners
                        .operator_receipts
                        .stage(&before, &cut.step, rows, &cut.position, kernel);
                    owners.operator_receipts.commit(&cut.position, kernel);
                }
            } else {
                owners
                    .operator_receipts
                    .abort("VERIFIED_RECOVERY_SUFFIX_BEFORE_CURSOR_UNOBSERVED");
                if let Some(cache) = &mut owners.activation_receipts {
                    cache.abort("VERIFIED_RECOVERY_SUFFIX_BEFORE_CURSOR_UNOBSERVED");
                }
            }
        },
    )?;
    owners.minute.finish()?;
    let minute_origin = owners.minute.origin();
    let checkpoint_cut_count = owners.checkpoint_cut_count;
    let adoption = owners
        .inputs
        .prepare_pending_adoption(owners.pending)
        .map_err(lineage)?;
    if checkpoint_cut_count.checked_add(adoption.durable_applied_cuts())
        != Some(recovered.completed_steps)
    {
        return Err(lineage("pending adoption and economic cut count differ"));
    }
    let mut activation_receipts = owners.activation_receipts;
    if let Some(cache) = &mut activation_receipts {
        // The shared pass has checked original seq1 through EOF, the checkpoint anchor,
        // ledger tail and the exact pending-consumption cursor before claiming completeness.
        cache.confirm_complete_history();
    }
    Ok(RecorderRecovery {
        recovered,
        checkpoint_core: owners.core,
        checkpoint_cut_count,
        inputs: owners.inputs,
        durable_pending: adoption.into_inputs(),
        run_key: config.run_key,
        checkpoint_pointer,
        checkpoint_buffers: owners.sink,
        minute_origin,
        seed_at,
        live_limits,
        operator_receipts: Some(owners.operator_receipts),
        activation_receipts,
    })
}
