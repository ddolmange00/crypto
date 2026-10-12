//! Bar fixtures shared by the C30-01 producer tests (`producers.rs`, `producers_levels.rs`). Each
//! test crate uses a subset of them, hence the module-wide `dead_code` allowance.
#![allow(dead_code)]

use std::error::Error;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{E8, Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::{Tf, days_from_civil};
use crypto_map::atr::compute_wilder_atr_series;
use crypto_map::member::{AnchorKind, MapMember, MemberSource};
use crypto_map::policy::MapPolicy;
use crypto_map::producers::{
    MapBars, PitFacts, ProducerError, ProducerInput, ZoneLineage, build_pit_facts,
};

pub type TestResult = Result<(), Box<dyn Error>>;

pub type Row = ([i64; 4], i64);

pub const HOUR: i64 = 3_600_000_000;
const H4: i64 = 4 * HOUR;

/// Price in tenths (955 = 95.5).
pub fn tenths(value: i64) -> Px {
    Px(value * 10_000_000)
}

/// 00:00 UTC of a civil date.
pub fn day(year: i64, month: u32, date: u32) -> Result<Ts, Box<dyn Error>> {
    Ok(Ts(days_from_civil(year, month, date)? * 24 * HOUR))
}

/// Consecutive finalized BTC bars of `tf` from `start`: `([open, high, low, close] in tenths,
/// volume)`.
pub fn build_bars(tf: Tf, start: Ts, rows: &[Row]) -> Result<Vec<Bar>, Box<dyn Error>> {
    let mut bars = Vec::with_capacity(rows.len());
    let mut open_time = start;
    for ([open, high, low, close], volume) in rows {
        bars.push(Bar::try_from(BarFields {
            series_id: SeriesId {
                venue: Venue::BinanceUm,
                symbol: Symbol::BTC,
                origin: SeriesOrigin::Derived,
            },
            tf,
            open_time,
            open: tenths(*open),
            high: tenths(*high),
            low: tenths(*low),
            close: tenths(*close),
            volume: Vol(i128::from(*volume) * i128::from(E8)),
            finalized: true,
            bar_source_revision: 0,
            late: false,
        })?);
        open_time = tf.bar_close(open_time)?;
    }
    Ok(bars)
}

pub fn input(decision_at: Ts, bars: MapBars<'_>) -> ProducerInput<'_> {
    ProducerInput {
        symbol: Symbol::BTC,
        decision_at,
        tick: tenths(1),
        bars,
    }
}

/// No bar on any timeframe.
pub fn no_bars() -> MapBars<'static> {
    MapBars {
        mo1: &[],
        w1: &[],
        d1: &[],
        h4: &[],
        h1: &[],
        m15: &[],
    }
}

pub fn h4_bars(h4: &[Bar]) -> MapBars<'_> {
    MapBars { h4, ..no_bars() }
}

pub type MemberRow = (MemberSource, AnchorKind, Tf, Px, Ts, Ts);

pub fn member_rows(members: &[MapMember]) -> Vec<MemberRow> {
    let row = |member: &MapMember| {
        let (source, kind, tf) = (member.source, member.kind, member.tf);
        (
            source,
            kind,
            tf,
            member.anchor,
            member.formed_at,
            member.available_at,
        )
    };
    members.iter().map(row).collect()
}

pub fn zone_of<'f>(facts: &'f PitFacts, member: &MapMember) -> Result<&'f ZoneLineage, String> {
    facts
        .zone(member.parent)
        .ok_or_else(|| format!("no zone for {member:?}"))
}

/// 1H window from Monday 2026-09-21 00:00, 8 bins over [100, 108] (bin 1): volume 8 spread 1 per
/// bin, 30 in bin 1, 20 in bin 6, 2 in bin 3 → histogram [1, 31, 1, 3, 1, 1, 21, 1]; TR 1 · 5 · 3.
pub const VP_ROWS: [Row; 4] = [
    ([1010, 1080, 1000, 1010], 8),
    ([1010, 1020, 1010, 1020], 30),
    ([1060, 1070, 1060, 1060], 20),
    ([1040, 1040, 1030, 1030], 2),
];

/// ATR period 2, the VP window 4 bars of 8 bins.
pub fn vp_policy() -> MapPolicy {
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 2;
    policy.vp_window.h1 = Some(4);
    policy.vp_bins = 8;
    policy
}

