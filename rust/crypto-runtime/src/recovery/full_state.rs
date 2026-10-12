//! Authenticated native owners + original Tape prefix + only the committed ledger suffix.
//! No live writer is attached here. Partial crash batches remain queued under native scheduling.
use super::*;
use crate::decision_tape::{
    DecisionTapePosition, PositionedTapeItem, PositionedTapeReader, PositionedTapeStep,
};
use crate::kernel::OwnedSymbolSource;
use crate::kernel::snapshot::artifact::{
    LoadedKernelCheckpoint, read_kernel_checkpoint_bounded_controlled,
    read_kernel_checkpoint_with_companion_bounded_controlled,
};
use crate::kernel::snapshot::{CapturedKernelState, KernelSnapshotLimits};
use crypto_store::checkpoint::{CheckpointLimits, CheckpointReadControl};
use crypto_store::tape::{TapePrefix, TapeReader};
use serde::de::DeserializeOwned;

pub struct CheckpointRecovery<'a> {
    pub ledger: &'a LedgerReader,
    pub checkpoint_root: &'a Path,
    pub checkpoint_seq: u64,
    pub tape: &'a TapeReader,
    /// Exact available physical range. This entrypoint verifies the original prefix from 1;
    /// archived-prefix proofs require a separate authenticated archive/source assembly.
    pub tape_range: Option<(u64, u64)>,
    pub artifact_limits: CheckpointLimits,
    pub kernel_limits: KernelSnapshotLimits,
    /// Shared caller-owned stop probe; errors discard this recovery candidate.
    pub read_control: CheckpointReadControl,
}

#[cfg_attr(not(feature = "live"), expect(dead_code))] // Read_control and quote_capture are read only by live recovery (live/recorder/checkpoint/recovery/wal.rs, resident/command).
pub struct FullRecovered<'a> {
    pub kernel: Kernel<'a>,
    pub completed_steps: u64,
    pub last_cut: Option<DecisionTapePosition>,
    pub matched_suffix_rows: u64,
    pub(crate) ledger_tail: LedgerTail,
    pub(crate) tape_prefix: TapePrefix,
    pub(crate) tape_range: Option<(u64, u64)>,
    pub(crate) read_control: CheckpointReadControl,
    pub(crate) quote_capture: bool,
}

impl FullRecovered<'_> {
    /// The full physical ledger tail checked by recovery, including non-chained pointers.
    pub fn verified_ledger_tail(&self) -> LedgerTail {
        self.ledger_tail
    }

    /// Complete physical Tape proof at successful EOF, including rows after the last cut.
    pub fn verified_tape_prefix(&self) -> TapePrefix {
        self.tape_prefix
    }

    pub fn verified_tape_range(&self) -> Option<(u64, u64)> {
        self.tape_range
    }
}

pub fn recover_owned_kernel_from_checkpoint<'a>(
    config: &'a KernelConfig,
    sources: Vec<OwnedSymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
) -> Result<FullRecovered<'a>, RecoveryError> {
    restore_with(config, input, |captured| {
        Kernel::restore_captured_owned_state_controlled(
            config,
            sources,
            captured,
            input.ledger,
            input.checkpoint_seq,
            input.kernel_limits,
            &input.read_control,
        )
    })
}

pub fn recover_kernel_from_checkpoint<'a>(
    config: &'a KernelConfig,
    sources: Vec<SymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
) -> Result<FullRecovered<'a>, RecoveryError> {
    restore_with(config, input, |captured| {
        Kernel::restore_captured_state(
            config,
            sources,
            captured,
            input.ledger,
            input.checkpoint_seq,
            input.kernel_limits,
        )
    })
}

/// Recover only the kernel's durable suffix. The authenticated companion remains the original
/// checkpoint state; its owner must reconcile it before attaching a resumed live coordinator.
/// This reads one artifact from the same verified physical pointer as the kernel sections.
pub fn recover_owned_kernel_from_checkpoint_with_companion<'a, C: DeserializeOwned>(
    config: &'a KernelConfig,
    sources: Vec<OwnedSymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
) -> Result<(FullRecovered<'a>, C), RecoveryError> {
    recover_owned_kernel_from_checkpoint_observed(
        config,
        sources,
        input,
        |_, companion| Ok(companion),
        |_, _, _| Ok(()),
    )
}

