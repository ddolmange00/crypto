//! Native Tape job ownership stays with this sink; worker IO owns no decision or position state.
use super::*;
use crate::live::recorder::run::{
    driver::TapeSealDispatch,
    seal::{OwnedSealBudget, SealWorkerEvent},
};
use crypto_store::retention::SystemFreeSpaceProbe;
use crypto_store::tape::{TapeSealBudget, TapeSealPhase};
use std::sync::Arc;

impl StoreRollupSink {
    pub(in crate::live::recorder) fn prepare_hourly_tape_seal(
        &mut self,
        now: Ts,
    ) -> Result<Option<TapeSealDispatch>, LiveError> {
        // Both archive and part jobs use cached original candidates and the same single
        // supervisor. Full catalog/manifest census and conversion belong to its worker.
        let budget = OwnedSealBudget {
            zone: self.config.tape.zone.clone(),
            preflight: self.config.preflight.clone(),
            free_space: Arc::new(SystemFreeSpaceProbe),
        };
        let borrowed = TapeSealBudget {
            zone: &budget.zone,
            preflight: &budget.preflight,
            free_space: budget.free_space.as_ref(),
        };
        if let Some(policy_id) = &self.archive_policy
            && let Some(job) = self
                .tape
                .plan_next_verified_archive(policy_id, &borrowed, now)
                .map_err(sink_error)?
        {
            return Ok(Some(TapeSealDispatch { job, budget }));
        }
        let job = self
            .tape
            .plan_next_closed_part_seal(
                &self.config.lake_root.join("tape"),
                now,
                &crate::live::recorder::start::RESIDENT_SEALED_TAPE_LIMITS,
                &borrowed,
            )
            .map_err(sink_error)?;
        Ok(job.map(|job| TapeSealDispatch { job, budget }))
    }

    pub(in crate::live::recorder) fn accept_hourly_tape_seal(
        &mut self,
        event: SealWorkerEvent,
    ) -> Result<(), LiveError> {
        match event {
            SealWorkerEvent::Completion(completion) => {
                if completion.is_archive() {
                    self.tape
                        .complete_verified_archive(*completion)
                        .map(|_| ())
                        .map_err(sink_error)
                } else {
                    self.tape
                        .complete_part_seal(*completion)
                        .map(|_| ())
                        .map_err(sink_error)
                }
            }
            SealWorkerEvent::Terminated(reason) => {
                let status = self
                    .tape
                    .hour_seal_status()
                    .map_err(sink_error)?
                    .ok_or_else(|| sink_error("no original Tape job for terminated worker"))?;
                if status.phase != TapeSealPhase::Failed {
                    return Err(sink_error(
                        "terminated worker has no native terminal Failed token",
                    ));
                }
                self.tape.reap_failed_hour_seal().map_err(sink_error)?;
                Err(sink_error(format!(
                    "Tape seal worker terminated: {reason:?}"
                )))
            }
        }
    }
}
