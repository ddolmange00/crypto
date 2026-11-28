//! 1m → higher-TF bars and the indicators the breakout rule reads, updated one bar at a time.
//!
//! Every formula is the research one (`scripts/research/scenario_lab.py` `bars` · `atr_of` ·
//! `minute_context` · `btc_trend_states` T1, `edge_scan.ema`) in the same operation order, so a
//! replay on the same 1m rows gives bit-identical values. Bars group 1m rows by
//! `open_time // tf * tf` (a bucket with no rows has no bar); a bar is available from its close
//! `bucket + tf` on.

use std::collections::VecDeque;

use serde::{Deserialize, Serialize};

pub const MIN_US: i64 = 60_000_000;
pub const H4_US: i64 = 240 * MIN_US;
pub const D1_US: i64 = 1_440 * MIN_US;
/// BTC 4H states kept for late reads (≈ 33 days).
const STATE_KEEP: usize = 200;

/// A stored f64 that serializes as its IEEE-754 bits in an i64 (the checkpoint's canonical JSON
/// admits no float, ARCHITECTURE §5-6); restores bit-identical, NaN and ±∞ included.
#[derive(Debug, Clone, Copy, PartialEq, PartialOrd, Default)]
pub struct Fx(pub f64);

impl Fx {
    pub fn to_i64_bits(self) -> i64 {
        i64::from_ne_bytes(self.0.to_bits().to_ne_bytes())
    }

    pub fn from_i64_bits(bits: i64) -> Fx {
        Fx(f64::from_bits(u64::from_ne_bytes(bits.to_ne_bytes())))
    }
}

impl Serialize for Fx {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        s.serialize_i64(self.to_i64_bits())
    }
}

impl<'de> Deserialize<'de> for Fx {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Fx, D::Error> {
        Ok(Fx::from_i64_bits(i64::deserialize(d)?))
    }
}

/// One closed 1m bar (`t` = open time, µs).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Bar1m {
    pub t: i64,
    pub o: f64,
    pub h: f64,
    pub l: f64,
    pub c: f64,
}

/// One closed higher-TF bar (`ct` = close time, µs).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct ClosedBar {
    pub ct: i64,
    pub h: f64,
    pub l: f64,
    pub c: f64,
}

/// Groups 1m bars into `tf_us` buckets.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Aggregator {
    pub tf_us: i64,
    /// `(bucket, h, l, c)` of the bucket being filled.
    open: Option<(i64, Fx, Fx, Fx)>,
}

impl Aggregator {
    pub fn new(tf_us: i64) -> Aggregator {
        Aggregator { tf_us, open: None }
    }

    fn bucket(&self, t: i64) -> i64 {
        t.div_euclid(self.tf_us) * self.tf_us
    }

    /// The bar left open by a gap: closed when a minute of a later bucket arrives (call before
    /// [`Aggregator::push`] of that minute).
    pub fn close_before(&mut self, t: i64) -> Option<ClosedBar> {
        let bucket = self.bucket(t);
        match self.open {
            Some((b, h, l, c)) if b < bucket => {
                self.open = None;
                Some(ClosedBar { ct: b + self.tf_us, h: h.0, l: l.0, c: c.0 })
            }
            _ => None,
        }
    }

    /// Adds the minute; returns the bar when this minute is its bucket's last one.
    pub fn push(&mut self, m: &Bar1m) -> Option<ClosedBar> {
        let bucket = self.bucket(m.t);
        let (b, h, l, c) = match self.open {
            Some((b, h, l, _)) if b == bucket => (b, h.0.max(m.h), l.0.min(m.l), m.c),
            _ => (bucket, m.h, m.l, m.c),
        };
        if m.t + MIN_US == b + self.tf_us {
            self.open = None;
            return Some(ClosedBar { ct: b + self.tf_us, h, l, c });
        }
        self.open = Some((b, Fx(h), Fx(l), Fx(c)));
        None
    }
}

/// `edge_scan.ema`: seeded with the first value, `out = prev + a·(x − prev)`.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Ema {
    pub n: u32,
    pub value: Option<Fx>,
}

