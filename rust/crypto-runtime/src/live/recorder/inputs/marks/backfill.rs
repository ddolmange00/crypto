//! The same contiguous source proof is consumed by live, snapshots and recorded cuts.
use super::*;
use crate::live::ingest::ClosedMinutePlan;

impl LiveMarks {
    pub(in crate::live::recorder::inputs) fn validate_original_prefix(
        &self,
        symbol: Symbol,
        start: Ts,
        through: Ts,
        pending: &[super::super::Pending],
        at: Ts,
    ) -> Result<(), LiveError> {
        let mut open = start;
        while open < through {
            let (fact, receipt) = self.minutes.get(&(symbol, open)).ok_or_else(|| {
                LiveError::frame("original R3 scalar cursor contains a missing closed slot")
            })?;
            if *receipt > at || !pending.iter().any(|owner|owner.facts.symbol == Some(symbol)
                && owner.facts.available_at == *receipt && matches!(owner.body,crate::kernel::event::EventPayload::Mark(mark) if mark == *fact)) {
                return Err(LiveError::frame("original selected R3 prefix lacks its exact pending receipt owner"));
            }
            open = open.checked_add(Dur::MINUTE)?;
        }
        for ((s, open), (fact, receipt)) in &self.minutes {
            if *s != symbol || *open < through {
                continue;
            }
            if fact.official.is_some() || !pending.iter().any(|owner|owner.facts.symbol == Some(symbol)
                && owner.facts.available_at == *receipt && matches!(owner.body,crate::kernel::event::EventPayload::Mark(mark) if mark == *fact)) {
                return Err(LiveError::frame("unpublished future mark lacks exact original sampled pending owner"));
            }
        }
        Ok(())
    }
    pub(in crate::live::recorder::inputs) fn validate_catchup_window(
        &self,
        plan: ClosedMinutePlan,
        at: Ts,
    ) -> Result<(), LiveError> {
        for symbol in CORE_SYMBOLS {
            self.backfill
                .get(&symbol)
                .ok_or_else(|| LiveError::frame("CORE5 mark proof not armed"))?
                .prepare_window(plan, at)?;
        }
        Ok(())
    }
    pub(in crate::live::recorder::inputs) fn apply_catchup_window(
        &mut self,
        plan: ClosedMinutePlan,
    ) {
        for proof in self.backfill.values_mut() {
            proof.window = Some(plan);
            proof.previous_admission = proof.admission.or(proof.previous_admission);
            proof.admission = None;
            proof.page_bar_received = false;
            proof.page_mark_received = false;
        }
    }
    pub(in crate::live::recorder::inputs) fn validate_catchup_finish(
        &self,
        through: Ts,
        at: Ts,
    ) -> Result<(), LiveError> {
        for symbol in CORE_SYMBOLS {
            self.backfill
                .get(&symbol)
                .ok_or_else(|| LiveError::frame("CORE5 mark proof not armed"))?
                .finish(through, at)?;
        }
        Ok(())
    }
    pub(in crate::live::recorder::inputs) fn apply_catchup_finish(&mut self, through: Ts) {
        for proof in self.backfill.values_mut() {
            debug_assert_eq!(proof.through, through);
            proof.finished = true;
            proof.window = None;
            proof.previous_admission = proof.admission.or(proof.previous_admission);
            proof.admission = None;
        }
    }
    pub(in crate::live::recorder::inputs) fn validate_catchup_acknowledgement(
        &self,
        command: crate::live::ingest::ClosedMinutePollCommand,
        receipt: crate::live::ingest::MinuteAdmissionReceipt,
    ) -> Result<(), LiveError> {
        for symbol in CORE_SYMBOLS {
            self.backfill
                .get(&symbol)
                .ok_or_else(|| LiveError::frame("CORE5 mark admission proof missing"))?
                .acknowledge(command, receipt)?;
        }
        Ok(())
    }
    pub(in crate::live::recorder::inputs) fn apply_catchup_acknowledgement(
        &mut self,
        receipt: crate::live::ingest::MinuteAdmissionReceipt,
    ) {
        for proof in self.backfill.values_mut() {
            proof.admission = Some(receipt);
        }
    }
}
