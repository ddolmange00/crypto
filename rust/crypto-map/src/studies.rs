//! Technical studies of the indicator layer (engine v61, D-69): session / weekly / anchored VWAP
//! with its volume-weighted σ, the prior Donchian channel, the Bollinger bandwidth rank
//! (compression), Wilder RSI and the Supertrend direction. Pure functions of closed bars, recomputed
//! at every call over fixed trailing windows, so a value at `T` never depends on how much older
//! history the caller passes (the `compute_warmed_ema` rule). Only ARCHITECTURE.md §5-4 float
//! operations (`+ − × ÷ sqrt abs min max`); sums are Neumaier-compensated.
//!
//! Roles (STRATEGY D-69 · D-70, literature in `session_20261014_indicator_layer.md` §2):
//! - VWAP lines and their σ bands are **levels** (indicator overlay views that arm the existing
//!   lower-TF triggers between static zones), never score weight on their own.
//! - The Donchian channel feeds the Breakout `donchian` score feature (Gerritsen et al. 2020;
//!   Zarattini et al. 2025 — daily range breakouts are the crypto rule with forecasting power).
//! - Bandwidth rank, RSI and Supertrend are recorded features (weight 0) the shadow calibrates
//!   (§7-1): crypto evidence for them was not found.
use crypto_domain::bar::Bar;
use crypto_domain::num::{Px, Ts};

use crate::atr::compute_wilder_atr_series;
use crate::float_sum::compute_neumaier_sum;

/// Volume-weighted mean and dispersion of the typical price over a window.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct VwapReading {
    /// `Σ v·tp / Σ v`, `tp = (high + low + close) / 3`.
    pub vwap: f64,
    /// `sqrt(Σ v·(tp − vwap)² / Σ v)` (the σ of VWAP bands).
    pub sigma: f64,
    /// Bars in the window.
    pub bars: u32,
}

/// VWAP and σ of the closed `bars` (ascending) opening at or after `from`; `None` for an empty
/// window or no volume.
pub fn compute_vwap(bars: &[Bar], from: Ts) -> Option<VwapReading> {
    let start = bars.partition_point(|bar| bar.open_time < from);
    let window = bars.get(start..)?;
    if window.is_empty() {
        return None;
    }
    let points: Vec<(f64, f64)> = window
        .iter()
        .map(|bar| {
            let typical = (bar.high.to_f64() + bar.low.to_f64() + bar.close.to_f64()) / 3.0;
            (typical, bar.volume.to_f64())
        })
        .collect();
    let volume = compute_neumaier_sum(points.iter().map(|(_, v)| *v));
    if volume <= 0.0 || !volume.is_finite() {
        return None;
    }
    let vwap = compute_neumaier_sum(points.iter().map(|(p, v)| p * v)) / volume;
    let variance = compute_neumaier_sum(points.iter().map(|(p, v)| {
        let d = p - vwap;
        v * d * d
    })) / volume;
    let sigma = variance.max(0.0).sqrt();
    (vwap.is_finite() && sigma.is_finite()).then_some(VwapReading {
        vwap,
        sigma,
        bars: u32::try_from(window.len()).ok()?,
    })
}

/// The channel the last bar is judged against: lowest low and highest high of the `n` closed bars
/// before the last one. `None` below `n + 1` bars.
pub fn compute_prior_channel(bars: &[Bar], n: usize) -> Option<(Px, Px)> {
    if n == 0 || bars.len() < n + 1 {
        return None;
    }
    let window = &bars[bars.len() - 1 - n..bars.len() - 1];
    let low = window.iter().map(|bar| bar.low).min()?;
    let high = window.iter().map(|bar| bar.high).max()?;
    Some((low, high))
}

/// Bollinger bandwidth now and its rank among the trailing values.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BandwidthReading {
    /// `4σ / SMA` of the last `period` closes (σ = population).
    pub bandwidth: f64,
    /// Share of the previous `lookback` bandwidths at or below the current one, 0‥1.
    pub rank: f64,
}

fn compute_bandwidth_at(window: &[f64]) -> Option<f64> {
    let n = window.len() as f64;
    let mean = compute_neumaier_sum(window.iter().copied()) / n;
    if mean <= 0.0 || !mean.is_finite() {
        return None;
    }
    let variance = compute_neumaier_sum(window.iter().map(|x| {
        let d = x - mean;
        d * d
    })) / n;
    let bandwidth = 4.0 * variance.max(0.0).sqrt() / mean;
    bandwidth.is_finite().then_some(bandwidth)
}