/// Prepare an isolated companion owner after authenticating the same file, then observe every
/// post-checkpoint cut in the existing single Tape pass. Callbacks must not mutate external
/// storage or attach a writer. Returning an owner still requires the final EOF/ledger checks.
pub(crate) fn recover_owned_kernel_from_checkpoint_observed<'a, C: DeserializeOwned, O>(
    config: &'a KernelConfig,
    sources: Vec<OwnedSymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
    prepare: impl FnOnce(&LoadedKernelCheckpoint, C) -> Result<O, RecoveryError>,
    observe: impl FnMut(&mut O, &PositionedTapeStep, bool) -> Result<(), RecoveryError>,
) -> Result<(FullRecovered<'a>, O), RecoveryError> {
    recover_owned_kernel_from_checkpoint_items_observed(
        config,
        sources,
        input,
        prepare,
        |_, _, item| {
            if matches!(item, PositionedTapeItem::Admission(_)) {
                return Err(RecoveryError::Lineage(
                    "minute admission requires a guarded recorder recovery owner".into(),
                ));
            }
            Ok(())
        },
        observe,
    )
}

/// Current economic owner and original physical consumption are distinct during WAL scan.
/// An unapplied cut never grants authority to a following metadata marker.
#[cfg_attr(not(feature = "live"), allow(dead_code))] // Guarded recorder owners consume these fields.
pub(crate) struct TapeRecoveryCursor<'k, 'a> {
    pub kernel: &'k Kernel<'a>,
    pub completed_steps: u64,
    pub last_cut: Option<&'k DecisionTapePosition>,
    pub observed_steps: u64,
    pub previous_physical_cut: Option<&'k DecisionTapePosition>,
    pub apply: bool,
}

pub(crate) fn recover_owned_kernel_from_checkpoint_items_observed<'a, C: DeserializeOwned, O>(
    config: &'a KernelConfig,
    sources: Vec<OwnedSymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
    prepare: impl FnOnce(&LoadedKernelCheckpoint, C) -> Result<O, RecoveryError>,
    observe_item: impl FnMut(
        &mut O,
        TapeRecoveryCursor<'_, 'a>,
        &PositionedTapeItem,
    ) -> Result<(), RecoveryError>,
    observe: impl FnMut(&mut O, &PositionedTapeStep, bool) -> Result<(), RecoveryError>,
) -> Result<(FullRecovered<'a>, O), RecoveryError> {
    recover_owned_kernel_from_checkpoint_items_native_observed(
        config,
        sources,
        input,
        prepare,
        observe_item,
        observe,
        |_, _, _, _| {},
    )
}

/// Additional read-only native output observation in the same verified Tape pass. The isolated
/// owner is returned only after the original complete EOF, physical tail and ledger checks.
pub(crate) fn recover_owned_kernel_from_checkpoint_items_native_observed<
    'a,
    C: DeserializeOwned,
    O,
>(
    config: &'a KernelConfig,
    sources: Vec<OwnedSymbolSource<'a>>,
    input: &CheckpointRecovery<'_>,
    prepare: impl FnOnce(&LoadedKernelCheckpoint, C) -> Result<O, RecoveryError>,
    observe_item: impl FnMut(
        &mut O,
        TapeRecoveryCursor<'_, 'a>,
        &PositionedTapeItem,
    ) -> Result<(), RecoveryError>,
    observe: impl FnMut(&mut O, &PositionedTapeStep, bool) -> Result<(), RecoveryError>,
    observe_native: impl FnMut(&mut O, &PositionedTapeStep, &[DurableTransition], &Kernel<'a>),
) -> Result<(FullRecovered<'a>, O), RecoveryError> {
    validate_tape_start(input)?;
    let decode_started = std::time::Instant::now();
    let loaded = read_kernel_checkpoint_with_companion_bounded_controlled::<C>(
        input.checkpoint_root,
        input.ledger,
        input.checkpoint_seq,
        config.run_key,
        input.artifact_limits,
        input.kernel_limits.owner,
        &input.read_control,
    )?;
    eprintln!(
        "native recovery checkpoint={} phase=artifact-authentication-and-decode elapsed_ms={}",
        input.checkpoint_seq,
        decode_started.elapsed().as_millis()
    );
    let (kernel, companion) = loaded.into_parts();
    check_read_control(input)?;
    let owner = prepare(&kernel, companion)?;
    check_read_control(input)?;
    restore_loaded_observed(
        input,
        kernel,
        |captured| {
            Kernel::restore_captured_owned_state_controlled(
                config,
                sources,
                captured,
                input.ledger,
                input.checkpoint_seq,
                input.kernel_limits,
                &input.read_control,
            )
        },
        owner,
        observe_item,
        observe,
        observe_native,
    )
}

fn validate_tape_start(input: &CheckpointRecovery<'_>) -> Result<(), RecoveryError> {
    check_read_control(input)?;
    if input.tape_range.is_some_and(|(first, _)| first != 1) {
        return Err(RecoveryError::Lineage(
            "original Tape prefix proof is required".into(),
        ));
    }
    Ok(())
}

fn check_read_control(input: &CheckpointRecovery<'_>) -> Result<(), RecoveryError> {
    input
        .read_control
        .check()
        .map_err(|error| RecoveryError::Lineage(error.to_string()))
}

fn restore_with<'a>(
    config: &'a KernelConfig,
    input: &CheckpointRecovery<'_>,
    create: impl FnOnce(CapturedKernelState) -> Result<Kernel<'a>, crate::kernel::KernelError>,
) -> Result<FullRecovered<'a>, RecoveryError> {
    validate_tape_start(input)?;
    let loaded = read_kernel_checkpoint_bounded_controlled(
        input.checkpoint_root,
        input.ledger,
        input.checkpoint_seq,
        config.run_key,
        input.artifact_limits,
        input.kernel_limits.owner,
        &input.read_control,
    )?;
    restore_loaded(input, loaded, create)
}

