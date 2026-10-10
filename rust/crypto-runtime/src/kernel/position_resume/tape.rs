//! Bind current-price protection to the same authenticated decision cut as its controls.
use super::{CurrentMark, CurrentTrade, Kernel, KernelError};
use crate::chain::DurableTransition;
use crate::replay::kernel_run::TapeStep;
use crypto_domain::{num::Ts, symbol::CORE_SYMBOLS};
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum QuoteExecutionKind {
    Analysis,
    Quotes,
    /// Legacy-to-full-checkpoint handoff. It seals a clock without evaluating any effects.
    Anchor,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct QuoteExecution {
    pub kind: QuoteExecutionKind,
    pub marks: Vec<CurrentMark>,
    pub trades: Vec<CurrentTrade>,
}

impl QuoteExecution {
    pub(crate) fn validate(&self, at: Ts) -> Result<(), KernelError> {
        let refuse =
            || KernelError::Protection("recorded quote identity/time/bound differs".into());
        if self.marks.len() > CORE_SYMBOLS.len() || self.trades.len() > CORE_SYMBOLS.len() {
            return Err(refuse());
        }
        if self.kind == QuoteExecutionKind::Anchor
            && (!self.marks.is_empty() || !self.trades.is_empty())
        {
            return Err(refuse());
        }
        let mut marks = std::collections::BTreeSet::new();
        for mark in &self.marks {
            if !CORE_SYMBOLS.contains(&mark.symbol)
                || !marks.insert(mark.symbol)
                || mark.price.0 <= 0
                || mark.source_at > at
                || !matches!(
                    mark.basis,
                    crypto_shadow::protection::JudgeBasis::MarkWs
                        | crypto_shadow::protection::JudgeBasis::MarkSampled
                )
            {
                return Err(refuse());
            }
        }
        let mut trades = std::collections::BTreeSet::new();
        for trade in &self.trades {
            if !CORE_SYMBOLS.contains(&trade.symbol)
                || !trades.insert(trade.symbol)
                || trade.price.0 <= 0
                || trade.source_at > at
            {
                return Err(refuse());
            }
        }
        Ok(())
    }
}

impl TapeStep {
    pub fn is_analysis(&self) -> bool {
        self.execution
            .as_ref()
            .is_none_or(|execution| execution.kind == QuoteExecutionKind::Analysis)
    }

    /// Live and cold/WAL replay consume exactly the recorded execution inputs.
    pub fn apply(&self, kernel: &mut Kernel<'_>) -> Result<Vec<DurableTransition>, KernelError> {
        let Some(execution) = &self.execution else {
            return kernel.step(&self.batch, &self.payloads);
        };
        execution.validate(self.batch.decision_at)?;
        if execution.kind == QuoteExecutionKind::Anchor {
            return self.apply_anchor(kernel);
        }
        if self.is_analysis() {
            kernel.step_with_current_quotes(
                &self.batch,
                &self.payloads,
                &execution.marks,
                &execution.trades,
            )
        } else {
            let rows = kernel.apply_position_step(
                self.batch.decision_at,
                Some((&self.batch, &self.payloads)),
                &execution.marks,
                &execution.trades,
            )?;
            // Even a no-effect cut consumed recorded inputs. Its clock must survive a checkpoint.
            kernel.state.last_decision_at = Some(self.batch.decision_at);
            kernel.last_decision_at = Some(self.batch.decision_at);
            Ok(rows)
        }
    }

    fn apply_anchor(&self, kernel: &mut Kernel<'_>) -> Result<Vec<DurableTransition>, KernelError> {
        let at = self.batch.decision_at;
        let confirmation = kernel.confirmation();
        if !self.batch.events.is_empty()
            || !self.payloads.is_empty()
            || at < kernel.genesis_at()
            || kernel.last_decision_at.is_some_and(|last| at <= last)
            || confirmation.failed.is_some()
            || confirmation.queued_rows != 0
            || confirmation.pending_boundaries != 0
        {
            return Err(KernelError::Protection(
                "handoff requires an empty cut and fully confirmed economic owner".into(),
            ));
        }
        kernel.state.last_decision_at = Some(at);
        kernel.last_decision_at = Some(at);
        Ok(Vec::new())
    }
}
