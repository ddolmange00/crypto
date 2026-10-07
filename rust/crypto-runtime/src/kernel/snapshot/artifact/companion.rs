//! One authenticated typed artifact for kernel sections and an application-owned companion.
//! Generic decoding authenticates bytes, not the companion's native semantic invariants.
use super::*;
use serde::de::DeserializeOwned;

pub(super) const LEGACY_COMPANION_SCHEMA: &str = "crypto.v3.KernelStateCompanionFile.v1";
pub(super) const COMPANION_SCHEMA: &str = "crypto.v3.KernelStateCompanionFile.v2";

#[derive(Serialize)]
struct CompanionView<'a, C: Serialize> {
    schema: &'static str,
    completed_steps: u64,
    last_cut: Option<&'a DecisionTapePosition>,
    sections: Ref<'a, KernelStateSections>,
    companion: &'a C,
}

struct CompanionFile<C> {
    completed_steps: u64,
    last_cut: Option<DecisionTapePosition>,
    sections: KernelStateSections,
    companion: C,
}
impl<'de, C: Deserialize<'de>> Deserialize<'de> for CompanionFile<C> {
    fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        use serde::de::Error as _;
        let file = read_file(deserializer, true)?;
        Ok(Self {
            completed_steps: file.completed_steps,
            last_cut: file.last_cut,
            sections: file.sections,
            companion: file
                .companion
                .ok_or_else(|| D::Error::custom("missing authenticated companion"))?,
        })
    }
}

pub struct LoadedKernelCheckpointWithCompanion<C> {
    kernel: LoadedKernelCheckpoint,
    companion: C,
}
impl<C> LoadedKernelCheckpointWithCompanion<C> {
    pub fn kernel(&self) -> &LoadedKernelCheckpoint {
        &self.kernel
    }
    pub fn companion(&self) -> &C {
        &self.companion
    }
    pub fn into_parts(self) -> (LoadedKernelCheckpoint, C) {
        (self.kernel, self.companion)
    }
}

impl CapturedKernelState {
    /// Borrow the existing native sections; serialization never clones the history owner.
    /// The caller validates companion owners against this kernel/cut before pointer publication.
    pub fn write_file_with_companion<C: Serialize>(
        &self,
        root: &Path,
        relative_dir: &str,
        completed_steps: u64,
        last_cut: Option<&DecisionTapePosition>,
        companion: &C,
        limits: CheckpointLimits,
    ) -> Result<CheckpointFile, KernelError> {
        validate_position(&self.sections, completed_steps, last_cut)?;
        write_checkpoint(
            root,
            relative_dir,
            &CompanionView {
                schema: COMPANION_SCHEMA,
                completed_steps,
                last_cut,
                sections: Ref(&self.sections),
                companion,
            },
            limits,
        )
        .map_err(refuse)
    }
}

/// Both payloads pass whole-file authentication before decoding and again before returning.
/// The native companion owner must additionally check run/cursor/policy/observation relations.
pub fn read_kernel_checkpoint_with_companion<C: DeserializeOwned>(
    root: &Path,
    original_ledger: &LedgerReader,
    checkpoint_seq: u64,
    run_key: RunKey,
    limits: CheckpointLimits,
) -> Result<LoadedKernelCheckpointWithCompanion<C>, KernelError> {
    let anchor = VerifiedLedgerCheckpoint::read(original_ledger, checkpoint_seq, run_key)?;
    let file: CompanionFile<C> = read_checkpoint(root, anchor.file(), limits).map_err(refuse)?;
    let kernel = validate_loaded_sections(
        file.completed_steps,
        file.last_cut,
        file.sections,
        &anchor,
        run_key,
    )?;
    Ok(LoadedKernelCheckpointWithCompanion {
        kernel,
        companion: file.companion,
    })
}

/// Add native history's caller budget to the same authenticated companion file reader.
pub fn read_kernel_checkpoint_with_companion_bounded<C: DeserializeOwned>(
    root: &Path,
    original_ledger: &LedgerReader,
    checkpoint_seq: u64,
    run_key: RunKey,
    limits: CheckpointLimits,
    owner_limits: crypto_domain::snapshot::SnapshotLimits,
) -> Result<LoadedKernelCheckpointWithCompanion<C>, KernelError> {
    let anchor = VerifiedLedgerCheckpoint::read(original_ledger, checkpoint_seq, run_key)?;
    let file = read_checkpoint_with_seed(
        root,
        anchor.file(),
        limits,
        compact::FileSeed::<C> {
            with_companion: true,
            owner_limits,
            marker: std::marker::PhantomData,
        },
    )
    .map_err(refuse)?;
    let kernel = validate_loaded_sections(
        file.completed_steps,
        file.last_cut,
        file.sections,
        &anchor,
        run_key,
    )?;
    Ok(LoadedKernelCheckpointWithCompanion {
        kernel,
        companion: file
            .companion
            .ok_or_else(|| refuse("missing authenticated companion"))?,
    })
}
