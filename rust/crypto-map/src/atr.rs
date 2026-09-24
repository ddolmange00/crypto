//! Wilder ATR (`map.atr`, OBS-04 `A_s` · `A_trig` · ATR_TF): the Rust twin of Arm A
//! `market_data/indicators.py::wilder_atr_series` — same seed (the mean of the first `period` true
//! ranges is the ATR of bar `period`), same recurrence `((period − 1)·ATR + TR) / period`, the seed
//! summed with [`compute_neumaier_sum`] (= CPython 3.12+ `sum()`, which is compensated, not a plain
//! left-to-right sum), and prices converted with `Px::to_f64` (the nearest double of the decimal,
//! as Python's `float(text)`), so the values match bit for bit on the same bars. Only
//! ARCHITECTURE.md §5-4 float operations. `None` before the seed and for a value that is not finite
//! and positive (a zero-volatility window is not a usable width — callers fail closed).
use crypto_domain::bar::Bar;

use crate::float_sum::compute_neumaier_sum;

/// Why an ATR series was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum AtrError {
    #[error("ATR period {period} is below 2")]
    Period { period: u32 },
    #[error("bar {index} is not finalized (closed-bar contract: a provisional bar is lookahead)")]
    NotFinalized { index: usize },
}

/// ATR at every bar, aligned 1:1 with `bars` (confirmed bars of one series in time order).
pub fn compute_wilder_atr_series(bars: &[Bar], period: u32) -> Result<Vec<Option<f64>>, AtrError> {
    if period < 2 {
        return Err(AtrError::Period { period });
    }
    if let Some(index) = bars.iter().position(|bar| !bar.finalized) {
        return Err(AtrError::NotFinalized { index });
    }
    let seed_len = period as usize;
    let mut values = vec![None; bars.len()];
    if bars.len() < seed_len + 1 {
        return Ok(values);
    }
    let true_ranges: Vec<f64> = bars
        .windows(2)
        .map(|pair| compute_true_range(&pair[0], &pair[1]))
        .collect();
    let period_f = f64::from(period);
    let (seed, rest) = true_ranges.split_at(seed_len);
    let mut atr = compute_neumaier_sum(seed.iter().copied()) / period_f;
    values[seed_len] = select_usable(atr);
    for (offset, tr) in rest.iter().enumerate() {
        atr = ((period_f - 1.0) * atr + tr) / period_f;
        values[seed_len + 1 + offset] = select_usable(atr);
    }
    Ok(values)
}

/// ATR at the last bar of `bars`.
pub fn compute_wilder_atr(bars: &[Bar], period: u32) -> Result<Option<f64>, AtrError> {
    Ok(compute_wilder_atr_series(bars, period)?
        .last()
        .copied()
        .flatten())
}

/// `max(high − low, |high − prev_close|, |low − prev_close|)` in price units.
fn compute_true_range(previous: &Bar, current: &Bar) -> f64 {
    let high = current.high.to_f64();
    let low = current.low.to_f64();
    let previous_close = previous.close.to_f64();
    (high - low)
        .max((high - previous_close).abs())
        .max((low - previous_close).abs())
}

fn select_usable(atr: f64) -> Option<f64> {
    (atr.is_finite() && atr > 0.0).then_some(atr)
}
