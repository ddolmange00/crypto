//! D-64 (engine v61) market regime of the entry score and its weight multipliers (STRATEGY
//! D-64; 정민님 10-13 "가중치도 시장 국면, 상황에 따라 다르게"). Daily trend persistence (Detzel et
//! al. 2021), 1~4 h reversal stronger in ranges (De Nicola 2021; Wen et al. 2022), high-volatility
//! breakouts (Eross et al. 2019). Every multiplier `# unverified initial`.
//!
//! **Order** HighVol → Trend → Range:
//! - HighVol: the realized-volatility ratio of the `high_vol` feature (`ScorePolicy::
//!   high_vol_ratio` 1.5), or (BTC / ETH) a DVOL 24 h change ≥ `DvolPolicy::rise` read PIT by the
//!   caller (newest closed DVOL bar ≤ `max_age` old);
//! - Trend: D1 `map_bias` Up / Down and the 4H `flow` the same direction;
//! - Range: everything else (unknown bias or flow included).
//!
//! **Multipliers** scale the playbook weights before the tilt sum, in hundredths (100 = ×1.0); a
//! feature without one is ×1.0. The weighted weight is rounded to an integer hundredth half away
//! from zero with integer math only ([`compute_scaled_weight`]), so every platform sums the same
//! tilt.
use serde::Serialize;

use crypto_domain::num::{Dur, Rate};
use crypto_domain::trend::{Direction, MapBias};

use super::{Playbook, PlaybookWeights};

/// D-64 market regime (module docs "Order").
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum Regime {
    HighVol,
    Trend,
    Range,
}

/// One multiplier table per playbook (the [`PlaybookWeights`] shape, hundredths: 100 = ×1.0).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct PlaybookMultipliers {
    pub trend_pullback: PlaybookWeights,
    pub counter_trend: PlaybookWeights,
    pub failed_break: PlaybookWeights,
    pub breakout: PlaybookWeights,
}

impl PlaybookMultipliers {
    fn read(&self, playbook: Playbook) -> &PlaybookWeights {
        match playbook {
            Playbook::TrendPullback => &self.trend_pullback,
            Playbook::CounterTrend => &self.counter_trend,
            Playbook::FailedBreak => &self.failed_break,
            Playbook::Breakout => &self.breakout,
        }
    }
}

/// `entry.score.regime_multipliers` (D-64, `# unverified initial`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct RegimeMultipliers {
    pub high_vol: PlaybookMultipliers,
    pub trend: PlaybookMultipliers,
    pub range: PlaybookMultipliers,
}

/// Every multiplier ×1.0 (the v59/v60 arm, and the base of every D-64 row).
pub const UNIT_MULTIPLIERS: PlaybookWeights = PlaybookWeights {
    trend: 100,
    overextended: 100,
    support_long: 100,
    round_number: 100,
    sweep: 100,
    rvol: 100,
    choch: 100,
    high_vol: 100,
    session: 100,
    oi: 100,
    funding: 100,
    cvd: 100,
    crowd: 100,
    rs: 100,
    strength: 100,
};

/// D-64 Trend: trend ×1.5 · overextended ×0.5 · crowd ×0.5 (every playbook).
const TREND_ROW: PlaybookWeights = PlaybookWeights {
    trend: 150,
    overextended: 50,
    crowd: 50,
    ..UNIT_MULTIPLIERS
};

/// D-64 Range: trend ×0.5 · overextended ×1.5 · round ×1.5 · sweep ×1.25 (every playbook).
const RANGE_ROW: PlaybookWeights = PlaybookWeights {
    trend: 50,
    overextended: 150,
    round_number: 150,
    sweep: 125,
    ..UNIT_MULTIPLIERS
};

/// D-64 HighVol: round ×0.5 (every playbook).
const HIGH_VOL_ROW: PlaybookWeights = PlaybookWeights {
    round_number: 50,
    ..UNIT_MULTIPLIERS
};

