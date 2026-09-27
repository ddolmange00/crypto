//! Statistics of the RF3 inputs (`super` module docs): the robust z of Arm A's single z SSOT
//! (`00_auto_trade/src/auto_trade/market_data/robust_stats.py:33-61`: median + MAD × 1.4826, the
//! current value never in its own baseline, `None` below the minimum sample or with zero MAD), the
//! log divergence `ln(crowd/top)` (`binance_rest.py:902-930`) and the 15m taker delta z (BAR_FLOW
//! `bar_delta_robust_z`, `indicators.py:778-800`, delta = taker buy − taker sell).
//!
//! Decisions (canon silent):
//! - **ln without a transcendental call** (ARCHITECTURE §5-4 allows `+ − × ÷` only, for bit-equal
//!   results across machines): range reduction by powers of two to `[1/√2, √2]`, then the series
//!   `ln m = 2·Σ y^(2k+1)/(2k+1)`, `y = (m−1)/(m+1)` (|y| ≤ 0.172, 30 terms: error below 1e-40),
//!   plus `k·ln 2`. Every operation is a correctly rounded IEEE-754 basic operation.
//! - **15m flow bar** = the 15 one-minute rollups of `[B − 15m, B)`; a bar missing a minute (or with
//!   a GAPPED tape) has no delta and leaves the baseline (Arm A skips unknown deltas).
use crypto_domain::num::{Dur, E8, Rate, Ts};
use crypto_scenario::micro::{TapeMinute, TradeRollup1m};

/// MAD → σ for a normal distribution (`robust_stats.py:22` `MAD_TO_SIGMA`).
const MAD_TO_SIGMA: f64 = 1.4826;
/// ln 2 to f64 precision.
const LN_2: f64 = std::f64::consts::LN_2;
const SQRT_2: f64 = std::f64::consts::SQRT_2;
/// Series terms of [`compute_ln`] (module docs).
const LN_SERIES_TERMS: u32 = 30;
/// Minutes of one RF3 flow bar (M15).
const FLOW_BAR_MINUTES: usize = 15;

fn median_sorted(values: &[f64]) -> Option<f64> {
    let count = values.len();
    let mid = count / 2;
    match count {
        0 => None,
        _ if count % 2 == 1 => values.get(mid).copied(),
        _ => Some((values.get(mid - 1)? + values.get(mid)?) / 2.0),
    }
}

/// Robust z of `current` against `baseline` (module docs); `None` below `min_samples` finite
/// values, with zero MAD or a non-finite current value.
pub fn compute_robust_z(current: f64, baseline: &[f64], min_samples: usize) -> Option<f64> {
    if !current.is_finite() {
        return None;
    }
    let mut values: Vec<f64> = baseline.iter().copied().filter(|v| v.is_finite()).collect();
    if values.is_empty() || values.len() < min_samples.max(1) {
        return None;
    }
    values.sort_by(f64::total_cmp);
    let median = median_sorted(&values)?;
    let mut deviations: Vec<f64> = values.iter().map(|v| (v - median).abs()).collect();
    deviations.sort_by(f64::total_cmp);
    let mad = median_sorted(&deviations)?;
    if mad.total_cmp(&0.0).is_le() {
        return None;
    }
    Some((current - median) / (mad * MAD_TO_SIGMA))
}

/// `ln x` for `x > 0` from basic operations only (module docs); `None` for `x ≤ 0` or non-finite.
pub fn compute_ln(x: f64) -> Option<f64> {
    if !x.is_finite() || x.total_cmp(&0.0).is_le() {
        return None;
    }
    let (mut m, mut k) = (x, 0i32);
    while m.total_cmp(&SQRT_2).is_gt() {
        m /= 2.0;
        k += 1;
    }
    while m.total_cmp(&(1.0 / SQRT_2)).is_lt() {
        m *= 2.0;
        k -= 1;
    }
    let y = (m - 1.0) / (m + 1.0);
    let y2 = y * y;
    let (mut power, mut sum) = (y, 0.0);
    for term in 0..LN_SERIES_TERMS {
        sum += power / f64::from(2 * term + 1);
        power *= y2;
    }
    Some(2.0 * sum + f64::from(k) * LN_2)
}

/// `ln(crowd / top)` of two positive e8 ratios.
pub fn compute_log_divergence(crowd: Rate, top: Rate) -> Option<f64> {
    if crowd.0 <= 0 || top.0 <= 0 {
        return None;
    }
    let ratio = (crowd.0 as f64 / E8 as f64) / (top.0 as f64 / E8 as f64);
    compute_ln(ratio)
}

/// Taker delta (buy − sell, base e8) of the 15m bar opening at `open`, from `minutes` (open-time
/// order); `None` when a minute is missing or GAPPED.
fn flow_bar_delta(minutes: &[TradeRollup1m], open: Ts) -> Option<f64> {
    let start = minutes.partition_point(|m| m.open_time < open);
    let bar = minutes.get(start..start + FLOW_BAR_MINUTES)?;
    let mut delta: i128 = 0;
    for (index, minute) in bar.iter().enumerate() {
        let expected = Ts(open.0 + i64::try_from(index).ok()? * Dur::MINUTE.0);
        let TapeMinute::Complete(stats) = minute.tape else {
            return None;
        };
        if minute.open_time != expected {
            return None;
        }
        delta = delta.checked_add(stats.taker_buy.0 - stats.taker_sell.0)?;
    }
    Some(delta as f64 / E8 as f64)
}

/// RF3 taker flow at `at`: the robust z of the newest 15m bar's delta (the bar closing at the last
/// 15m boundary ≤ `at`) against the earlier bars of a `bars`-bar window; with the admitted instant
/// of the newest bar's last minute. `minutes` = the rollups admitted by `at`.
pub fn compute_taker_delta_z(
    minutes: &[TradeRollup1m],
    at: Ts,
    bars: usize,
    min_samples: usize,
) -> Option<(f64, Ts)> {
    let fifteen = Dur(FLOW_BAR_MINUTES as i64 * Dur::MINUTE.0);
    let newest_open = Ts(at.0.div_euclid(fifteen.0) * fifteen.0 - fifteen.0);
    let current = flow_bar_delta(minutes, newest_open)?;
    let admitted = minutes
        .iter()
        .rev()
        .find(|m| m.open_time.0 == newest_open.0 + fifteen.0 - Dur::MINUTE.0)?
        .available_at;
    let baseline: Vec<f64> = (1..bars)
        .filter_map(|back| {
            let open = Ts(newest_open.0 - i64::try_from(back).ok()? * fifteen.0);
            flow_bar_delta(minutes, open)
        })
        .collect();
    compute_robust_z(current, &baseline, min_samples).map(|z| (z, admitted))
}