impl Ema {
    pub fn new(n: u32) -> Ema {
        Ema { n, value: None }
    }

    pub fn update(&mut self, x: f64) -> f64 {
        let a = 2.0 / (f64::from(self.n) + 1.0);
        let v = match self.value {
            None => x,
            Some(Fx(p)) => p + a * (x - p),
        };
        self.value = Some(Fx(v));
        v
    }
}

/// Wilder ATR (`atr_of`): TR with the previous close (the first bar uses its own close),
/// seeded with the first TR, `a = a + (tr − a)/n`.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct WilderAtr {
    pub n: u32,
    prev_close: Option<Fx>,
    pub value: Option<Fx>,
}

impl WilderAtr {
    pub fn new(n: u32) -> WilderAtr {
        WilderAtr { n, prev_close: None, value: None }
    }

    pub fn update(&mut self, b: &ClosedBar) -> f64 {
        let pc = self.prev_close.map_or(b.c, |x| x.0);
        let tr = (b.h - b.l).max((b.h - pc).abs().max((b.l - pc).abs()));
        let v = match self.value {
            None => tr,
            Some(Fx(a)) => a + (tr - a) / f64::from(self.n),
        };
        self.prev_close = Some(Fx(b.c));
        self.value = Some(Fx(v));
        v
    }
}

/// Confirmed swing low with `k` bars each side (`minute_context`): bar `i` is a swing low when
/// `l[i] == min(l[i−k..=i+k])` and `l[i] < min(l[i−k..i])`; it becomes known at the close of bar
/// `i + k`. Only bars with `i ≥ k` count (the research loop starts at `k`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SwingLow {
    pub k: usize,
    lows: VecDeque<Fx>,
    /// Bars seen so far.
    seen: u64,
    /// The latest confirmed swing low (`−∞` before the first, as the research array).
    pub last: Fx,
}

impl SwingLow {
    pub fn new(k: usize) -> SwingLow {
        SwingLow { k, lows: VecDeque::new(), seen: 0, last: Fx(f64::NEG_INFINITY) }
    }

    /// Feeds one closed bar; returns the swing it confirms, if any.
    pub fn update(&mut self, b: &ClosedBar) -> Option<f64> {
        self.lows.push_back(Fx(b.l));
        self.seen += 1;
        let w = 2 * self.k + 1;
        if self.lows.len() > w {
            self.lows.pop_front();
        }
        // candidate index i = seen − 1 − k must satisfy i ≥ k
        if self.lows.len() < w || self.seen < (2 * self.k + 1) as u64 {
            return None;
        }
        let li = self.lows[self.k].0;
        let all_ge = self.lows.iter().all(|x| li <= x.0);
        let left_gt = self.lows.iter().take(self.k).all(|x| li < x.0);
        if all_ge && left_gt {
            self.last = Fx(li);
            return Some(li);
        }
        None
    }
}

/// Rolling `n`-bar high / low including the current bar.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RollingBox {
    pub n: usize,
    hl: VecDeque<(Fx, Fx)>,
}

impl RollingBox {
    pub fn new(n: usize) -> RollingBox {
        RollingBox { n, hl: VecDeque::new() }
    }

    pub fn update(&mut self, b: &ClosedBar) {
        self.hl.push_back((Fx(b.h), Fx(b.l)));
        if self.hl.len() > self.n {
            self.hl.pop_front();
        }
    }

    /// `(high, low)` once `n` bars are in.
    pub fn read(&self) -> Option<(f64, f64)> {
        if self.hl.len() < self.n {
            return None;
        }
        let h = self.hl.iter().map(|x| x.0.0).fold(f64::NEG_INFINITY, f64::max);
        let l = self.hl.iter().map(|x| x.1.0).fold(f64::INFINITY, f64::min);
        Some((h, l))
    }
}

