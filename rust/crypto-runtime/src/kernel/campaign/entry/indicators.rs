//! D-72 (engine v62) indicator readings of the entry score (`crypto_scenario::score::
//! IndicatorReadings`), resolved from the lane's closed bars at the decision `at` and handed to the
//! score as plain numbers.
//!
//! **PIT (S0).** Every bar read is closed by `at` (`BarBook::read_closed`, the trigger series'
//! `available_at`); the quarter-hour minute is the kline row of the first minute after the latest
//! quarter-hour mark that closed by `at`, admitted by `at` (seed rows `admitted_at ≤ at`, the
//! native tail's rows `admitted_cut ≤ at`, as the D-65 CVD reader).
//!
//! **Sources** (`crypto_map::studies`, `compute_warmed_ema`):
//! - `donchian_4h`: the last closed 4H bar against the 20 closed 4H bars before it;
//! - `qh_imbalance`: `(2·taker_buy_quote − quote_volume) / quote_volume` of that minute;
//! - `vwap_side`: the last closed 1m close against the 15m-bar session VWAP of the UTC day (no 15m
//!   bars in the book = `None`, as the D-70 overlay line);
//! - `ema_stack` · `rsi` · `supertrend`: the card sTF's closed bars (EMA20/50 warm-up ×3, Wilder
//!   RSI14 warm-up ×3, Supertrend (10, 3) over the last 100 bars);
//! - `compression_rank`: Bollinger (20, 2) bandwidth of the closed 1H closes, ranked among the 120
//!   before it.
use crypto_domain::num::convert::stat_to_e8;
use crypto_domain::num::{Dur, E8, Rate, Rounding, Ts};
use crypto_domain::time::Tf;
use crypto_map::liquidation::LiqMinute;
use crypto_map::studies::{
    compute_bandwidth_rank, compute_prior_channel, compute_supertrend, compute_vwap,
    compute_wilder_rsi,
};
use crypto_map::trend::indicators::compute_warmed_ema;
use crypto_scenario::score::IndicatorReadings;

use crate::kernel::campaign::StepCampaign;
use crate::kernel::symbol::SymbolLane;

/// Donchian lookback in 4H bars (Turtle 20; Gerritsen et al. 2020 range breakout).
const DONCHIAN_BARS: usize = 20;
/// EMA periods and warm-up of the stack (STATE-01 ① EMA20/50, `compute_warmed_ema` ×3).
const EMA_FAST: u32 = 20;
const EMA_SLOW: u32 = 50;
const WARMUP: u32 = 3;
/// Wilder RSI period (Wilder 1978).
const RSI_PERIOD: u32 = 14;
/// Supertrend ATR period, multiplier and fixed window (`# unverified initial` window).
const SUPERTREND_ATR: u32 = 10;
const SUPERTREND_MULT: f64 = 3.0;
const SUPERTREND_WINDOW: usize = 100;
/// Bollinger period and the bandwidth rank lookback (`# unverified initial` lookback, 5 days of 1H).
const BB_PERIOD: usize = 20;
const BB_LOOKBACK: usize = 120;
/// History read for the sTF and 1H studies: enough for EMA50 × 3 and the rank window.
const STUDY_DAYS: i64 = 40;

const DAY_US: i64 = 86_400_000_000;

fn sign_of(value: f64) -> i8 {
    if value > 0.0 {
        1
    } else if value < 0.0 {
        -1
    } else {
        0
    }
}

/// The 4H close against its prior channel (module docs).
fn read_donchian(lane: &SymbolLane<'_>, at: Ts) -> Option<i8> {
    let from = Ts(at.0 - 30 * DAY_US);
    let bars = lane.bar_book().read_closed(Tf::H4, from, at)?;
    let (low, high) = compute_prior_channel(bars, DONCHIAN_BARS)?;
    let close = bars.last()?.close;
    Some(if close >= high {
        1
    } else if close <= low {
        -1
    } else {
        0
    })
}

/// The kline row of the first minute after the latest quarter-hour mark closed by `at`.
fn read_qh_imbalance(lane: &SymbolLane<'_>, at: Ts) -> Option<Rate> {
    let mark = Tf::M15.bar_open(Ts(at.0 - Dur::MINUTE.0)).ok()?;
    let next = Ts(mark.0 + Dur::MINUTE.0);
    let seed: &[LiqMinute] = lane
        .context()
        .liquidation
        .as_ref()
        .map_or(&[], |series| series.inputs.minutes.as_slice());
    let index = seed.partition_point(|minute| minute.open_time < mark);
    let row = seed
        .get(index)
        .filter(|minute| minute.open_time == mark && minute.admitted_at <= at)
        .copied()
        .or_else(|| {
            lane.read_live_liquidation()
                .read_minutes(mark, next, at)
                .into_iter()
                .find(|minute| minute.open_time == mark)
        })?;
    let (quote, taker) = (row.quote_volume.0, row.taker_buy_quote.0);
    if quote <= 0 {
        return None;
    }
    let ratio = taker
        .checked_mul(2)?
        .checked_sub(quote)?
        .checked_mul(i128::from(E8))?
        / quote;
    i64::try_from(ratio).ok().map(Rate)
}

