//! Validated producer input (STRATEGY §3 OBS-02 봉 SSOT): per map timeframe, the finalized bars of
//! the input symbol in time order, each closed by `decision_at`, with close times and the
//! `map.atr` Wilder series ([`compute_wilder_atr_series`]) aligned 1:1.
//!
//! A hole between two bars is a GAPPED or missing interval (the caller passes FINALIZED bars
//! only): it is never bridged or filled (OBS-02 "1m 갭을 상위 TF 봉으로 몰래 메우지 않는다"), and only the
//! outputs whose window contains it are dropped (the producers' gap rules, `super` module docs).
//! Bars out of order or overlapping are refused, and a bar closing after `decision_at` is
//! lookahead (T02).
use crypto_domain::bar::Bar;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use std::borrow::Cow;

use super::{ProducerError, ProducerInput};
use crate::atr::{MapTfAtrs, compute_wilder_atr_series};

/// One validated series.
pub(crate) struct TfSeries<'a> {
    pub tf: Tf,
    pub bars: &'a [Bar],
    /// `closes[i]` = exclusive end of `bars[i]` = its earliest `available_at`.
    pub closes: Cow<'a, [Ts]>,
    pub atr: Cow<'a, [Option<f64>]>,
    /// Decision time of the input (every bar closed by it).
    pub decision_at: Ts,
    /// First bar index of every run of contiguous bars (0 and each bar that follows a hole).
    pub(super) run_starts: Cow<'a, [usize]>,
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
        let mut run_starts = Vec::new();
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
            match closes.last() {
                Some(close) if bar.open_time < *close => {
                    return Err(refuse(
                        "opens before the previous close (disorder or overlap)",
                    ));
                }
                Some(close) if bar.open_time == *close => {}
                _ => run_starts.push(index),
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
            closes: Cow::Owned(closes),
            atr: Cow::Owned(atr),
            decision_at,
            run_starts: Cow::Owned(run_starts),
        })
    }

    /// A series of `tf` without bars (a timeframe the input does not supply: 15m on a stream built
    /// without a 15m sTF, `super` module decision 7).
    pub(super) fn empty(tf: Tf, decision_at: Ts) -> TfSeries<'a> {
        TfSeries {
            tf,
            bars: &[],
            closes: Cow::Owned(Vec::new()),
            atr: Cow::Owned(Vec::new()),
            decision_at,
            run_starts: Cow::Owned(Vec::new()),
        }
    }

    /// Number of bars closed at or before `at`.
    pub fn closed_count(&self, at: Ts) -> usize {
        self.closes.partition_point(|close| *close <= at)
    }

    /// ATR of the interval in force at `at` (the last one closed by `at`): `None` when that
    /// interval is GAPPED or missing, or its ATR window holds a hole (a member scaled on it has no
    /// width, the producers count it unscaled).
    pub fn atr_at(&self, at: Ts) -> Result<Option<f64>, ProducerError> {
        let Some(index) = self.closed_count(at).checked_sub(1) else {
            return Ok(None);
        };
        if self.tf.bar_close(self.closes[index])? <= at {
            return Ok(None);
        }
        Ok(self.atr[index])
    }

    /// Scale of an existing zone at `at`: the latest usable ATR of a bar closed by `at`. A hole
    /// removes new members and outputs, never an existing zone, so the scale of the last bar with a
    /// usable ATR stays in force across it (on contiguous bars this is the ATR of the last bar).
    pub fn scale_at(&self, at: Ts) -> Option<f64> {
        self.atr[..self.closed_count(at)]
            .iter()
            .rev()
            .find_map(|atr| *atr)
    }

    /// Close of the interval that opens at `close` when it has closed by `decision_at`, present,
    /// GAPPED or missing alike: the instant a value computed on the bar closing at `close` is
    /// superseded ("직전 기간", the next window). `None` while that interval is still open.
    pub fn successor_close(&self, close: Ts) -> Result<Option<Ts>, ProducerError> {
        let next = self.tf.bar_close(close)?;
        Ok((next <= self.decision_at).then_some(next))
    }

    /// Bar `index` opens after a hole (a GAPPED or missing interval right before it).
    pub fn follows_gap(&self, index: usize) -> bool {
        index > 0 && self.run_starts.binary_search(&index).is_ok()
    }

    /// `bars[first..=last]` holds no hole.
    pub fn is_contiguous(&self, first: usize, last: usize) -> bool {
        let run = self.run_starts.partition_point(|start| *start <= last);
        run.checked_sub(1)
            .and_then(|run| self.run_starts.get(run))
            .is_some_and(|start| *start <= first)
    }

    /// Index ranges of the runs of contiguous bars, in time order.
    pub fn runs(&self) -> impl Iterator<Item = std::ops::Range<usize>> + '_ {
        let ends = self
            .run_starts
            .iter()
            .skip(1)
            .copied()
            .chain(std::iter::once(self.bars.len()));
        self.run_starts.iter().copied().zip(ends).map(|(s, e)| s..e)
    }

    /// First missing interval after bar `index`, closed by `decision_at`: the close of that
    /// interval, or `None` when the bars run on without a hole through `decision_at`.
    pub fn first_hole_after(&self, index: usize) -> Result<Option<Ts>, ProducerError> {
        let run = self.run_starts.partition_point(|start| *start <= index);
        let run_end = self
            .run_starts
            .get(run)
            .map_or(self.bars.len(), |next| *next);
        match run_end
            .checked_sub(1)
            .and_then(|last| self.closes.get(last))
        {
            Some(close) => self.successor_close(*close),
            None => Ok(None),
        }
    }
}

/// The map series of one input: the five map timeframes and 15m (empty without a 15m sTF).
pub(crate) struct SeriesSet<'a> {
    mo1: TfSeries<'a>,
    w1: TfSeries<'a>,
    d1: TfSeries<'a>,
    h4: TfSeries<'a>,
    h1: TfSeries<'a>,
    m15: TfSeries<'a>,
}

impl<'a> SeriesSet<'a> {
    /// The five map series and the stream's 15m series; an empty 15m series when the stream owns
    /// none (no 15m sTF, `super` module decision 7).
    pub(super) fn from_series(
        [mo1, w1, d1, h4, h1]: [TfSeries<'a>; 5],
        m15: Option<TfSeries<'a>>,
    ) -> Self {
        let m15 = m15.unwrap_or_else(|| TfSeries::empty(Tf::M15, h1.decision_at));
        Self {
            mo1,
            w1,
            d1,
            h4,
            h1,
            m15,
        }
    }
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
            m15: load(Tf::M15, input.bars.m15)?,
        })
    }

    /// [`TfSeries::scale_at`] of every map timeframe at `at` (the ATR the D-48 views read).
    pub fn read_atrs(&self, at: Ts) -> MapTfAtrs {
        MapTfAtrs {
            mo1: self.mo1.scale_at(at),
            w1: self.w1.scale_at(at),
            d1: self.d1.scale_at(at),
            h4: self.h4.scale_at(at),
            h1: self.h1.scale_at(at),
            m15: self.m15.scale_at(at),
        }
    }

    pub fn get(&self, tf: Tf) -> Result<&TfSeries<'a>, ProducerError> {
        match tf {
            Tf::MO1 => Ok(&self.mo1),
            Tf::W1 => Ok(&self.w1),
            Tf::D1 => Ok(&self.d1),
            Tf::H4 => Ok(&self.h4),
            Tf::H1 => Ok(&self.h1),
            Tf::M15 => Ok(&self.m15),
            Tf::M1 | Tf::M5 => Err(ProducerError::NotMapTf { tf }),
        }
    }
}