/// Bandwidth of the last `period` closes and its rank among the `lookback` bandwidths before it;
/// `None` below `period + lookback` closes.
pub fn compute_bandwidth_rank(
    closes: &[f64],
    period: usize,
    lookback: usize,
) -> Option<BandwidthReading> {
    if period < 2 || lookback == 0 || closes.len() < period + lookback {
        return None;
    }
    let end = closes.len();
    let current = compute_bandwidth_at(&closes[end - period..end])?;
    let mut at_or_below = 0usize;
    for back in 1..=lookback {
        let value = compute_bandwidth_at(&closes[end - back - period..end - back])?;
        if value <= current {
            at_or_below += 1;
        }
    }
    Some(BandwidthReading {
        bandwidth: current,
        rank: at_or_below as f64 / lookback as f64,
    })
}

/// Wilder RSI over exactly the last `warmup_factor × period + 1` closes (SMA-seeded average gain
/// and loss, then Wilder smoothing); `None` below that length. A window without losses reads 100.
pub fn compute_wilder_rsi(closes: &[f64], period: u32, warmup_factor: u32) -> Option<f64> {
    let p = usize::try_from(period).ok()?;
    let changes = p.checked_mul(usize::try_from(warmup_factor).ok()?)?;
    if p < 2 || changes < p || closes.len() < changes + 1 {
        return None;
    }
    let tail = &closes[closes.len() - changes - 1..];
    let deltas: Vec<f64> = tail.windows(2).map(|pair| pair[1] - pair[0]).collect();
    let period_f = f64::from(period);
    let mut gain = compute_neumaier_sum(deltas[..p].iter().map(|d| d.max(0.0))) / period_f;
    let mut loss = compute_neumaier_sum(deltas[..p].iter().map(|d| (-d).max(0.0))) / period_f;
    for &delta in &deltas[p..] {
        gain = (gain * (period_f - 1.0) + delta.max(0.0)) / period_f;
        loss = (loss * (period_f - 1.0) + (-delta).max(0.0)) / period_f;
    }
    if loss <= 0.0 {
        return Some(100.0);
    }
    let rsi = 100.0 - 100.0 / (1.0 + gain / loss);
    rsi.is_finite().then_some(rsi)
}

/// Supertrend state at the last bar.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SupertrendReading {
    /// `true` = up (price above the lower band).
    pub up: bool,
    /// The active band (trailing line).
    pub line: f64,
}

