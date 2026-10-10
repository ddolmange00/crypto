//! Session owner only. The coordinator must authenticate this DTO alongside a restored
//! recorder and kernel; this component API neither reads files nor attaches a writer.
use super::*;
use crate::decision_tape::DecisionTapePosition;
use crate::kernel::ledger::snapshot::LedgerTaskSnapshot;
use crate::live::recorder::inputs::DecisionInputsSnapshot;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

const SCHEMA: &str = "crypto.v3.DecisionSession.v3";

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DecisionSessionSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub cuts: u64,
    /// Between-minute physical cuts do not advance the analysis input cursor.
    #[serde(default)]
    pub quote_cuts: u64,
    /// Dequeue sequence, distinct from physical Tape row sequence.
    pub next_input_sequence: u64,
    pub last_position: Option<DecisionTapePosition>,
    pub kernel_ledger: LedgerTaskSnapshot,
    pub inputs: DecisionInputsSnapshot,
}

/// Native inputs validated once, awaiting the matching restored kernel. Not deserializable.
pub struct PreparedDecisionSession {
    inputs: DecisionInputs,
    cuts: u64,
    last_position: Option<DecisionTapePosition>,
    next_input_sequence: u64,
    kernel_ledger: LedgerTaskSnapshot,
    kernel_binding: Option<crate::kernel::snapshot::KernelStateBinding>,
}

impl PreparedDecisionSession {
    pub(in crate::live::recorder) fn pending_reconciliation(
        &self,
        limits: SnapshotLimits,
    ) -> Result<crate::live::recorder::inputs::reconcile::CheckpointInputReconciliation, LiveError>
    {
        crate::live::recorder::inputs::reconcile::CheckpointInputReconciliation::from_native(
            &self.inputs,
            self.next_input_sequence,
            limits,
        )
    }

    pub(in crate::live::recorder) fn checkpoint_cut_count(&self) -> u64 {
        self.cuts
    }

    /// Recovery consumes this checkpoint-only binder before adopting durable pending inputs.
    /// Its old kernel/ledger binding must never be reused after applying a native suffix.
    pub(in crate::live::recorder) fn into_checkpoint_inputs(self) -> DecisionInputs {
        self.inputs
    }

    pub(in crate::live::recorder) fn with_kernel_binding(
        mut self,
        binding: crate::kernel::snapshot::KernelStateBinding,
    ) -> Self {
        self.kernel_binding = Some(binding);
        self
    }

    pub fn bind<'k, 'a>(
        self,
        kernel: &'k mut Kernel<'a>,
        core: &RecorderCore,
    ) -> Result<DecisionSession<'k, 'a>, LiveError> {
        if let Some(binding) = &self.kernel_binding {
            kernel.validate_snapshot_binding(binding).map_err(refuse)?;
        }
        let reference_at = self
            .last_position
            .as_ref()
            .map_or(kernel.genesis_at(), |p| p.decision_at);
        if core.last_decision_position_checked()? != self.last_position.as_ref()
            || core.read_next_input_sequence() != self.next_input_sequence
            || kernel
                .capture_ledger_snapshot(reference_at)
                .map_err(refuse)?
                != self.kernel_ledger
        {
            return Err(refuse("prepared kernel/core binding differs"));
        }
        let session = DecisionSession {
            kernel,
            inputs: self.inputs,
            failed: None,
            cuts: self.cuts,
            last_position: self.last_position,
        };
        session.validate_recorder_binding(core)?;
        Ok(session)
    }
}

impl DecisionSessionSnapshot {
    /// The genuine native snapshot instant: genesis before any cut, then the actual decision.
    pub(in crate::live::recorder) fn reference_at(&self) -> Ts {
        self.last_position
            .as_ref()
            .map_or(self.inputs.seed_at, |p| p.decision_at)
    }

    /// Checkpoint-only view of the original native pending owner. No session or writer is minted.
    pub(in crate::live::recorder) fn capture_recovery_checked(
        kernel: &Kernel<'_>,
        core: &RecorderCore,
        inputs: &DecisionInputs,
        cuts: u64,
        position: Option<&DecisionTapePosition>,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        let reference_at = position.map_or(kernel.genesis_at(), |p| p.decision_at);
        if core.last_decision_position_checked()? != position
            || at < reference_at
            || kernel.state().last_decision_at != position.map(|p| p.decision_at)
        {
            return Err(refuse(
                "native recovery checkpoint cut or observation differs",
            ));
        }
        let ledger = kernel
            .capture_ledger_snapshot(reference_at)
            .map_err(refuse)?;
        let inputs = inputs.capture_snapshot_checked(at, input_budget(limits, &ledger)?)?;
        let quote_cuts = cuts
            .checked_sub(analysis_cut_count(inputs.seed_at, inputs.boundary)?)
            .ok_or_else(|| refuse("analysis count exceeds physical cuts"))?;
        validate_cursor(&inputs, cuts, quote_cuts, position, false)?;
        if position.is_none() && inputs.seed_at != reference_at {
            return Err(refuse("original input seed and native genesis differ"));
        }
        let next_input_sequence = core.read_next_input_sequence();
        validate_sequence(&inputs, next_input_sequence)?;
        Ok(Self {
            schema: SCHEMA.into(),
            captured_at: at,
            cuts,
            quote_cuts,
            next_input_sequence,
            last_position: position.cloned(),
            kernel_ledger: ledger,
            inputs,
        })
    }

