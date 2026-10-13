//! Wall-clock split of [`super::Kernel::step_with_current_quotes`] by stage (measurement only).
//!
//! Each stage adds the elapsed nanoseconds of its section; the kernel never reads them back, so
//! decisions, the chain and the ledger are unchanged. `perf replay` reports the totals to choose
//! what a fast research replay must remove (session_20261013_pro_pipeline_v60.md §11).
use std::time::Instant;

/// Stages in step order.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StepStage {
    /// `self.state.clone()` at the start of a step.
    StateClone,
    /// Event sort, funding observations, retention, authority, capabilities, market inputs,
    /// package activations, marks, funding settlements.
    Inputs,
    /// Minute fills, pending stops, current marks/trades and protection evaluation.
    Protection,
    /// Campaign views, pending fills and registry/capability copies for the book.
    BookInputs,
    /// ④ ⑤ ⑥: bars, history, map and LSM per symbol.
    Bars,
    /// ⑦: the scenario book per symbol.
    Book,
    /// Entry, trigger, sizing, management.
    Campaign,
    /// Accounting binding, funnel and chain/ledger submit.
    Ledger,
}

pub const STEP_STAGES: [StepStage; 8] = [
    StepStage::StateClone,
    StepStage::Inputs,
    StepStage::Protection,
    StepStage::BookInputs,
    StepStage::Bars,
    StepStage::Book,
    StepStage::Campaign,
    StepStage::Ledger,
];

impl StepStage {
    pub fn read_name(self) -> &'static str {
        match self {
            Self::StateClone => "state_clone",
            Self::Inputs => "inputs",
            Self::Protection => "protection",
            Self::BookInputs => "book_inputs",
            Self::Bars => "bars_map_lsm",
            Self::Book => "scenario_book",
            Self::Campaign => "campaign",
            Self::Ledger => "ledger_chain",
        }
    }
}

/// Accumulated nanoseconds per stage since kernel creation.
#[derive(Debug, Clone, Default)]
pub struct StepProfile {
    nanos: [u64; STEP_STAGES.len()],
}

impl StepProfile {
    pub(crate) fn record(&mut self, stage: StepStage, since: Instant) {
        let elapsed = u64::try_from(since.elapsed().as_nanos()).unwrap_or(u64::MAX);
        let slot = &mut self.nanos[stage as usize];
        *slot = slot.saturating_add(elapsed);
    }

    /// `(stage name, total ms)` in step order.
    pub fn read_totals_ms(&self) -> Vec<(&'static str, u64)> {
        STEP_STAGES
            .iter()
            .map(|stage| (stage.read_name(), self.nanos[*stage as usize] / 1_000_000))
            .collect()
    }
}
