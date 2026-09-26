//! `lsm dump` core (PLAN I24 C40-10, `crypto_runtime::dump::lsm`): the level state machine driven
//! over synthetic BTC minutes 2024-07-01 … 07-12 (07-06 10:17 missing: that hour is a GAPPED sTF bar,
//! L20) with one producer replay and a small map policy — LevelEvents are emitted (the waves cross
//! the views: TOUCH and close rows), every close has a close line, and a second run over the same
//! input writes the same bytes.
use std::collections::BTreeSet;
use std::error::Error;
use std::fs;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{E8, Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::policy::{BarsPerTf, CardLookback, Lookback, LsmPolicy, MapPolicy, TrendPolicy};
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::dump::lsm::{LsmRunSettings, MinuteFeed, compute_lsm_closes};
use crypto_runtime::dump::map_close::{MapSettings, compute_history_start, compute_warm_up_months};
use crypto_runtime::dump::{DumpError, JsonlWriter};
use serde_json::Value;
use tempfile::TempDir;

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

struct VecMinutes(Vec<Bar>);

impl MinuteFeed for VecMinutes {
    fn read_minutes(&mut self, t0: i64, t1: i64) -> Result<Vec<Bar>, DumpError> {
        let window = self
            .0
            .iter()
            .filter(|bar| (t0..t1).contains(&bar.open_time.0));
        Ok(window.cloned().collect())
    }
}

/// One run over the last nine days into `path`; the output lines.
fn run_lsm(path: &std::path::Path) -> Result<Vec<Value>, Box<dyn Error>> {
    let minutes: Vec<Bar> = (0..DAYS * 1_440)
        .filter(|i| *i != MISSING)
        .map(minute)
        .collect::<Result<_, _>>()?;
    let mut book = BarBook::new(Venue::BinanceUm, Symbol::BTC)?;
    for bar in &minutes {
        book.apply_minute(bar.clone())?;
    }
    let (first, last) = (
        Ts(START + 3 * 24 * HOUR + HOUR),
        Ts(START + DAYS * 24 * HOUR),
    );
    book.materialize_through(last)?;
    let (map_policy, lsm, trend) = (policy(), LsmPolicy::v3_initial(), TrendPolicy::v3_initial());
    let map = MapSettings {
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        stf: Tf::H1,
        tick: Px(1_000_000),
        warm_up_months: compute_warm_up_months(&map_policy),
        policy: &map_policy,
        with_members: false,
        lsm_eps_k: LsmPolicy::v3_initial().eps_k,
    };
    let settings = LsmRunSettings {
        history_start: compute_history_start(first, map.warm_up_months)?,
        map,
        lsm: &lsm,
        trend: &trend,
    };
    let mut writer = JsonlWriter::create(path)?;
    let counts = compute_lsm_closes(
        &book,
        &settings,
        (first, last),
        &mut VecMinutes(minutes),
        &mut writer,
    )?;
    writer.finish()?;
    let lines: Vec<Value> = fs::read_to_string(path)?
        .lines()
        .map(serde_json::from_str)
        .collect::<Result<_, _>>()?;
    assert_eq!(counts.closes, u64::try_from((DAYS - 3) * 24)?);
    Ok(lines)
}

#[test]
fn lsm_run_emits_level_events_and_is_deterministic() -> TestResult {
    let temp = TempDir::new()?;
    let (first_path, second_path) = (temp.path().join("a.jsonl"), temp.path().join("b.jsonl"));
    let lines = run_lsm(&first_path)?;
    run_lsm(&second_path)?;
    assert_eq!(fs::read(&first_path)?, fs::read(&second_path)?);
    let of_schema = |schema: &str| {
        let lines = lines.iter().filter(move |line| line["schema"] == schema);
        lines.collect::<Vec<&Value>>()
    };
    let (events, closes) = (
        of_schema("crypto.v3.lsm_dump.event.v1"),
        of_schema("crypto.v3.lsm_dump.close.v1"),
    );
    assert_eq!(closes.len() as i64, (DAYS - 3) * 24);
    let kinds: BTreeSet<&str> = events
        .iter()
        .filter_map(|event| event["kind"].as_str())
        .collect();
    for kind in ["TOUCH", "CAPABILITY_GAP"] {
        assert!(kinds.contains(kind), "{kind} in {kinds:?}");
    }
    // Every event names its track; every TOUCH carries its touch id.
    let hex16 = |value: &Value| value.as_str().is_some_and(|text| text.len() == 16);
    assert!(events.iter().all(|event| hex16(&event["track_id"])));
    let touches = events.iter().filter(|event| event["kind"] == "TOUCH");
    assert!(touches.clone().count() > 0 && touches.clone().all(|event| hex16(&event["touch_id"])));
    assert!(kinds.len() >= 4, "{kinds:?}");
    // The GAPPED 10:00-11:00 bar of 07-06 is an error line with CAPABILITY_GAP; most closes carry
    // views and a trend context.
    let gap_close = START + (5 * 24 + 11) * HOUR;
    let gap = closes
        .iter()
        .find(|line| line["t_us"] == gap_close)
        .ok_or("gap close")?;
    assert!(
        gap["error"]
            .as_str()
            .is_some_and(|error| error.contains("GAPPED")),
        "{gap}"
    );
    let with_context = closes
        .iter()
        .filter(|line| !line["trend"]["context"].is_null())
        .count();
    assert!(with_context > closes.len() / 2, "{with_context}");
    Ok(())
}
