//! Original permission and complete raw-page evidence; uncommitted economic owners stay deferred.
use super::*;
use crate::decision_tape::{
    MinuteAdmissionDirective, PositionedMinuteAdmission, PositionedTapeItem, decode_worker_fault,
};
use crate::recovery::full_state::TapeRecoveryCursor;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Dur;
use crypto_domain::time::Tf;
use crypto_store::holdout::HoldoutLedger;
use crypto_store::tape::{TapePrefix, physical_row_bytes};
mod raw_pages;
use raw_pages::{OriginalMinutePages, read_original_minute};

#[derive(Clone, Copy)]
pub(super) struct MinuteRestorationOrigin {
    next_seq: u64,
    prefix: TapePrefix,
}

impl MinuteRestorationOrigin {
    pub(super) fn from_sink(sink: &StoreSinkSnapshot) -> Self {
        Self {
            next_seq: sink.next_tape_seq,
            prefix: sink.tape_prefix,
        }
    }
}

struct ActiveAdmission {
    pages: OriginalMinutePages,
    deferred: bool,
}

pub(super) struct MinuteRestoration {
    origin: Option<MinuteRestorationOrigin>,
    origin_verified: bool,
    physical_seq: u64,
    prefix: TapePrefix,
    run_key: RunKey,
    genesis_at: Ts,
    limits: SnapshotLimits,
    active: Option<ActiveAdmission>,
    applied_prefix_end: u64,
}