/// BTC trend T1 (`btc_trend_states` T1): at each 4H close, `up4 = EMA20 > EMA50 ∧ EMA20 >
/// EMA20[5 bars ago]`, `d_up = daily close > daily EMA50` of the last daily bar closed by then;
/// state = +1 when both, −1 when neither, 0 otherwise.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BtcT1 {
    agg4: Aggregator,
    agg1d: Aggregator,
    e20: Ema,
    e50: Ema,
    e20_hist: VecDeque<Fx>,
    d50: Ema,
    /// `(daily close, daily EMA50)` of the last closed daily bar.
    daily: Option<(Fx, Fx)>,
    /// `(ct, state)` of the recent closed 4H bars, oldest first (a symbol whose 4H bar closes
    /// late after a gap still reads the state at its own close).
    pub states: VecDeque<(i64, i8)>,
    /// Minutes before these instants are not aggregated (a kernel lane primed from closed bars
    /// starts its own 1m aggregation at the next bucket boundary).
    pub skip_h4_until: i64,
    pub skip_d1_until: i64,
}

impl Default for BtcT1 {
    fn default() -> Self {
        BtcT1 {
            agg4: Aggregator::new(H4_US),
            agg1d: Aggregator::new(D1_US),
            e20: Ema::new(20),
            e50: Ema::new(50),
            e20_hist: VecDeque::new(),
            d50: Ema::new(50),
            daily: None,
            states: VecDeque::new(),
            skip_h4_until: i64::MIN,
            skip_d1_until: i64::MIN,
        }
    }
}

impl BtcT1 {
    fn on_daily(&mut self, b: &ClosedBar) {
        let e = self.d50.update(b.c);
        self.daily = Some((Fx(b.c), Fx(e)));
    }

    fn on_4h(&mut self, b: &ClosedBar) {
        let e20 = self.e20.update(b.c);
        let e50 = self.e50.update(b.c);
        // e20[5 bars ago]: NaN for the first 5 bars → comparison false
        let rising = self.e20_hist.len() == 5 && self.e20_hist.front().is_some_and(|p| e20 > p.0);
        self.e20_hist.push_back(Fx(e20));
        if self.e20_hist.len() > 5 {
            self.e20_hist.pop_front();
        }
        let up4 = e20 > e50 && rising;
        let d_up = self.daily.is_some_and(|(c, e)| c.0 > e.0);
        let s = if up4 && d_up {
            1
        } else if !up4 && !d_up {
            -1
        } else {
            0
        };
        self.states.push_back((b.ct, s));
        if self.states.len() > STATE_KEEP {
            self.states.pop_front();
        }
    }

    /// Feeds one BTC 1m bar (daily bars close before the 4H bar of the same instant).
    pub fn push(&mut self, m: &Bar1m) {
        let (d1, h4) = (m.t >= self.skip_d1_until, m.t >= self.skip_h4_until);
        if d1 && let Some(d) = self.agg1d.close_before(m.t) {
            self.on_daily(&d);
        }
        if h4 && let Some(b) = self.agg4.close_before(m.t) {
            self.on_4h(&b);
        }
        if d1 && let Some(d) = self.agg1d.push(m) {
            self.on_daily(&d);
        }
        if h4 && let Some(b) = self.agg4.push(m) {
            self.on_4h(&b);
        }
    }

    /// A closed daily bar from history (priming; call in close order, daily before the 4H bar
    /// closing at the same instant).
    pub fn prime_d1(&mut self, b: &ClosedBar) {
        self.on_daily(b);
    }

    /// A closed 4H bar from history (priming).
    pub fn prime_h4(&mut self, b: &ClosedBar) {
        self.on_4h(b);
    }

    /// State of the last BTC 4H bar closed at or before `ct` (0 when none).
    pub fn at(&self, ct: i64) -> i8 {
        self.states.iter().rev().find(|(c, _)| *c <= ct).map_or(0, |(_, s)| *s)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fx_round_trips_bits_including_nan_and_infinity() {
        for v in [0.1_f64, -0.0, f64::NAN, f64::NEG_INFINITY, f64::INFINITY, 1.234_567_890_123_456_7e-300] {
            let back = Fx::from_i64_bits(Fx(v).to_i64_bits());
            assert_eq!(back.0.to_bits(), v.to_bits(), "{v}");
        }
    }
}
