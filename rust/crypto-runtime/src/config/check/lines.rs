//! Output lines of the ablation check (`super` module docs): one line per run, the summary last.
use crypto_domain::time::Tf;
use serde::Serialize;

use super::probe::CheckCounts;

pub const CHECK_SCHEMA: &str = "crypto.v3.ablation_check.v2";
pub const CHECK_SUMMARY_SCHEMA: &str = "crypto.v3.ablation_check.summary.v2";

/// Decisions of one run.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct RunDigest {
    pub decision_hash: String,
    pub scenario_hash: String,
    pub campaign_hash: String,
    pub thesis_hash: String,
    pub counts: CheckCounts,
}

/// Count differences arm − baseline of the same window.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct CountDeltas {
    pub cards: i64,
    pub triggered: i64,
    pub revisions: i64,
    pub campaign_sized: i64,
    pub campaign_approved: i64,
    pub thesis_pins: i64,
    pub thesis_emissions: i64,
    pub thesis_deaths: i64,
}

fn delta(arm: u64, base: u64) -> i64 {
    i64::try_from(arm).unwrap_or(i64::MAX) - i64::try_from(base).unwrap_or(i64::MAX)
}

impl CountDeltas {
    pub fn compute(arm: &CheckCounts, base: &CheckCounts) -> CountDeltas {
        CountDeltas {
            cards: delta(arm.cards, base.cards),
            triggered: delta(arm.triggered, base.triggered),
            revisions: delta(arm.revisions, base.revisions),
            campaign_sized: delta(arm.campaign_sized, base.campaign_sized),
            campaign_approved: delta(arm.campaign_approved, base.campaign_approved),
            thesis_pins: delta(arm.thesis_pins, base.thesis_pins),
            thesis_emissions: delta(arm.thesis_emissions, base.thesis_emissions),
            thesis_deaths: delta(arm.thesis_deaths, base.thesis_deaths),
        }
    }
}

/// One JSONL line per run (each window's baseline first).
#[derive(Debug, Clone, Serialize)]
pub struct ArmCheckLine {
    pub schema: &'static str,
    pub window: &'static str,
    pub file: String,
    pub arm: Option<u8>,
    pub variant: Option<&'static str>,
    /// BASELINE · PASS · PASS_FIXTURE+PENDING_REAL(80%) · PENDING(80%) · FAIL ·
    /// INFO (a run on a window the arm is not judged on).
    pub status: &'static str,
    pub reason: Option<String>,
    pub validators: String,
    pub config_hash: Option<String>,
    pub config_differs: bool,
    pub decisions: Option<RunDigest>,
    pub decision_differs: bool,
    pub fixture_hash: Option<String>,
    pub fixture_differs: bool,
    pub deltas: Option<CountDeltas>,
}

/// The last line.
#[derive(Debug, Clone, Serialize)]
pub struct CheckSummary {
    pub schema: &'static str,
    pub windows: Vec<WindowSummary>,
    /// Arm files (each counted once, on its judging window).
    pub arms: usize,
    pub pass: usize,
    pub pass_fixture_pending_real: usize,
    pub pending: usize,
    pub fail: usize,
    pub authority: &'static str,
    pub elapsed_ms: u64,
}

/// One window of the summary.
#[derive(Debug, Clone, Serialize)]
pub struct WindowSummary {
    pub name: &'static str,
    pub venue: &'static str,
    pub symbol: &'static str,
    pub from_us: i64,
    pub to_us: i64,
    pub stfs: Vec<Tf>,
    pub trend_bars: u32,
    pub runs: usize,
}

/// Every line of one check.
#[derive(Debug, Clone)]
pub struct CheckReport {
    pub lines: Vec<ArmCheckLine>,
    pub summary: CheckSummary,
}
