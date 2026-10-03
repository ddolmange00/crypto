//! R07-a pre-registered numeric grid (PLAN C90-03 · T135; STRATEGY §12 PARAM-00 "R07-a 사전 등록
//! 목록 38"; §10 EVID-00 튜닝 규약 "결과를 본 뒤 격자를 바꾸지 않는다"): the 38 rows exactly as the
//! canon table, each a delta over the §12 initial policies applied through the arm path
//! (`super::apply::build_delta_config`: one owner field per key, the owners' validators, the
//! per-section config hash). `crypto-runtime replay --stage kernel --grid <row>` runs one row;
//! a row outside 1..=38 is refused before any read (T135).
//!
//! Registered 2026-09-29 before any grid result was read; the frozen identities live in
//! `config/v3/r07a_grid.v1.json` ([`GridFreeze`]; the `r07a_grid` test proves the registry still
//! hashes to the file — a changed row after results is a test failure and a new registration).
//!
//! Decisions (canon silent):
//! - Row 1 is the baseline: an empty delta, so its config hash is the baseline's and its kernel
//!   policies are exactly `KernelPolicies::v3_initial()`.
//! - Rows 30–33 are the four corners of ⑦{C, B} × ⑧{2봉, 1봉} × ⑭{엄격, MAJOR만} with ≥ 2 factors
//!   away from the baseline (C · 2봉 · 엄격): (B, 1봉), (B, MAJOR), (1봉, MAJOR), (B, 1봉, MAJOR).
//! - Rows 24–25 set both horizons of the pair (1H/4H 48/40 · 120/100) as the table writes them.
//! - PENDING rows (`pending` on the row): the key's consumer is a `PendingSwitches` field, not a
//!   kernel owner — row 9 (⑦ 하위 TF 트레일) and row 21 (⑩ RETEST_HOLD 확인 뒤 게시). They keep
//!   their place in N = 38 (the canon count); the kernel stage runs them at the baseline
//!   decisions until the consumer exists, which the run header makes visible through the row.
use std::collections::BTreeMap;

use serde::Serialize;

use crypto_domain::num::Rate;

use super::apply::{ArmConfig, build_delta_config};
use super::hypothesis::{
    HYPOTHESES, HYPOTHESES_FREEZE_SCHEMA, HYPOTHESES_REGISTERED_AT,
};
use super::hash::format_rate;
use super::{AblationError, ArmValue, ConfigKey};
use crate::config::check::{CONFIG_HASH_TAG, compute_arm_config_hash};

/// Schema of the frozen grid file.
pub const GRID_FREEZE_SCHEMA: &str = "crypto.v3.r07a_grid.v1";
/// When the grid was registered (before any grid result; EVID-00).
pub const GRID_REGISTERED_AT: &str = "2026-09-29";
/// Repository path of the frozen grid file.
pub const GRID_FREEZE_PATH: &str = "config/v3/r07a_grid.v1.json";

/// One pre-registered grid row.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct GridRow {
    /// 1..=38 (the STRATEGY table number).
    pub row: u8,
    /// The tuned axis (registry key path, or the EVID-00 arm for a switch).
    pub axis: &'static str,
    /// The table's value text.
    pub label: &'static str,
    pub delta: &'static [(ConfigKey, ArmValue)],
    /// The consumer is not a kernel owner yet (module docs).
    pub pending: Option<&'static str>,
}

const fn hundredths(units: i64) -> ArmValue {
    ArmValue::Rate(Rate(units * 1_000_000))
}

const fn count(value: u32) -> ArmValue {
    ArmValue::Count(value)
}

const fn choice(value: &'static str) -> ArmValue {
    ArmValue::Choice(value)
}

macro_rules! row {
    ($row:literal, $axis:literal, $label:literal, [$(($key:ident, $value:expr)),* $(,)?]) => {
        GridRow {
            row: $row,
            axis: $axis,
            label: $label,
            delta: &[$((ConfigKey::$key, $value)),*],
            pending: None,
        }
    };
    ($row:literal, $axis:literal, $label:literal, [$(($key:ident, $value:expr)),* $(,)?], pending $why:expr) => {
        GridRow {
            row: $row,
            axis: $axis,
            label: $label,
            delta: &[$((ConfigKey::$key, $value)),*],
            pending: Some($why),
        }
    };
}

const PENDING_LOWER_TF_TRAIL: &str =
    "runner trail on lower-TF swings; manage models C · A · B only (PendingSwitches)";
const PENDING_RETEST_HOLD: &str =
    "crypto-shadow limit policy owns the placement rule (PendingSwitches)";

