//! D-65 (engine v61) external readings of the entry score (`crypto_scenario::score::
//! ExternalReadings`), resolved from the lane's context rows at the decision `at` and handed to
//! the score as plain numbers (the scenario crate sees no runtime type).
//!
//! **PIT (S0).** No row is read by its event time alone:
//! - funding, positioning and aggTrades minutes go through the views the book step reads
//!   (`FundingView::latest`, `PositioningView::points`, `TradeView::points`): seed rows with
//!   `admitted_at ≤ at`, native rows with `admitted_cut ≤ at`;
//! - OI snapshots and kline minutes are the seed's liquidation inputs with `admitted_at ≤ at`
//!   (binary search on the ascending vectors, then a scan bounded by the tolerance / window) plus
//!   the native tail's rows with `admitted_cut ≤ at` (`LiquidationTail::read_oi_point` /
//!   `read_minutes`);
//! - price changes read the lane's closed 15m bars, `available_at` (= close) `≤ at`.
//!
//! **Staleness** (`ExternalAgePolicy`, `# unverified initial`): funding ≤ 2 of its intervals old,
//! positioning ≤ 2 h, each OI / price end within 15 min of its target, CVD minutes covering
//! ≥ 90 % of the hour. A reading that fails its rule is `None` (the feature reads 0).
//!
//! **CVD source** (D-65 ③): the kline taker volume of the 60 1m rows of the last four closed 15m
//! bars, `(2·Σtaker_buy_quote − Σquote_volume) / Σquote_volume`; below the coverage floor the
//! aggTrades minutes of the same hour, `(Σbuy − Σsell) / (Σbuy + Σsell)` (base volume, the same
//! ratio); below it again `None`.
//!
//! **Live tails** (measured from the owners' retention, 2026-10-13): funding / positioning /
//! aggTrades tails keep the 2-day warm-up, enough for every window here; the native liquidation
//! tail keeps the map's last interval (≈ 7 min behind its cursor) for the map and, since v61
//! review #9a, OI snapshots for 4 h 15 min and kline minutes for 75 min beside it for these
//! readers (`ContextPolicy::score_oi_window` · `score_minute_window`).
//!
//! **DVOL** (D-64 HighVol arm, BTC / ETH): the run's options artifact rows
//! (`OptionsContext::read_dvol_series`). The Deribit DVOL candle (resolution 3600 s) is stamped at
//! its open and its loader stamps `available_at` at its close (v61 review #9b); a row is read here
//! only once its bar has closed (`at_us + DvolPolicy::bar ≤ decision`) and `available_at ≤
//! decision`. The artifact is loaded once per run (no live refresh path exists), so a resident
//! older than `DvolPolicy::max_age` reads `None` (realized volatility alone decides HighVol).
use std::collections::BTreeMap;

use crypto_domain::num::{Dur, Rate, Ts};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_map::liquidation::{LiqMinute, LiqOiPoint};
use crypto_scenario::micro::TapeMinute;
use crypto_scenario::options_ctx::DvolObservation;
use crypto_scenario::score::{DvolPolicy, ExternalAgePolicy, ExternalReadings};
use crypto_scenario::trigger::TriggerBar;

use crate::kernel::campaign::StepCampaign;
use crate::kernel::symbol::SymbolLane;
use crate::replay::context::live_funding::FundingView;
use crate::replay::context::live_liquidation::LiquidationTail;
use crate::replay::context::live_positioning::PositioningView;
use crate::replay::context::live_trades::TradeView;

const E8: i128 = 100_000_000;

/// e8 fraction `(now − then) / then`; `None` when `then ≤ 0` or the result leaves `i64`.
fn compute_change(now: i128, then: i128) -> Option<Rate> {
    if then <= 0 {
        return None;
    }
    let change = now.checked_sub(then)?.checked_mul(E8)? / then;
    i64::try_from(change).ok().map(Rate)
}

