//! Scenario replay core (PLAN I26 C50-14, `crypto_runtime::replay::driver`): map replay + the 1H
//! and 4H LSM lanes + the ScenarioBook over synthetic BTC minutes 2024-07-01 … 07-12 (07-06 10:17
//! missing) with a small map policy — the book receives LevelEvents and records funnel why-not
//! records (and cards when a gate passes), every step runs, and a second run over the same input
//! gives the same lines.
use std::error::Error;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::ids::Digest32;
use crypto_domain::num::{E8, Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::policy::{BarsPerTf, CardLookback, Lookback, LsmPolicy, MapPolicy, TrendPolicy};
use crypto_runtime::dump::DumpError;
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::dump::lsm::MinuteFeed;
use crypto_runtime::dump::map_close::{compute_history_start, compute_warm_up_months};
use crypto_runtime::replay::driver::{ReplaySettings, ReplaySink, ScenarioDriver};
use crypto_runtime::replay::lines::{ErrorLine, FunnelLine, RevisionLine};
use crypto_scenario::cards::policy::ScenarioPolicy;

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

/// Every line as JSON text, and the step count.
#[derive(Default)]
struct Collect {
    lines: Vec<String>,
    steps: u64,
}

impl ReplaySink for Collect {
    fn write_package_decision(
        &mut self,
        line: &crypto_scenario::book::PackageDecisionRecord,
    ) -> Result<(), DumpError> {
        self.lines.push(serde_json::to_string(line)?);
        Ok(())
    }
    fn write_package_review(
        &mut self,
        line: &crypto_scenario::book::PackageReviewRecord,
    ) -> Result<(), DumpError> {
        self.lines.push(serde_json::to_string(line)?);
        Ok(())
    }
    fn write_revision(&mut self, line: &RevisionLine) -> Result<(), DumpError> {
        self.lines.push(serde_json::to_string(line)?);
        Ok(())
    }

    fn write_funnel(&mut self, line: &FunnelLine) -> Result<(), DumpError> {
        self.lines.push(serde_json::to_string(line)?);
        Ok(())
    }

    fn write_error(&mut self, line: &ErrorLine) -> Result<(), DumpError> {
        self.lines.push(serde_json::to_string(line)?);
        Ok(())
    }

    fn record_step(&mut self, _step_us: u64, _load_us: Option<u64>) {
        self.steps += 1;
    }
}

/// One driver run over the last nine days: the lines (outcome lines appended).
fn run_driver() -> Result<(Vec<String>, u64), Box<dyn Error>> {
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
    let map = policy();
    let (lsm, trend, scenario) = (
        LsmPolicy::v3_initial(),
        TrendPolicy::v3_initial(),
        ScenarioPolicy::v3_initial(),
    );
    let stfs = [Tf::H1, Tf::H4];
    let settings = ReplaySettings {
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        tick: Px(1_000_000),
        map: &map,
        lsm: &lsm,
        trend: &trend,
        scenario: &scenario,
        stfs: &stfs,
        history_start: compute_history_start(first, compute_warm_up_months(&map))?,
        trend_bars: 1_500,
        config_hash: Digest32([7; 32]),
        context: &crypto_runtime::replay::context::EMPTY_CONTEXT,
        switches: crypto_runtime::replay::context::ContextSwitches::V3_INITIAL,
        macro_ctx: &crypto_runtime::replay::context::EMPTY_MACRO,
        text_ctx: &crypto_runtime::replay::context::EMPTY_TEXT,
        options_ctx: &crypto_runtime::replay::context::EMPTY_OPTIONS,
        cross_venue_ctx: &crypto_runtime::replay::context::EMPTY_CROSS_VENUE,
    };
    let mut driver = ScenarioDriver::create(&book, settings, last, &[])?;
    let mut sink = Collect::default();
    driver.run((first, last), &mut VecMinutes(minutes), &mut sink)?;
    let (outcomes, counts, _) = driver.finish();
    for line in &outcomes {
        sink.lines.push(serde_json::to_string(line)?);
    }
    assert_eq!(counts.steps, sink.steps);
    Ok((sink.lines, counts.events))
}

#[test]
fn scenario_replay_feeds_the_book_every_close_and_repeats_byte_for_byte() -> TestResult {
    let (lines, events) = run_driver()?;
    let (again, _) = run_driver()?;
    assert_eq!(lines, again);
    assert!(events > 0);
    let count = |schema: &str| lines.iter().filter(|line| line.contains(schema)).count();
    let funnel = count("crypto.v3.scenario_replay.funnel.v1");
    let revisions = count("crypto.v3.scenario_replay.revision.v1");
    assert!(funnel + revisions > 0, "{lines:?}");
    // The GAPPED hour of 07-06 is a map error line on the 1H lane, never a silent skip.
    let gap = format!("\"t_us\":{}", START + (5 * 24 + 11) * HOUR);
    assert!(
        lines
            .iter()
            .any(|line| line.contains("scenario_replay.error.v1") && line.contains(&gap)),
        "{lines:?}"
    );
    Ok(())
}