/// The 38 rows of the STRATEGY §12 R07-a table (module docs).
pub const R07A_GRID: [GridRow; 38] = [
    row!(1, "baseline", "§12 initial", []),
    row!(
        2,
        "card.room_min_r",
        "0.6/0.8/1.0",
        [
            (RoomMinRWith, hundredths(60)),
            (RoomMinRNeutral, hundredths(80)),
            (RoomMinRAgainst, hundredths(100)),
        ]
    ),
    row!(
        3,
        "card.room_min_r",
        "1.0/1.2/1.4",
        [
            (RoomMinRWith, hundredths(100)),
            (RoomMinRNeutral, hundredths(120)),
            (RoomMinRAgainst, hundredths(140)),
        ]
    ),
    row!(
        4,
        "card.room_min_r",
        "1.2/1.4/1.6",
        [
            (RoomMinRWith, hundredths(120)),
            (RoomMinRNeutral, hundredths(140)),
            (RoomMinRAgainst, hundredths(160)),
        ]
    ),
    row!(
        5,
        "mgmt.emergency_m",
        "0.35",
        [(EmergencyM, hundredths(35))]
    ),
    row!(
        6,
        "mgmt.emergency_m",
        "0.75",
        [(EmergencyM, hundredths(75))]
    ),
    row!(7, "arm07.runner_rule", "A", [(RunnerRule, choice("A"))]),
    row!(8, "arm07.runner_rule", "B", [(RunnerRule, choice("B"))]),
    row!(
        9,
        "arm07.runner_rule",
        "LOWER_TF_TRAIL",
        [(RunnerRule, choice("LOWER_TF_TRAIL"))],
        pending PENDING_LOWER_TF_TRAIL
    ),
    row!(
        10,
        "arm08.thesis.rejection",
        "ONE_BAR",
        [(RejectionThesis, choice("ONE_BAR"))]
    ),
    row!(
        11,
        "arm09.thesis.acceptance",
        "MID_ONE_CLOSE",
        [(AcceptanceThesis, choice("MID_ONE_CLOSE")),]
    ),
    row!(12, "map.core_cap", "0.75", [(MapCoreCap, hundredths(75))]),
    row!(13, "map.core_cap", "1.5", [(MapCoreCap, hundredths(150))]),
    row!(14, "map.fatigue_tau_max", "2", [(FatigueTauMax, count(2))]),
    row!(15, "map.fatigue_tau_max", "5", [(FatigueTauMax, count(5))]),
    row!(
        16,
        "arm14.single_htf_pivot_blocking",
        "MAJOR_ONLY",
        [(SingleHtfPivot, choice("MAJOR_ONLY")),]
    ),
    row!(17, "map.link", "0.35", [(MapLink, hundredths(35))]),
    row!(18, "map.link", "0.75", [(MapLink, hundredths(75))]),
    row!(19, "exec.peg_cap", "0.35", [(PegCap, hundredths(35))]),
    row!(20, "exec.peg_cap", "0.5", [(PegCap, hundredths(50))]),
    row!(
        21,
        "arm10.peg_rule",
        "RETEST_HOLD_CONFIRM",
        [(PegRule, choice("RETEST_HOLD_CONFIRM"))],
        pending PENDING_RETEST_HOLD
    ),
    row!(22, "mgmt.k_trail", "1", [(KTrail, count(1))]),
    row!(23, "mgmt.k_trail", "3", [(KTrail, count(3))]),
    row!(
        24,
        "mgmt.horizon_bars",
        "1H 48 / 4H 40",
        [(HorizonH1, count(48)), (HorizonH4, count(40)),]
    ),
    row!(
        25,
        "mgmt.horizon_bars",
        "1H 120 / 4H 100",
        [(HorizonH1, count(120)), (HorizonH4, count(100)),]
    ),
    row!(
        26,
        "campaign.cost_budget_r",
        "0.15",
        [(CostBudgetR, hundredths(15))]
    ),
    row!(
        27,
        "campaign.cost_budget_r",
        "0.40",
        [(CostBudgetR, hundredths(40))]
    ),
    row!(28, "arm17.r7_action", "EXIT", [(R7Action, choice("EXIT"))]),
    row!(
        29,
        "arm12.near_reject",
        "OFF",
        [(NearReject, ArmValue::Bool(false))]
    ),
    row!(
        30,
        "corner.arm07x08x14",
        "B · ONE_BAR · STRICT",
        [
            (RunnerRule, choice("B")),
            (RejectionThesis, choice("ONE_BAR")),
        ]
    ),
    row!(
        31,
        "corner.arm07x08x14",
        "B · 2봉 · MAJOR_ONLY",
        [
            (RunnerRule, choice("B")),
            (SingleHtfPivot, choice("MAJOR_ONLY")),
        ]
    ),
    row!(
        32,
        "corner.arm07x08x14",
        "C · ONE_BAR · MAJOR_ONLY",
        [
            (RejectionThesis, choice("ONE_BAR")),
            (SingleHtfPivot, choice("MAJOR_ONLY")),
        ]
    ),
    row!(
        33,
        "corner.arm07x08x14",
        "B · ONE_BAR · MAJOR_ONLY",
        [
            (RunnerRule, choice("B")),
            (RejectionThesis, choice("ONE_BAR")),
            (SingleHtfPivot, choice("MAJOR_ONLY")),
        ]
    ),
    row!(34, "lsm.eps_k", "0.15", [(LsmEpsK, hundredths(15))]),
    row!(35, "lsm.eps_k", "0.40", [(LsmEpsK, hundredths(40))]),
    row!(36, "lsm.n_arm", "1.0", [(LsmNArm, hundredths(100))]),
    row!(37, "lsm.n_arm", "2.0", [(LsmNArm, hundredths(200))]),
    row!(
        38,
        "arm18.rank.range_rejection",
        "SECONDARY",
        [(RangeRejectionRank, choice("SECONDARY")),]
    ),
];

