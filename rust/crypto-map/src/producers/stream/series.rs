//! Owned bounded bars and append-only indices. Views borrow metadata; no historical ATR rebuild.
//!
//! 15m (STRATEGY D-50): a set built with [`OwnedSeriesSet::create_with_m15`] also owns an
//! append-only 15m series (the resident's 15m lane, its 15m pivots). A set built with
//! [`OwnedSeriesSet::new`] owns none and refuses 15m bars as before (`NotMapTf`). The 15m series is
//! bounded exactly like the other timeframes: by the caller's `max_bars_per_tf` (a full series
//! refuses and requires a rebase), never trimmed — pivot, reaction and held cursors are absolute
//! indices into it, and restore re-derives every ATR from its first bar.
use std::borrow::Cow;

use crypto_domain::bar::Bar;
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;

use crate::atr::WilderState;
use crate::producers::ProducerError;
use crate::producers::series::{SeriesSet, TfSeries};

pub(super) mod snapshot;

pub(super) const TFS: [Tf; 5] = [Tf::MO1, Tf::W1, Tf::D1, Tf::H4, Tf::H1];

pub(super) struct OwnedSeries {
    tf: Tf,
    bars: Vec<Bar>,
    closes: Vec<Ts>,
    atr: Vec<Option<f64>>,
    runs: Vec<usize>,
    wilder: WilderState,
}

impl OwnedSeries {
    fn new(tf: Tf, period: u32) -> Result<Self, ProducerError> {
        Ok(Self {
            tf,
            bars: Vec::new(),
            closes: Vec::new(),
            atr: Vec::new(),
            runs: Vec::new(),
            wilder: WilderState::new(period)?,
        })
    }

    fn append(
        &mut self,
        bar: &Bar,
        symbol: Symbol,
        at: Ts,
        after: Option<Ts>,
        cap: usize,
    ) -> Result<(), ProducerError> {
        let index = self.bars.len();
        let refuse = |rule| ProducerError::Series {
            tf: self.tf,
            index,
            rule,
        };
        if index >= cap {
            return Err(refuse("stream bar capacity reached; rebase required"));
        }
        if bar.tf != self.tf || bar.series_id.symbol != symbol || !bar.finalized {
            return Err(refuse(
                "stream requires finalized bars of its symbol/timeframe",
            ));
        }
        let close = bar.close_time()?;
        if close > at {
            return Err(refuse("closes after decision_at (lookahead, T02)"));
        }
        if after.is_some_and(|last| close <= last) {
            return Err(refuse(
                "stream correction/late history requires explicit reconstruction",
            ));
        }
        if let Some(previous) = self.bars.last() {
            if bar.series_id != previous.series_id {
                return Err(refuse("stream series identity changed"));
            }
            if bar.open_time < previous.close_time()? {
                return Err(refuse("opens before previous close (disorder or revision)"));
            }
        }
        let value = match self.bars.last() {
            Some(previous) => self.wilder.advance(previous, bar)?,
            None => None,
        };
        if self.closes.last().is_none_or(|last| *last != bar.open_time) {
            self.runs.push(index);
        }
        self.closes.push(close);
        self.atr.push(value);
        self.bars.push(bar.clone());
        Ok(())
    }

    fn view(&self, at: Ts) -> TfSeries<'_> {
        TfSeries {
            tf: self.tf,
            bars: &self.bars,
            closes: Cow::Borrowed(&self.closes),
            atr: Cow::Borrowed(&self.atr),
            decision_at: at,
            run_starts: Cow::Borrowed(&self.runs),
        }
    }
}

/// The five map series and, for a 15m sTF only, the 15m series (module docs).
pub(super) struct OwnedSeriesSet([OwnedSeries; 5], Option<OwnedSeries>);

impl OwnedSeriesSet {
    pub(super) fn release(&mut self) {
        for series in self.0.iter_mut().chain(self.1.as_mut()) {
            series.bars = Vec::new();
            series.closes = Vec::new();
            series.atr = Vec::new();
            series.runs = Vec::new();
        }
    }

    pub(super) fn new(period: u32) -> Result<Self, ProducerError> {
        Ok(Self(
            [
                OwnedSeries::new(Tf::MO1, period)?,
                OwnedSeries::new(Tf::W1, period)?,
                OwnedSeries::new(Tf::D1, period)?,
                OwnedSeries::new(Tf::H4, period)?,
                OwnedSeries::new(Tf::H1, period)?,
            ],
            None,
        ))
    }

    /// The five map series and an empty 15m series (module docs).
    pub(super) fn create_with_m15(period: u32) -> Result<Self, ProducerError> {
        let mut set = Self::new(period)?;
        set.1 = Some(OwnedSeries::new(Tf::M15, period)?);
        Ok(set)
    }

    /// The set owns a 15m series (built with [`OwnedSeriesSet::create_with_m15`]).
    pub(super) fn is_tracking_m15(&self) -> bool {
        self.1.is_some()
    }

    pub(super) fn append(
        &mut self,
        bars: &[Bar],
        symbol: Symbol,
        at: Ts,
        after: Option<Ts>,
        cap: usize,
    ) -> Result<(), ProducerError> {
        for bar in bars {
            let series = match TFS.iter().position(|tf| *tf == bar.tf) {
                Some(slot) => &mut self.0[slot],
                // 15m only on a set that owns it (module docs).
                None => self
                    .1
                    .as_mut()
                    .filter(|m15| m15.tf == bar.tf)
                    .ok_or(ProducerError::NotMapTf { tf: bar.tf })?,
            };
            series.append(bar, symbol, at, after, cap)?;
        }
        Ok(())
    }

    pub(super) fn view(&self, at: Ts) -> SeriesSet<'_> {
        SeriesSet::from_series(
            std::array::from_fn(|i| self.0[i].view(at)),
            self.1.as_ref().map(|m15| m15.view(at)),
        )
    }

    pub(super) fn len(&self) -> usize {
        self.0
            .iter()
            .chain(self.1.as_ref())
            .map(|s| s.bars.len())
            .sum()
    }
}
