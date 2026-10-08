//! Durable native state, authenticated against a verified physical ledger pointer. Returning
//! this capture still does not authorize a writer: original Tape position and suffix must match.
use std::path::Path;

use super::*;
use crate::decision_tape::DecisionTapePosition;
use crate::kernel::ledger::snapshot::VerifiedLedgerCheckpoint;
use crypto_store::checkpoint::{
    CheckpointEncodingObservation, CheckpointLimits, read_checkpoint, write_checkpoint,
    write_checkpoint_observed,
};
use crypto_store::ledger::{CheckpointFile, LedgerReader};
mod compact;
mod companion;
use crate::dump::book::artifact::Ref;
use compact::read_file;
pub(crate) use companion::read_kernel_checkpoint_with_companion_bounded_controlled;
pub use companion::{
    LoadedKernelCheckpointWithCompanion, read_kernel_checkpoint_with_companion,
    read_kernel_checkpoint_with_companion_bounded,
};

const LEGACY_FILE_SCHEMA: &str = "crypto.v3.KernelStateFile.v1";
const FILE_SCHEMA: &str = "crypto.v3.KernelStateFile.v2";

#[derive(Serialize)]
struct FileView<'a> {
    schema: &'static str,
    completed_steps: u64,
    last_cut: Option<&'a DecisionTapePosition>,
    sections: Ref<'a, KernelStateSections>,
}
struct StateFile {
    completed_steps: u64,
    last_cut: Option<DecisionTapePosition>,
    sections: KernelStateSections,
}
impl<'de> Deserialize<'de> for StateFile {
    fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let file = read_file::<D, ()>(deserializer, false)?;
        Ok(Self {
            completed_steps: file.completed_steps,
            last_cut: file.last_cut,
            sections: file.sections,
        })
    }
}

/// Whole file and physical ledger cut have been checked. The position names the original
/// complete Tape cut; a recovery coordinator must independently verify that input before use.
pub struct LoadedKernelCheckpoint {
    completed_steps: u64,
    last_cut: Option<DecisionTapePosition>,
    captured: CapturedKernelState,
}
impl LoadedKernelCheckpoint {
    pub fn completed_steps(&self) -> u64 {
        self.completed_steps
    }
    pub fn last_cut(&self) -> Option<&DecisionTapePosition> {
        self.last_cut.as_ref()
    }
    pub fn captured(&self) -> &CapturedKernelState {
        &self.captured
    }
    pub fn into_captured(self) -> CapturedKernelState {
        self.captured
    }
}

fn validate_position(
    sections: &KernelStateSections,
    steps: u64,
    cut: Option<&DecisionTapePosition>,
) -> Result<(), KernelError> {
    let valid = match (sections.decision.last_decision_at, cut) {
        (None, None) => steps == 0,
        (Some(at), Some(cut)) => {
            steps > 0
                && cut.prefix_first_seq > 0
                && cut.prefix_first_seq <= cut.first_seq
                && cut.first_seq > 0
                && cut.last_seq >= cut.first_seq
                && cut.decision_at == at
                && at == sections.captured_at
        }
        _ => false,
    };
    if !valid {
        return Err(refuse("checkpoint decision Tape position/cut differs"));
    }
    Ok(())
}

impl CapturedKernelState {
    /// Write/fsync all native owners before publishing their pointer with record_checkpoint.
    /// This serializes the captured owners directly into bounded typed columnar frames.
    pub fn write_file(
        &self,
        root: &Path,
        relative_dir: &str,
        completed_steps: u64,
        last_cut: Option<&DecisionTapePosition>,
        limits: CheckpointLimits,
    ) -> Result<CheckpointFile, KernelError> {
        validate_position(&self.sections, completed_steps, last_cut)?;
        write_checkpoint(
            root,
            relative_dir,
            &FileView {
                schema: FILE_SCHEMA,
                completed_steps,
                last_cut,
                sections: Ref(&self.sections),
            },
            limits,
        )
        .map_err(refuse)
    }

