//! D-65 (engine v61) external-data features of the entry score: open interest, settled funding,
//! kline taker flow, crowd positioning and relative strength (STRATEGY D-65; 정민님 10-13 "주어진
//! 데이터를 전부 다 활용"). Each reads −1 / 0 / +1; a reading the caller could not resolve PIT
//! (missing, stale, not covered) is `None` and reads 0, never a pass.
//!
//! The caller (the kernel, `crypto_runtime::kernel::campaign::entry::external`) resolves every
//! reading from rows available at the decision; this module sees only the resolved numbers.
//!
//! Spec-silent decisions (conservative reading, `# unverified initial`):
//! - **oi** off-diagonals read 0: a TrendPullback / Breakout after a 4 h move against the entry and
//!   a CounterTrend / FailedBreak after a move with it are not in D-65's table. "Moved in the entry
//!   direction" is the sign of the 4 h close change, no magnitude floor; an unchanged close reads 0.
//! - **rs** reads 0 for BTC (D-65 "알트만") and when either 24 h return is missing.
use serde::Serialize;

use crypto_domain::num::{Dur, Rate};
use crypto_domain::symbol::{Side, Symbol};

use super::{Playbook, ScoreFeatures};

/// The external readings of one decision, PIT-resolved by the caller (module docs). Fractions and
/// ratios are e8 (`Rate(2_000_000)` = +2 %).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
pub struct ExternalReadings {
    /// Open-interest change over the last 4 h, `(OI_now − OI_4h) / OI_4h`.
    pub oi_change_4h: Option<Rate>,
    /// Close change over the same 4 h, `(close_now − close_4h) / close_4h`.
    pub price_change_4h: Option<Rate>,
    /// The latest settled funding rate per interval (positive = longs pay).
    pub funding_rate: Option<Rate>,
    /// Kline taker flow of the last four closed 15m bars, `(2·taker_buy − volume) / volume`.
    pub cvd_ratio_1h: Option<Rate>,
    /// Global account long/short ratio of the newest positioning snapshot.
    pub crowd_ls: Option<Rate>,
    /// The symbol's 24 h return minus BTC's; `None` for BTC itself.
    pub rs_24h: Option<Rate>,
}

/// D-65 feature thresholds (all `# unverified initial`; STRATEGY D-65 ①~⑤).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct ExternalThresholds {
    /// ① `|ΔOI_4h|` at or beyond this is a build-up (+) or an unwind (−): 2 %.
    pub oi_change: Rate,
    /// ② `|funding|` at or beyond this names the crowd (RF4 threshold): 0.0005.
    pub funding_abs: Rate,
    /// ③ `|cvd ratio|` at or beyond this is one-sided taker flow: 0.10.
    pub cvd_ratio: Rate,
    /// ④ global L/S at or above this = the crowd is long: 2.0.
    pub crowd_long_heavy: Rate,
    /// ④ global L/S at or below this = the crowd is short: 0.7.
    pub crowd_short_heavy: Rate,
    /// ⑤ `|rs_24h|` at or beyond this is relative strength / weakness: 2 %.
    pub rs: Rate,
}

impl ExternalThresholds {
    /// STRATEGY D-65 values (`# unverified initial`).
    pub const INITIAL: ExternalThresholds = ExternalThresholds {
        oi_change: Rate(2_000_000),
        funding_abs: Rate(50_000),
        cvd_ratio: Rate(10_000_000),
        crowd_long_heavy: Rate(200_000_000),
        crowd_short_heavy: Rate(70_000_000),
        rs: Rate(2_000_000),
    };
}

/// D-65 windows and staleness the kernel resolves [`ExternalReadings`] with (all `# unverified
/// initial`; the brief's per-source staleness rule).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct ExternalAgePolicy {
    /// Funding: the latest settled row admitted by the decision is read while `decision −
    /// funding_time ≤` this many of its own intervals: 2.
    pub funding_max_intervals: i64,
    /// Positioning: the newest admitted snapshot is read while `decision − snapshot ≤` this: 2 h.
    pub positioning_max_age: Dur,
    /// OI / price change window (D-65 ① "4h"): 4 h.
    pub change_window: Dur,
    /// OI: each end is the newest admitted 5m snapshot at or before its target, read only within
    /// this of the target: 15 min.
    pub oi_tolerance: Dur,
    /// Price: each end is the newest closed 15m bar at or before its target, read only when its
    /// close lies within this of the target: 15 min.
    pub price_tolerance: Dur,
    /// CVD window (D-65 ③ "직전 15m 4봉"): 1 h ending at the last closed 15m boundary.
    pub cvd_window: Dur,
    /// CVD: the minutes read must cover at least this share of the window (kline minutes first,
    /// else aggTrades minutes); below it the reading is `None`: 0.90.
    pub cvd_min_coverage: Rate,
    /// Relative-strength window (D-65 ⑤ "24h"): 24 h.
    pub rs_window: Dur,
}

