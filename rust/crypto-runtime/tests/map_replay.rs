//! C30-06 "revision 시계열 재생 = 일괄 계산 결과" (STRATEGY §3 OBS-04, v3.1 §B-7): the map of a close
//! computed incrementally — minutes fed and materialized hour by hour (retention on), a map line
//! built at every 1H close — equals the map computed in one batch at that close (the whole
//! `map dump` line: views, active levels, members). Synthetic BTC minutes 2024-07-01 … 07-12 with
//! 07-06 10:17 missing (that hour, day and week are GAPPED holes in both paths), a small policy
//! so twelve days carry every producer. The `map dump` path (one producer replay per history
//! start, `ReplayGroup`) gives the same line as the per-close oracle at every close.
use std::error::Error;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{E8, Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::policy::{BarsPerTf, CardLookback, Lookback, LsmPolicy, MapPolicy};
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::dump::map_close::{
    FactsSource, MapSettings, ReplayGroup, build_map_line, build_map_line_from,
    compute_history_start, compute_warm_up_months,
};
use serde_json::Value;

type TestResult = Result<(), Box<dyn Error>>;

const MINUTE: i64 = 60_000_000;
const HOUR: i64 = 60 * MINUTE;
/// 2024-07-01T00:00:00Z, a Monday.
const START: i64 = 1_719_792_000_000_000;
const DAYS: i64 = 12;
/// Minute index of 2024-07-06 10:17, never offered.
const MISSING: i64 = 5 * 1_440 + 10 * 60 + 17;

fn triangle(index: i64, period: i64) -> i64 {
    let phase = index.rem_euclid(period);
    phase.min(period - phase)
}

/// Minute `index` of a fast (≈ 7 h) and a slow (3 d) triangle wave around 60,000 plus noise.
fn minute(index: i64) -> Result<Bar, Box<dyn Error>> {
    let level = |i: i64| {
        let waves = 60_000 + 5 * triangle(i, 433) + triangle(i, 4_320);
        waves * E8 + (i * 7_919).rem_euclid(31) * E8 / 10
    };
    let (open, close) = (level(index), level(index + 1));
    Ok(Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            origin: SeriesOrigin::Native,
        },
        tf: Tf::M1,
        open_time: Ts(START + index * MINUTE),
        open: Px(open),
        high: Px(open.max(close) + (index % 7 + 1) * E8 / 10),
        low: Px(open.min(close) - (index % 5 + 1) * E8 / 10),
        close: Px(close),
        volume: Vol(i128::from(index % 13 + 1) * i128::from(E8)),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })?)
}

/// §12 values scaled to twelve days (pivot k, VP windows, lookbacks, D1 NOT_READY at 3 bars).
fn policy() -> MapPolicy {
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 3;
    policy.pivot_k = BarsPerTf {
        w1: Some(1),
        d1: Some(1),
        h4: Some(2),
        h1: Some(2),
        ..policy.pivot_k
    };
    policy.min_history = BarsPerTf {
        mo1: Some(0),
        d1: Some(3),
        ..policy.min_history
    };
    policy.vp_window = BarsPerTf {
        h4: Some(12),
        h1: Some(24),
        ..policy.vp_window
    };
    policy.vp_bins = 24;
    let days = Lookback::Days;
    policy.lookback = CardLookback {
        h1_card: [
            (Tf::H1, days(4)),
            (Tf::H4, days(8)),
            (Tf::D1, days(12)),
            (Tf::W1, days(30)),
        ],
        h4_card: [
            (Tf::H4, days(8)),
            (Tf::D1, days(12)),
            (Tf::W1, days(30)),
            (Tf::MO1, Lookback::Months(2)),
        ],
    };
    policy
}

/// A book fed every minute before `close` and materialized once at `close`.
fn build_batch(close: Ts) -> Result<BarBook, Box<dyn Error>> {
    let mut book = BarBook::new(Venue::BinanceUm, Symbol::BTC)?;
    for index in (0..(close.0 - START) / MINUTE).filter(|i| *i != MISSING) {
        book.apply_minute(minute(index)?)?;
    }
    book.materialize_through(close)?;
    Ok(book)
}

