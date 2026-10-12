//! Confirmed swing pivots (STRATEGY §3 OBS-03 #1 "좌·우 k 확인봉이 닫힌 뒤에만 피벗", T02): the Rust
//! twin of Arm A `market_data/indicators.py` `confirmed_swing_highs` / `confirmed_swing_lows` —
//! bar `i` is a pivot high when its high is strictly above the highs of the `k` bars on each side
//! (pivot low: low strictly below), ties abstain, and only `i <= len − 1 − k` can be confirmed.
//! The pivot exists from the close of bar `i + k` (OBS-04 PIT 표: `available_at` = k-th right
//! confirming close) and `formed_at` is the open of bar `i`. GAPPED rule: pivots are found within
//! each run of contiguous bars only, so a pivot whose `2k + 1` window holds a GAPPED or missing
//! interval is not formed (the hole is never bridged); every other pivot is unchanged.
use crypto_domain::bar::Bar;
use crypto_domain::num::{Dur, Px, Ts};

use super::ProducerError;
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
/// no neighbours and yields nothing. Gapped or mixed/provisional windows cannot confirm a pivot.
pub fn compute_confirmed_pivots(bars: &[Bar], k: usize) -> Vec<ConfirmedPivot> {
    let mut pivots = Vec::new();
    let Some(width) = pivot_window_width(k) else {
        return pivots;
    };
    if bars.len() < width {
        return pivots;
    }
    let mut run_start = 0;
    for confirm in 0..bars.len() {
        if confirm > 0 && !is_adjacent_finalized(&bars[confirm - 1], &bars[confirm]) {
            run_start = confirm;
        }
        if confirm + 1 - run_start < width {
            continue;
        }
        let index = confirm - k;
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

/// Whether the last bar has its actual consecutive 2k+1 finalized confirmation window.
/// Callers still own the decision-time boundary; this does not make a future bar available.
pub fn is_pivot_confirmation_observed(bars: &[Bar], k: usize) -> bool {
    pivot_window_width(k)
        .and_then(|width| bars.len().checked_sub(width))
        .is_some_and(|start| {
            bars[start..]
                .windows(2)
                .all(|pair| is_adjacent_finalized(&pair[0], &pair[1]))
        })
}

fn pivot_window_width(k: usize) -> Option<usize> {
    if k == 0 {
        return None;
    }
    k.checked_mul(2)?.checked_add(1)
}

fn is_adjacent_finalized(left: &Bar, right: &Bar) -> bool {
    left.finalized
        && right.finalized
        && left.series_id == right.series_id
        && left.tf == right.tf
        && left.close_time().ok() == Some(right.open_time)
}

/// Records the confirmed pivots of `series` as members (PH HIGH, PL LOW), run by run (module
/// docs). A pivot whose confirming bar has no ATR (series warm-up, or the bar right after a hole)
/// has no scale and is counted as unscaled. `lifetime` = `Some(d)` retires each pivot at
/// `formed_at + d` (15m tier, `super` module decision 7); `None` = live through the history.
pub(crate) fn record_pivots(
    timeline: &mut Timeline,
    series: &TfSeries<'_>,
    k: usize,
    lifetime: Option<Dur>,
) -> Result<(), ProducerError> {
    record_pivots_after(timeline, series, (k, lifetime), None)
}

/// Records only pivots whose confirming close is strictly after `after`. The bounded overlap
/// preserves the full confirmation window and maps every pivot back to its global series index.
pub(crate) fn record_pivots_after(
    timeline: &mut Timeline,
    series: &TfSeries<'_>,
    (k, lifetime): (usize, Option<Dur>),
    after: Option<Ts>,
) -> Result<(), ProducerError> {
    let Some(width) = pivot_window_width(k) else {
        return Ok(());
    };
    let Some(after) = after else {
        for run in series.runs() {
            let offset = run.start;
            for pivot in compute_confirmed_pivots(&series.bars[run], k) {
                record_pivot(
                    timeline,
                    series,
                    (k, lifetime),
                    ConfirmedPivot {
                        index: pivot.index + offset,
                        ..pivot
                    },
                )?;
            }
        }
        return Ok(());
    };
    let first_new = series.closes.partition_point(|close| *close <= after);
    if first_new == series.bars.len() {
        return Ok(());
    }
    let offset = first_new.saturating_sub(width - 1);
    let pivots = compute_confirmed_pivots(&series.bars[offset..], k)
        .into_iter()
        .map(|pivot| ConfirmedPivot {
            index: pivot.index + offset,
            ..pivot
        })
        .filter(|pivot| pivot.index + k >= first_new);
    for pivot in pivots {
        record_pivot(timeline, series, (k, lifetime), pivot)?;
    }
    Ok(())
}

fn record_pivot(
    timeline: &mut Timeline,
    series: &TfSeries<'_>,
    (k, lifetime): (usize, Option<Dur>),
    pivot: ConfirmedPivot,
) -> Result<(), ProducerError> {
    // `compute_confirmed_pivots` only returns `index + k` inside a contiguous run.
    let confirm_index = pivot.index + k;
    let Some(atr) = series.atr[confirm_index] else {
        timeline.record_unscaled(series.closes[confirm_index], 1);
        return Ok(());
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
        retires_at: match lifetime {
            Some(lifetime) => Some(bar.open_time.checked_add(lifetime)?),
            None => None,
        },
        atr,
        band: MemberBand::Swing,
        reference_close: bar.close,
        pivot: Some(PivotTrack {
            side,
            index: pivot.index,
            confirm_index,
        }),
    });
    Ok(())
}
