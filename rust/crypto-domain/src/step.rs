//! Step batch and barrier (ARCHITECTURE.md §2 `StepBatch` / `BarrierClosed` · §5-5). No IO.
use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};

use crate::envelope::EventEnvelope;
use crate::error::{ContractError, ensure};
use crate::num::Ts;
use crate::symbol::Symbol;
use crate::time::Tf;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BarrierClosedFields {
    /// 1m grid boundary B.
    pub boundary: Ts,
    /// Symbols whose confirmed bar for B arrived; the rest are MISSING (their cards NOT_READY).
    pub present_mask: BTreeSet<Symbol>,
    pub closed_at: Ts,
}

fn check_barrier_closed(fields: &BarrierClosedFields) -> Result<(), ContractError> {
    const OBJECT: &str = "BarrierClosed";
    ensure(
        Tf::M1.is_bar_open(fields.boundary)?,
        OBJECT,
        "boundary is on the 1m grid",
    )?;
    ensure(
        fields.closed_at >= fields.boundary,
        OBJECT,
        "closed_at >= boundary",
    )
}

validated_contract!(
    /// Recorded on the Tape; replay consumes the record instead of re-timing (§5-5).
    #[derive(Debug, Clone, PartialEq, Eq)]
    BarrierClosed,
    BarrierClosedFields,
    check_barrier_closed
);

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StepBatchFields {
    /// = barrier `closed_at`; every in-kernel time comparison uses it (§5-3).
    pub decision_at: Ts,
    pub boundary: Ts,
    pub events: Vec<EventEnvelope>,
    pub barrier: BarrierClosed,
}

fn check_step_batch(fields: &StepBatchFields) -> Result<(), ContractError> {
    const OBJECT: &str = "StepBatch";
    ensure(
        fields.decision_at == fields.barrier.closed_at,
        OBJECT,
        "decision_at = barrier closed_at",
    )?;
    ensure(
        fields.boundary == fields.barrier.boundary,
        OBJECT,
        "boundary = barrier boundary",
    )?;
    ensure(
        fields
            .events
            .iter()
            .all(|event| event.available_at <= fields.decision_at),
        OBJECT,
        "every event has available_at <= decision_at (PIT, I1 · T01)",
    )
}

validated_contract!(
    /// Input of one `Kernel::step`.
    #[derive(Debug, Clone, PartialEq, Eq)]
    StepBatch,
    StepBatchFields,
    check_step_batch
);
