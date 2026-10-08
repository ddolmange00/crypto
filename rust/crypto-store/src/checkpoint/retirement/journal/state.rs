//! Validate each complete approved batch, including a partially written preparation manifest.
use super::*;
use crate::checkpoint::PackedCheckpointReceipt;
use crate::retention::CheckpointRetirementApproval;

pub(super) struct PlanState {
    approval: CheckpointRetirementApproval,
    sources: Vec<PackedCheckpointReceipt>,
    pub prepared: BTreeMap<String, RetentionAppliedRecord>,
    pub removed: BTreeMap<String, RetentionAppliedRecord>,
    pub cancelled: Option<RetentionAppliedRecord>,
}

impl PlanState {
    pub fn is_unfinished(&self) -> bool {
        self.cancelled.is_none() && self.removed.len() != self.sources.len()
    }

    fn observe(&mut self, record: RetentionAppliedRecord) -> CheckpointRetirementResult<()> {
        let proof = record
            .checkpoint_retirement
            .as_deref()
            .ok_or_else(|| fail("retirement proof absent"))?;
        if proof.approval != self.approval
            || !self.sources.contains(&proof.receipt)
            || self.cancelled.is_some()
        {
            return Err(fail(
                "retirement record changed an approval or followed cancellation",
            ));
        }
        match record.action {
            RetentionAction::CheckpointRetirementPrepared => self.record_preparation(record),
            RetentionAction::SourceRemoved => self.record_completion(record),
            RetentionAction::CheckpointRetirementCancelled => {
                let first = self
                    .sources
                    .first()
                    .ok_or_else(|| fail("source manifest empty"))?;
                if proof.receipt != *first
                    || !self.is_unfinished()
                    || self
                        .prepared
                        .get(&first.original.path)
                        .is_none_or(|p| p.dst_sha256 != record.dst_sha256)
                {
                    return Err(fail("cancellation lacks the unfinished original batch"));
                }
                self.cancelled = Some(record);
                Ok(())
            }
            RetentionAction::Archived => Err(fail("retirement proof on generic archive")),
        }
    }

    fn record_preparation(
        &mut self,
        record: RetentionAppliedRecord,
    ) -> CheckpointRetirementResult<()> {
        let proof = record
            .checkpoint_retirement
            .as_deref()
            .ok_or_else(|| fail("preparation proof absent"))?;
        if !self.removed.is_empty()
            || self.sources.get(self.prepared.len()) != Some(&proof.receipt)
            || proof.prepared_source_set.is_some() != self.prepared.is_empty()
        {
            return Err(fail("preparation source order or whole manifest differs"));
        }
        self.prepared
            .insert(proof.receipt.original.path.clone(), record);
        Ok(())
    }

    fn record_completion(
        &mut self,
        record: RetentionAppliedRecord,
    ) -> CheckpointRetirementResult<()> {
        let proof = record
            .checkpoint_retirement
            .as_deref()
            .ok_or_else(|| fail("completion proof absent"))?;
        let path = proof.receipt.original.path.clone();
        if self.prepared.len() != self.sources.len()
            || self
                .prepared
                .get(&path)
                .is_none_or(|p| p.dst_sha256 != record.dst_sha256)
            || self.removed.contains_key(&path)
        {
            return Err(fail(
                "retirement completion lacks its complete original preparation",
            ));
        }
        self.removed.insert(path, record);
        Ok(())
    }
}

pub(super) fn observe(
    plans: &mut BTreeMap<Digest32, PlanState>,
    record: RetentionAppliedRecord,
) -> CheckpointRetirementResult<()> {
    let proof = record
        .checkpoint_retirement
        .as_deref()
        .ok_or_else(|| fail("retirement record has no proof"))?;
    let plan = proof.approval.plan_digest;
    if let std::collections::btree_map::Entry::Vacant(entry) = plans.entry(plan) {
        if record.action != RetentionAction::CheckpointRetirementPrepared {
            return Err(fail("retirement action precedes its original preparation"));
        }
        entry.insert(PlanState {
            approval: proof.approval.clone(),
            sources: proof
                .prepared_source_set
                .clone()
                .ok_or_else(|| fail("first preparation lost the whole source manifest"))?,
            prepared: BTreeMap::new(),
            removed: BTreeMap::new(),
            cancelled: None,
        });
    }
    plans
        .get_mut(&plan)
        .ok_or_else(|| fail("approved batch disappeared"))?
        .observe(record)
}
