//! Period levels (STRATEGY §3 OBS-03 #3, "신규(단순)"): of every closed D1 · W1 · MO1 bar, the high
//! (PDH · PWH · PMH, `PeriodHigh` HIGH), the low (PDL · PWL · PML, `PeriodLow` LOW) and, for W1 and
//! MO1, the close (PWC · PMC, `PeriodClose` CENTER); the daily open is context only and the daily
//! close is not a canon level. A level is the previous period's ("직전 기간"): available at the
//! period close (OBS-04 PIT 표, D1 00:00 UTC · W1 Monday · MO1 1st) and superseded by the next
//! period close. Width = `max(tick, map.period_width × ATR_TF)` with the ATR of the period bar,
//! placed inward like the view bands (OBS-04 view step 5): HIGH `[p − w, p]`, LOW `[p, p + w]`,
//! CENTER `[p − w/2, p + w/2]`, lo floored and hi ceiled to e8 (§5-2).
//!
//! GAPPED rule: a GAPPED or missing period has no bar, so it produces no level; the previous
//! period's levels still retire at that period's close (grid), so the absence is visible and never
//! filled by older levels. The period after a hole has no ATR (its true range needs the missing
//! close): its levels are unscaled and counted, like the series warm-up.
use crypto_domain::num::{Px, Rate, Rounding, Ts};
use crypto_domain::time::Tf;

use super::ProducerError;
use super::observation::{MemberBand, MemberKey, Observation, Timeline};
use super::series::TfSeries;
use crate::member::{AnchorKind, MemberSource};

/// Records the period levels of every bar of `series` (D1, W1 or MO1).
pub(crate) fn record_period_levels(
    timeline: &mut Timeline,
    series: &TfSeries<'_>,
    tick: Px,
    period_width: Rate,
) -> Result<(), ProducerError> {
    record_period_levels_after(timeline, series, tick, period_width, None)
}

/// Records levels and unscaled counts only for period closes strictly after `after`.
pub(crate) fn record_period_levels_after(
    timeline: &mut Timeline,
    series: &TfSeries<'_>,
    tick: Px,
    period_width: Rate,
    after: Option<Ts>,
) -> Result<(), ProducerError> {
    let with_close = matches!(series.tf, Tf::W1 | Tf::MO1);
    let first = after.map_or(0, |at| series.closes.partition_point(|close| *close <= at));
    for (index, bar) in series.bars.iter().enumerate().skip(first) {
        let Some(atr) = series.atr[index] else {
            timeline.record_unscaled(series.closes[index], if with_close { 3 } else { 2 });
            continue;
        };
        let width = tick.to_f64().max(period_width.to_f64() * atr);
        let (high, low, close) = (bar.high, bar.low, bar.close);
        let mut levels = vec![
            (
                MemberSource::PeriodHigh,
                AnchorKind::High,
                high,
                Px::from_stat(high.to_f64() - width, Rounding::Floor)?,
                high,
            ),
            (
                MemberSource::PeriodLow,
                AnchorKind::Low,
                low,
                low,
                Px::from_stat(low.to_f64() + width, Rounding::Ceil)?,
            ),
        ];
        if with_close {
            let (lo, hi) = (close.to_f64() - width / 2.0, close.to_f64() + width / 2.0);
            let (lo, hi) = (
                Px::from_stat(lo, Rounding::Floor)?,
                Px::from_stat(hi, Rounding::Ceil)?,
            );
            levels.push((MemberSource::PeriodClose, AnchorKind::Center, close, lo, hi));
        }
        let retires_at = series.successor_close(series.closes[index])?;
        for (source, kind, anchor, lo, hi) in levels {
            timeline.record(Observation {
                key: MemberKey {
                    source,
                    tf: series.tf,
                    formed_at: bar.open_time,
                    kind,
                    ordinal: 0,
                },
                anchor,
                available_at: series.closes[index],
                retires_at,
                atr,
                band: MemberBand::Fixed { lo, hi },
                reference_close: close,
                pivot: None,
            });
        }
    }
    Ok(())
}
