//! Validated producer input (STRATEGY §3 OBS-02 봉 SSOT): per map timeframe, the finalized bars of
//! the input symbol in time order, contiguous, each closed by `decision_at`, with close times and
//! the `map.atr` Wilder series ([`compute_wilder_atr_series`]) aligned 1:1.
//!
//! A hole is refused rather than bridged (OBS-02 "1m 갭을 상위 TF 봉으로 몰래 메우지 않는다"; a
//! GAPPED interval is a capability tag of the caller, OBS-05 L20 · OBS-07), and a bar closing after
//! `decision_at` is lookahead (T02).
use crypto_domain::bar::Bar;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;

use super::{ProducerError, ProducerInput};
use crate::atr::compute_wilder_atr_series;

/// One validated series.
pub(crate) struct TfSeries<'a> {
    pub tf: Tf,
    pub bars: &'a [Bar],
    /// `closes[i]` = exclusive end of `bars[i]` = its earliest `available_at`.
    pub closes: Vec<Ts>,
    pub atr: Vec<Option<f64>>,
}

impl<'a> TfSeries<'a> {
    fn load(
        tf: Tf,
        bars: &'a [Bar],
        symbol: Symbol,
        decision_at: Ts,
        atr_period: u32,
    ) -> Result<TfSeries<'a>, ProducerError> {
        let mut closes: Vec<Ts> = Vec::with_capacity(bars.len());
        for (index, bar) in bars.iter().enumerate() {
            let refuse = |rule: &'static str| ProducerError::Series { tf, index, rule };
            if bar.tf != tf {
                return Err(refuse("bar timeframe differs from its series"));
            }
            if bar.series_id.symbol != symbol {
                return Err(refuse("bar symbol differs from the input symbol"));
            }
            if !bar.finalized {
                return Err(refuse("not finalized (a provisional bar is lookahead)"));
            }
            if closes.last().is_some_and(|close| *close != bar.open_time) {
                return Err(refuse(
                    "does not open at the previous close (hole or disorder)",
                ));
            }
            let close = bar.close_time()?;
            if close > decision_at {
                return Err(refuse("closes after decision_at (lookahead, T02)"));
            }
            closes.push(close);
        }
        let atr = compute_wilder_atr_series(bars, atr_period)?;
        Ok(TfSeries {
            tf,
            bars,
            closes,
            atr,
        })
    }

    /// Number of bars closed at or before `at`.
    pub fn closed_count(&self, at: Ts) -> usize {
        self.closes.partition_point(|close| *close <= at)
    }

    /// ATR of the last bar closed at or before `at`.
    pub fn atr_at(&self, at: Ts) -> Option<f64> {
        self.closed_count(at)
            .checked_sub(1)
            .and_then(|index| self.atr.get(index).copied().flatten())
    }
}

/// The five map series of one input.
pub(crate) struct SeriesSet<'a> {
    mo1: TfSeries<'a>,
    w1: TfSeries<'a>,
    d1: TfSeries<'a>,
    h4: TfSeries<'a>,
    h1: TfSeries<'a>,
}

impl<'a> SeriesSet<'a> {
    pub fn load(
        input: &ProducerInput<'a>,
        atr_period: u32,
    ) -> Result<SeriesSet<'a>, ProducerError> {
        let load = |tf: Tf, bars: &'a [Bar]| {
            TfSeries::load(tf, bars, input.symbol, input.decision_at, atr_period)
        };
        Ok(SeriesSet {
            mo1: load(Tf::MO1, input.bars.mo1)?,
            w1: load(Tf::W1, input.bars.w1)?,
            d1: load(Tf::D1, input.bars.d1)?,
            h4: load(Tf::H4, input.bars.h4)?,
            h1: load(Tf::H1, input.bars.h1)?,
        })
    }

    pub fn get(&self, tf: Tf) -> Result<&TfSeries<'a>, ProducerError> {
        match tf {
            Tf::MO1 => Ok(&self.mo1),
            Tf::W1 => Ok(&self.w1),
            Tf::D1 => Ok(&self.d1),
            Tf::H4 => Ok(&self.h4),
            Tf::H1 => Ok(&self.h1),
            Tf::M1 | Tf::M5 | Tf::M15 => Err(ProducerError::NotMapTf { tf }),
        }
    }
}
