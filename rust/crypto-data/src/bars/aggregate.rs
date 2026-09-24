//! Pure folds of source minutes into one derived interval: OHLCV, data revision, coverage,
//! status and `late` (rules: the `bars` module docs). No IO.
use std::collections::BTreeMap;

use crypto_domain::bar::{Bar, BarFields, SeriesId};
use crypto_domain::num::{Dur, NumError, Px, Ts, Vol};
use crypto_domain::time::Tf;

use super::{BarError, BarStatus, Coverage, DerivedInterval, EmptyIntervalSemantics};

/// Identity and empty-interval rule of the derived series being built.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct DerivedTarget {
    pub(crate) series_id: SeriesId,
    pub(crate) semantics: EmptyIntervalSemantics,
}

/// Running OHLCV, minute count and data revision of consecutive source minutes.
#[derive(Debug, Clone, Copy)]
struct Fold {
    open: Px,
    high: Px,
    low: Px,
    close: Px,
    volume: Vol,
    present: u32,
    /// Sum of (1 + `bar_source_revision`) over the folded minutes.
    revision: u32,
}

fn overflow(op: &'static str) -> BarError {
    BarError::Num(NumError::Overflow { op })
}

impl Fold {
    fn of_minute(bar: &Bar) -> Result<Fold, BarError> {
        Ok(Fold {
            open: bar.open,
            high: bar.high,
            low: bar.low,
            close: bar.close,
            volume: bar.volume,
            present: 1,
            revision: bar
                .bar_source_revision
                .checked_add(1)
                .ok_or_else(|| overflow("derived revision"))?,
        })
    }
}

/// `folded` followed by the later part `next`.
fn compute_merged(folded: Option<Fold>, next: Fold) -> Result<Option<Fold>, BarError> {
    let Some(earlier) = folded else {
        return Ok(Some(next));
    };
    Ok(Some(Fold {
        open: earlier.open,
        high: earlier.high.max(next.high),
        low: earlier.low.min(next.low),
        close: next.close,
        volume: earlier.volume.checked_add(next.volume)?,
        present: earlier
            .present
            .checked_add(next.present)
            .ok_or_else(|| overflow("present minutes"))?,
        revision: earlier
            .revision
            .checked_add(next.revision)
            .ok_or_else(|| overflow("derived revision"))?,
    }))
}

/// Fold of the minutes opening in `[from, until)`; `None` when there is none.
fn compute_minute_fold(
    minutes: &BTreeMap<Ts, Bar>,
    from: Ts,
    until: Ts,
) -> Result<Option<Fold>, BarError> {
    if from >= until {
        return Ok(None);
    }
    minutes
        .range(from..until)
        .try_fold(None, |folded, (_, bar)| {
            compute_merged(folded, Fold::of_minute(bar)?)
        })
}

/// MO1 = the month's D1 folds re-aggregated (OBS-02). Each day is folded exactly as its D1 bar is
/// built, so OHLCV, coverage and revision equal the month's D1 series re-aggregated. Minutes at or
/// after `until` are not read.
fn compute_month_fold(
    minutes: &BTreeMap<Ts, Bar>,
    open: Ts,
    until: Ts,
) -> Result<Option<Fold>, BarError> {
    let mut folded = None;
    let mut day = open;
    while day < until {
        let day_close = Tf::D1.bar_close(day)?;
        if let Some(day_fold) = compute_minute_fold(minutes, day, day_close.min(until))? {
            folded = compute_merged(folded, day_fold)?;
        }
        day = day_close;
    }
    Ok(folded)
}

/// Minutes in `[open, close)`; both lie on the 1m grid.
fn compute_minute_count(open: Ts, close: Ts) -> Result<u32, BarError> {
    let span = close.duration_since(open)?;
    u32::try_from(span.0 / Dur::MINUTE.0).map_err(|_| overflow("interval minutes"))
}

/// Status of the interval closing at `close`, seen at barrier `boundary` (module rules).
fn evaluate_status(
    close: Ts,
    boundary: Ts,
    semantics: EmptyIntervalSemantics,
    coverage: Coverage,
) -> BarStatus {
    if close > boundary {
        BarStatus::Provisional
    } else if coverage.is_complete() || semantics == EmptyIntervalSemantics::NoTrade {
        BarStatus::Finalized
    } else {
        // One GAP minute is enough; `# unverified initial` for D1 · W1 · MO1 (module rules).
        BarStatus::Gapped
    }
}

/// The derived `tf` interval opening at `open` as seen at `boundary`: minutes before
/// `min(close, boundary)` only, `late = close < boundary`, not a revision; `None` when no source
/// minute falls inside.
pub(crate) fn compute_interval(
    minutes: &BTreeMap<Ts, Bar>,
    target: DerivedTarget,
    tf: Tf,
    open: Ts,
    boundary: Ts,
) -> Result<Option<DerivedInterval>, BarError> {
    let close = tf.bar_close(open)?;
    let until = close.min(boundary);
    let folded = match tf {
        Tf::MO1 => compute_month_fold(minutes, open, until)?,
        _ => compute_minute_fold(minutes, open, until)?,
    };
    let Some(fold) = folded else {
        return Ok(None);
    };
    let coverage = Coverage {
        present: fold.present,
        expected: compute_minute_count(open, close)?,
    };
    let status = evaluate_status(close, boundary, target.semantics, coverage);
    let late = close < boundary;
    let bar = Bar::try_from(BarFields {
        series_id: target.series_id,
        tf,
        open_time: open,
        open: fold.open,
        high: fold.high,
        low: fold.low,
        close: fold.close,
        volume: fold.volume,
        finalized: status == BarStatus::Finalized,
        bar_source_revision: fold.revision,
        late,
    })?;
    Ok(Some(DerivedInterval {
        series_id: target.series_id,
        tf,
        open_time: open,
        late,
        revises: false,
        coverage,
        status,
        bar: Some(bar),
    }))
}

/// Record of a GAP interval that closed by `boundary` without any source minute.
pub(crate) fn build_gap(
    target: DerivedTarget,
    tf: Tf,
    open: Ts,
    boundary: Ts,
) -> Result<DerivedInterval, BarError> {
    let close = tf.bar_close(open)?;
    Ok(DerivedInterval {
        series_id: target.series_id,
        tf,
        open_time: open,
        late: close < boundary,
        revises: false,
        coverage: Coverage {
            present: 0,
            expected: compute_minute_count(open, close)?,
        },
        status: BarStatus::Gapped,
        bar: None,
    })
}
