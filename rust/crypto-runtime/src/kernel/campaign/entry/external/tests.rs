//! D-65 PIT resolver: a row not yet available at the decision is ignored, a stale row reads
//! `None`, and the binary-search edges (a row available exactly at the decision) are included.
use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{Dur, Px, Rate, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::liquidation::{LiqMinute, LiqOiPoint};
use crypto_scenario::micro::{TapeMinute, TradeMinuteStats, TradeRollup1m};
use crypto_scenario::score::ExternalAgePolicy;
use crypto_scenario::trigger::TriggerBar;

use super::*;
use crate::replay::context::live_liquidation::LiquidationTail;
use crate::replay::context::{ContextSeries, FundingPoint, PositioningPoint};

type TestResult = Result<(), Box<dyn std::error::Error>>;

const MIN: i64 = 60_000_000;
const HOUR: i64 = 60 * MIN;
/// 2026-08-20 00:00 UTC (a 15m boundary).
const T0: i64 = 1_787_184_000_000_000;
const POLICY: ExternalAgePolicy = ExternalAgePolicy::INITIAL;

fn bar_15m(open_us: i64, close: i64) -> Result<TriggerBar, Box<dyn std::error::Error>> {
    let bar = Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::SOL,
            origin: SeriesOrigin::Native,
        },
        tf: Tf::M15,
        open_time: Ts(open_us),
        open: Px(close),
        high: Px(close),
        low: Px(close),
        close: Px(close),
        volume: Vol(1),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })?;
    let available_at = bar.close_time()?;
    Ok(TriggerBar { bar, available_at })
}

/// 24 h of 15m bars from `T0`, closes rising by 1 unit per bar from 100.
fn rising_bars() -> Result<Vec<TriggerBar>, Box<dyn std::error::Error>> {
    (0..96)
        .map(|i| bar_15m(T0 + i * 15 * MIN, (100 + i) * 100_000_000))
        .collect()
}

#[test]
fn price_change_reads_closed_bars_only_within_tolerance() -> TestResult {
    let bars = rising_bars()?;
    // The bar opening at T0 + 4h closes at T0 + 4h15m (close 116); 4 h before, close 100.
    let at = Ts(T0 + 4 * HOUR + 15 * MIN);
    let change = compute_price_change(&bars, at, POLICY.change_window, POLICY.price_tolerance);
    assert_eq!(
        change,
        Some(Rate(16_000_000)),
        "+16 % at the exact close (edge included)"
    );
    // One µs earlier the 116 bar is not closed: the newest closed is 115, the reference 99 is
    // before the first bar → the start end is missing.
    let early = Ts(at.0 - 1);
    let change = compute_price_change(&bars, early, POLICY.change_window, POLICY.price_tolerance);
    assert_eq!(change, None, "no bar closed by the 4h target");
    // 20 min after the last close (> 15 min tolerance): the now end is stale.
    let last = bars.last().ok_or("bars")?.available_at;
    let stale = Ts(last.0 + 20 * MIN);
    let change = compute_price_change(&bars, stale, POLICY.change_window, POLICY.price_tolerance);
    assert_eq!(change, None);
    Ok(())
}

#[test]
fn funding_ignores_unadmitted_rows_and_reads_none_when_stale() {
    let interval = Dur(8 * HOUR);
    let row = |time: i64, admitted: i64, rate: i64| FundingPoint {
        funding_time: Ts(time),
        admitted_at: Ts(admitted),
        interval,
        rate: Rate(rate),
    };
    let series = ContextSeries {
        funding: vec![
            row(T0, T0 + MIN, 10_000),
            row(T0 + 8 * HOUR, T0 + 8 * HOUR + MIN, -70_000),
        ],
        ..ContextSeries::default()
    };
    let view = FundingView::seed(&series);
    // The second settlement exists but is admitted one minute later: the first is read.
    let at = Ts(T0 + 8 * HOUR);
    assert_eq!(read_funding_rate(view, at, &POLICY), Some(Rate(10_000)));
    assert_eq!(
        read_funding_rate(view, Ts(T0 + 8 * HOUR + MIN), &POLICY),
        Some(Rate(-70_000)),
        "admitted exactly at the decision"
    );
    // More than two intervals after the newest settlement: stale.
    let stale = Ts(T0 + 8 * HOUR + 16 * HOUR + 1);
    assert_eq!(read_funding_rate(view, stale, &POLICY), None);
    assert_eq!(
        read_funding_rate(view, Ts(T0), &POLICY),
        None,
        "nothing admitted yet"
    );
}