impl MinuteRestoration {
    pub(super) fn new(
        origin: Option<MinuteRestorationOrigin>,
        run_key: RunKey,
        genesis_at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Self, RecoveryError> {
        let prefix = TapePrefix::new(1).map_err(lineage)?;
        let origin_verified =
            origin.is_some_and(|saved| saved.next_seq == 1 && saved.prefix == prefix);
        if origin.is_some_and(|saved| {
            saved.next_seq == 0
                || saved.prefix.first_seq != 1
                || saved.next_seq == 1 && saved.prefix != prefix
        }) {
            return Err(lineage(
                "minute recovery checkpoint has no complete original Tape origin",
            ));
        }
        Ok(Self {
            origin,
            origin_verified,
            physical_seq: 0,
            prefix,
            run_key,
            genesis_at,
            limits,
            active: None,
            applied_prefix_end: 0,
        })
    }

    pub(super) fn origin(&self) -> Option<MinuteRestorationOrigin> {
        self.origin
    }

    /// The original positioned reader and WAL caller independently verify this native cut
    /// anchor. Already durable markers are checked physically, without mutating later owners.
    pub(super) fn skip_applied_prefix(&mut self, cut: Option<&DecisionTapePosition>) {
        self.applied_prefix_end = cut.map_or(0, |cut| cut.last_seq);
    }

    pub(super) fn observe(
        &mut self,
        core: &mut RecorderCore,
        pending: &mut DecisionInputs,
        binder: &mut CheckpointInputReconciliation,
        guard: Option<&HoldoutLedger>,
        cursor: TapeRecoveryCursor<'_, '_>,
        item: &PositionedTapeItem,
    ) -> Result<(), RecoveryError> {
        let covered = self.advance_physical(item)?;
        match item {
            PositionedTapeItem::Admission(marker) => {
                let guard = guard.ok_or_else(|| {
                    lineage("minute admission requires guarded recorder recovery")
                })?;
                self.validate_marker(marker, &cursor, guard)?;
                let deferred = covered || cursor.observed_steps > cursor.completed_steps;
                if !deferred {
                    self.apply_marker(core, pending, binder, marker, &cursor, guard)?;
                }
                self.active = match marker.admission.directive {
                    MinuteAdmissionDirective::Range {
                        start,
                        end,
                        limit,
                        authorized_at,
                    } => Some(ActiveAdmission {
                        pages: OriginalMinutePages::new(
                            crate::live::ingest::ClosedMinutePlan {
                                start,
                                end,
                                limit,
                                authorized_at,
                            },
                            self.limits,
                        )?,
                        deferred,
                    }),
                    MinuteAdmissionDirective::Finished { .. } => None,
                };
            }
            PositionedTapeItem::Capture(row) => {
                if let Some(fault) = decode_worker_fault(&row.record).map_err(lineage)? {
                    if self.origin.is_none() {
                        return Err(lineage(
                            "worker fault lacks authenticated original Store Tape origin",
                        ));
                    }
                    // Covered captures still authenticate their original codec and policy.
                    // A later actual worker loss is conservative operational evidence even
                    // when preceding economic cuts have not yet been applied from the WAL.
                    core.validate_recorded_worker_fault(&fault)
                        .map_err(lineage)?;
                    if !covered {
                        let prepared = core
                            .prepare_recorded_worker_fault(&fault)
                            .map_err(lineage)?;
                        core.apply_recorded_worker_fault(prepared);
                    }
                }
                if let Some(active) = &mut self.active
                    && let Some(frame) = read_original_minute(row)?
                    && let Some(frames) = active.pages.record(frame)?
                    && !covered
                    && !active.deferred
                {
                    let first = frames
                        .first()
                        .ok_or_else(|| lineage("original complete page is empty"))?;
                    let crate::live::census::CensusSource::Rest(endpoint) = first.source else {
                        return Err(lineage("original complete page source is not public REST"));
                    };
                    let symbol = first
                        .event
                        .envelope
                        .symbol
                        .ok_or_else(|| lineage("original page symbol missing"))?;
                    let at = first.event.envelope.received_at;
                    pending
                        .validate_recorded_closed_minute_page(endpoint, symbol, frames, at)
                        .map_err(lineage)?;
                    core.validate_recorded_closed_minute_page(endpoint, symbol, frames, at)
                        .map_err(lineage)?;
                }
            }
            PositionedTapeItem::Step(cut) => {
                if !covered
                    && cut.step.is_analysis()
                    && let Some(active) = &self.active
                {
                    active.pages.validate_cut(cut)?;
                }
            }
        }
        Ok(())
    }

    fn advance_physical(&mut self, item: &PositionedTapeItem) -> Result<bool, RecoveryError> {
        match item {
            PositionedTapeItem::Capture(row) => {
                if self.physical_seq.checked_add(1) != Some(row.tape_seq) {
                    return Err(lineage("minute recovery raw sequence changed"));
                }
                self.prefix.append_canonical(
                    &physical_row_bytes(row.tape_seq, &row.record).map_err(lineage)?,
                );
                self.physical_seq = row.tape_seq;
            }
            PositionedTapeItem::Admission(marker) => {
                if self.physical_seq.checked_add(1) != Some(marker.receipt.tape_sequence)
                    || marker.admission.before_tape_seq != self.physical_seq
                    || marker.admission.before != self.prefix
                {
                    return Err(lineage("minute recovery original admission prefix changed"));
                }
                self.prefix.digest = marker.receipt.prefix_digest;
                self.physical_seq = marker.receipt.tape_sequence;
            }
            PositionedTapeItem::Step(cut) => {
                if self.physical_seq.checked_add(1) != Some(cut.position.first_seq)
                    || cut.position.prefix_first_seq != self.prefix.first_seq
                {
                    return Err(lineage(
                        "minute recovery native cut original sequence changed",
                    ));
                }
                self.physical_seq = cut.position.last_seq;
                self.prefix.digest = cut.position.prefix_digest;
            }
        }
        if let Some(saved) = self.origin {
            if self.physical_seq == saved.next_seq - 1 {
                if self.prefix != saved.prefix {
                    return Err(lineage(
                        "original physical prefix differs from authenticated store checkpoint",
                    ));
                }
                self.origin_verified = true;
            } else if !self.origin_verified && self.physical_seq >= saved.next_seq {
                return Err(lineage(
                    "checkpoint physical origin is missing or interrupts an atomic cut",
                ));
            }
            Ok(self.physical_seq < saved.next_seq || self.physical_seq <= self.applied_prefix_end)
        } else {
            Ok(self.physical_seq <= self.applied_prefix_end)
        }
    }

    fn validate_marker(
        &self,
        marker: &PositionedMinuteAdmission,
        cursor: &TapeRecoveryCursor<'_, '_>,
        guard: &HoldoutLedger,
    ) -> Result<(), RecoveryError> {
        let a = &marker.admission;
        if self.origin.is_none()
            || a.run_key != self.run_key
            || a.genesis_at != self.genesis_at
            || a.last_cut.as_ref() != cursor.previous_physical_cut
            || a.holdout_head
                != Digest32::from_hex(&guard.summary().last_sha256).map_err(lineage)?
        {
            return Err(lineage(
                "minute admission original run, genesis, cut, store or holdout owner differs",
            ));
        }
        if let MinuteAdmissionDirective::Range { start, end, .. } = a.directive {
            for symbol in crypto_domain::symbol::CORE_SYMBOLS {
                guard
                    .validate_read(symbol, start.0, end.0)
                    .map_err(lineage)?;
            }
        }
        Ok(())
    }

    fn apply_marker(
        &self,
        core: &mut RecorderCore,
        pending: &mut DecisionInputs,
        binder: &mut CheckpointInputReconciliation,
        marker: &PositionedMinuteAdmission,
        cursor: &TapeRecoveryCursor<'_, '_>,
        guard: &HoldoutLedger,
    ) -> Result<(), RecoveryError> {
        let a = &marker.admission;
        let proof = pending.read_catchup_proof().ok_or_else(|| {
            lineage("minute admission lacks authenticated checkpoint startup owner")
        })?;
        if a.last_cut.as_ref() != cursor.last_cut
            || a.chain_count != cursor.kernel.chain().count()
            || a.chain_head != cursor.kernel.chain().head()
            || a.confirmed_through != proof.through
        {
            return Err(lineage(
                "minute admission current native cut, chain or consumer cursor differs",
            ));
        }
        let tails = cursor.kernel.read_native_minute_tails();
        // Same rule as the live arm: a tail one step behind is ordinary when its received
        // minute still waits in pending (`DecisionInputs::accepts_native_tails`).
        if !pending
            .accepts_native_tails(&tails, a.confirmed_through, false, a.observed_at)
            .map_err(lineage)?
        {
            return Err(lineage(
                "minute admission consumer differs from actual CORE5 native history tail",
            ));
        }
        let command = match a.directive {
            MinuteAdmissionDirective::Range {
                start,
                end,
                limit,
                authorized_at,
            } => crate::live::ingest::ClosedMinutePollCommand::Range(
                crate::live::ingest::ClosedMinutePlan {
                    start,
                    end,
                    limit,
                    authorized_at,
                },
            ),
            MinuteAdmissionDirective::Finished { .. } => {
                crate::live::ingest::ClosedMinutePollCommand::Ordinary
            }
        };
        let receipt = crate::live::ingest::MinuteAdmissionReceipt {
            tape_sequence: marker.receipt.tape_sequence,
            prefix_digest: marker.receipt.prefix_digest,
            admission_digest: marker.receipt.admission_digest,
        };
        let inputs = pending
            .prepare_recorded_closed_minute_admission(command, receipt, guard, a.observed_at)
            .map_err(lineage)?;
        let recorder = core
            .prepare_recorded_closed_minute_admission(command, receipt, guard, a.observed_at)
            .map_err(lineage)?;
        let fence = binder
            .prepare_recorded_admission_fence(inputs.read_proof(), a.observed_at)
            .map_err(lineage)?;
        pending.apply_recorded_closed_minute_admission(inputs);
        core.apply_backfill(recorder);
        binder.commit_recorded_admission_fence(fence);
        Ok(())
    }

    pub(super) fn finish(&self) -> Result<(), RecoveryError> {
        if self.origin.is_some() && !self.origin_verified {
            return Err(lineage(
                "authenticated store checkpoint physical prefix was not reached",
            ));
        }
        Ok(())
    }
}
