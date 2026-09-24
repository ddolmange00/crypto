//! Wilder ATR (`map.atr`, OBS-04 `A_s` · `A_trig` · ATR_TF): the Rust twin of Arm A
//! `market_data/indicators.py::wilder_atr_series` — same seed (the mean of the first `period` true
//! ranges is the ATR of bar `period`), same recurrence `((period − 1)·ATR + TR) / period`, the seed
//! summed with [`compute_neumaier_sum`] (= CPython 3.12+ `sum()`, which is compensated, not a plain
//! left-to-right sum), and prices converted with `Px::to_f64` (the nearest double of the decimal,
//! as Python's `float(text)`), so the values match bit for bit on the same bars. Only
//! ARCHITECTURE.md §5-4 float operations. `None` before the seed and for a value that is not finite
//! and positive (a zero-volatility window is not a usable width — callers fail closed).
//!
//! GAPPED bars (added 2026-09-25 for the producers' gap rule, STRATEGY OBS-02 "1m 갭을 상위 TF 봉으로
//! 몰래 메우지 않는다"): a hole in `bars` (a bar opening after the previous close = a GAPPED or
//! missing interval) is never bridged. The bar after the hole has no true range (its previous close
//! is missing), so its ATR is `None` and the recurrence skips it; a hole inside the seed window
//! restarts the seed. Every other value is unchanged, so on contiguous bars the series is exactly
//! the Arm A twin, and a gap removes the ATR of the bar after it only (not of the rest of the
//! series).
use crypto_domain::bar::Bar;
use crypto_domain::error::ContractError;

use crate::float_sum::compute_neumaier_sum;

/// Why an ATR series was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum AtrError {
    #[error("ATR period {period} is below 2")]
    Period { period: u32 },
    #[error("bar {index} is not finalized (closed-bar contract: a provisional bar is lookahead)")]
    NotFinalized { index: usize },
    #[error("bar {index} opens before the previous bar closes (disorder or overlap)")]
    Disorder { index: usize },
    #[error(transparent)]
    Contract(#[from] ContractError),
}

/// ATR at every bar, aligned 1:1 with `bars` (confirmed bars of one series in time order; a hole
/// between two bars is a gap, see the module docs).
pub fn compute_wilder_atr_series(bars: &[Bar], period: u32) -> Result<Vec<Option<f64>>, AtrError> {
    if period < 2 {
        return Err(AtrError::Period { period });
    }
    if let Some(index) = bars.iter().position(|bar| !bar.finalized) {
        return Err(AtrError::NotFinalized { index });
    }
    let seed_len = period as usize;
    let period_f = f64::from(period);
    let mut values = vec![None; bars.len()];
    let mut seed: Vec<f64> = Vec::with_capacity(seed_len);
    let mut atr: Option<f64> = None;
    for (index, pair) in bars.windows(2).enumerate() {
        let (previous, current) = (&pair[0], &pair[1]);
        let previous_close = previous.close_time()?;
        if current.open_time < previous_close {
            return Err(AtrError::Disorder { index: index + 1 });
        }
        if current.open_time > previous_close {
            // No true range across a hole: the seed restarts, a seeded recurrence skips it.
            seed.clear();
            continue;
        }
        let tr = compute_true_range(previous, current);
        let next = match atr {
            Some(atr) => ((period_f - 1.0) * atr + tr) / period_f,
            None => {
                seed.push(tr);
                if seed.len() < seed_len {
                    continue;
                }
                compute_neumaier_sum(seed.iter().copied()) / period_f
            }
        };
        atr = Some(next);
        values[index + 1] = select_usable(next);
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
