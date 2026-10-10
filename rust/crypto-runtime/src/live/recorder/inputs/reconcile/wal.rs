//! Consume only the next physically authenticated WAL cut, after its native step succeeds.
use super::*;

pub(in crate::live::recorder) struct PreparedWalAdoption {
    consumed: BTreeSet<u64>,
    bytes: usize,
    next: Ts,
    confirmed: Ts,
    at: Ts,
    keep: Ts,
    applied_cuts: u64,
    analysis: bool,
}

impl CheckpointInputReconciliation {
    pub(in crate::live::recorder) fn prepare_wal_adoption(
        &self,
        inputs: &DecisionInputs,
        cut: &PositionedTapeStep,
    ) -> Result<PreparedWalAdoption, LiveError> {
        inputs.check_failure()?;
        if self.wal_positions.front() != Some(&cut.position)
            || inputs.boundary != self.durable_boundary
            || inputs.last_decision != self.durable_last_decision
            || (cut.step.is_analysis() && cut.step.batch.boundary != self.durable_boundary)
            || self
                .durable_last_decision
                .is_some_and(|last| cut.step.batch.decision_at <= last)
            || self.write_ahead_cuts == 0
        {
            return Err(refuse(
                "next original WAL position or adopted cursor differs",
            ));
        }
        let (next, keep) = if cut.step.is_analysis() {
            inputs.commit_cursor()?
        } else {
            (inputs.boundary, inputs.retained_from()?)
        };
        let at = cut.step.batch.decision_at;
        let events: BTreeMap<_, _> = cut
            .step
            .batch
            .events
            .iter()
            .filter_map(|event| event.ingest_seq.map(|seq| (seq, event)))
            .collect();
        let mut consumed = BTreeSet::new();
        let mut bytes = 0usize;
        let mut original_bytes = 0usize;
        for p in &inputs.pending {
            original_bytes = original_bytes
                .checked_add(p.bytes)
                .ok_or_else(|| refuse("WAL byte count overflow"))?;
            let seq = p
                .facts
                .ingest_seq
                .ok_or_else(|| refuse("WAL sequence missing"))?;
            let proof = self
                .pending
                .get(&seq)
                .ok_or_else(|| refuse("WAL pending differs"))?;
            if p.facts != proof.facts
                || p.body != proof.body
                || p.close != proof.close
                || p.bytes != proof.bytes
                || proof.consumed == Some(true)
            {
                return Err(refuse("WAL pending source identity differs"));
            }
            if (cut.step.is_analysis() || events.contains_key(&seq))
                && p.close <= inputs.boundary
                && p.facts.available_at <= at
            {
                let envelope = events
                    .get(&seq)
                    .ok_or_else(|| refuse("WAL omits eligible adopted pending"))?;
                if proof.consumed != Some(false) || !consumed.insert(seq) {
                    return Err(refuse("WAL pending was not authenticated exactly once"));
                }
                validate_identity(proof, envelope, &cut.step, self.recovery_late_through)?;
            } else {
                bytes = bytes
                    .checked_add(p.bytes)
                    .ok_or_else(|| refuse("WAL byte count overflow"))?;
            }
        }
        if original_bytes != inputs.bytes {
            return Err(refuse("WAL pending byte count differs"));
        }
        Ok(PreparedWalAdoption {
            analysis: cut.step.is_analysis(),
            consumed,
            bytes,
            next,
            confirmed: cut.step.batch.boundary,
            at,
            keep,
            applied_cuts: self
                .applied_cuts
                .checked_add(1)
                .ok_or_else(|| refuse("WAL applied count overflow"))?,
        })
    }

    /// The coordinator exclusively owns both owners between preparation and this commit.
    pub(in crate::live::recorder) fn commit_wal_adoption(
        &mut self,
        inputs: &mut DecisionInputs,
        prepared: PreparedWalAdoption,
    ) {
        for seq in &prepared.consumed {
            if let Some(proof) = self.pending.get_mut(seq) {
                proof.consumed = Some(true);
            }
        }
        inputs.pending.retain(|p| {
            !p.facts
                .ingest_seq
                .is_some_and(|seq| prepared.consumed.contains(&seq))
        });
        inputs.bytes = prepared.bytes;
        inputs.boundary = prepared.next;
        if prepared.analysis {
            inputs.last_decision = Some(prepared.at);
        }
        if prepared.analysis
            && let Some(proof) = &mut inputs.catchup
            && !proof.finished
        {
            proof.through = prepared.confirmed;
        }
        inputs.retain_native_sources(prepared.keep);
        self.durable_boundary = prepared.next;
        if prepared.analysis {
            self.durable_last_decision = Some(prepared.at);
            self.applied_minutes += 1;
        }
        self.applied_cuts = prepared.applied_cuts;
        self.write_ahead_cuts -= 1;
        self.wal_positions.pop_front();
    }
}