fn restore_loaded<'a>(
    input: &CheckpointRecovery<'_>,
    loaded: LoadedKernelCheckpoint,
    create: impl FnOnce(CapturedKernelState) -> Result<Kernel<'a>, crate::kernel::KernelError>,
) -> Result<FullRecovered<'a>, RecoveryError> {
    restore_loaded_observed(
        input,
        loaded,
        create,
        (),
        |_, _, item| {
            if matches!(item, PositionedTapeItem::Admission(_)) {
                return Err(RecoveryError::Lineage(
                    "minute admission requires a guarded recorder recovery owner".into(),
                ));
            }
            Ok(())
        },
        |_, _, _| Ok(()),
        |_, _, _, _| {},
    )
    .map(|(kernel, ())| kernel)
}

fn restore_loaded_observed<'a, O>(
    input: &CheckpointRecovery<'_>,
    loaded: LoadedKernelCheckpoint,
    create: impl FnOnce(CapturedKernelState) -> Result<Kernel<'a>, crate::kernel::KernelError>,
    mut owner: O,
    mut observe_item: impl FnMut(
        &mut O,
        TapeRecoveryCursor<'_, 'a>,
        &PositionedTapeItem,
    ) -> Result<(), RecoveryError>,
    mut observe: impl FnMut(&mut O, &PositionedTapeStep, bool) -> Result<(), RecoveryError>,
    mut observe_native: impl FnMut(&mut O, &PositionedTapeStep, &[DurableTransition], &Kernel<'a>),
) -> Result<(FullRecovered<'a>, O), RecoveryError> {
    let saved_steps = loaded.completed_steps();
    let saved_cut = loaded.last_cut().cloned();
    if saved_cut
        .as_ref()
        .is_some_and(|cut| cut.prefix_first_seq != 1)
    {
        return Err(RecoveryError::Lineage(
            "checkpoint names a partial Tape prefix".into(),
        ));
    }
    let tail = input.ledger.verify()?;
    let mut heads = Vec::new();
    let mut last_row_at = None;
    for row in input.ledger.rows_after(input.checkpoint_seq) {
        check_read_control(input)?;
        let row = row?;
        if row.is_chained() {
            heads.push(row.chain_head);
            last_row_at =
                Some(last_row_at.map_or(row.available_at, |at: Ts| at.max(row.available_at)));
        }
    }
    let total = heads.len();
    let matched = Rc::new(Cell::new(0));
    let restore_started = std::time::Instant::now();
    check_read_control(input)?;
    let mut kernel = create(loaded.into_captured())?;
    check_read_control(input)?;
    eprintln!(
        "native recovery checkpoint={} phase=owner-restoration elapsed_ms={}",
        input.checkpoint_seq,
        restore_started.elapsed().as_millis()
    );
    let base = kernel.chain().count();
    let sink = LedgerReplaySink::resume(*kernel.chain(), heads, matched.clone());
    kernel.replace_sink(Some(Box::new(sink)));
    // A migrated checkpoint authenticates the earlier raw capture prefix. Raw mark clock
    // skew stays capture-only; every consumed quote is now in a separately PIT-checked cut.
    let quote_capture = input.ledger.checkpoints()?.iter().any(|(seq, cp)| {
        *seq <= input.checkpoint_seq
            && cp
                .state
                .as_ref()
                .is_some_and(|file| file.path.contains("/position-analysis/"))
    });
    let mut cuts = if quote_capture {
        PositionedTapeReader::for_checkpoint_anchor(input.tape.records(), input.tape_range, 0)
    } else {
        PositionedTapeReader::new(input.tape.records(), input.tape_range, true)
    }
    .map_err(|e| RecoveryError::Lineage(e.to_string()))?;
    let mut observed = 0u64;
    let mut completed_steps = saved_steps;
    let mut last_cut = saved_cut.clone();
    let mut anchored = saved_steps == 0 && saved_cut.is_none();
    let mut previous_physical_cut = None;
    let tape_started = std::time::Instant::now();
    // Drain the stream even after all durable effects matched: EOF verifies the caller's
    // exact physical range. Later write-ahead cuts are validated but are not applied here.
    while let Some(item) = cuts.next_item() {
        check_read_control(input)?;
        let item = item.map_err(|e| RecoveryError::Lineage(e.to_string()))?;
        let next_step = observed
            .checked_add(1)
            .ok_or_else(|| RecoveryError::Lineage("Tape step count overflow".into()))?;
        let apply = matches!(&item,PositionedTapeItem::Step(cut)
            if next_step > saved_steps && matched.get() < total
                && last_row_at.is_some_and(|at|cut.step.batch.decision_at <= at));
        observe_item(
            &mut owner,
            TapeRecoveryCursor {
                kernel: &kernel,
                completed_steps,
                last_cut: last_cut.as_ref(),
                observed_steps: observed,
                previous_physical_cut: previous_physical_cut.as_ref(),
                apply,
            },
            &item,
        )?;
        let PositionedTapeItem::Step(cut) = item else {
            continue;
        };
        observed = observed
            .checked_add(1)
            .ok_or_else(|| RecoveryError::Lineage("Tape step count overflow".into()))?;
        previous_physical_cut = Some(cut.position.clone());
        if observed <= saved_steps {
            if observed == saved_steps {
                if saved_cut.as_ref() != Some(&cut.position) {
                    return Err(RecoveryError::Lineage(
                        "original Tape prefix/cut differs from checkpoint".into(),
                    ));
                }
                anchored = true;
            }
            continue;
        }
        if !anchored {
            return Err(RecoveryError::Lineage("checkpoint cut is missing".into()));
        }
        let applied = apply;
        let rows = if applied {
            let rows = cut.step.apply(&mut kernel)?;
            completed_steps = observed;
            last_cut = Some(cut.position.clone());
            Some(rows)
        } else {
            None
        };
        observe(&mut owner, &cut, applied)?;
        if let Some(rows) = rows {
            observe_native(&mut owner, &cut, &rows, &kernel);
        }
    }
    let tape_prefix = cuts
        .verified_prefix()
        .ok_or_else(|| RecoveryError::Lineage("Tape EOF was not authenticated".into()))?;
    check_read_control(input)?;
    if !anchored
        || matched.get() != total
        || kernel.chain().count() != tail.chain.last_seq
        || kernel.chain().head() != tail.chain.head
    {
        return Err(RecoveryError::Divergence {
            ordinal: base + matched.get() as u64 + 1,
        });
    }
    if input.ledger.verify()? != tail {
        return Err(RecoveryError::Lineage(
            "ledger changed during suffix recovery".into(),
        ));
    }
    kernel.replace_sink(None);
    eprintln!(
        "native recovery checkpoint={} phase=tape-and-durable-suffix elapsed_ms={} observed_cuts={} applied_suffix_rows={}",
        input.checkpoint_seq,
        tape_started.elapsed().as_millis(),
        observed,
        matched.get()
    );
    Ok((
        FullRecovered {
            kernel,
            completed_steps,
            last_cut,
            matched_suffix_rows: matched.get() as u64,
            ledger_tail: tail,
            tape_prefix,
            tape_range: input.tape_range,
            read_control: input.read_control.clone(),
            quote_capture,
        },
        owner,
    ))
}
