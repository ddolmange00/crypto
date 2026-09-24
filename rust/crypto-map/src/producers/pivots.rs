//! Confirmed swing pivots (STRATEGY §3 OBS-03 #1 "좌·우 k 확인봉이 닫힌 뒤에만 피벗", T02): the Rust
//! twin of Arm A `market_data/indicators.py` `confirmed_swing_highs` / `confirmed_swing_lows` —
//! bar `i` is a pivot high when its high is strictly above the highs of the `k` bars on each side
//! (pivot low: low strictly below), ties abstain, and only `i <= len − 1 − k` can be confirmed.
//! The pivot exists from the close of bar `i + k` (OBS-04 PIT 표: `available_at` = k-th right
//! confirming close) and `formed_at` is the open of bar `i`.
use crypto_domain::bar::Bar;
use crypto_domain::num::Px;

use super::observation::{MemberBand, MemberKey, Observation, PivotSide, PivotTrack, Timeline};
use super::series::TfSeries;
use crate::member::{AnchorKind, MemberSource};

/// One confirmed pivot of a series.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ConfirmedPivot {
    pub index: usize,
    pub high: bool,
    pub price: Px,
}

/// Every confirmed pivot of `bars` in time order (high before low on an outside bar). `k = 0` has
/// no neighbours and yields nothing.
pub fn compute_confirmed_pivots(bars: &[Bar], k: usize) -> Vec<ConfirmedPivot> {
    let mut pivots = Vec::new();
    if k == 0 || bars.len() <= 2 * k {
        return pivots;
    }
    for index in k..bars.len() - k {
        let bar = &bars[index];
        let neighbours = || {
            bars[index - k..index]
                .iter()
                .chain(&bars[index + 1..=index + k])
        };
        if neighbours().all(|other| bar.high > other.high) {
            pivots.push(ConfirmedPivot {
                index,
                high: true,
                price: bar.high,
            });
        }
        if neighbours().all(|other| bar.low < other.low) {
            pivots.push(ConfirmedPivot {
                index,
                high: false,
                price: bar.low,
            });
        }
    }
    pivots
}

/// Records the confirmed pivots of `series` as members (PH HIGH, PL LOW). A pivot whose confirming
/// bar has no ATR yet (series warm-up) has no scale and is counted as unscaled.
pub(crate) fn record_pivots(timeline: &mut Timeline, series: &TfSeries<'_>, k: usize) {
    for pivot in compute_confirmed_pivots(series.bars, k) {
        // `compute_confirmed_pivots` only returns `index + k < len`.
        let confirm_index = pivot.index + k;
        let Some(atr) = series.atr[confirm_index] else {
            timeline.record_unscaled(1);
            continue;
        };
        let bar = &series.bars[pivot.index];
        let (side, kind) = if pivot.high {
            (PivotSide::High, AnchorKind::High)
        } else {
            (PivotSide::Low, AnchorKind::Low)
        };
        timeline.record(Observation {
            key: MemberKey {
                source: MemberSource::SwingPivot,
                tf: series.tf,
                formed_at: bar.open_time,
                kind,
                ordinal: 0,
            },
            anchor: pivot.price,
            available_at: series.closes[confirm_index],
            retires_at: None,
            atr,
            band: MemberBand::Swing,
            reference_close: bar.close,
            pivot: Some(PivotTrack {
                side,
                index: pivot.index,
                confirm_index,
            }),
        });
    }
}
