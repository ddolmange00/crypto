//! Startup permission is checkpointed before intake; every late row needs a bounded window.
use super::*;
use crate::live::ingest::{ClosedMinutePlan, MinuteBackfillProof};

impl BarDeduper {
    pub(crate) fn read_last_close(&self, symbol: Symbol) -> Result<Option<Ts>, LiveError> {
        self.last_open
            .get(&symbol)
            .copied()
            .map(minute_close)
            .transpose()
    }
}

impl MarkRowSelector {
    pub(crate) fn read_last_emitted_close(&self) -> Result<Option<Ts>, LiveError> {
        self.last_emitted.map(minute_close).transpose()
    }
    pub(crate) fn backfill_proof(&self) -> Option<&MinuteBackfillProof> {
        self.backfill.as_ref()
    }
    pub(crate) fn prepare_backfill_arm_preserving(
        &self,
        start: Ts,
        preserved: Ts,
        at: Ts,
    ) -> Result<MinuteBackfillProof, LiveError> {
        if let Some(old) = &self.backfill {
            if self
                .last_emitted
                .map(minute_close)
                .transpose()?
                .is_some_and(|close| close > preserved)
                || self
                    .reconciled_published
                    .range(preserved..)
                    .next()
                    .is_some()
            {
                return Err(LiveError::frame(
                    "startup rearm follows unconsumed published mark source",
                ));
            }
            return old.rearm(start, at);
        }
        if self.backfill.is_some()
            || self
                .last_emitted
                .map(minute_close)
                .transpose()?
                .is_some_and(|close| close > preserved)
            || self
                .reconciled_published
                .range(preserved..)
                .next()
                .is_some()
        {
            return Err(LiveError::frame(
                "mark backfill follows an already published source; reconstruction required",
            ));
        }
        MinuteBackfillProof::arm(start, at)
    }

    pub(crate) fn prepare_backfill_window(
        &self,
        plan: ClosedMinutePlan,
        at: Ts,
    ) -> Result<MinuteBackfillProof, LiveError> {
        self.backfill
            .as_ref()
            .ok_or_else(|| LiveError::frame("mark backfill proof is not armed"))?
            .prepare_window(plan, at)
    }

    pub(crate) fn prepare_backfill_finish(
        &self,
        through: Ts,
        at: Ts,
    ) -> Result<MinuteBackfillProof, LiveError> {
        self.backfill
            .as_ref()
            .ok_or_else(|| LiveError::frame("mark backfill proof is not armed"))?
            .finish(through, at)
    }

    pub(crate) fn apply_backfill(&mut self, proof: MinuteBackfillProof) {
        self.backfill = Some(proof);
    }
    pub(crate) fn record_backfill_page(
        &mut self,
        endpoint: crate::live::endpoint::RestEndpoint,
        plan: ClosedMinutePlan,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.backfill
            .as_mut()
            .ok_or_else(|| LiveError::frame("minute page source is not armed"))?
            .record_page(endpoint, plan, at)
    }
}