#[test]
fn crowd_ignores_unadmitted_snapshots_and_reads_none_past_two_hours() {
    let point = |at: i64, crowd: i64| PositioningPoint {
        snapshot_at: Ts(at),
        admitted_at: Ts(at + 5 * MIN),
        crowd: Rate(crowd),
        top: Rate(100_000_000),
    };
    let series = ContextSeries {
        positioning: vec![point(T0, 150_000_000), point(T0 + 5 * MIN, 250_000_000)],
        ..ContextSeries::default()
    };
    let view = PositioningView::seed(&series);
    let at = Ts(T0 + 9 * MIN);
    assert_eq!(read_crowd_ratio(view, at, &POLICY), Some(Rate(150_000_000)));
    let at = Ts(T0 + 10 * MIN);
    assert_eq!(read_crowd_ratio(view, at, &POLICY), Some(Rate(250_000_000)));
    let stale = Ts(T0 + 5 * MIN + 2 * HOUR + 1);
    assert_eq!(read_crowd_ratio(view, stale, &POLICY), None);
}

fn oi(at: i64, admitted: i64, open_interest: i128) -> LiqOiPoint {
    LiqOiPoint {
        at: Ts(at),
        admitted_at: Ts(admitted),
        open_interest: Vol(open_interest),
    }
}

#[test]
fn oi_change_reads_admitted_snapshots_within_tolerance() {
    let tail = LiquidationTail::default();
    let at = T0 + 4 * HOUR;
    let seed = vec![
        oi(T0 - 5 * MIN, T0, 900),
        oi(T0, T0 + 5 * MIN, 1_000),
        oi(at - 5 * MIN, at, 1_030),
        // Taken at the decision, admitted 5 min later: never read at `at`.
        oi(at, at + 5 * MIN, 2_000),
    ];
    assert_eq!(
        compute_oi_change(&seed, &tail, Ts(at), &POLICY),
        Some(Rate(3_000_000)),
        "(1030 − 1000) / 1000, the unadmitted 2000 ignored"
    );
    // The start end only has a snapshot 20 min before its target: outside the 15 min tolerance.
    let sparse = vec![
        oi(T0 - 20 * MIN, T0 - 15 * MIN, 1_000),
        oi(at - 5 * MIN, at, 1_030),
    ];
    assert_eq!(compute_oi_change(&sparse, &tail, Ts(at), &POLICY), None);
    assert_eq!(compute_oi_change(&[], &tail, Ts(at), &POLICY), None);
}

fn minute(open: i64, quote: i128, taker: i128) -> LiqMinute {
    LiqMinute {
        open_time: Ts(open),
        admitted_at: Ts(open + MIN),
        high: Px(1),
        low: Px(1),
        volume: Vol(quote),
        quote_volume: Vol(quote),
        taker_buy_quote: Vol(taker),
    }
}

fn trade(open: i64, buy: i128, sell: i128) -> TradeRollup1m {
    TradeRollup1m {
        open_time: Ts(open),
        available_at: Ts(open + MIN),
        tape: TapeMinute::Complete(TradeMinuteStats {
            taker_buy: Vol(buy),
            taker_sell: Vol(sell),
            agg_ids: None,
        }),
    }
}

#[test]
fn kline_cvd_reads_the_last_closed_hour_and_falls_back_to_trades() -> TestResult {
    let tail = LiquidationTail::default();
    // Decision 7 min after the 15m boundary T0 + 1h: the window is [T0, T0 + 1h).
    let at = Ts(T0 + HOUR + 7 * MIN);
    let window = read_cvd_window(at, &POLICY).ok_or("window")?;
    assert_eq!(window, (Ts(T0), Ts(T0 + HOUR)));
    // 60 minutes, 60 % taker buy → (2·0.6 − 1) = +0.20; minutes after the window are not read.
    let mut seed: Vec<LiqMinute> = (0..60).map(|i| minute(T0 + i * MIN, 100, 60)).collect();
    seed.extend((60..67).map(|i| minute(T0 + i * MIN, 100, 0)));
    assert_eq!(
        compute_kline_cvd(&seed, &tail, window, at, &POLICY),
        Some(Rate(20_000_000))
    );
    // 7 of 60 minutes missing (88 % < 90 %): no kline reading.
    let gapped: Vec<LiqMinute> = (7..60).map(|i| minute(T0 + i * MIN, 100, 60)).collect();
    assert_eq!(compute_kline_cvd(&gapped, &tail, window, at, &POLICY), None);
    // 54 of 60 (90 %) is enough.
    let edge: Vec<LiqMinute> = (6..60).map(|i| minute(T0 + i * MIN, 100, 60)).collect();
    assert!(compute_kline_cvd(&edge, &tail, window, at, &POLICY).is_some());
    // The trade fallback over the same hour: buy 30 · sell 70 → −0.40.
    let series = ContextSeries {
        trades: (0..67).map(|i| trade(T0 + i * MIN, 30, 70)).collect(),
        ..ContextSeries::default()
    };
    let view = TradeView::seed(&series);
    assert_eq!(
        compute_trade_cvd(view, window, at, &POLICY),
        Some(Rate(-40_000_000))
    );
    Ok(())
}