/// Supertrend (`hl2 ± multiplier·ATR`, Wilder ATR of `atr_period`) over exactly the last
/// `window` closed bars; `None` below that length or before the ATR exists.
pub fn compute_supertrend(
    bars: &[Bar],
    atr_period: u32,
    multiplier: f64,
    window: usize,
) -> Option<SupertrendReading> {
    if bars.len() < window || window < 2 {
        return None;
    }
    let tail = &bars[bars.len() - window..];
    let atr = compute_wilder_atr_series(tail, atr_period).ok()?;
    let mut state: Option<(bool, f64, f64)> = None; // (up, final upper, final lower)
    for (index, bar) in tail.iter().enumerate() {
        let Some(a) = atr[index] else {
            continue;
        };
        let hl2 = (bar.high.to_f64() + bar.low.to_f64()) / 2.0;
        let (basic_upper, basic_lower) = (hl2 + multiplier * a, hl2 - multiplier * a);
        let close = bar.close.to_f64();
        let previous_close = index.checked_sub(1).map(|prior| tail[prior].close.to_f64());
        state = Some(match (state, previous_close) {
            (Some((up, upper, lower)), Some(prior)) => {
                let upper = if basic_upper < upper || prior > upper {
                    basic_upper
                } else {
                    upper
                };
                let lower = if basic_lower > lower || prior < lower {
                    basic_lower
                } else {
                    lower
                };
                let up = if up { close >= lower } else { close > upper };
                (up, upper, lower)
            }
            _ => (close >= hl2, basic_upper, basic_lower),
        });
    }
    let (up, upper, lower) = state?;
    Some(SupertrendReading {
        up,
        line: if up { lower } else { upper },
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::bar::{BarFields, SeriesId, SeriesOrigin};
    use crypto_domain::num::Vol;
    use crypto_domain::symbol::{Symbol, Venue};
    use crypto_domain::time::Tf;

    fn bar(minute: i64, high: i64, low: i64, close: i64, volume: i128) -> Bar {
        let px = |v: i64| Px(v * 100_000_000);
        Bar::try_from(BarFields {
            series_id: SeriesId {
                venue: Venue::BinanceUm,
                symbol: Symbol::BTC,
                origin: SeriesOrigin::Native,
            },
            tf: Tf::M15,
            open_time: Ts(minute * 15 * 60_000_000),
            open: px(low),
            high: px(high),
            low: px(low),
            close: px(close),
            volume: Vol(volume * 100_000_000),
            finalized: true,
            bar_source_revision: 0,
            late: false,
        })
        .expect("bar")
    }

    #[test]
    fn vwap_weights_typical_price_by_volume_and_reads_sigma() {
        // tp 100 (vol 1) and 130 (vol 3): vwap 122.5, σ = sqrt((1·22.5² + 3·7.5²)/4) = 12.99…
        let bars = [bar(0, 110, 90, 100, 1), bar(1, 140, 120, 130, 3)];
        let reading = compute_vwap(&bars, Ts(0)).expect("vwap");
        assert!((reading.vwap - 122.5).abs() < 1e-9);
        assert!((reading.sigma - (675.0_f64 / 4.0).sqrt()).abs() < 1e-9);
        assert_eq!(reading.bars, 2);
        // A window that starts after the first bar reads only the second.
        let later = compute_vwap(&bars, Ts(15 * 60_000_000)).expect("vwap");
        assert!((later.vwap - 130.0).abs() < 1e-9 && later.sigma.abs() < 1e-12);
        assert!(compute_vwap(&bars, Ts(30 * 60_000_000)).is_none());
        assert!(compute_vwap(&[bar(0, 110, 90, 100, 0)], Ts(0)).is_none());
    }

    #[test]
    fn prior_channel_excludes_the_last_bar() {
        let bars = [
            bar(0, 105, 95, 100, 1),
            bar(1, 110, 99, 108, 1),
            bar(2, 130, 100, 125, 1),
        ];
        assert_eq!(
            compute_prior_channel(&bars, 2),
            Some((Px(95 * 100_000_000), Px(110 * 100_000_000)))
        );
        assert_eq!(compute_prior_channel(&bars, 3), None);
    }

    #[test]
    fn bandwidth_rank_is_low_after_compression() {
        let mut closes: Vec<f64> = (0..40)
            .map(|i| 100.0 + if i % 2 == 0 { 5.0 } else { -5.0 })
            .collect();
        closes.extend((0..20).map(|i| 100.0 + if i % 2 == 0 { 0.5 } else { -0.5 }));
        let reading = compute_bandwidth_rank(&closes, 20, 20).expect("rank");
        assert!(reading.rank <= 0.05, "compressed: {reading:?}");
        assert!(compute_bandwidth_rank(&closes[..30], 20, 20).is_none());
    }

    #[test]
    fn rsi_is_100_without_losses_and_50_on_alternation() {
        let rising: Vec<f64> = (0..60).map(f64::from).collect();
        let full = compute_wilder_rsi(&rising, 14, 3).expect("rsi");
        assert!((full - 100.0).abs() < 1e-12);
        let alternating: Vec<f64> = (0..61)
            .map(|i| if i % 2 == 0 { 100.0 } else { 101.0 })
            .collect();
        let rsi = compute_wilder_rsi(&alternating, 14, 3).expect("rsi");
        assert!((rsi - 50.0).abs() < 2.0, "{rsi}");
        assert!(compute_wilder_rsi(&rising[..40], 14, 3).is_none());
    }

    #[test]
    fn supertrend_follows_a_trend_and_flips_on_a_crash() {
        let mut bars: Vec<Bar> = (0..40)
            .map(|i| bar(i, 101 + i, 99 + i, 100 + i, 1))
            .collect();
        let up = compute_supertrend(&bars, 10, 3.0, 40).expect("supertrend");
        assert!(up.up && up.line < 139.0);
        for i in 40..50 {
            bars.push(bar(
                i,
                120 - (i - 40) * 3,
                110 - (i - 40) * 3,
                112 - (i - 40) * 3,
                1,
            ));
        }
        let down = compute_supertrend(&bars, 10, 3.0, 40).expect("supertrend");
        assert!(!down.up, "{down:?}");
    }
}