/// The registered row `row` (R07-a 1..=38 or a hypothesis row 101+, `super::hypothesis`), or
/// `None` (T135 refusal by the caller).
pub fn find_grid_row(row: u8) -> Option<&'static GridRow> {
    R07A_GRID
        .iter()
        .chain(HYPOTHESES.iter())
        .find(|candidate| candidate.row == row)
}

/// The policies and section hashes of row `row` (module docs).
pub fn build_grid_config(row: u8) -> Result<ArmConfig, AblationError> {
    let grid = find_grid_row(row).ok_or(AblationError::GridRow(row))?;
    build_delta_config(grid.delta, |rule| AblationError::GridBounds { row, rule })
}

/// The file text of a value (`0.35000000` rates, integers, `INF`, bools, choices).
pub fn format_arm_value(value: ArmValue) -> String {
    match value {
        ArmValue::Rate(rate) => format_rate(rate),
        ArmValue::Count(count) => count.to_string(),
        ArmValue::Infinite => "INF".to_string(),
        ArmValue::Bool(flag) => flag.to_string(),
        ArmValue::Choice(choice) => choice.to_string(),
    }
}

/// One row as frozen in the grid file.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, serde::Deserialize)]
pub struct GridRowRecord {
    pub row: u8,
    pub axis: String,
    pub label: String,
    /// `key path → value text` ([`format_arm_value`]).
    pub delta: BTreeMap<String, String>,
    /// Combined config hash (`crate::config::check::compute_arm_config_hash`).
    pub config_hash: String,
    pub pending: Option<String>,
}

/// The frozen grid file (`config/v3/r07a_grid.v1.json`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, serde::Deserialize)]
pub struct GridFreeze {
    pub schema: String,
    pub canon: String,
    pub registered_at: String,
    pub hash_tag: String,
    pub rows: Vec<GridRowRecord>,
}

fn describe_row(grid: &GridRow) -> Result<GridRowRecord, AblationError> {
    let config = build_grid_config(grid.row)?;
    let config_hash =
        compute_arm_config_hash(&config).map_err(|error| AblationError::Hash(error.to_string()))?;
    Ok(GridRowRecord {
        row: grid.row,
        axis: grid.axis.to_string(),
        label: grid.label.to_string(),
        delta: grid
            .delta
            .iter()
            .map(|(key, value)| (key.path().to_string(), format_arm_value(*value)))
            .collect(),
        config_hash: config_hash.to_hex(),
        pending: grid.pending.map(str::to_string),
    })
}

/// The registry as the grid file freezes it (every row built, validated and hashed).
pub fn describe_grid() -> Result<GridFreeze, AblationError> {
    Ok(GridFreeze {
        schema: GRID_FREEZE_SCHEMA.to_string(),
        canon: "STRATEGY §12 PARAM-00 R07-a 사전 등록 목록 38 · §10 EVID-00 튜닝 규약 · PLAN C90-03 T135"
            .to_string(),
        registered_at: GRID_REGISTERED_AT.to_string(),
        hash_tag: CONFIG_HASH_TAG.to_string(),
        rows: R07A_GRID.iter().map(describe_row).collect::<Result<_, _>>()?,
    })
}

/// The hypothesis rows as their freeze file holds them (`super::hypothesis`).
pub fn describe_hypotheses() -> Result<GridFreeze, AblationError> {
    Ok(GridFreeze {
        schema: HYPOTHESES_FREEZE_SCHEMA.to_string(),
        canon: "STRATEGY §10 EVID-00 튜닝 규약 (새 가설 사전 등록) · session_20260930_entry_diag"
            .to_string(),
        registered_at: HYPOTHESES_REGISTERED_AT.to_string(),
        hash_tag: CONFIG_HASH_TAG.to_string(),
        rows: HYPOTHESES.iter().map(describe_row).collect::<Result<_, _>>()?,
    })
}