/// The last closed 1m close against the session VWAP (module docs).
fn read_vwap_side(lane: &SymbolLane<'_>, at: Ts) -> Option<i8> {
    let book = lane.bar_book();
    if !book.is_tracking_m15() {
        return None;
    }
    let day = Ts(at.0.div_euclid(DAY_US) * DAY_US);
    let m15 = book.read_closed(Tf::M15, day, at)?;
    let vwap = compute_vwap(m15, day)?;
    let close = lane
        .feed
        .m1
        .bars
        .iter()
        .rev()
        .find(|bar| bar.available_at <= at)?
        .bar
        .close
        .to_f64();
    Some(sign_of(close - vwap.vwap))
}

/// EMA stack, RSI and Supertrend of the sTF closes (module docs).
fn read_stf_studies(
    lane: &SymbolLane<'_>,
    stf: Tf,
    at: Ts,
) -> (Option<i8>, Option<Rate>, Option<i8>) {
    let from = Ts(at.0 - STUDY_DAYS * DAY_US);
    let Some(bars) = lane.bar_book().read_closed(stf, from, at) else {
        return (None, None, None);
    };
    let closes: Vec<f64> = bars.iter().map(|bar| bar.close.to_f64()).collect();
    let stack = match (
        compute_warmed_ema(&closes, EMA_FAST, WARMUP),
        compute_warmed_ema(&closes, EMA_SLOW, WARMUP),
        closes.last(),
    ) {
        (Some(fast), Some(slow), Some(&close)) => Some(if fast > slow && close > fast {
            1
        } else if fast < slow && close < fast {
            -1
        } else {
            0
        }),
        _ => None,
    };
    let rsi = compute_wilder_rsi(&closes, RSI_PERIOD, WARMUP)
        .and_then(|value| stat_to_e8(value, Rounding::Floor).ok().map(Rate));
    let supertrend = compute_supertrend(bars, SUPERTREND_ATR, SUPERTREND_MULT, SUPERTREND_WINDOW)
        .map(|reading| if reading.up { 1 } else { -1 });
    (stack, rsi, supertrend)
}

/// Bollinger bandwidth rank of the 1H closes (module docs).
fn read_compression(lane: &SymbolLane<'_>, at: Ts) -> Option<Rate> {
    let from = Ts(at.0 - STUDY_DAYS * DAY_US);
    let bars = lane.bar_book().read_closed(Tf::H1, from, at)?;
    let closes: Vec<f64> = bars.iter().map(|bar| bar.close.to_f64()).collect();
    let reading = compute_bandwidth_rank(&closes, BB_PERIOD, BB_LOOKBACK)?;
    stat_to_e8(reading.rank, Rounding::Floor).ok().map(Rate)
}

/// [`IndicatorReadings`] of `lane` for a card of `stf` at `at` (module docs).
pub(crate) fn read_indicator_readings(lane: &SymbolLane<'_>, stf: Tf, at: Ts) -> IndicatorReadings {
    let (ema_stack, rsi, supertrend) = read_stf_studies(lane, stf, at);
    IndicatorReadings {
        donchian_4h: read_donchian(lane, at),
        qh_imbalance: read_qh_imbalance(lane, at),
        vwap_side: read_vwap_side(lane, at),
        ema_stack,
        compression_rank: read_compression(lane, at),
        rsi,
        supertrend,
    }
}

impl StepCampaign<'_> {
    /// The step's [`IndicatorReadings`] of `lane` for a card of `stf`, resolved once per
    /// (symbol, sTF) and step; all `None` with the indicator features off
    /// (`entry.score_indicators`).
    pub(super) fn read_step_indicators(
        &mut self,
        lane: &SymbolLane<'_>,
        stf: Tf,
    ) -> IndicatorReadings {
        let policy = &self.config.policies.entry.score;
        if !policy.enabled || !policy.indicators {
            return IndicatorReadings::default();
        }
        let at = self.at;
        *self
            .indicators
            .entry((lane.symbol(), stf))
            .or_insert_with(|| read_indicator_readings(lane, stf, at))
    }
}
