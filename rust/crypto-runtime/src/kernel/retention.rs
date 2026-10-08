//! Native retention evidence follows Tape -> kernel -> the existing P3 ledger lane.
//! No filesystem effects or execution/kill authority are granted by these observations.
use super::{KernelError, StepWork, state::DecisionState};
use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind;
use crypto_store::retention::RetentionAuditFact;

pub(super) fn apply_retention_audits(
    state: &mut DecisionState,
    facts: &[RetentionAuditFact],
    at: Ts,
    work: &mut StepWork,
) -> Result<(), KernelError> {
    for fact in facts {
        let next = fact
            .next_cursor(at)
            .map_err(|e| KernelError::Batch(e.into()))?;
        if next == state.retention_audit {
            continue;
        }
        if fact.previous != state.retention_audit {
            return Err(KernelError::Batch(
                "retention audit gap, rewind or changed anchor".into(),
            ));
        }
        work.push(DurableTransitionKind::RetentionApplied, at, fact)?;
        state.retention_audit = next;
    }
    Ok(())
}
