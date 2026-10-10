use super::*;
use crate::live::recorder::checkpoint::CapturedRecorderCheckpoint;

impl PositionDriver<'_, '_> {
    pub(super) fn record_periodic_checkpoint(&mut self, at: Ts) -> Result<(), LiveError> {
        let inputs = self
            .quotes
            .inputs
            .as_ref()
            .ok_or_else(|| fail("analysis owner missing"))?;
        let confirmation = self.kernel.confirmation();
        if inputs.is_catchup_active()
            || !self.services.checkpoint_due(at)
            || confirmation.queued_rows != 0
            || confirmation.pending_boundaries != 0
        {
            return Ok(());
        }
        self.record_analysis_checkpoint(at)
    }

    /// A legacy economic-owner handoff becomes an authenticated full recovery base before
    /// consuming any new market/control input. Subsequent starts use common cold/WAL recovery.
    pub(super) fn record_analysis_checkpoint(&mut self, at: Ts) -> Result<(), LiveError> {
        let inputs = self
            .quotes
            .inputs
            .as_ref()
            .ok_or_else(|| fail("analysis owner missing"))?;
        let result = (|| {
            let publication = self.services.checkpoint_publication_limits()?;
            let captured = CapturedRecorderCheckpoint::capture_current(
                self.kernel,
                &self.core,
                inputs,
                self.completed_cuts,
                self.sink,
                at,
                publication.limits,
            )?;
            let file = captured.write_file_with_basis(
                &self.services.checkpoint_root,
                &format!("{}/position-analysis", self.services.checkpoint_directory),
                publication.limits.artifact,
                publication.basis,
            )?;
            self.kernel
                .record_checkpoint(file.clone(), captured.reference_at())
                .map_err(fail)?;
            Ok(file)
        })();
        self.services.acknowledge_periodic_checkpoint(at, result)
    }

    pub(super) fn seal_legacy_handoff(&mut self, at: Ts) -> Result<(), LiveError> {
        use crypto_domain::step::{BarrierClosed, BarrierClosedFields};
        let barrier = BarrierClosed::try_from(BarrierClosedFields {
            boundary: crypto_domain::time::Tf::M1.bar_open(at)?,
            present_mask: Default::default(),
            closed_at: at,
        })
        .map_err(fail)?;
        let step = crate::replay::kernel_run::TapeStep {
            batch: crypto_data::barrier::build_step_batch(barrier, Vec::new()).map_err(fail)?,
            payloads: Default::default(),
            execution: Some(crate::kernel::position_resume::QuoteExecution {
                kind: crate::kernel::position_resume::QuoteExecutionKind::Anchor,
                marks: Vec::new(),
                trades: Vec::new(),
            }),
        };
        let (_, position) = self.core.execute_quote_cut_staged(
            self.kernel,
            self.sink,
            &step,
            &mut |_, _, _, _| {},
        )?;
        self.core.last_decision_position = Some(position);
        self.completed_cuts = self
            .completed_cuts
            .checked_add(1)
            .ok_or_else(|| fail("handoff cut count exhausted"))?;
        let before = self.services.checkpoint_writes;
        self.record_analysis_checkpoint(at)?;
        if self.services.checkpoint_writes == before {
            return Err(fail(
                "legacy handoff checkpoint deferred; no market effects admitted",
            ));
        }
        Ok(())
    }
}
