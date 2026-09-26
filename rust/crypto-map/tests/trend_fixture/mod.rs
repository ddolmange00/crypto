//! Synthetic 1H series of the C40-07 · C40-09 trend tests (`trend_states.rs`): flat bars
//! (O = H = L = C) along piecewise-linear paths, so every turning point of a leg of ≥ 5 bars is a
//! confirmed pivot with `map.pivot_k` = 4, and hand-made sTF views.
#![allow(dead_code)]

use std::error::Error;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::ids::{LevelId, ViewId};
use crypto_domain::level::{Grade, RelativePosition, ZoneView, ZoneViewFields};
use crypto_domain::num::{E8, Px, Ts, Vol};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;

pub type TestResult = Result<(), Box<dyn Error>>;
pub type Fallible<T> = Result<T, Box<dyn Error>>;

pub const HOUR: i64 = 3_600_000_000;
const DAY: i64 = 24 * HOUR;
/// Open of bar 0 (a day boundary, so also a 1H and 4H boundary).
pub const T0: Ts = Ts(1_788_000_000_000_000 - 1_788_000_000_000_000 % DAY);

/// Whole price units → e8.
pub fn units(value: i64) -> Px {
    Px(value * E8)
}

/// Close time of 1H bar `index` = the decision time right after it.
pub fn close_at(index: usize) -> Ts {
    Ts(T0.0 + (index as i64 + 1) * HOUR)
}

fn interval(tf: Tf) -> i64 {
    tf.fixed_interval().map_or(HOUR, |dur| dur.0)
}

/// Flat 1H bars through `anchors` = `(bar index, price in units)`, linearly interpolated on the e8
/// grid; bar 0 is the first anchor, the last bar is the last anchor.
pub fn path_bars(anchors: &[(usize, i64)]) -> Fallible<Vec<Bar>> {
    path_bars_tf(Tf::H1, anchors)
}

/// [`path_bars`] on another fixed-interval timeframe.
pub fn path_bars_tf(tf: Tf, anchors: &[(usize, i64)]) -> Fallible<Vec<Bar>> {
    let mut bars = Vec::new();
    for pair in anchors.windows(2) {
        let ((i0, p0), (i1, p1)) = (pair[0], pair[1]);
        let first = if bars.is_empty() { i0 } else { i0 + 1 };
        for index in first..=i1 {
            let step = (p1 - p0) * E8 * (index - i0) as i64 / (i1 - i0) as i64;
            bars.push(flat_bar(tf, index, Px(p0 * E8 + step))?);
        }
    }
    Ok(bars)
}

pub fn flat_bar(tf: Tf, index: usize, price: Px) -> Fallible<Bar> {
    Ok(Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            origin: SeriesOrigin::Derived,
        },
        tf,
        open_time: Ts(T0.0 + index as i64 * interval(tf)),
        open: price,
        high: price,
        low: price,
        close: price,
        volume: Vol(0),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })?)
}

/// Down legs to 1300 (bar 120), the reversal (HH 1700 at 150, HL 1550 at 165 → up structure,
/// origin = the 1300 low), up legs of 400 to 2450 (bar 285), a 300 pullback to 2150 (bar 325), a
/// lower high 2350 (bar 345), a lower low 2000 (bar 375) and a bounce to 2100 (bar 390).
pub const T76_PATH: &[(usize, i64)] = &[
    (0, 2000),
    (30, 1700),
    (45, 1850),
    (75, 1500),
    (90, 1650),
    (120, 1300),
    (150, 1700),
    (165, 1550),
    (195, 1950),
    (210, 1800),
    (240, 2200),
    (255, 2050),
    (285, 2450),
    (325, 2150),
    (345, 2350),
    (375, 2000),
    (390, 2100),
];

/// Rising zig-zag: +40 over 30 bars, −15 over 15 bars, from 1000, ending on an up leg.
pub fn rising_path(legs: usize) -> Vec<(usize, i64)> {
    let mut anchors = vec![(0, 1000)];
    let (mut index, mut price) = (0, 1000);
    for _ in 0..legs {
        index += 30;
        price += 40;
        anchors.push((index, price));
        index += 15;
        price -= 15;
        anchors.push((index, price));
    }
    anchors.push((index + 20, price + 30));
    anchors
}

/// The price mirror `2 × 1000 − p` of a path.
pub fn mirror(anchors: &[(usize, i64)]) -> Vec<(usize, i64)> {
    anchors.iter().map(|(i, p)| (*i, 2000 - p)).collect()
}

/// sTF 1H view `[lo, hi]` (e8), parent `level_id`.
pub fn view(level_id: u64, lo: Px, hi: Px, grade: Grade, a_s: f64) -> Fallible<ZoneView> {
    Ok(ZoneView::try_from(ZoneViewFields {
        view_id: ViewId {
            level_id: LevelId(level_id),
            sub_index: 0,
        },
        stf: Tf::H1,
        lo,
        hi,
        mid: Px(lo.0 + (hi.0 - lo.0) / 2),
        a_s_f64: a_s,
        grade,
        blocking: true,
        relative_position: RelativePosition::Above,
    })?)
}
