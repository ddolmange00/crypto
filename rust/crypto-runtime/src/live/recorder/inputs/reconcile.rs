//! Bounded proof of checkpoint pending consumption, not reconstruction of market recurrence.
//! Pending identities, consumed-sequence intervals and bounded WAL positions survive the scan.
use super::*;
use crate::decision_tape::{DecisionTapePosition, PositionedTapeStep};
use crypto_domain::envelope::EventEnvelope;
use std::collections::BTreeSet;

mod adoption;
mod sequences;
mod wal;
use sequences::SequenceConsumption;

struct PendingProof {
    facts: EnvelopeFacts,
    body: EventPayload,
    close: Ts,
    bytes: usize,
    /// None = unseen; Some(false) = only in uncommitted write-ahead; true = native applied.
    consumed: Option<bool>,
}

/// Read-only evidence. The sequence lower bound never attests a resumed dequeue cursor:
/// many observed frames are absent from decision cuts, and their recurrence is unknown.
pub struct CheckpointInputReconciliation {
    pending: BTreeMap<u64, PendingProof>,
    checkpoint_pending_order: Vec<u64>,
    next_checkpoint_sequence: u64,
    checkpoint_boundary: Ts,
    checkpoint_last_decision: Option<Ts>,
    durable_boundary: Ts,
    durable_last_decision: Option<Ts>,
    boundary: Ts,
    last_decision: Option<Ts>,
    recovery_late_through: Option<Ts>,
    applied_cuts: u64,
    applied_minutes: u64,
    write_ahead_cuts: u64,
    observed_sequence_lower_bound: Option<u64>,
    consumed_sequences: SequenceConsumption,
    wal_positions: std::collections::VecDeque<DecisionTapePosition>,
    max_entries: usize,
}

fn refuse(detail: impl std::fmt::Display) -> LiveError {
    LiveError::frame(format!("checkpoint pending reconciliation: {detail}"))
}

impl CheckpointInputReconciliation {
    pub(in crate::live::recorder) fn from_native(
        inputs: &DecisionInputs,
        next_sequence: u64,
        limits: crypto_domain::snapshot::SnapshotLimits,
    ) -> Result<Self, LiveError> {
        inputs.check_failure()?;
        let mut pending = BTreeMap::new();
        let mut checkpoint_pending_order = Vec::with_capacity(inputs.pending.len());
        for p in &inputs.pending {
            let seq = p
                .facts
                .ingest_seq
                .ok_or_else(|| refuse("missing sequence"))?;
            if seq >= next_sequence
                || pending
                    .insert(
                        seq,
                        PendingProof {
                            facts: p.facts,
                            body: p.body.clone(),
                            close: p.close,
                            bytes: p.bytes,
                            consumed: None,
                        },
                    )
                    .is_some()
            {
                return Err(refuse("pending sequence identity differs"));
            }
            checkpoint_pending_order.push(seq);
        }
        let last_decision = inputs.last_decision;
        let max_ranges = limits
            .max_entries
            .checked_sub(pending.len())
            .ok_or_else(|| refuse("pending proof exceeds entry budget"))?;
        Ok(Self {
            pending,
            checkpoint_pending_order,
            next_checkpoint_sequence: next_sequence,
            checkpoint_boundary: inputs.boundary,
            checkpoint_last_decision: last_decision,
            durable_boundary: inputs.boundary,
            durable_last_decision: last_decision,
            boundary: inputs.boundary,
            last_decision,
            recovery_late_through: inputs.recovery_late_through,
            applied_cuts: 0,
            applied_minutes: 0,
            write_ahead_cuts: 0,
            observed_sequence_lower_bound: next_sequence.checked_sub(1),
            consumed_sequences: SequenceConsumption::new(max_ranges),
            wal_positions: std::collections::VecDeque::new(),
            max_entries: limits.max_entries,
        })
    }

    pub fn checkpoint_pending_count(&self) -> usize {
        self.pending.len()
    }

    pub fn consumed_pending_count(&self) -> usize {
        self.pending
            .values()
            .filter(|p| p.consumed == Some(true))
            .count()
    }

    pub fn remaining_pending_sequences(&self) -> Vec<u64> {
        self.pending
            .iter()
            .filter_map(|(&seq, p)| (p.consumed != Some(true)).then_some(seq))
            .collect()
    }

    pub fn applied_cuts(&self) -> u64 {
        self.applied_cuts
    }

    pub fn write_ahead_cuts(&self) -> u64 {
        self.write_ahead_cuts
    }

    pub fn observed_sequence_lower_bound(&self) -> Option<u64> {
        self.observed_sequence_lower_bound
    }