#[test]
fn cvd_ignores_minutes_not_yet_admitted() -> TestResult {
    let tail = LiquidationTail::default();
    // A decision exactly at the boundary T0 + 1h: the hour [T0, T0 + 1h) is closed by then.
    let at = Ts(T0 + HOUR);
    let window = read_cvd_window(at, &POLICY).ok_or("window")?;
    assert_eq!(window, (Ts(T0), Ts(T0 + HOUR)));
    // The last `shift` minutes (all taker buy) are admitted an hour late: with 2 late, 58 of 60
    // still cover 90 % and read neutral; with 10 late the hour is not covered.
    let late = |shift: i64| -> Vec<LiqMinute> {
        (0..60)
            .map(|i| {
                let mut m = minute(T0 + i * MIN, 100, if i >= 60 - shift { 100 } else { 50 });
                m.admitted_at = Ts(T0 + (i + 1) * MIN + if i >= 60 - shift { HOUR } else { 0 });
                m
            })
            .collect()
    };
    assert_eq!(
        compute_kline_cvd(&late(2), &tail, window, at, &POLICY),
        Some(Rate(0)),
        "the two all-buy minutes not yet admitted are not read"
    );
    assert_eq!(
        compute_kline_cvd(&late(10), &tail, window, at, &POLICY),
        None
    );
    let trades = ContextSeries {
        trades: (0..60)
            .map(|i| {
                let mut t = trade(T0 + i * MIN, 50, 50);
                if i >= 50 {
                    t.available_at = Ts(at.0 + MIN);
                }
                t
            })
            .collect(),
        ..ContextSeries::default()
    };
    assert_eq!(
        compute_trade_cvd(TradeView::seed(&trades), window, at, &POLICY),
        None,
        "10 aggTrades minutes not yet admitted: 50 of 60 < 90 %"
    );
    Ok(())
}

fn dvol_rows(
    hours: impl Iterator<Item = i64>,
) -> Vec<crypto_scenario::options_ctx::DvolObservation> {
    hours
        .map(|k| crypto_scenario::options_ctx::DvolObservation {
            at: Ts(T0 + k * HOUR),
            close_e8: if k == 24 {
                56 * 100_000_000
            } else {
                50 * 100_000_000
            },
            available_at: Ts(T0 + k * HOUR),
        })
        .collect()
}

#[test]
fn dvol_change_reads_closed_bars_only_and_none_when_stale() {
    let policy = crypto_scenario::score::DvolPolicy::INITIAL;
    let series = dvol_rows(-5..=24);
    // Bar 24 (DVOL 56) closes at T0 + 25 h: +12 % against bar 0 (50).
    assert_eq!(
        compute_dvol_change(&series, Ts(T0 + 25 * HOUR), &policy),
        Some(Rate(12_000_000))
    );
    // One µs earlier bar 24 is stamped (`available_at` = its open) but not closed: bar 23 vs
    // bar −1, unchanged.
    assert_eq!(
        compute_dvol_change(&series, Ts(T0 + 25 * HOUR - 1), &policy),
        Some(Rate(0))
    );
    // The newest close more than 6 h old: stale.
    let stale = Ts(T0 + 25 * HOUR + 6 * HOUR + 1);
    assert_eq!(compute_dvol_change(&series, stale, &policy), None);
    // No reference bar within one bar of the 24 h target.
    let gapped = dvol_rows((-5..=-2).chain(1..=24));
    assert_eq!(
        compute_dvol_change(&gapped, Ts(T0 + 25 * HOUR), &policy),
        None
    );
    assert_eq!(compute_dvol_change(&[], Ts(T0), &policy), None);
}