impl ExternalAgePolicy {
    /// The brief's staleness rule (`# unverified initial`).
    pub const INITIAL: ExternalAgePolicy = ExternalAgePolicy {
        funding_max_intervals: 2,
        positioning_max_age: Dur(2 * Dur::HOUR.0),
        change_window: Dur(4 * Dur::HOUR.0),
        oi_tolerance: Dur(15 * Dur::MINUTE.0),
        price_tolerance: Dur(15 * Dur::MINUTE.0),
        cvd_window: Dur(Dur::HOUR.0),
        cvd_min_coverage: Rate(90_000_000),
        rs_window: Dur(24 * Dur::HOUR.0),
    };
}

/// `x` seen from the entry: long as is, short negated.
fn signed(side: Side, x: i64) -> i64 {
    match side {
        Side::Long => x,
        Side::Short => -x,
    }
}

/// +1 at or beyond `threshold`, −1 at or beyond `−threshold`, else 0.
fn read_band(x: i64, threshold: Rate) -> i8 {
    if x >= threshold.0 {
        1
    } else if x <= -threshold.0 {
        -1
    } else {
        0
    }
}

/// Writes the five D-65 features of `readings` into `features` (module docs).
pub(super) fn apply_external_features(
    features: &mut ScoreFeatures,
    readings: &ExternalReadings,
    side: Side,
    symbol: Symbol,
    playbook: Playbook,
    thresholds: &ExternalThresholds,
) {
    features.oi = read_oi(readings, side, playbook, thresholds);
    features.funding = read_funding(readings, side, thresholds);
    features.cvd = readings
        .cvd_ratio_1h
        .map_or(0, |ratio| read_band(signed(side, ratio.0), thresholds.cvd_ratio));
    features.crowd = read_crowd(readings, side, thresholds);
    features.rs = match (symbol, readings.rs_24h) {
        (Symbol::BTC, _) | (_, None) => 0,
        (_, Some(rs)) => read_band(signed(side, rs.0), thresholds.rs),
    };
}

/// ① OI × price quadrant: with the entry and OI building → TrendPullback / Breakout +1 (OI
/// unwinding: a short-covering / long-liquidation move, −1); against the entry and OI unwinding
/// (exhaustion) → CounterTrend / FailedBreak +1 (OI building, −1). Off-diagonals 0 (module docs).
fn read_oi(
    readings: &ExternalReadings,
    side: Side,
    playbook: Playbook,
    t: &ExternalThresholds,
) -> i8 {
    let (Some(oi), Some(price)) = (readings.oi_change_4h, readings.price_change_4h) else {
        return 0;
    };
    let moved = signed(side, price.0);
    let build = read_band(oi.0, t.oi_change);
    match playbook {
        Playbook::TrendPullback | Playbook::Breakout if moved > 0 => build,
        Playbook::CounterTrend | Playbook::FailedBreak if moved < 0 => -build,
        _ => 0,
    }
}

/// ② `|f| ≥ funding_abs`: the crowd pays on the other side of the entry → +1, on the same side
/// → −1 (positive funding = longs pay = the crowd is long).
fn read_funding(readings: &ExternalReadings, side: Side, t: &ExternalThresholds) -> i8 {
    let Some(rate) = readings.funding_rate else {
        return 0;
    };
    if rate.0.abs() < t.funding_abs.0 {
        return 0;
    }
    if signed(side, rate.0) > 0 { -1 } else { 1 }
}

/// ④ global L/S ≥ `crowd_long_heavy`: short +1 · long −1; ≤ `crowd_short_heavy`: long +1 ·
/// short −1.
fn read_crowd(readings: &ExternalReadings, side: Side, t: &ExternalThresholds) -> i8 {
    let Some(ls) = readings.crowd_ls else {
        return 0;
    };
    let crowd = if ls.0 >= t.crowd_long_heavy.0 {
        1
    } else if ls.0 <= t.crowd_short_heavy.0 {
        -1
    } else {
        0
    };
    // The crowd on the other side of the entry reads +1.
    if signed(side, crowd) > 0 {
        -1
    } else if signed(side, crowd) < 0 {
        1
    } else {
        0
    }
}
