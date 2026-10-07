//! A bounded copy of the last confirmed economics remains observable after owner failure/close.
use super::*;
use crypto_domain::authority::AuthorityState;
use crypto_domain::ids::Digest32;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RecoveryRunReport {
    pub phase: RecoveryRunPhase,
    pub confirmed_phase: RecoveryRunPhase,
    pub committed_cuts: u64,
    pub pending_events: usize,
    pub decision_at: Option<Ts>,
    pub decision_hash: Digest32,
    pub authority: AuthorityState,
    pub failure: Option<String>,
    pub economics: crate::kernel::economics::EconomicReport,
}

impl RecoveryRunReport {
    pub(super) fn capture_market(owner: &RecorderMarketRecovery<'_>) -> Result<Self, LiveError> {
        owner.check_health()?;
        let position = owner.recovery.recovered.last_cut.as_ref();
        Self::capture(
            owner.kernel(),
            RecoveryRunPhase::Market,
            owner.recovery.completed_steps(),
            owner.recovery.durable_pending.pending_count(),
            position.map(|p| p.decision_at),
        )
    }

    fn capture_decision(owner: &RecoveredDecisionRecorder<'_>) -> Result<Self, LiveError> {
        owner.validate_report_health()?;
        let position = owner.core().last_decision_position_checked()?;
        Self::capture(
            owner.kernel(),
            RecoveryRunPhase::Decision,
            owner.committed_cuts()?,
            owner.pending_count()?,
            position.map(|p| p.decision_at),
        )
    }

    fn capture(
        kernel: &Kernel<'_>,
        phase: RecoveryRunPhase,
        cuts: u64,
        pending: usize,
        at: Option<Ts>,
    ) -> Result<Self, LiveError> {
        let confirmation = kernel.confirmation();
        if (cuts == 0) != at.is_none()
            || kernel.state().last_decision_at != at
            || confirmation.failed.is_some()
            || confirmation.queued_rows != 0
            || confirmation.pending_boundaries != 0
        {
            return Err(LiveError::frame(
                "report economic prefix is not fully confirmed",
            ));
        }
        Ok(Self {
            phase,
            confirmed_phase: phase,
            committed_cuts: cuts,
            pending_events: pending,
            decision_at: at,
            decision_hash: kernel.chain().head(),
            authority: kernel.state().authority.clone(),
            failure: None,
            economics: kernel
                .read_economic_report()
                .map_err(|error| LiveError::frame(error.to_string()))?,
        })
    }
}

impl RecoveryDecisionRun<'_> {
    /// This copy grants no mutation, session, writer or economic authority. A failed/closed owner
    /// reports its last fully confirmed prefix instead of claiming partially applied work.
    pub fn report(&self) -> RecoveryRunReport {
        let mut view = self.last_confirmed.clone();
        view.phase = self.phase();
        view.failure = self.failed.clone();
        view
    }

    pub(super) fn refresh_report(&mut self) {
        let next = match self.phase.as_ref() {
            Some(Phase::Market(owner)) => RecoveryRunReport::capture_market(owner),
            Some(Phase::Decision(owner)) => RecoveryRunReport::capture_decision(owner),
            None => return,
        };
        if let Ok(next) = next {
            self.last_confirmed = next;
        }
    }
}