/// Close change over `window` ending at `at` from closed bars (ascending, `available_at` = close):
/// each end is the newest bar closed by its target, read only when it closed within `tolerance`
/// of the target.
pub(crate) fn compute_price_change(
    bars: &[TriggerBar],
    at: Ts,
    window: Dur,
    tolerance: Dur,
) -> Option<Rate> {
    let read_close = |target: Ts| {
        let end = bars.partition_point(|bar| bar.available_at <= target);
        let bar = bars[..end].last()?;
        (target.0 - bar.available_at.0 <= tolerance.0).then_some(bar.bar.close.0)
    };
    let now = read_close(at)?;
    let then = read_close(Ts(at.0.checked_sub(window.0)?))?;
    compute_change(i128::from(now), i128::from(then))
}

/// The latest settled funding rate admitted by `at`, while `at − funding_time ≤
/// funding_max_intervals × interval`.
pub(crate) fn read_funding_rate(
    view: FundingView<'_>,
    at: Ts,
    policy: &ExternalAgePolicy,
) -> Option<Rate> {
    let point = view.latest(at)?;
    let max_age = point.interval.0.checked_mul(policy.funding_max_intervals)?;
    let age = at.0.checked_sub(point.funding_time.0)?;
    (point.interval.0 > 0 && (0..=max_age).contains(&age)).then_some(point.rate)
}

/// The global long/short ratio of the newest snapshot admitted by `at`, while `at − snapshot ≤
/// positioning_max_age`.
pub(crate) fn read_crowd_ratio(
    view: PositioningView<'_>,
    at: Ts,
    policy: &ExternalAgePolicy,
) -> Option<Rate> {
    let points = view.points(at, 1);
    let point = points.last()?;
    let age = at.0.checked_sub(point.snapshot_at.0)?;
    (point.crowd.0 > 0 && (0..=policy.positioning_max_age.0).contains(&age)).then_some(point.crowd)
}

/// The newest OI snapshot taken in `[target − tolerance, target]` and admitted by `at`: the
/// seed's rows (binary search, then at most the tolerance's rows back) or the native tail's.
fn read_oi_point(
    seed: &[LiqOiPoint],
    tail: &LiquidationTail,
    target: Ts,
    at: Ts,
    tolerance: Dur,
) -> Option<LiqOiPoint> {
    let earliest = Ts(target.0.checked_sub(tolerance.0)?);
    let end = seed.partition_point(|point| point.at <= target);
    let original = seed[..end]
        .iter()
        .rev()
        .take_while(|point| point.at >= earliest)
        .find(|point| point.admitted_at <= at)
        .copied();
    let native = tail.read_oi_point(earliest, target, at);
    match (original, native) {
        (Some(original), Some(native)) if native.at > original.at => Some(native),
        (Some(original), _) => Some(original),
        (None, native) => native,
    }
}

/// OI change over `change_window` ending at `at` (both ends within `oi_tolerance`).
pub(crate) fn compute_oi_change(
    seed: &[LiqOiPoint],
    tail: &LiquidationTail,
    at: Ts,
    policy: &ExternalAgePolicy,
) -> Option<Rate> {
    let then = Ts(at.0.checked_sub(policy.change_window.0)?);
    let now = read_oi_point(seed, tail, at, at, policy.oi_tolerance)?;
    let then = read_oi_point(seed, tail, then, at, policy.oi_tolerance)?;
    compute_change(now.open_interest.0, then.open_interest.0)
}

/// `[from, to)`: the CVD hour ending at the last 15m boundary at or before `at`.
fn read_cvd_window(at: Ts, policy: &ExternalAgePolicy) -> Option<(Ts, Ts)> {
    let to = Tf::M15.bar_open(at).ok()?;
    Some((Ts(to.0.checked_sub(policy.cvd_window.0)?), to))
}

/// `count` minutes cover at least `cvd_min_coverage` of the window.
fn is_covered(count: usize, policy: &ExternalAgePolicy) -> bool {
    let expected = i128::from(policy.cvd_window.0 / Dur::MINUTE.0);
    let count = i128::try_from(count).unwrap_or(i128::MAX);
    expected > 0 && count.saturating_mul(E8) >= i128::from(policy.cvd_min_coverage.0) * expected
}

