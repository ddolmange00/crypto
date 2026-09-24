//! Daily naked POC (STRATEGY §3 OBS-03 #4): semantics of Arm A `structure/naked_poc.py:135-188` —
//! the POC of every complete UTC-day session of closed 1H bars (sessions whose profile abstains are
//! skipped), band = the POC bin `[poc − bin/2, poc + bin/2]`, published at the session close
//! (OBS-04 PIT 표), and naked until the first later 1H bar whose range overlaps the band
//! (`low <= band.high ∧ high >= band.low`); the member retires at that bar's close. CENTER, a
//! target candidate, never blocking (OBS-04 blocking table).
//!
//! Differences from Arm A: no `naked_poc_max_age_sessions` expiry (the canon has none; the D1
//! `map.lookback` of the views bounds the age) and no UNKNOWN state (input bars are contiguous).
use crypto_domain::num::{Px, Rounding};
use crypto_domain::time::Tf;

use super::ProducerError;
use super::observation::{MemberBand, MemberKey, Observation, Timeline};
use super::series::TfSeries;
use super::volume::SessionProfile;
use crate::member::{AnchorKind, MemberSource};

/// Records one naked-POC member per D1 session of `sessions` (profiled from `h1`), scaled by the
/// D1 ATR at the session close.
pub(crate) fn record_naked_pocs(
    timeline: &mut Timeline,
    sessions: &[SessionProfile],
    h1: &TfSeries<'_>,
    d1: &TfSeries<'_>,
) -> Result<(), ProducerError> {
    for session in sessions {
        let Some(atr) = d1.atr_at(session.close) else {
            timeline.record_unscaled(1);
            continue;
        };
        let half = session.profile.bin_size / 2.0;
        let (band_low, band_high) = (session.profile.poc - half, session.profile.poc + half);
        let first_future = session.last_index + 1;
        let visited_at = h1.bars.get(first_future..).and_then(|future| {
            future
                .iter()
                .position(|bar| bar.low.to_f64() <= band_high && bar.high.to_f64() >= band_low)
                .map(|offset| h1.closes[first_future + offset])
        });
        timeline.record(Observation {
            key: MemberKey {
                source: MemberSource::NakedPoc,
                tf: Tf::D1,
                formed_at: session.open,
                kind: AnchorKind::Center,
                ordinal: 0,
            },
            anchor: Px::from_stat(session.profile.poc, Rounding::Floor)?,
            available_at: session.close,
            retires_at: visited_at,
            atr,
            band: MemberBand::Fixed {
                lo: Px::from_stat(band_low, Rounding::Floor)?,
                hi: Px::from_stat(band_high, Rounding::Ceil)?,
            },
            reference_close: session.reference_close,
            pivot: None,
        });
    }
    Ok(())
}