    /// Additive metadata-only observation of the original direct encoding and publication.
    pub fn write_file_observed(
        &self,
        root: &Path,
        relative_dir: &str,
        completed_steps: u64,
        last_cut: Option<&DecisionTapePosition>,
        limits: CheckpointLimits,
        observation: &mut CheckpointEncodingObservation,
    ) -> Result<CheckpointFile, KernelError> {
        *observation = CheckpointEncodingObservation::default();
        validate_position(&self.sections, completed_steps, last_cut)?;
        write_checkpoint_observed(
            root,
            relative_dir,
            &FileView {
                schema: FILE_SCHEMA,
                completed_steps,
                last_cut,
                sections: Ref(&self.sections),
            },
            limits,
            observation,
        )
        .map_err(refuse)
    }
}

pub fn read_kernel_checkpoint(
    root: &Path,
    original_ledger: &LedgerReader,
    checkpoint_seq: u64,
    run_key: RunKey,
    limits: CheckpointLimits,
) -> Result<LoadedKernelCheckpoint, KernelError> {
    let anchor = VerifiedLedgerCheckpoint::read(original_ledger, checkpoint_seq, run_key)?;
    let file: StateFile = read_checkpoint(root, anchor.file(), limits).map_err(refuse)?;
    validate_loaded_sections(
        file.completed_steps,
        file.last_cut,
        file.sections,
        &anchor,
        run_key,
    )
}

/// Decode native history with the same independent owner limits used by restore.
/// Books, inputs, auxiliary, campaign and companion retain their existing store/import guards.
pub fn read_kernel_checkpoint_bounded(
    root: &Path,
    original_ledger: &LedgerReader,
    checkpoint_seq: u64,
    run_key: RunKey,
    limits: CheckpointLimits,
    owner_limits: crypto_domain::snapshot::SnapshotLimits,
) -> Result<LoadedKernelCheckpoint, KernelError> {
    read_kernel_checkpoint_bounded_controlled(
        root,
        original_ledger,
        checkpoint_seq,
        run_key,
        limits,
        owner_limits,
        &crypto_store::checkpoint::CheckpointReadControl::default(),
    )
}

pub(crate) fn read_kernel_checkpoint_bounded_controlled(
    root: &Path,
    original_ledger: &LedgerReader,
    checkpoint_seq: u64,
    run_key: RunKey,
    limits: CheckpointLimits,
    owner_limits: crypto_domain::snapshot::SnapshotLimits,
    control: &crypto_store::checkpoint::CheckpointReadControl,
) -> Result<LoadedKernelCheckpoint, KernelError> {
    control.check().map_err(refuse)?;
    let anchor = VerifiedLedgerCheckpoint::read(original_ledger, checkpoint_seq, run_key)?;
    let file = crypto_store::checkpoint::read_checkpoint_with_seed_controlled(
        root,
        anchor.file(),
        limits,
        compact::FileSeed::<()> {
            with_companion: false,
            owner_limits,
            marker: std::marker::PhantomData,
        },
        control,
    )
    .map_err(refuse)?;
    validate_loaded_sections(
        file.completed_steps,
        file.last_cut,
        file.sections,
        &anchor,
        run_key,
    )
}

fn validate_loaded_sections(
    completed_steps: u64,
    last_cut: Option<DecisionTapePosition>,
    sections: KernelStateSections,
    anchor: &VerifiedLedgerCheckpoint,
    run_key: RunKey,
) -> Result<LoadedKernelCheckpoint, KernelError> {
    let s = &sections;
    if s.schema != SCHEMA
        || s.run_key != run_key
        || s.engine != crate::replay::kernel_run::KERNEL_ENGINE_VERSION
        || s.captured_at != anchor.decision_at()
        || s.ledger.captured_at != anchor.decision_at()
        || s.ledger.run_key != run_key
        || s.ledger.chain_seq != anchor.chain().count()
        || s.ledger.chain_head != anchor.chain().head()
    {
        return Err(refuse(
            "authenticated file schema/run/cut/chain differs from ledger",
        ));
    }
    validate_position(s, completed_steps, last_cut.as_ref())?;
    Ok(LoadedKernelCheckpoint {
        completed_steps,
        last_cut,
        captured: CapturedKernelState { sections },
    })
}
