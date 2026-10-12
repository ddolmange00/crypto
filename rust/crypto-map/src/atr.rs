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
use crypto_domain::time::Tf;

use crate::float_sum::compute_neumaier_sum;

pub mod snapshot;
pub use snapshot::WilderStateSnapshot;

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

/// `map.atr` of every map timeframe in force at one decision time (OBS-04 `ATR_TF`): the latest
/// usable Wilder ATR of a bar closed by it — the scale the producers keep for an existing zone
/// (`producers` `TfSeries::scale_at`, a hole never removes it). `None` = that timeframe has no
/// usable ATR yet. Carried by `producers::PitFacts` to the D-48 sTF views, which scale a member
/// band by the ATR of the member's own TF (`policy::ViewWidthRule`).
#[derive(Debug, Clone, Copy, Default)]
pub struct MapTfAtrs {
    pub mo1: Option<f64>,
    pub w1: Option<f64>,
    pub d1: Option<f64>,
    pub h4: Option<f64>,
    pub h1: Option<f64>,
    /// `None` unless the run feeds 15m bars to the map (15m sTF, D-50).
    pub m15: Option<f64>,
}

impl MapTfAtrs {
    /// ATR of `tf`; `None` for a timeframe without a map series (5m · 1m, and 15m without a 15m
    /// sTF).
    pub const fn get(&self, tf: Tf) -> Option<f64> {
        match tf {
            Tf::MO1 => self.mo1,
            Tf::W1 => self.w1,
            Tf::D1 => self.d1,
            Tf::H4 => self.h4,
            Tf::H1 => self.h1,
            Tf::M15 => self.m15,
            Tf::M5 | Tf::M1 => None,
        }
    }
}

/// Shared Wilder recurrence for batch and append-only confirmed-bar producers. The raw value
/// (including zero) remains in the recurrence; only the published width must be usable.
pub struct WilderState {
    period: u32,
    seed: Vec<f64>,
    atr: Option<f64>,
}

impl WilderState {
    pub fn new(period: u32) -> Result<Self, AtrError> {
        if period < 2 {
            return Err(AtrError::Period { period });
        }
        Ok(Self {
            period,
            seed: Vec::with_capacity(period as usize),
            atr: None,
        })
    }

    pub fn advance(&mut self, previous: &Bar, current: &Bar) -> Result<Option<f64>, AtrError> {
        if current.open_time > previous.close_time()? {
            self.seed.clear();
            return Ok(None);
        }
        let period = f64::from(self.period);
        let tr = compute_true_range(previous, current);
        let next = match self.atr {
            Some(atr) => ((period - 1.0) * atr + tr) / period,
            None => {
                self.seed.push(tr);
                if self.seed.len() < self.period as usize {
                    return Ok(None);
                }
                compute_neumaier_sum(self.seed.iter().copied()) / period
            }
        };
        self.atr = Some(next);
        Ok(select_usable(next))
    }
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
    let mut values = vec![None; bars.len()];
    let mut state = WilderState::new(period)?;
    for (index, pair) in bars.windows(2).enumerate() {
        let (previous, current) = (&pair[0], &pair[1]);
        let previous_close = previous.close_time()?;
        if current.open_time < previous_close {
            return Err(AtrError::Disorder { index: index + 1 });
        }
        values[index + 1] = state.advance(previous, current)?;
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
