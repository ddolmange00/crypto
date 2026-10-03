//! Pre-registered strategy hypotheses outside the R07-a table (rows 101+; STRATEGY §10 EVID-00
//! 튜닝 규약 "결과를 본 뒤 격자를 바꾸지 않는다" — a rule changed after a RESEARCH result is a new
//! hypothesis, registered before its own result is read, then VALIDATION once). Each row is a delta
//! over the §12 initial policies through the same arm path as the grid (`super::grid`), so
//! `crypto-runtime replay --stage kernel --grid <row>` runs it. The registry hashes to the frozen
//! file `config/v3/hypotheses.v1.json` (`r07a_grid` test).
//!
//! Evidence the rows answer: `pipeline/results/session_20260930_entry_diag.md` (RESEARCH, baseline
//! R07-a #1 — triggered cards the kernel filled reached T1 first 30 %, the unfilled ones 55 %).
//!
//! - **101 H-ENTRY-1** `exec.entry_price = TRIGGER_CLOSE`: SCOUT · CONFIRMATION rest post-only at
//!   the decision's last 1m close (bounded by p*) instead of the zone edge cap
//!   `hi + exec.peg_cap·A_s`. Registered 2026-09-30 before any result of it was read.
//! - **102 H-RUN-1** `mgmt.runner_trail_tf = M15`: after the management target was reached, 15m
//!   k_trail swings (favourable side of the average) also feed the R13 ratchet (baseline: stop-moved
//!   EMERGENCY exits gave back MFE 3.3R → exit 0.7R). Registered 2026-09-30 before any result of it.
//! - **103** = 101 + 102 together (registered with them).
//! - Every row runs on the kernel with the T-event orientation fix (`orient_t_event`,
//!   2026-09-30); its baseline is R07-a row 1 re-run on the same binary, not the c90_02 numbers.
use super::grid::GridRow;
use super::{ArmValue, ConfigKey};

/// When the rows were registered (before any of their results; EVID-00).
pub const HYPOTHESES_REGISTERED_AT: &str = "2026-09-30";
/// Schema of the frozen file.
pub const HYPOTHESES_FREEZE_SCHEMA: &str = "crypto.v3.hypotheses.v1";
/// Repository path of the frozen file.
pub const HYPOTHESES_FREEZE_PATH: &str = "config/v3/hypotheses.v1.json";

/// The registered hypothesis rows (module docs).
pub const HYPOTHESES: [GridRow; 3] = [
    GridRow {
        row: 101,
        axis: "H-ENTRY-1 exec.entry_price",
        label: "TRIGGER_CLOSE",
        delta: &[(ConfigKey::EntryPrice, ArmValue::Choice("TRIGGER_CLOSE"))],
        pending: None,
    },
    GridRow {
        row: 102,
        axis: "H-RUN-1 mgmt.runner_trail_tf",
        label: "M15",
        delta: &[(ConfigKey::RunnerTrailTf, ArmValue::Choice("M15"))],
        pending: None,
    },
    GridRow {
        row: 103,
        axis: "H-ENTRY-1 × H-RUN-1",
        label: "TRIGGER_CLOSE · M15",
        delta: &[
            (ConfigKey::EntryPrice, ArmValue::Choice("TRIGGER_CLOSE")),
            (ConfigKey::RunnerTrailTf, ArmValue::Choice("M15")),
        ],
        pending: None,
    },
];
