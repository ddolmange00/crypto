//! Command evidence shares one original native cut and its existing commit boundary.
//! Observers never execute commands or advance authority, input or Tape ownership.
use crate::chain::DurableTransition;
use crate::decision_tape::DecisionTapePosition;
use crate::kernel::Kernel;
use crate::replay::kernel_run::TapeStep;

use super::activation::{ActivationCutBefore, ActivationReceiptCache};
use super::operator::{OperatorCutBefore, OperatorReceiptCache};

pub trait NativeCutReceiptObserver {
    type Before;
    fn capture_before(&self, kernel: &Kernel<'_>) -> Self::Before;
    fn stage(
        &mut self,
        before: &Self::Before,
        step: &TapeStep,
        rows: &[DurableTransition],
        position: &DecisionTapePosition,
        kernel: &Kernel<'_>,
    );
    fn commit(&mut self, position: &DecisionTapePosition, kernel: &Kernel<'_>);
    fn abort(&mut self, reason: &str);
}

impl NativeCutReceiptObserver for OperatorReceiptCache {
    type Before = OperatorCutBefore;
    fn capture_before(&self, kernel: &Kernel<'_>) -> Self::Before {
        OperatorCutBefore::capture(kernel)
    }
    fn stage(
        &mut self,
        before: &Self::Before,
        step: &TapeStep,
        rows: &[DurableTransition],
        position: &DecisionTapePosition,
        kernel: &Kernel<'_>,
    ) {
        OperatorReceiptCache::stage(self, before, step, rows, position, kernel);
    }
    fn commit(&mut self, position: &DecisionTapePosition, kernel: &Kernel<'_>) {
        OperatorReceiptCache::commit(self, position, kernel);
    }
    fn abort(&mut self, reason: &str) {
        OperatorReceiptCache::abort(self, reason);
    }
}

impl NativeCutReceiptObserver for ActivationReceiptCache {
    type Before = ActivationCutBefore;
    fn capture_before(&self, kernel: &Kernel<'_>) -> Self::Before {
        ActivationCutBefore::capture(kernel)
    }
    fn stage(
        &mut self,
        before: &Self::Before,
        step: &TapeStep,
        rows: &[DurableTransition],
        position: &DecisionTapePosition,
        kernel: &Kernel<'_>,
    ) {
        ActivationReceiptCache::stage(self, before, step, rows, position, kernel);
    }
    fn commit(&mut self, position: &DecisionTapePosition, kernel: &Kernel<'_>) {
        ActivationReceiptCache::commit(self, position, kernel);
    }
    fn abort(&mut self, reason: &str) {
        ActivationReceiptCache::abort(self, reason);
    }
}

pub struct CombinedCommandReceipts<'a> {
    pub operator: &'a mut OperatorReceiptCache,
    pub activation: &'a mut ActivationReceiptCache,
}
impl NativeCutReceiptObserver for CombinedCommandReceipts<'_> {
    type Before = (OperatorCutBefore, ActivationCutBefore);
    fn capture_before(&self, kernel: &Kernel<'_>) -> Self::Before {
        (
            OperatorCutBefore::capture(kernel),
            ActivationCutBefore::capture(kernel),
        )
    }
    fn stage(
        &mut self,
        before: &Self::Before,
        step: &TapeStep,
        rows: &[DurableTransition],
        position: &DecisionTapePosition,
        kernel: &Kernel<'_>,
    ) {
        self.operator.stage(&before.0, step, rows, position, kernel);
        self.activation
            .stage(&before.1, step, rows, position, kernel);
    }
    fn commit(&mut self, position: &DecisionTapePosition, kernel: &Kernel<'_>) {
        self.operator.commit(position, kernel);
        self.activation.commit(position, kernel);
    }
    fn abort(&mut self, reason: &str) {
        self.operator.abort(reason);
        self.activation.abort(reason);
    }
}
