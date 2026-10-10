//! Checkpoint pending adoption only; market recurrence and dequeue allocation remain unproved.
use super::*;

/// Owns the validated checkpoint input owner, preventing substitution between validation and
/// adoption. This handle grants no writer, transport or session binding authority.
pub(in crate::live::recorder) struct ValidatedPendingAdoption {
    inputs: DecisionInputs,
    durable_applied_cuts: u64,
}

impl ValidatedPendingAdoption {
    pub(in crate::live::recorder) fn durable_applied_cuts(&self) -> u64 {
        self.durable_applied_cuts
    }

    pub(in crate::live::recorder) fn into_inputs(self) -> DecisionInputs {
        self.inputs
    }
}

impl CheckpointInputReconciliation {
    pub(in crate::live::recorder) fn prepare_recorded_admission_fence(
        &self,
        proof: &crate::live::ingest::MinuteBackfillProof,
        at: Ts,
    ) -> Result<Ts, LiveError> {
        proof.validate_sealed(at)?;
        let confirmed = self.durable_boundary.checked_sub(Dur::MINUTE)?;
        let original_seed_tail = proof.seed_tail_reconstruction
            && self.applied_minutes == 0
            && self.durable_last_decision.is_none()
            && proof.through.checked_add(Dur::MINUTE)? == confirmed;
        if proof.through != confirmed && !original_seed_tail {
            return Err(refuse(
                "admission consumer differs from originally applied native cut",
            ));
        }
        let fence = Tf::M1.bar_open(at)?;
        if self.recovery_late_through.is_some_and(|old| old > fence) {
            return Err(refuse("original admission clock precedes late fence"));
        }
        Ok(fence)
    }
    pub(in crate::live::recorder) fn commit_recorded_admission_fence(&mut self, fence: Ts) {
        self.recovery_late_through = Some(fence);
    }
    /// Consumes the original checkpoint owner. Only checkpoint inputs applied by native ledger
    /// recovery are removed; unseen and WAL-only inputs keep their raw identity and order.
    /// Recurrence stays at the checkpoint state; native commit retention prunes closed identities.
    pub(in crate::live::recorder) fn prepare_pending_adoption(
        &self,
        mut inputs: DecisionInputs,
    ) -> Result<ValidatedPendingAdoption, LiveError> {
        inputs.check_failure()?;
        if inputs.boundary != self.checkpoint_boundary
            || inputs.last_decision != self.checkpoint_last_decision
            || inputs.recovery_late_through != self.recovery_late_through
            || inputs.pending.len() != self.pending.len()
        {
            return Err(refuse("adoption owner differs from checkpoint"));
        }
        let advance =
            i64::try_from(self.applied_minutes).map_err(|_| refuse("adoption cursor overflow"))?;
        if self
            .checkpoint_boundary
            .checked_add(Dur::MINUTE.checked_mul(advance)?)?
            != self.durable_boundary
        {
            return Err(refuse("adoption durable cursor differs"));
        }
        let mut seen = BTreeSet::new();
        let mut original_bytes = 0usize;
        let mut retained_bytes = 0usize;
        let minutes = i64::try_from(inputs.policy.retained_minutes)
            .map_err(|_| refuse("adoption retention overflow"))?;
        let retained_from = self
            .durable_boundary
            .checked_sub(Dur::MINUTE.checked_mul(minutes)?)?;
        for (pending, expected_sequence) in
            inputs.pending.iter().zip(&self.checkpoint_pending_order)
        {
            let seq = pending
                .facts
                .ingest_seq
                .ok_or_else(|| refuse("adoption sequence missing"))?;
            let proof = self
                .pending
                .get(&seq)
                .ok_or_else(|| refuse("adoption sequence differs"))?;
            if !seen.insert(seq)
                || seq != *expected_sequence
                || pending.facts != proof.facts
                || pending.body != proof.body
                || pending.close != proof.close
                || pending.bytes != proof.bytes
            {
                return Err(refuse("adoption pending source identity differs"));
            }
            original_bytes = original_bytes
                .checked_add(pending.bytes)
                .ok_or_else(|| refuse("adoption byte count overflow"))?;
            if proof.consumed != Some(true) {
                retained_bytes = retained_bytes
                    .checked_add(pending.bytes)
                    .ok_or_else(|| refuse("adoption byte count overflow"))?;
            }
        }
        if original_bytes != inputs.bytes {
            return Err(refuse("adoption pending byte count differs"));
        }
        inputs.pending.retain(|pending| {
            pending
                .facts
                .ingest_seq
                .and_then(|seq| self.pending.get(&seq))
                .is_some_and(|proof| proof.consumed != Some(true))
        });
        inputs.bytes = retained_bytes;
        inputs.boundary = self.durable_boundary;
        inputs.last_decision = self.durable_last_decision;
        if let Some(proof) = &inputs.catchup {
            let confirmed = inputs.boundary.checked_sub(Dur::MINUTE)?;
            let original_seed_tail = proof.seed_tail_reconstruction
                && inputs.last_decision.is_none()
                && proof.through.checked_add(Dur::MINUTE)? == confirmed;
            if !proof.finished && proof.through != confirmed && !original_seed_tail {
                return Err(refuse(
                    "adopted startup proof differs from actual consumed tail",
                ));
            }
        }
        if self.applied_cuts != 0 {
            inputs.retain_native_sources(retained_from);
        }
        Ok(ValidatedPendingAdoption {
            inputs,
            durable_applied_cuts: self.applied_cuts,
        })
    }
}