impl RegimeMultipliers {
    /// STRATEGY D-64 rows (`# unverified initial`).
    pub const INITIAL: RegimeMultipliers = RegimeMultipliers {
        high_vol: PlaybookMultipliers {
            trend_pullback: HIGH_VOL_ROW,
            // CounterTrend: choch ×1.25.
            counter_trend: PlaybookWeights {
                choch: 125,
                ..HIGH_VOL_ROW
            },
            failed_break: HIGH_VOL_ROW,
            // Breakout: rvol · oi · cvd ×1.25.
            breakout: PlaybookWeights {
                rvol: 125,
                oi: 125,
                cvd: 125,
                ..HIGH_VOL_ROW
            },
        },
        trend: PlaybookMultipliers {
            trend_pullback: TREND_ROW,
            counter_trend: TREND_ROW,
            failed_break: TREND_ROW,
            breakout: TREND_ROW,
        },
        range: PlaybookMultipliers {
            trend_pullback: RANGE_ROW,
            counter_trend: RANGE_ROW,
            failed_break: RANGE_ROW,
            // Breakout: rvol · oi ×0.75.
            breakout: PlaybookWeights {
                rvol: 75,
                oi: 75,
                ..RANGE_ROW
            },
        },
    };

    /// The multipliers of `playbook` in `regime`.
    pub fn read(&self, regime: Regime, playbook: Playbook) -> &PlaybookWeights {
        match regime {
            Regime::HighVol => self.high_vol.read(playbook),
            Regime::Trend => self.trend.read(playbook),
            Regime::Range => self.range.read(playbook),
        }
    }
}

/// D-64 DVOL arm of HighVol (BTC / ETH; all `# unverified initial`). The caller resolves the
/// change PIT with these windows.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct DvolPolicy {
    /// DVOL 24 h change at or above this = HighVol: +10 %.
    pub rise: Rate,
    /// Change window: 24 h.
    pub window: Dur,
    /// The newest DVOL bar is read while its close is at most this old: 6 h.
    pub max_age: Dur,
    /// DVOL bar length (`crypto_etl.sources.deribit` resolution 3600 s): a row stamped at its bar
    /// open is read only from `at + bar` (its close), and the 24 h reference row must lie within
    /// one bar of its target: 1 h.
    pub bar: Dur,
}

impl DvolPolicy {
    /// STRATEGY D-64 values (`# unverified initial`).
    pub const INITIAL: DvolPolicy = DvolPolicy {
        rise: Rate(10_000_000),
        window: Dur(24 * Dur::HOUR.0),
        max_age: Dur(6 * Dur::HOUR.0),
        bar: Dur(Dur::HOUR.0),
    };
}

/// The regime of one decision (module docs "Order"): `high_vol` = the realized-volatility feature
/// fired, `dvol_change` = the caller's PIT DVOL 24 h change (`None` = not BTC / ETH, stale or
/// missing).
pub fn evaluate_regime(
    high_vol: bool,
    dvol_change: Option<Rate>,
    map_bias: Option<MapBias>,
    flow: Option<Direction>,
    dvol: &DvolPolicy,
) -> Regime {
    if high_vol || dvol_change.is_some_and(|change| change.0 >= dvol.rise.0) {
        return Regime::HighVol;
    }
    match (map_bias, flow) {
        (Some(MapBias::Up), Some(Direction::Up)) | (Some(MapBias::Down), Some(Direction::Down)) => {
            Regime::Trend
        }
        _ => Regime::Range,
    }
}

/// `weight × multiplier / 100` (hundredths × hundredths → hundredths), rounded half away from
/// zero with integer division only (module docs): 15 × 0.75 = 11.25 → 11, 10 × 1.25 = 12.5 → 13,
/// −10 × 1.25 = −12.5 → −13.
pub fn compute_scaled_weight(weight: i32, multiplier: i32) -> i32 {
    let product = weight.saturating_mul(multiplier);
    product.saturating_add(product.signum() * 50) / 100
}
