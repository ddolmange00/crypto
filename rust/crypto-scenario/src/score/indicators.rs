//! D-72 (engine v62) indicator features of the entry score (STRATEGY D-72; 정민님 2026-10-14
//! "VWAP·거래량 가중 이평선 같은 실전 지표를 전부 구현해 매매에 참고"). The caller resolves every
//! reading point-in-time from closed bars (`crypto_map::studies`); the score sees plain numbers.
//!
//! Weights follow the crypto evidence (`pipeline/results/session_20261014_indicator_layer.md` §2):
//! - `donchian` — range breakout is the technical rule with forecasting power in crypto
//!   (Gerritsen et al. 2020 *FRL*; Zarattini et al. 2025 WP): Breakout 12, others 0.
//! - `qh_imbalance` — the taker imbalance of the first minute after a quarter-hour mark predicts
//!   4~12 h returns on Binance perpetuals (Kim & Hansen 2026, single WP): 8 everywhere.
//! - `vwap_side` · `ema_stack` · `compression` · `rsi` · `supertrend` — no crypto evidence found:
//!   weight 0, recorded on every scored entry so the shadow can calibrate them (§7-1).
//!
//! Every reading is −1 · 0 · +1 from the card side; a missing reading is 0. Regime multipliers do
//! not apply (×1.0, D-72). Every threshold `# unverified initial`.
use serde::Serialize;

use crypto_domain::num::Rate;
use crypto_domain::symbol::Side;

use super::Playbook;

/// PIT readings the caller resolved for one decision (`None` = missing; the feature reads 0).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct IndicatorReadings {
    /// The last closed 4H bar against the prior 20-bar channel: +1 closed at or above its high,
    /// −1 at or below its low, 0 inside.
    pub donchian_4h: Option<i8>,
    /// `(2·taker_buy − volume) / volume` of the first 1m bar after the latest quarter-hour mark,
    /// e8 (−1 ‥ +1).
    pub qh_imbalance: Option<Rate>,
    /// The last 1m close against the session VWAP: +1 above, −1 below, 0 on it.
    pub vwap_side: Option<i8>,
    /// sTF EMA stack: +1 EMA20 > EMA50 and close > EMA20, −1 the mirror, 0 otherwise.
    pub ema_stack: Option<i8>,
    /// 1H Bollinger (20, 2) bandwidth rank among the previous 120 bandwidths, e8 (0 ‥ 1).
    pub compression_rank: Option<Rate>,
    /// sTF Wilder RSI14, e8 (0 ‥ 100).
    pub rsi: Option<Rate>,
    /// sTF Supertrend (10, 3): +1 up, −1 down.
    pub supertrend: Option<i8>,
}

/// D-72 feature values (−1 · 0 · +1), recorded with every scored entry (D-74).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
pub struct IndicatorFeatures {
    pub donchian: i8,
    pub qh_imbalance: i8,
    pub vwap_side: i8,
    pub ema_stack: i8,
    pub compression: i8,
    pub rsi: i8,
    pub supertrend: i8,
}

impl IndicatorFeatures {
    /// Every reading with its record name, in a fixed order.
    pub fn read_named(&self) -> [(&'static str, i8); 7] {
        [
            ("donchian", self.donchian),
            ("qh_imbalance", self.qh_imbalance),
            ("vwap_side", self.vwap_side),
            ("ema_stack", self.ema_stack),
            ("compression", self.compression),
            ("rsi", self.rsi),
            ("supertrend", self.supertrend),
        ]
    }
}

/// Log-odds weights of one playbook in hundredths, [`IndicatorFeatures`] order.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
pub struct IndicatorWeights {
    pub donchian: i32,
    pub qh_imbalance: i32,
    pub vwap_side: i32,
    pub ema_stack: i32,
    pub compression: i32,
    pub rsi: i32,
    pub supertrend: i32,
}

impl IndicatorWeights {
    fn read_values(&self) -> [i32; 7] {
        [
            self.donchian,
            self.qh_imbalance,
            self.vwap_side,
            self.ema_stack,
            self.compression,
            self.rsi,
            self.supertrend,
        ]
    }

    /// Σ weight × feature (hundredths of a log-odds unit).
    pub fn compute_tilt(&self, features: &IndicatorFeatures) -> i32 {
        self.read_values()
            .iter()
            .zip(features.read_named())
            .map(|(weight, (_, x))| weight * i32::from(x))
            .sum()
    }
}

/// D-72 weights per playbook.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
pub struct IndicatorPlaybookWeights {
    pub trend_pullback: IndicatorWeights,
    pub counter_trend: IndicatorWeights,
    pub failed_break: IndicatorWeights,
    pub breakout: IndicatorWeights,
}

/// The every-playbook weights of D-72 (`qh_imbalance` 8; recorded features 0).
const SHARED: IndicatorWeights = IndicatorWeights {
    donchian: 0,
    qh_imbalance: 8,
    vwap_side: 0,
    ema_stack: 0,
    compression: 0,
    rsi: 0,
    supertrend: 0,
};

impl IndicatorPlaybookWeights {
    /// No indicator weight (the v59 · v60 · v61 arms).
    pub const ZERO: IndicatorPlaybookWeights = IndicatorPlaybookWeights {
        trend_pullback: IndicatorWeights {
            donchian: 0,
            qh_imbalance: 0,
            vwap_side: 0,
            ema_stack: 0,
            compression: 0,
            rsi: 0,
            supertrend: 0,
        },
        counter_trend: IndicatorWeights {
            donchian: 0,
            qh_imbalance: 0,
            vwap_side: 0,
            ema_stack: 0,
            compression: 0,
            rsi: 0,
            supertrend: 0,
        },
        failed_break: IndicatorWeights {
            donchian: 0,
            qh_imbalance: 0,
            vwap_side: 0,
            ema_stack: 0,
            compression: 0,
            rsi: 0,
            supertrend: 0,
        },
        breakout: IndicatorWeights {
            donchian: 0,
            qh_imbalance: 0,
            vwap_side: 0,
            ema_stack: 0,
            compression: 0,
            rsi: 0,
            supertrend: 0,
        },
    };