    pub(in crate::live::recorder) fn prepare_restoration(
        self,
        core: &RecorderCore,
        at: Ts,
        seed_at: Ts,
        policy: DecisionInputPolicy,
        limits: SnapshotLimits,
    ) -> Result<PreparedDecisionSession, LiveError> {
        let legacy = self.schema == "crypto.v3.DecisionSession.v2"
            || (self.schema == "crypto.v3.DecisionSession.v1" && self.last_position.is_some());
        if (self.schema != SCHEMA && !legacy)
            || self.captured_at != at
            || at < self.reference_at()
            || core.last_decision_position_checked()? != self.last_position.as_ref()
            || core.read_next_input_sequence() != self.next_input_sequence
            || policy.official_mark_window != core.read_policy().mark_official_window
            || policy.mark_close_grace != core.read_policy().rollup_close_grace
        {
            return Err(refuse("recorder, cutoff or schema differs"));
        }
        validate_cursor(
            &self.inputs,
            self.cuts,
            self.quote_cuts,
            self.last_position.as_ref(),
            legacy,
        )?;
        validate_sequence(&self.inputs, self.next_input_sequence)?;
        let limits = input_budget(limits, &self.kernel_ledger)?;
        let inputs =
            DecisionInputs::restore_snapshot_checked(self.inputs, at, seed_at, policy, limits)?;
        Ok(PreparedDecisionSession {
            inputs,
            cuts: self.cuts,
            last_position: self.last_position,
            next_input_sequence: self.next_input_sequence,
            kernel_ledger: self.kernel_ledger,
            kernel_binding: None,
        })
    }
}

fn refuse(detail: impl std::fmt::Display) -> LiveError {
    LiveError::frame(format!("decision session snapshot: {detail}"))
}

impl<'k, 'a> DecisionSession<'k, 'a> {
    /// Call under the loop's exclusive borrow, with a cutoff covering every observed receipt.
    /// The physical cut remains the last completed decision even if later inputs are pending.
    pub fn capture_snapshot_checked(
        &self,
        core: &RecorderCore,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<DecisionSessionSnapshot, LiveError> {
        self.check_failure()?;
        DecisionSessionSnapshot::capture_recovery_checked(
            self.kernel,
            core,
            &self.inputs,
            self.cuts,
            self.last_position.as_ref(),
            at,
            limits,
        )
    }

    pub fn restore_snapshot_checked(
        kernel: &'k mut Kernel<'a>,
        core: &RecorderCore,
        snapshot: DecisionSessionSnapshot,
        at: Ts,
        seed_at: Ts,
        policy: DecisionInputPolicy,
        limits: SnapshotLimits,
    ) -> Result<Self, LiveError> {
        snapshot
            .prepare_restoration(core, at, seed_at, policy, limits)?
            .bind(kernel, core)
    }
}

fn validate_sequence(inputs: &DecisionInputsSnapshot, next: u64) -> Result<(), LiveError> {
    if next == u64::MAX
        || inputs
            .pending
            .iter()
            .any(|p| p.envelope.ingest_seq.is_none_or(|seq| seq >= next))
    {
        return Err(refuse(
            "dequeue cursor precedes pending observations or is exhausted",
        ));
    }
    Ok(())
}

fn input_budget(
    limits: SnapshotLimits,
    ledger: &LedgerTaskSnapshot,
) -> Result<SnapshotLimits, LiveError> {
    let strings = SCHEMA
        .len()
        .checked_add(ledger.schema.len())
        .ok_or_else(|| refuse("string budget overflow"))?;
    Ok(SnapshotLimits {
        max_entries: limits
            .max_entries
            .checked_sub(2)
            .ok_or_else(|| refuse("owner budget"))?,
        max_string_bytes: limits
            .max_string_bytes
            .checked_sub(strings)
            .ok_or_else(|| refuse("string budget"))?,
    })
}

fn validate_cursor(
    inputs: &DecisionInputsSnapshot,
    cuts: u64,
    quote_cuts: u64,
    position: Option<&DecisionTapePosition>,
    legacy: bool,
) -> Result<(), LiveError> {
    if analysis_cut_count(inputs.seed_at, inputs.boundary)?.checked_add(quote_cuts) != Some(cuts)
        || (legacy && quote_cuts != 0)
    {
        return Err(refuse(
            "analysis and quote counts differ from physical cuts",
        ));
    }
    validate_cut_cursor(
        inputs.seed_at,
        inputs.boundary,
        inputs.last_decision,
        cuts,
        position,
        legacy,
    )
}

fn analysis_cut_count(seed: Ts, boundary: Ts) -> Result<u64, LiveError> {
    let elapsed = boundary
        .0
        .checked_sub(seed.0)
        .ok_or_else(|| refuse("input cursor overflow"))?;
    if elapsed < Dur::MINUTE.0 || elapsed % Dur::MINUTE.0 != 0 {
        return Err(refuse("input minute cursor differs"));
    }
    u64::try_from(elapsed / Dur::MINUTE.0 - 1).map_err(|_| refuse("minute cursor overflow"))
}

pub(in crate::live::recorder) fn validate_cut_cursor(
    seed: Ts,
    boundary: Ts,
    last: Option<Ts>,
    cuts: u64,
    position: Option<&DecisionTapePosition>,
    legacy: bool,
) -> Result<(), LiveError> {
    let minutes = analysis_cut_count(seed, boundary)?;
    let valid_position = match position {
        None => cuts == 0 && last.is_none(),
        Some(position) => {
            cuts != 0
                && if legacy {
                    last == Some(position.decision_at)
                } else {
                    last.is_none_or(|at| at <= position.decision_at)
                }
                && position.first_seq != 0
                && position.last_seq >= position.first_seq
                && position.prefix_first_seq == 1
        }
    };
    if minutes > cuts
        || (legacy && minutes != cuts)
        || (minutes == 0) != last.is_none()
        || !valid_position
    {
        return Err(refuse("input cursor and physical decision cut differ"));
    }
    Ok(())
}
