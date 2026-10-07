//! Daily naked POC (STRATEGY §3 OBS-03 #4): semantics of Arm A `structure/naked_poc.py:135-188` —
//! the POC of every complete UTC-day session of closed 1H bars (sessions whose profile abstains are
//! skipped), band = the POC bin `[poc − bin/2, poc + bin/2]`, published at the session close
//! (OBS-04 PIT 표), and naked until the first later 1H bar whose range overlaps the band
//! (`low <= band.high ∧ high >= band.low`); the member retires at that bar's close. CENTER, a
//! target candidate, never blocking (OBS-04 blocking table).
//!
//! Differences from Arm A: no `naked_poc_max_age_sessions` expiry (the canon has none; the D1
//! `map.lookback` of the views bounds the age). Arm A's UNKNOWN state (the hourly future after the
//! session is not contiguous) is the GAPPED rule here: whether the POC was visited during a GAPPED
//! or missing hour is unknown, so the member retires at the close of the first missing 1H interval
//! after the session unless a visit came first; it is never assumed unvisited.
use crypto_domain::num::{Px, Rounding, Ts};
use crypto_domain::time::Tf;

use super::ProducerError;
use super::observation::{MemberBand, MemberKey, Observation, Timeline};
use super::series::TfSeries;
use super::volume::SessionProfile;
use crate::member::{AnchorKind, MemberSource};

pub(super) struct NakedObservation {
    pub observation: Observation,
    pub band_low: f64,
    pub band_high: f64,
}

/// Records one naked-POC member per D1 session of `sessions` (profiled from `h1`), scaled by the
/// D1 ATR at the session close.
pub(crate) fn record_naked_pocs(
    timeline: &mut Timeline,
    sessions: &[SessionProfile],
    h1: &TfSeries<'_>,
    d1: &TfSeries<'_>,
) -> Result<(), ProducerError> {
    for session in sessions {
        let Some(NakedObservation {
            mut observation,
            band_low,
            band_high,
        }) = build_naked_observation(session, d1)?
        else {
            timeline.record_unscaled(session.close, 1);
            continue;
        };
        let visited_at = find_first_visit(h1, session.last_index, band_low, band_high);
        let unknown_at = h1.first_hole_after(session.last_index)?;
        observation.retires_at = match (visited_at, unknown_at) {
            (Some(visit), Some(hole)) => Some(visit.min(hole)),
            (visit, hole) => visit.or(hole),
        };
        timeline.record(observation);
    }
    Ok(())
}

/// Same anchor/band for batch and incremental publication. Keep raw profile bounds for visits:
/// rounded e8 display bands must not expand the interval used by the existing visit predicate.
pub(super) fn build_naked_observation(
    session: &SessionProfile,
    d1: &TfSeries<'_>,
) -> Result<Option<NakedObservation>, ProducerError> {
    let Some(atr) = d1.atr_at(session.close)? else {
        return Ok(None);
    };
    let half = session.profile.bin_size / 2.0;
    let (band_low, band_high) = (session.profile.poc - half, session.profile.poc + half);
    Ok(Some(NakedObservation {
        observation: Observation {
            key: MemberKey {
                source: MemberSource::NakedPoc,
                tf: Tf::D1,
                formed_at: session.open,
                kind: AnchorKind::Center,
                ordinal: 0,
            },
            anchor: Px::from_stat(session.profile.poc, Rounding::Floor)?,
            available_at: session.close,
            retires_at: None,
            atr,
            band: MemberBand::Fixed {
                lo: Px::from_stat(band_low, Rounding::Floor)?,
                hi: Px::from_stat(band_high, Rounding::Ceil)?,
            },
            reference_close: session.reference_close,
            pivot: None,
        },
        band_low,
        band_high,
    }))
}

/// Close of the first 1H bar after `last_index` whose range overlaps `[band_low, band_high]`.
fn find_first_visit(
    h1: &TfSeries<'_>,
    last_index: usize,
    band_low: f64,
    band_high: f64,
) -> Option<Ts> {
    let first_future = last_index + 1;
    h1.bars.get(first_future..).and_then(|future| {
        future
            .iter()
            .position(|bar| bar.low.to_f64() <= band_high && bar.high.to_f64() >= band_low)
            .map(|offset| h1.closes[first_future + offset])
    })
}
