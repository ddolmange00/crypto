//! Close-series statistics of STATE-01 ① and ③: the warmed EMA, the least-squares slope and the
//! efficiency ratio. Only ARCHITECTURE.md §5-4 float operations; the ER verdict is exact integer
//! arithmetic on the e8 closes.
use crypto_domain::num::Px;

use crate::float_sum::compute_neumaier_sum;

/// SMA-seeded recursive EMA (`alpha = 2 / (period + 1)`) over exactly the last
/// `warmup_factor × period` closes (Arm A `market_data/indicators.py:543-561` `ema_series` ·
/// `:588-597` `warmed_ema`); `None` below that length.
pub fn compute_warmed_ema(closes: &[f64], period: u32, warmup_factor: u32) -> Option<f64> {
    let period_len = usize::try_from(period).ok()?;
    let window = period_len.checked_mul(usize::try_from(warmup_factor).ok()?)?;
    if period_len < 2 || window < period_len || closes.len() < window {
        return None;
    }
    let tail = &closes[closes.len() - window..];
    let period_f = f64::from(period);
    let alpha = 2.0 / (period_f + 1.0);
    let mut ema = compute_neumaier_sum(tail[..period_len].iter().copied()) / period_f;
    for &value in &tail[period_len..] {
        ema = alpha * value + (1.0 - alpha) * ema;
    }
    ema.is_finite().then_some(ema)
}

/// Least-squares slope per bar of the last `bars` closes (Arm A `indicators.py:614-651`
/// `normalized_slope`, before the ATR division); `None` for a short window.
pub fn compute_ls_slope(closes: &[f64], bars: u32) -> Option<f64> {
    let n = usize::try_from(bars).ok()?;
    if n < 2 || closes.len() < n {
        return None;
    }
    let window = &closes[closes.len() - n..];
    let n_f = f64::from(bars);
    let mean_x = (n_f - 1.0) / 2.0;
    let mean_y = compute_neumaier_sum(window.iter().copied()) / n_f;
    let mut variance = 0.0_f64;
    let mut covariance = 0.0_f64;
    let mut x = 0.0_f64;
    for &y in window {
        let dx = x - mean_x;
        variance += dx * dx;
        covariance += dx * (y - mean_y);
        x += 1.0;
    }
    let slope = covariance / variance;
    (variance > 0.0 && slope.is_finite()).then_some(slope)
}

/// Efficiency ratio of the last `bars` closes, signed by the trend side (STATE-01 ③).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Efficiency {
    /// `(x_t − x_(t−n)) · sign / Σ|Δx|`; `0` when the path is zero (no directionality, v2 §3).
    pub ratio_f64: f64,
    /// Net move against the side, a zero path, or `|ER| < 1/√n` (TrendPolicy `er_bars`).
    pub weak: bool,
}

/// `None` when fewer than `bars + 1` closes are given. `up` = the side the move is signed by.
pub fn compute_efficiency(closes: &[Px], bars: u32, up: bool) -> Option<Efficiency> {
    let n = usize::try_from(bars).ok()?;
    if n == 0 || closes.len() <= n {
        return None;
    }
    let window = &closes[closes.len() - 1 - n..];
    let first = i128::from(window.first()?.0);
    let last = i128::from(window.last()?.0);
    let net = if up { last - first } else { first - last };
    let path: i128 = window
        .windows(2)
        .map(|pair| (i128::from(pair[1].0) - i128::from(pair[0].0)).abs())
        .sum();
    if path == 0 {
        return Some(Efficiency {
            ratio_f64: 0.0,
            weak: true,
        });
    }
    // |ER| < 1/√n ⇔ net² · n < path² (exact; |net| ≤ path ≤ n · max price keeps it in i128).
    let below_random_walk = net * net * i128::from(bars) < path * path;
    Some(Efficiency {
        ratio_f64: net as f64 / path as f64,
        weak: net <= 0 || below_random_walk,
    })
}
