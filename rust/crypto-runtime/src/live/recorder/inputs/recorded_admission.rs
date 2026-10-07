//! Only a coordinator-authenticated typed marker may prepare new source admission in recovery.
use super::*;
use crate::live::ingest::{
    ClosedMinutePlan, ClosedMinutePollCommand, MinuteAdmissionReceipt, MinuteBackfillProof,
};
use crypto_store::holdout::HoldoutLedger;

pub(in crate::live::recorder) struct PreparedRecordedMinuteAdmission {
    consumer: MinuteBackfillProof,
    marks: BTreeMap<Symbol, MinuteBackfillProof>,
    fence: Ts,
}
impl PreparedRecordedMinuteAdmission {
    pub(in crate::live::recorder) fn read_proof(&self) -> &MinuteBackfillProof {
        &self.consumer
    }
}

impl DecisionInputs {
    pub(in crate::live::recorder) fn validate_recorded_closed_minute_page(
        &self,
        endpoint: RestEndpoint,
        symbol: Symbol,
        frames: &[SequencedFrame],
        at: Ts,
    ) -> Result<(), LiveError> {
        self.check_failure()?;
        let proof = self.catchup.as_ref().ok_or_else(|| {
            LiveError::frame("recorded minute page lacks checkpoint startup proof")
        })?;
        proof.validate_sealed(at)?;
        proof
            .window
            .ok_or_else(|| LiveError::frame("recorded minute page lacks original pre-row Range"))?
            .validate_sequenced_page(endpoint, symbol, frames, at)
    }
    /// `at` and `receipt` belong to the original pre-row Tape marker, authenticated by the
    /// coordinator with native cut/chain, holdout head, original physical prefix and raw pages.
    pub(in crate::live::recorder) fn prepare_recorded_closed_minute_admission(
        &self,
        command: ClosedMinutePollCommand,
        receipt: MinuteAdmissionReceipt,
        guard: &HoldoutLedger,
        at: Ts,
    ) -> Result<PreparedRecordedMinuteAdmission, LiveError> {
        self.check_failure()?;
        let mut consumer = self
            .catchup
            .as_ref()
            .ok_or_else(|| {
                LiveError::frame("recorded admission lacks original checkpoint startup proof")
            })?
            .clone();
        let mut marks = self.marks.backfill.clone();
        if marks.len() != CORE_SYMBOLS.len() {
            return Err(LiveError::frame(
                "recorded admission lacks CORE5 source proofs",
            ));
        }
        if consumer.read_command() != Some(command) {
            match command {
                ClosedMinutePollCommand::Range(plan) => {
                    let checked = ClosedMinutePlan::authorize(
                        guard,
                        plan.start,
                        plan.end,
                        plan.limit,
                        plan.authorized_at,
                    )?;
                    if checked != plan {
                        return Err(LiveError::frame("recorded range guard differs"));
                    }
                    consumer = consumer.prepare_window(plan, at)?;
                    for source in marks.values_mut() {
                        *source = source.prepare_window(plan, at)?;
                    }
                }
                ClosedMinutePollCommand::Ordinary => {
                    let confirmed = consumer.through;
                    if confirmed != Tf::M1.bar_open(at)? {
                        return Err(LiveError::frame(
                            "recorded finish is not original actual-current confirmed tail",
                        ));
                    }
                    consumer = consumer.finish(confirmed, at)?;
                    for source in marks.values_mut() {
                        *source = source.finish(confirmed, at)?;
                    }
                }
                ClosedMinutePollCommand::Waiting => {
                    return Err(LiveError::frame(
                        "Waiting is not recorded admission authority",
                    ));
                }
            }
        }
        // Recheck the read guard even when the exact already sealed Range is replayed.
        if let ClosedMinutePollCommand::Range(plan) = command {
            ClosedMinutePlan::authorize(
                guard,
                plan.start,
                plan.end,
                plan.limit,
                plan.authorized_at,
            )?;
        }
        consumer = consumer.acknowledge(command, receipt)?;
        consumer.validate_sealed(at)?;
        for symbol in CORE_SYMBOLS {
            let source = marks
                .get_mut(&symbol)
                .ok_or_else(|| LiveError::frame("recorded CORE5 admission owner missing"))?;
            *source = source.acknowledge(command, receipt)?;
            source.validate_sealed(at)?;
        }
        let current = Tf::M1.bar_open(at)?;
        let fence = self
            .recovery_late_through
            .map_or(current, |old| old.max(current));
        Ok(PreparedRecordedMinuteAdmission {
            consumer,
            marks,
            fence,
        })
    }

    pub(in crate::live::recorder) fn apply_recorded_closed_minute_admission(
        &mut self,
        prepared: PreparedRecordedMinuteAdmission,
    ) {
        self.catchup = Some(prepared.consumer);
        self.marks.backfill = prepared.marks;
        self.recovery_late_through = Some(prepared.fence);
    }
}