/// Kline taker ratio of the window's 1m rows admitted by `at` (seed by binary search, native tail
/// by range; a minute in both reads the seed's row), `None` below the coverage floor.
fn compute_kline_cvd(
    seed: &[LiqMinute],
    tail: &LiquidationTail,
    (from, to): (Ts, Ts),
    at: Ts,
    policy: &ExternalAgePolicy,
) -> Option<Rate> {
    let start = seed.partition_point(|minute| minute.open_time < from);
    let end = seed.partition_point(|minute| minute.open_time < to);
    let mut minutes: BTreeMap<Ts, (i128, i128)> = BTreeMap::new();
    for minute in seed[start..end.max(start)].iter() {
        if minute.admitted_at <= at {
            let row = (minute.quote_volume.0, minute.taker_buy_quote.0);
            minutes.entry(minute.open_time).or_insert(row);
        }
    }
    for minute in tail.read_minutes(from, to, at) {
        let row = (minute.quote_volume.0, minute.taker_buy_quote.0);
        minutes.entry(minute.open_time).or_insert(row);
    }
    if !is_covered(minutes.len(), policy) {
        return None;
    }
    let (quote, taker) = minutes
        .values()
        .fold((0i128, 0i128), |(q, t), (quote, taker)| {
            (q.saturating_add(*quote), t.saturating_add(*taker))
        });
    if quote <= 0 {
        return None;
    }
    let ratio = taker.checked_mul(2)?.checked_sub(quote)?.checked_mul(E8)? / quote;
    i64::try_from(ratio).ok().map(Rate)
}

/// aggTrades taker ratio of the window's complete minutes admitted by `at`, `None` below the
/// coverage floor (a GAPPED minute does not count).
fn compute_trade_cvd(
    view: TradeView<'_>,
    (from, to): (Ts, Ts),
    at: Ts,
    policy: &ExternalAgePolicy,
) -> Option<Rate> {
    let limit = usize::try_from(at.0.checked_sub(from.0)? / Dur::MINUTE.0 + 1).ok()?;
    let points = view.points(at, limit);
    let (mut count, mut buy, mut sell) = (0usize, 0i128, 0i128);
    for point in points
        .iter()
        .filter(|point| point.open_time >= from && point.open_time < to)
    {
        if let TapeMinute::Complete(stats) = point.tape {
            count += 1;
            buy = buy.saturating_add(stats.taker_buy.0);
            sell = sell.saturating_add(stats.taker_sell.0);
        }
    }
    let total = buy.saturating_add(sell);
    if !is_covered(count, policy) || total <= 0 {
        return None;
    }
    let ratio = buy.checked_sub(sell)?.checked_mul(E8)? / total;
    i64::try_from(ratio).ok().map(Rate)
}

/// D-64 DVOL 24 h change at `at` (module docs "DVOL"): the newest closed, available bar whose
/// close is at most `max_age` old, against the newest closed bar stamped at or before its own
/// stamp − `window` and within one `bar` of that target. Binary search on the ascending rows;
/// the scans are bounded by `max_age` and one bar.
pub(crate) fn compute_dvol_change(
    series: &[DvolObservation],
    at: Ts,
    policy: &DvolPolicy,
) -> Option<Rate> {
    let is_readable = |row: &DvolObservation| {
        row.available_at <= at && row.at.0.saturating_add(policy.bar.0) <= at.0
    };
    let closed = series.partition_point(|row| row.at.0.saturating_add(policy.bar.0) <= at.0);
    let now = series[..closed]
        .iter()
        .rev()
        .take_while(|row| at.0 - (row.at.0 + policy.bar.0) <= policy.max_age.0)
        .find(|row| is_readable(*row))?;
    let target = now.at.0.checked_sub(policy.window.0)?;
    let end = series.partition_point(|row| row.at.0 <= target);
    let then = series[..end]
        .iter()
        .rev()
        .take_while(|row| target - row.at.0 <= policy.bar.0)
        .find(|row| is_readable(*row))?;
    compute_change(i128::from(now.close_e8), i128::from(then.close_e8))
}