    pub(in crate::live::recorder) fn observe_cut(
        &mut self,
        cut: &PositionedTapeStep,
        applied: bool,
    ) -> Result<(), LiveError> {
        let step = &cut.step;
        if (step.is_analysis() && step.batch.boundary != self.boundary)
            || self
                .last_decision
                .is_some_and(|last| step.batch.decision_at <= last)
            || (applied && self.write_ahead_cuts != 0)
        {
            return Err(refuse("suffix boundary or application order differs"));
        }
        let next = if step.is_analysis() {
            self.boundary.checked_add(Dur::MINUTE)?
        } else {
            self.boundary
        };
        let mut sequences = BTreeSet::new();
        let mut matched = BTreeSet::new();
        let mut maximum = self.observed_sequence_lower_bound;
        for e in &step.batch.events {
            let Some(seq) = e.ingest_seq else {
                continue;
            };
            if !sequences.insert(seq) {
                return Err(refuse("cut repeats a dequeue sequence"));
            }
            maximum = Some(maximum.map_or(seq, |old| old.max(seq)));
            if seq >= self.next_checkpoint_sequence {
                continue;
            }
            let p = self
                .pending
                .get(&seq)
                .ok_or_else(|| refuse("cut reuses a pre-checkpoint consumed sequence"))?;
            validate_match(p, e, step, self.recovery_late_through)?;
            matched.insert(seq);
        }
        let consumed = self.consumed_sequences.prepare(&sequences)?;
        let entries = self
            .pending
            .len()
            .checked_add(self.consumed_sequences.range_count_after(&consumed))
            .and_then(|n| n.checked_add(self.wal_positions.len()))
            .and_then(|n| n.checked_add(usize::from(!applied)))
            .ok_or_else(|| refuse("proof entry count overflow"))?;
        if entries > self.max_entries {
            return Err(refuse("pending, sequence and WAL proof budget exceeded"));
        }
        for (&seq, p) in &self.pending {
            if step.is_analysis()
                && p.consumed.is_none()
                && p.close <= self.boundary
                && p.facts.available_at <= step.batch.decision_at
                && !matched.contains(&seq)
            {
                return Err(refuse(
                    "eligible checkpoint pending input is missing from cut",
                ));
            }
        }
        let count = if applied {
            self.applied_cuts
        } else {
            self.write_ahead_cuts
        };
        let count = count
            .checked_add(1)
            .ok_or_else(|| refuse("cut count overflow"))?;
        // No ownership moves until every sequence, receipt and typed body has matched.
        self.consumed_sequences.commit(consumed);
        for seq in matched {
            if let Some(p) = self.pending.get_mut(&seq) {
                p.consumed = Some(applied);
            }
        }
        if applied {
            self.applied_cuts = count;
            self.durable_boundary = next;
            if step.is_analysis() {
                self.applied_minutes = self
                    .applied_minutes
                    .checked_add(1)
                    .ok_or_else(|| refuse("minute count overflow"))?;
                self.durable_last_decision = Some(step.batch.decision_at);
            }
        } else {
            self.write_ahead_cuts = count;
            self.wal_positions.push_back(cut.position.clone());
        }
        self.boundary = next;
        if step.is_analysis() {
            self.last_decision = Some(step.batch.decision_at);
        }
        self.observed_sequence_lower_bound = maximum;
        Ok(())
    }
}

fn validate_match(
    p: &PendingProof,
    envelope: &EventEnvelope,
    step: &TapeStep,
    recovery_late_through: Option<Ts>,
) -> Result<(), LiveError> {
    if p.consumed.is_some()
        || (step.is_analysis() && p.close > step.batch.boundary)
        || p.facts.available_at > step.batch.decision_at
    {
        return Err(refuse(
            "pending input is repeated or consumed before eligibility",
        ));
    }
    validate_identity(p, envelope, step, recovery_late_through)
}

fn validate_identity(
    p: &PendingProof,
    envelope: &EventEnvelope,
    step: &TapeStep,
    recovery_late_through: Option<Ts>,
) -> Result<(), LiveError> {
    let pending = Pending {
        facts: p.facts,
        body: p.body.clone(),
        close: p.close,
        bytes: 0,
    };
    let mut body = pending.body_at(step.batch.boundary, recovery_late_through)?;
    // A restart after this checkpoint can conservatively mark an otherwise on-boundary
    // closed bar LATE. That is recorded decision metadata, not a change to the source fact.
    // Permit only false -> true; a checkpoint/boundary-mandated LATE can never be removed.
    if let EventPayload::Bar(expected) = &body
        && !expected.late
        && matches!(step.payloads.get(&envelope.event_id), Some(EventPayload::Bar(actual)) if actual.late)
    {
        let mut fields = expected.clone().into_fields();
        fields.late = true;
        body = EventPayload::Bar(Bar::try_from(fields)?);
    }
    if build_envelope(p.facts, &body)? != *envelope
        || step.payloads.get(&envelope.event_id) != Some(&body)
    {
        return Err(refuse("pending sequence receipt or typed body differs"));
    }
    Ok(())
}
