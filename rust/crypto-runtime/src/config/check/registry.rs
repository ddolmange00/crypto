//! Pre-registered windows and the arm classification of the ablation check (`super` module docs).
//! Everything here is fixed before a check run; changing it after seeing a result is tuning.
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;

use crate::config::ablation::AblationArm;

/// A pre-registered check window.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CheckWindow {
    pub name: &'static str,
    pub venue: Venue,
    pub symbol: Symbol,
    pub from_us: i64,
    pub to_us: i64,
    /// Ascending; the first is the step grid.
    pub stfs: &'static [Tf],
    pub trend_bars: u32,
}

/// The primary window, registered 2026-09-26 before the first check run: BTC binance_um
/// 2026-06-01T00:00Z ~ 2026-09-01T00:00Z (inside BURNED B03-01 · B05), lanes 1H + 4H, the C50-11
/// trend window. Three months so the TRIGGERED cards the thesis arms need occur (C60-10: one month
/// of the same series = 366 sized stages).
pub const C70_10_WINDOW: CheckWindow = CheckWindow {
    name: "C70_10",
    venue: Venue::BinanceUm,
    symbol: Symbol::BTC,
    from_us: 1_780_272_000_000_000,
    to_us: 1_788_220_800_000_000,
    stfs: &[Tf::H1, Tf::H4],
    trend_bars: 1500,
};

/// The axis-presence window of the arms whose axis needs RANGE-sourced cards ([`AXIS_RANGE_ARMS`]),
/// registered 2026-09-26 (coordinator decision) after the primary window had no RANGE-sourced card:
/// BTC binance_um 2023-01-01T00:00Z ~ 2023-04-01T00:00Z, lanes 1H + 4H, trend_bars 1500 (inside
/// BURNED B01 · B02 · B03-01).
///
/// Chosen by axis presence, not by outcomes: in the C50-14 replay (`c50_14_outcomes.jsonl`, one
/// line per BTC card with its `map_bias_source`) the RANGE share of BTC cards by creation half-year
/// was 2022H2 38 % (25/65) and 2023H1 37 % (38/102), against 0~17 % from 2024H1 on (W1 leaves
/// UNKNOWN in 2024 and TRANSITION takes over, c50_14.md); 2023Q1 is the first full quarter of that
/// stretch (38/73 RANGE). No outcome, rank or p̂ column was read for the choice.
pub const C70_10_RANGE_WINDOW: CheckWindow = CheckWindow {
    name: "C70_10_RANGE",
    venue: Venue::BinanceUm,
    symbol: Symbol::BTC,
    from_us: 1_672_531_200_000_000,
    to_us: 1_680_307_200_000_000,
    stfs: &[Tf::H1, Tf::H4],
    trend_bars: 1500,
};

/// Arms judged on [`C70_10_RANGE_WINDOW`] (their axis acts only on RANGE-sourced cards).
pub const AXIS_RANGE_ARMS: &[AblationArm] = &[AblationArm::RangeRejectionRank];

/// The window an arm is judged on.
pub fn select_judging_window(arm: AblationArm) -> CheckWindow {
    if AXIS_RANGE_ARMS.contains(&arm) {
        C70_10_RANGE_WINDOW
    } else {
        C70_10_WINDOW
    }
}

/// Variants whose axis acts only on a filled campaign: the fixture tape proves the decision hash
/// changes (`PASS_FIXTURE`), the real-window proof needs the 80 % shadow fills (`PENDING_REAL`).
pub const FILL_DEPENDENT: &[(AblationArm, &str, &str)] = &[
    (
        AblationArm::Pyramid,
        "NO_PYRAMID",
        "PYRAMID adds are evaluated on filled campaigns (reservation after a fill)",
    ),
    (
        AblationArm::RunnerRule,
        "A",
        "manage_decide runner rule acts on a filled campaign's T event",
    ),
    (
        AblationArm::RunnerRule,
        "B",
        "manage_decide runner rule acts on a filled campaign's T event",
    ),
    (
        AblationArm::NearReject,
        "OFF",
        "T1_NEAR_REJECT is a management row of a filled campaign",
    ),
    (
        AblationArm::TacticalOffset,
        "MINUS_0_10A",
        "TACTICAL price of a filled campaign (manage matrix)",
    ),
    (
        AblationArm::TacticalOffset,
        "PLUS_0_25W",
        "TACTICAL price of a filled campaign (manage matrix)",
    ),
    (
        AblationArm::HtfReversal,
        "EXIT",
        "R7 acts on a filled campaign (manage_decide)",
    ),
];

/// Variants whose axis has no kernel path before the 80 % shadow (neither window nor fixture).
pub const PENDING_80: &[(AblationArm, &str, &str)] = &[
    (
        AblationArm::StfManagement,
        "M3",
        "management runs on filled campaigns (shadow fills); no 3m bar path in the kernel",
    ),
    (
        AblationArm::RunnerRule,
        "LOWER_TF_TRAIL",
        "runner trail on lower-TF swings of a filled campaign; manage models C · A · B only",
    ),
    (
        AblationArm::PricePlacement,
        "LOWER_HALF",
        "crypto-shadow limit policy (resting price inside the band)",
    ),
    (
        AblationArm::PricePlacement,
        "RETEST_HOLD_CONFIRM",
        "crypto-shadow limit policy (resting price inside the band)",
    ),
];

/// The reason listed for `key` in `table`.
pub fn find_listed(
    table: &[(AblationArm, &str, &'static str)],
    key: (AblationArm, &str),
) -> Option<&'static str> {
    table
        .iter()
        .find(|(arm, variant, _)| (*arm, *variant) == key)
        .map(|(_, _, reason)| *reason)
}
