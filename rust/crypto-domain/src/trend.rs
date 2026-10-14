//! Trend context vocabularies (ARCHITECTURE.md §2 `TrendContext`; STRATEGY §4 STATE-01 ~ STATE-04). No IO.
use serde::{Deserialize, Serialize};

use crate::num::convert::stat_e8;
use crate::time::Tf;

/// ① Direction (STATE-01).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Direction {
    Up,
    Down,
    Range,
    Transition,
    Unknown,
}

/// ③ Health (STATE-01).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Health {
    Healthy,
    Weakening,
    Broken,
    Unknown,
}

/// ④ Maturity (STATE-01).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Maturity {
    Early,
    Mid,
    Late,
    Exhausted,
    Unknown,
}

/// ⑤ Transition hazard (STATE-01).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Hazard {
    Low,
    Rising,
    High,
    Confirmed,
}

/// `map_bias` = D1 direction, else W1, else NEUTRAL (STATE-03).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum MapBias {
    Up,
    Down,
    Neutral,
}

/// `map_bias_source` (STATE-03).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum MapBiasSource {
    D1,
    W1,
    #[serde(rename = "RANGE")]
    Range,
    #[serde(rename = "TRANSITION")]
    Transition,
    /// D-1 ① (2026-10-14 pre-shadow review): D1 has no direction, the bias would fall back to a
    /// directional W1, but D1's EMA order and slope both lean against W1 — a turn D1's swing
    /// structure has not confirmed yet. The bias is held NEUTRAL instead of W1.
    #[serde(rename = "TURN")]
    Turn,
}

/// Alignment tag (STATE-04). Declaration order = `AGAINST < NEUTRAL < WITH`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Alignment {
    Against,
    Neutral,
    With,
}

/// Card rank (STATE-03).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Rank {
    Primary,
    Secondary,
}

/// Approach character (STATE-04); recorded only until R05.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ApproachCharacter {
    Orderly,
    Panic,
}

/// Room to the nearest MAJOR zone in the two STATE-01 ② units (statistics).
#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Room {
    /// In `ATR_TF` units.
    #[serde(with = "stat_e8")]
    pub atr_units_f64: f64,
    /// In round-trip cost units.
    #[serde(with = "stat_e8")]
    pub cost_units_f64: f64,
}

/// ② Location (STATE-01): `None` room = no MAJOR zone on that side.
#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Location {
    pub room_up: Option<Room>,
    pub room_down: Option<Room>,
    pub near_major: bool,
}

/// Per-TF trend context (ARCHITECTURE.md §2). `flow` = 4H direction (STATE-04).
#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrendContext {
    pub tf: Tf,
    pub direction: Direction,
    pub location: Location,
    pub health: Health,
    pub maturity: Maturity,
    pub hazard: Hazard,
    pub map_bias: MapBias,
    pub map_bias_source: MapBiasSource,
    pub flow: Direction,
}