    /// D-72 priors (module docs).
    pub const V62: IndicatorPlaybookWeights = IndicatorPlaybookWeights {
        trend_pullback: SHARED,
        counter_trend: SHARED,
        failed_break: SHARED,
        breakout: IndicatorWeights {
            donchian: 12,
            ..SHARED
        },
    };

    pub fn read(&self, playbook: Playbook) -> &IndicatorWeights {
        match playbook {
            Playbook::TrendPullback => &self.trend_pullback,
            Playbook::CounterTrend => &self.counter_trend,
            Playbook::FailedBreak => &self.failed_break,
            Playbook::Breakout => &self.breakout,
        }
    }

    /// `true` for [`Self::ZERO`] (left out of the policy hash: the earlier arms keep their bytes).
    pub fn is_zero(&self) -> bool {
        *self == Self::ZERO
    }
}

/// D-72 thresholds (`# unverified initial`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct IndicatorThresholds {
    /// |quarter-hour imbalance| at or above = ±1 (0.20).
    pub qh_imbalance: Rate,
    /// Bandwidth rank at or below = compressed (0.20 = the lowest fifth).
    pub compression_rank: Rate,
    /// Long: RSI inside [40, 80] = +1 (Cardwell bull range), below 30 = −1.
    pub rsi_long_lo: Rate,
    pub rsi_long_hi: Rate,
    pub rsi_long_against: Rate,
    /// Short: RSI inside [20, 60] = +1 (Cardwell bear range), above 70 = −1.
    pub rsi_short_lo: Rate,
    pub rsi_short_hi: Rate,
    pub rsi_short_against: Rate,
}

const fn units(value: i64) -> Rate {
    Rate(value * 100_000_000)
}

impl IndicatorThresholds {
    pub const INITIAL: IndicatorThresholds = IndicatorThresholds {
        qh_imbalance: Rate(20_000_000),
        compression_rank: Rate(20_000_000),
        rsi_long_lo: units(40),
        rsi_long_hi: units(80),
        rsi_long_against: units(30),
        rsi_short_lo: units(20),
        rsi_short_hi: units(60),
        rsi_short_against: units(70),
    };

    /// `true` for [`Self::INITIAL`] (left out of the policy hash).
    pub fn is_initial(&self) -> bool {
        *self == Self::INITIAL
    }
}

/// `value` from the card side: a long reads it as is, a short reads its mirror.
fn orient(side: Side, value: i8) -> i8 {
    match side {
        Side::Long => value.signum(),
        Side::Short => -value.signum(),
    }
}

fn read_signed_threshold(side: Side, value: Option<Rate>, threshold: Rate) -> i8 {
    let Some(value) = value else {
        return 0;
    };
    let raw = if value.0 >= threshold.0 {
        1
    } else if value.0 <= -threshold.0 {
        -1
    } else {
        0
    };
    orient(side, raw)
}

fn read_rsi(side: Side, rsi: Option<Rate>, t: &IndicatorThresholds) -> i8 {
    let Some(rsi) = rsi else {
        return 0;
    };
    match side {
        Side::Long if t.rsi_long_lo <= rsi && rsi <= t.rsi_long_hi => 1,
        Side::Long if rsi < t.rsi_long_against => -1,
        Side::Short if t.rsi_short_lo <= rsi && rsi <= t.rsi_short_hi => 1,
        Side::Short if rsi > t.rsi_short_against => -1,
        _ => 0,
    }
}

/// The D-72 features of `readings` from the card `side` (module docs).
pub fn read_indicator_features(
    readings: &IndicatorReadings,
    side: Side,
    thresholds: &IndicatorThresholds,
) -> IndicatorFeatures {
    let directional = |value: Option<i8>| value.map_or(0, |v| orient(side, v));
    IndicatorFeatures {
        donchian: directional(readings.donchian_4h),
        qh_imbalance: read_signed_threshold(side, readings.qh_imbalance, thresholds.qh_imbalance),
        vwap_side: directional(readings.vwap_side),
        ema_stack: directional(readings.ema_stack),
        compression: i8::from(
            readings
                .compression_rank
                .is_some_and(|rank| rank <= thresholds.compression_rank),
        ),
        rsi: read_rsi(side, readings.rsi, thresholds),
        supertrend: directional(readings.supertrend),
    }
}