/// D1 from Friday 2026-09-18 (TR 10, 10), W1 from Monday 2026-08-31 (TR 20, 22), MO1 from June
/// 2026 (TR 15, 14): with ATR period 2 only the last bar of each series has an ATR (10, 21, 14.5).
pub const D1_ROWS: [Row; 3] = [
    ([1000, 1100, 1000, 1050], 1),
    ([1050, 1120, 1020, 1100], 1),
    ([1100, 1200, 1100, 1180], 1),
];
pub const W1_ROWS: [Row; 3] = [
    ([900, 1050, 850, 1000], 1),
    ([1000, 1150, 950, 980], 1),
    ([980, 1200, 980, 1180], 1),
];
pub const MO1_ROWS: [Row; 3] = [
    ([600, 700, 550, 650], 1),
    ([650, 750, 600, 700], 1),
    ([700, 800, 660, 780], 1),
];

/// Bars of the period fixture.
pub struct PeriodBars {
    pub d1: Vec<Bar>,
    pub w1: Vec<Bar>,
    pub mo1: Vec<Bar>,
}

pub fn period_bars() -> Result<PeriodBars, Box<dyn Error>> {
    Ok(PeriodBars {
        d1: build_bars(Tf::D1, day(2026, 9, 18)?, &D1_ROWS)?,
        w1: build_bars(Tf::W1, day(2026, 8, 31)?, &W1_ROWS)?,
        mo1: build_bars(Tf::MO1, day(2026, 6, 1)?, &MO1_ROWS)?,
    })
}

/// 4H fixture from Monday 2026-09-14: 16 flat bars (TR 10), a 10-bar slide to 100, a double
/// bottom — pivot low 95 at bar 26 and 95.5 at bar 32 (k = 4: every other low of 22..30 and 28..36
/// is higher; no pivot high) — a rally from bar 37 and two closes below 95 at bars 41·42.
fn swing_rows() -> Vec<Row> {
    let mut rows = vec![([2000, 2050, 1950, 2000], 1); 16];
    for step in 0..10 {
        let top = 2000 - 100 * step;
        rows.push(([top, top, top - 100, top - 100], 1));
    }
    rows.extend([
        ([1000, 1010, 950, 1005], 1), // 26 pivot low 95, closes 100.5
        ([990, 1000, 970, 980], 1),
        ([980, 990, 960, 970], 1),
        ([970, 990, 965, 985], 1),
        ([985, 1000, 970, 990], 1), // 30 confirms bar 26
        ([990, 995, 960, 965], 1),
        ([965, 970, 955, 960], 1), // 32 pivot low 95.5, closes 96
        ([960, 980, 960, 975], 1),
        ([975, 990, 970, 980], 1),
        ([980, 995, 975, 990], 1),
        ([990, 1000, 980, 995], 1), // 36 confirms bar 32
        ([995, 1010, 990, 1005], 1),
        ([1010, 1060, 1005, 1055], 1), // 38 lifts both reactions past 1 ATR
        ([1055, 1070, 1040, 1060], 1),
        ([1060, 1080, 1050, 1070], 1),
        ([1070, 1070, 940, 945], 1), // 41 first close below 95
        ([945, 950, 920, 930], 1),   // 42 second close below 95
    ]);
    rows
}

pub struct SwingFixture {
    pub bars: Vec<Bar>,
    pub start: Ts,
    /// Wilder ATR14 at the confirming bars (lead ATR twin): 7.987… and 5.885….
    pub atr30: f64,
    pub atr36: f64,
}

impl SwingFixture {
    pub fn load() -> Result<SwingFixture, Box<dyn Error>> {
        let start = day(2026, 9, 14)?;
        let bars = build_bars(Tf::H4, start, &swing_rows())?;
        let atr = compute_wilder_atr_series(&bars, MapPolicy::v3_initial().atr_period)?;
        let atr30 = atr[30].ok_or("ATR of bar 30")?;
        let atr36 = atr[36].ok_or("ATR of bar 36")?;
        Ok(SwingFixture {
            bars,
            start,
            atr30,
            atr36,
        })
    }

    pub fn open(&self, index: i64) -> Ts {
        Ts(self.start.0 + index * H4)
    }

    pub fn close(&self, index: i64) -> Ts {
        Ts(self.start.0 + (index + 1) * H4)
    }

    /// Producers (v3 initial policy) at the close of bar `last` over bars `0..=last`.
    pub fn facts_through(&self, last: usize) -> Result<PitFacts, ProducerError> {
        let bars = h4_bars(&self.bars[..=last]);
        let decision_at = self.close(last as i64);
        build_pit_facts(&input(decision_at, bars), &MapPolicy::v3_initial())
    }
}
