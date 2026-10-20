//! Range rows on an intrabar bar (STRATEGY §3 OBS-05 L01 · L02 · L16 and the `departure_ok` run;
//! 가격 원천 "APPROACH·TOUCH·재접촉 분리 = 확정 1m 봉 범위, 결손이면 5m, 그것도 없으면 sTF 봉 범위").
use crypto_domain::level::{EpisodeGeom, LevelEventKind, LsmPhase, LsmRow};

use super::geometry::{self, PriceRange};
use super::work::ZoneSource;
use super::{LsmError, Qualifiers, Work, input_error};

/// Range rows of the track's phase; `coarse` = a 5m bar or the sTF range fallback.
pub(super) fn apply_range_rows(
    work: &mut Work<'_>,
    source: ZoneSource<'_>,
    range: &PriceRange,
    coarse: bool,
) -> Result<(), LsmError> {
    if work.track.progress.expire_next_close {
        // The zone completes its expiry at the next close (L19): no range row on it.
        return Ok(());
    }
    match work.track.state.phase {
        LsmPhase::Idle | LsmPhase::Approaching => {
            let rule = "an IDLE / APPROACHING zone is in the view revision in force";
            let geom = work.read_zone_geom(source)?.ok_or(input_error(rule))?;
            if work.track.progress.awaiting_departure {
                // G-4: born on the price — no row until a bar leaves the band. The side it left to
                // is the approach side from then on (the creation guess `close <= mid` could be the
                // far side; 2026-10-19 pre-build review). No event: the role was never read.
                if let Some(side) = geometry::read_departure_side(range, geom.lo, geom.hi) {
                    work.track.progress.awaiting_departure = false;
                    work.track.state.a = side;
                }
                return Ok(());
            }
            apply_approach_rows(work, geom, range)
        }
        LsmPhase::Held => apply_retouch_rows(work, source, range, coarse),
        LsmPhase::BrokenProv => update_departure(work, range, coarse),
        LsmPhase::Testing | LsmPhase::Expired => Ok(()),
    }
}

/// L02 (range meets the band) before L01 (close within `n_arm · A` of the band, from IDLE).
fn apply_approach_rows(
    work: &mut Work<'_>,
    geom: EpisodeGeom,
    range: &PriceRange,
) -> Result<(), LsmError> {
    let (lo, hi) = (geom.lo, geom.hi);
    let a = work.track.state.a;
    if geometry::is_range_touching(range, lo, hi) {
        let from_idle = work.track.state.phase == LsmPhase::Idle;
        work.start_episode(geom, LsmPhase::Testing)?;
        work.record_touch_id()?;
        let kinds: &[LevelEventKind] = if from_idle {
            LsmRow::L02.emitted_kinds()
        } else {
            &[LevelEventKind::Touch]
        };
        return work.record_kinds(LsmRow::L02, kinds, Qualifiers::default());
    }
    // A bar wholly on the far side of `a` came through a hole: the close decides L03 / L21.
    if geometry::evaluate_price_side(range.close, lo, hi) != Some(a) {
        return Ok(());
    }
    let arm = geometry::compute_a_multiple(work.policy.n_arm, geom.a_f64)?;
    let near = geometry::compute_band_distance(range.close, lo, hi) <= i128::from(arm.0);
    if work.track.state.phase == LsmPhase::Idle && near {
        work.track.state.phase = LsmPhase::Approaching;
        work.record(LsmRow::L01, Qualifiers::default())?;
    }
    Ok(())
}

/// L16: after the separation run, a bar meeting the frozen band starts a new TESTING episode.
fn apply_retouch_rows(
    work: &mut Work<'_>,
    source: ZoneSource<'_>,
    range: &PriceRange,
    coarse: bool,
) -> Result<(), LsmError> {
    let geom = work.frozen_geom()?;
    let a = work.track.state.a;
    if geometry::is_range_touching(range, geom.lo, geom.hi) {
        let separated = work.track.progress.separated;
        work.track.progress.separation = super::BarRun::default();
        if !separated {
            return Ok(());
        }
        let Some(next_geom) = work.read_refreeze_geom(source)? else {
            return Ok(());
        };
        work.start_episode(next_geom, LsmPhase::Testing)?;
        work.record_touch_id()?;
        let state = &mut work.track.state;
        state.retest_count = state.retest_count.saturating_add(1);
        let q = Qualifiers {
            retest: true,
            ..Qualifiers::default()
        };
        return work.record(LsmRow::L16, q);
    }
    let progress = &mut work.track.progress;
    if geometry::is_range_outside_on_side(range, geom.lo, geom.hi, a) {
        progress.separation.record_bar(coarse);
        if progress.separation.is_complete(work.policy) {
            progress.separated = true;
        }
    } else {
        progress.separation = super::BarRun::default();
    }
    Ok(())
}

/// `departure_ok` (OBS-05 "형태"): consecutive bars wholly past the retest band after the break.
fn update_departure(work: &mut Work<'_>, range: &PriceRange, coarse: bool) -> Result<(), LsmError> {
    let geom = work.frozen_geom()?;
    let band = geometry::compute_a_multiple(work.policy.retest_band_k, geom.a_f64)?;
    let a = work.track.state.a;
    let progress = &mut work.track.progress;
    if geometry::is_range_past_retest_band(range, &geom, a, band) {
        progress.departure.record_bar(coarse);
        if progress.departure.is_complete(work.policy) {
            work.track.state.departure_ok = true;
        }
    } else {
        progress.departure = super::BarRun::default();
    }
    Ok(())
}
