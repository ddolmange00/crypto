//! Authenticate startup before CP, then consume bounded windows through the original session.
use super::*;
use crate::live::ingest::{ClosedMinutePlan, ClosedMinutePollCommand, MinuteAdmissionReceipt};
use crypto_domain::time::Tf;
use crypto_store::holdout::HoldoutLedger;

impl DecisionSession<'_, '_> {
    /// Must be captured in a genuine joint checkpoint before a new range can be issued.
    /// Original pending sources must first use their existing reconciliation/consumption path.
    pub fn arm_closed_minute_catchup(
        &mut self,
        core: &mut RecorderCore,
        at: Ts,
    ) -> Result<(), LiveError> {
        self.validate_recorder_binding(core)?;
        if self.inputs.is_catchup_active() {
            return Ok(());
        }
        let (seed, boundary, last) = self.inputs.read_recovered_cursor()?;
        let confirmed = boundary.checked_sub(Dur::MINUTE)?;
        let tails = self.kernel.read_native_minute_tails();
        let reconstruction = last.is_none()
            && confirmed == seed
            && self.kernel.read_seed_tail_reconstruction_ready();
        let start = if reconstruction {
            seed.checked_sub(Dur::MINUTE)?
        } else {
            confirmed
        };
        if !self
            .inputs
            .accepts_native_tails(&tails, start, reconstruction, at)?
        {
            return Err(LiveError::frame(format!(
                "startup native history tail differs from confirmed cut; explicit seed reconstruction required: start={} seed={} boundary={} last={:?} reconstruction={reconstruction} tails={:?} pending_bars={:?} prefixes={:?}",
                start.0,
                seed.0,
                boundary.0,
                last.map(|at| at.0),
                tails
                    .iter()
                    .map(|(symbol, tail)| (format!("{symbol:?}"), tail.map(|at| at.0)))
                    .collect::<Vec<_>>(),
                self.inputs.describe_pending_bars(),
                core.read_backfill_source_prefixes(start).map(|prefixes| prefixes
                    .iter()
                    .map(|(symbol, prefix)| (format!("{symbol:?}"), prefix.bar_through.0, prefix.mark_through.0))
                    .collect::<Vec<_>>()),
            )));
        }
        let prefixes = core.read_backfill_source_prefixes(start)?;
        let proof = self
            .inputs
            .prepare_catchup_arm(start, reconstruction, at, &prefixes)?;
        let prepared_core = core.prepare_backfill_arm(&proof.sources, at)?;
        core.apply_backfill(prepared_core);
        self.inputs.apply_catchup_arm(proof);
        Ok(())
    }

    pub fn read_closed_minute_confirmed_through(&self) -> Result<Option<Ts>, LiveError> {
        self.check_failure()?;
        self.inputs.read_catchup_confirmed_through()
    }
    pub fn read_closed_minute_catchup_proof(
        &self,
    ) -> Result<Option<crate::live::ingest::MinuteBackfillProof>, LiveError> {
        self.check_failure()?;
        Ok(self.inputs.read_catchup_proof().cloned())
    }

    /// Prepared command needing a durable typed marker before publication or capture.
    pub fn read_pending_closed_minute_admission(
        &self,
    ) -> Result<Option<ClosedMinutePollCommand>, LiveError> {
        self.check_failure()?;
        Ok(self
            .inputs
            .read_catchup_proof()
            .filter(|proof| proof.admission.is_none())
            .and_then(|proof| proof.read_command()))
    }

    pub fn read_closed_minute_admission_receipt(
        &self,
        command: ClosedMinutePollCommand,
    ) -> Result<Option<MinuteAdmissionReceipt>, LiveError> {
        self.check_failure()?;
        Ok(self
            .inputs
            .read_catchup_proof()
            .filter(|proof| proof.read_command() == Some(command))
            .and_then(|proof| proof.admission))
    }

    /// Both owners are preflighted before any proof changes. A repeated exact receipt is inert.
    pub fn acknowledge_closed_minute_admission(
        &mut self,
        core: &mut RecorderCore,
        command: ClosedMinutePollCommand,
        receipt: MinuteAdmissionReceipt,
    ) -> Result<(), LiveError> {
        self.validate_recorder_binding(core)?;
        let proof = self
            .inputs
            .validate_catchup_acknowledgement(command, receipt)?;
        let prepared = core.prepare_backfill_acknowledgement(command, receipt)?;
        core.apply_backfill(prepared);
        self.inputs.apply_catchup_acknowledgement(proof);
        Ok(())
    }

    pub fn prepare_closed_minute_poll(
        &mut self,
        core: &mut RecorderCore,
        guard: &HoldoutLedger,
        maximum_rows: u16,
        now: Ts,
    ) -> Result<Option<ClosedMinutePlan>, LiveError> {
        self.validate_recorder_binding(core)?;
        if !self.inputs.is_catchup_active() {
            return Ok(None);
        }
        self.inputs.refresh_catchup_late_fence(now)?;
        let plan = self.inputs.prepare_catchup_plan(guard, maximum_rows, now)?;
        if let Some(plan) = plan {
            if self.inputs.read_catchup_window() == Some(plan) {
                return Ok(Some(plan));
            }
            let proof = self.inputs.validate_catchup_window(plan, now)?;
            let prepared_core = core.prepare_backfill_window(plan, now)?;
            core.apply_backfill(prepared_core);
            self.inputs.apply_catchup_window(proof, now);
            Ok(Some(plan))
        } else {
            let proof = self.inputs.validate_catchup_finish(now)?;
            let prepared_core = core.prepare_backfill_finish(proof.through, now)?;
            core.apply_backfill(prepared_core);
            self.inputs.apply_catchup_finish(proof);
            Ok(None)
        }
    }

    pub fn prepare_closed_minute_command(
        &mut self,
        core: &mut RecorderCore,
        guard: &HoldoutLedger,
        maximum_rows: u16,
        now: Ts,
    ) -> Result<ClosedMinutePollCommand, LiveError> {
        let (seed, boundary, _) = self.inputs.read_recovered_cursor()?;
        if self
            .inputs
            .read_catchup_proof()
            .is_some_and(|proof| proof.seed_tail_reconstruction && proof.through < seed)
            && Tf::M1.bar_open(now)? < boundary
        {
            self.validate_recorder_binding(core)?;
            self.inputs.refresh_catchup_late_fence(now)?;
            return Ok(ClosedMinutePollCommand::Waiting);
        }
        self.prepare_closed_minute_poll(core, guard, maximum_rows, now)
            .map(|plan| {
                plan.map_or(
                    ClosedMinutePollCommand::Ordinary,
                    ClosedMinutePollCommand::Range,
                )
            })
    }
}