/// [`ExternalReadings`] of `lane` at `at` (module docs); `btc_return` = BTC's close change over
/// `rs_window` at `at` (`None` without a BTC lane or bars).
pub(crate) fn read_external_readings(
    lane: &SymbolLane<'_>,
    at: Ts,
    policy: &ExternalAgePolicy,
    btc_return: Option<Rate>,
) -> ExternalReadings {
    let context = lane.context();
    let empty_oi: &[LiqOiPoint] = &[];
    let empty_minutes: &[LiqMinute] = &[];
    let (oi_seed, minute_seed) =
        context
            .liquidation
            .as_ref()
            .map_or((empty_oi, empty_minutes), |series| {
                (
                    series.inputs.oi.as_slice(),
                    series.inputs.minutes.as_slice(),
                )
            });
    let tail = lane.read_live_liquidation();
    let bars = lane.feed.m15.bars.as_slice();
    let cvd = read_cvd_window(at, policy).and_then(|window| {
        compute_kline_cvd(minute_seed, tail, window, at, policy)
            .or_else(|| compute_trade_cvd(lane.read_trade_view(), window, at, policy))
    });
    let own_return = compute_price_change(bars, at, policy.rs_window, policy.price_tolerance);
    ExternalReadings {
        oi_change_4h: compute_oi_change(oi_seed, tail, at, policy),
        price_change_4h: compute_price_change(
            bars,
            at,
            policy.change_window,
            policy.price_tolerance,
        ),
        funding_rate: read_funding_rate(lane.read_funding_view(), at, policy),
        cvd_ratio_1h: cvd,
        crowd_ls: read_crowd_ratio(lane.read_positioning_view(), at, policy),
        rs_24h: match (lane.symbol(), own_return, btc_return) {
            (Symbol::BTC, _, _) => None,
            (_, Some(own), Some(btc)) => own.0.checked_sub(btc.0).map(Rate),
            _ => None,
        },
    }
}

impl StepCampaign<'_> {
    /// BTC's close change over `rs_window` at this step (the BTC lane's closed 15m bars); `None`
    /// with the external features off, without a BTC lane or without bars.
    pub(crate) fn compute_btc_return(&self, lanes: &[SymbolLane<'_>]) -> Option<Rate> {
        let policy = &self.config.policies.entry.score;
        if !policy.enabled || !policy.external {
            return None;
        }
        let age = policy.external_age;
        let lane = lanes.iter().find(|lane| lane.symbol() == Symbol::BTC)?;
        compute_price_change(
            &lane.feed.m15.bars,
            self.at,
            age.rs_window,
            age.price_tolerance,
        )
    }

    /// D-64: the DVOL 24 h change of `symbol` at this step (`None` with the regime off, for a
    /// symbol other than BTC / ETH, or stale).
    pub(super) fn read_step_dvol(&self, symbol: Symbol) -> Option<Rate> {
        let policy = &self.config.policies.entry.score;
        if !policy.enabled || !policy.regime {
            return None;
        }
        let series = self.config.options_ctx.read_dvol_series(symbol);
        compute_dvol_change(series, self.at, &policy.dvol)
    }

    /// The step's [`ExternalReadings`] of `lane`, resolved once per symbol and step; all `None`
    /// with the external features off (`entry.score_external`).
    pub(super) fn read_step_external(&mut self, lane: &SymbolLane<'_>) -> ExternalReadings {
        let policy = &self.config.policies.entry.score;
        if !policy.enabled || !policy.external {
            return ExternalReadings::default();
        }
        let (at, age, btc) = (self.at, policy.external_age, self.btc_return);
        *self
            .external
            .entry(lane.symbol())
            .or_insert_with(|| read_external_readings(lane, at, &age, btc))
    }
}

#[cfg(test)]
mod tests;