fn settings(policy: &MapPolicy) -> MapSettings<'_> {
    MapSettings {
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        stf: Tf::H1,
        tick: Px(1_000_000),
        warm_up_months: compute_warm_up_months(policy),
        policy,
        with_members: true,
        lsm_eps_k: LsmPolicy::v3_initial().eps_k,
    }
}

#[test]
fn map_replayed_close_by_close_equals_the_batch_map_at_each_close() -> TestResult {
    let policy = policy();
    let settings = settings(&policy);
    // Incremental: minutes of each hour, materialization at its close, a line per close of the
    // last three days.
    let mut incremental = BarBook::new(Venue::BinanceUm, Symbol::BTC)?;
    let mut lines: Vec<(Ts, String)> = Vec::new();
    for hour in 0..DAYS * 24 {
        for index in (hour * 60..(hour + 1) * 60).filter(|i| *i != MISSING) {
            incremental.apply_minute(minute(index)?)?;
        }
        let close = Ts(START + (hour + 1) * HOUR);
        incremental.materialize_through(close)?;
        if hour >= (DAYS - 3) * 24 {
            let line = build_map_line(&incremental, &settings, close);
            lines.push((close, serde_json::to_string(&line)?));
        }
    }
    let (last_close, last_line) = lines.last().cloned().ok_or("no close")?;
    // The last close computed a real map: views, active levels and members.
    let parsed: Value = serde_json::from_str(&last_line)?;
    assert_eq!(parsed["error"], Value::Null, "{last_line}");
    let non_empty = |key: &str| {
        parsed[key]
            .as_array()
            .is_some_and(|items| !items.is_empty())
    };
    assert!(non_empty("views") && non_empty("members"), "{last_line}");
    let sources: Vec<&str> = parsed["members"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|member| member["source"].as_str())
        .collect();
    for source in ["SWING_PIVOT", "PERIOD_HIGH", "VOLUME_HVN"] {
        assert!(sources.contains(&source), "{source} in {sources:?}");
    }
    // Batch at every 12th close and at the last one: the same line.
    let last = (last_close, last_line.clone());
    for (close, line) in lines.iter().step_by(12).chain(std::iter::once(&last)) {
        let batch = build_map_line(&build_batch(*close)?, &settings, *close);
        assert_eq!(&serde_json::to_string(&batch)?, line, "close {close:?}");
    }
    Ok(())
}

#[test]
fn replay_group_lines_equal_the_per_close_lines_at_every_close() -> TestResult {
    let policy = policy();
    let settings = settings(&policy);
    // Every 1H close from 07-04 (warm-up done) to the end: one month, one history start.
    let closes: Vec<Ts> = (3 * 24..DAYS * 24)
        .map(|hour| Ts(START + (hour + 1) * HOUR))
        .collect();
    let last = *closes.last().ok_or("no close")?;
    let book = build_batch(last)?;
    let start = compute_history_start(closes[0], settings.warm_up_months)?;
    let mut group = ReplayGroup::new(&book, &settings, start, last);
    let mut computed = 0;
    for close in &closes {
        let replayed = build_map_line_from(
            &book,
            &settings,
            *close,
            &mut FactsSource::Group(&mut group),
        );
        let oracle = build_map_line(&book, &settings, *close);
        computed += usize::from(oracle.error.is_none() && !oracle.views.is_empty());
        let (replayed, oracle) = (
            serde_json::to_string(&replayed)?,
            serde_json::to_string(&oracle)?,
        );
        assert_eq!(replayed, oracle, "close {close:?}");
    }
    // Not vacuous: most closes carry a map, the GAPPED hour and NOT_READY ones are error lines in
    // both paths; the replay was loaded once.
    assert!(
        computed > closes.len() / 2,
        "{computed} of {}",
        closes.len()
    );
    assert!(group.report().loaded);
    Ok(())
}
