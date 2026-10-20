//! Close rows on an sTF close (STRATEGY §3 OBS-05 L03~L15 · L17~L21; 가격 원천 "HELD·CLOSE_BREAK·
//! ACCEPT·BREAK_FAIL·LEAVE·DEPART = sTF 확정 종가(+ 그 봉 고저)"). One close-based row per zone per
//! bar; the order inside each phase is the table's precedence (module doc of `lsm`).
use crypto_domain::bar::Bar;
use crypto_domain::level::{LsmPhase, LsmRow, RoleChange};
use crypto_domain::time::Tf;

use super::geometry::{self, CloseBand, PriceRange};
use super::work::ZoneSource;
use super::{LevelTrack, LsmContext, LsmError, LsmOutput, Qualifiers, RangeSource, Work};
use super::{input_error, intrabar, read_range};
use crate::policy::LsmPolicy;

/// One FINALIZED sTF bar: the range fallback (T61), the close rows, then the progress marks.
pub(super) fn apply_closed_bar(
    track: &LevelTrack,
    source: ZoneSource<'_>,
    bar: &Bar,
    range_source: RangeSource,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<LsmOutput, LsmError> {
    if bar.tf != track.state.stf || !bar.finalized {
        return Err(input_error(
            "sTF close is a finalized bar of the track's sTF",
        ));
    }
    let bar_ref = bar.bar_ref()?;
    let close_time = bar_ref.close_time;
    let p = &track.progress;
    if track.state.phase == LsmPhase::Expired || p.last_stf_close.is_some_and(|t| close_time <= t) {
        return Ok((track.clone(), Vec::new()));
    }
    if p.last_intrabar_close.is_some_and(|t| t > close_time) {
        return Err(input_error(
            "an sTF close is applied before the next bar's intrabar bars",
        ));
    }
    let stf_range = range_source == RangeSource::StfBar;
    if stf_range && p.last_intrabar_close.is_some_and(|t| t > bar.open_time) {
        return Err(input_error(
            "sTF range fallback only when no intrabar bar of it was applied",
        ));
    }
    let mut work = Work {
        track: track.clone(),
        events: Vec::new(),
        bar_ref,
        available_at: ctx.available_at,
        tick: ctx.tick,
        policy,
        resolved_touch: None,
    };
    let range = read_range(bar);
    if stf_range {
        intrabar::apply_range_rows(&mut work, source, &range, bar.tf != Tf::M1)?;
    }
    apply_close_rows(&mut work, source, &range)?;
    let progress = &mut work.track.progress;
    progress.prev_stf_close = Some(bar.close);
    progress.last_stf_close = Some(close_time);
    progress.last_intrabar_close = Some(close_time);
    Ok((work.track, work.events))
}

fn apply_close_rows(
    work: &mut Work<'_>,
    source: ZoneSource<'_>,
    range: &PriceRange,
) -> Result<(), LsmError> {
    if work.track.progress.expire_next_close {
        // L19 completion deferred from the verdict close (`Work::finish_result`).
        return work.expire();
    }
    let phase = work.track.state.phase;
    if source.is_absent() {
        return match phase {
            LsmPhase::Idle | LsmPhase::Approaching => work.expire(),
            LsmPhase::Expired => Ok(()),
            LsmPhase::Testing | LsmPhase::Held | LsmPhase::BrokenProv => {
                work.track.state.pending_expire = true;
                apply_frozen_rows(work, source, range)
            }
        };
    }
    match phase {
        LsmPhase::Idle | LsmPhase::Approaching => apply_live_rows(work, source, range),
        LsmPhase::Expired => Ok(()),
        LsmPhase::Testing | LsmPhase::Held | LsmPhase::BrokenProv => {
            apply_frozen_rows(work, source, range)
        }
    }
}

fn apply_frozen_rows(
    work: &mut Work<'_>,
    source: ZoneSource<'_>,
    range: &PriceRange,
) -> Result<(), LsmError> {
    match work.track.state.phase {
        LsmPhase::Testing => apply_testing_rows(work, range),
        LsmPhase::BrokenProv => apply_broken_rows(work, source, range),
        LsmPhase::Held => apply_held_rows(work, source, range),
        LsmPhase::Idle | LsmPhase::Approaching | LsmPhase::Expired => Ok(()),
    }
}

/// IDLE: L03 → L21. APPROACHING: L03 → L21 → L04. Geometry = the view revision of this close (or
/// the pinned geometry).
fn apply_live_rows(
    work: &mut Work<'_>,
    source: ZoneSource<'_>,
    range: &PriceRange,
) -> Result<(), LsmError> {
    let rule = "an IDLE / APPROACHING zone is in the view revision of this close";
    let geom = work.read_zone_geom(source)?.ok_or(input_error(rule))?;
    if work.track.progress.awaiting_departure {
        // G-4: born on the price — no close row until a bar leaves the band; the side it left to
        // is the approach side from then on (as `intrabar::apply_range_rows`).
        if let Some(side) = geometry::read_departure_side(range, geom.lo, geom.hi) {
            work.track.progress.awaiting_departure = false;
            work.track.state.a = side;
        }
        return Ok(());
    }
    let a = work.track.state.a;
    let prev_near_out =
        work.track.progress.prev_stf_close.is_some_and(|prev| {
            geometry::evaluate_close_band(prev, &geom, a) == CloseBand::NearOut
        });
    if prev_near_out && geometry::is_range_beyond(range, &geom, a) {
        work.start_episode(geom, LsmPhase::BrokenProv)?;
        work.start_break()?;
        work.record_touch_id()?;
        let q = Qualifiers {
            gapped: true,
            ..Qualifiers::default()
        };
        return work.record(LsmRow::L03, q);
    }
    if geometry::evaluate_close_band(range.close, &geom, a) == CloseBand::Beyond {
        let state = &mut work.track.state;
        state.a = geometry::flip_side(a);
        state.role_uncertain = true;
        return work.record(LsmRow::L21, Qualifiers::default());
    }
    if work.track.state.phase == LsmPhase::Approaching {
        let leave = geometry::compute_a_multiple(work.policy.n_leave, geom.a_f64)?;
        let distance = geometry::compute_band_distance(range.close, geom.lo, geom.hi);
        if distance > i128::from(leave.0) {
            work.end_episode(LsmPhase::Idle);
            return work.record(LsmRow::L04, Qualifiers::default());
        }
    }
    Ok(())
}

/// TESTING: L05 → L06 → dwell + 1 (L07 · L08) → L09.
fn apply_testing_rows(work: &mut Work<'_>, range: &PriceRange) -> Result<(), LsmError> {
    let geom = work.frozen_geom()?;
    let a = work.track.state.a;
    let band = geometry::evaluate_close_band(range.close, &geom, a);
    if band == CloseBand::Beyond {
        work.start_break()?;
        return work.record(LsmRow::L05, Qualifiers::default());
    }
    let shape = match band {
        CloseBand::NearOut => geometry::evaluate_held_shape(range, &geom, a, work.policy)?,
        _ => None,
    };
    if let Some(shape) = shape {
        work.enter_phase(LsmPhase::Held);
        let q = Qualifiers {
            held_shape: Some(shape),
            ..Qualifiers::default()
        };
        work.record(LsmRow::L06, q)?;
        return work.finish_result();
    }
    let state = &mut work.track.state;
    state.dwell = state.dwell.saturating_add(1);
    if state.dwell >= work.policy.test_dwell_max {
        work.end_episode(LsmPhase::Approaching);
        work.record(LsmRow::L09, Qualifiers::default())?;
        return work.finish_result();
    }
    Ok(())
}

/// BROKEN_PROV: L10 → L11 → L14 → L12 → L13.
fn apply_broken_rows(
    work: &mut Work<'_>,
    source: ZoneSource<'_>,
    range: &PriceRange,
) -> Result<(), LsmError> {
    let geom = work.frozen_geom()?;
    let a = work.track.state.a;
    let band = geometry::evaluate_close_band(range.close, &geom, a);
    if band == CloseBand::Beyond {
        let state = &mut work.track.state;
        state.accept_count = state.accept_count.saturating_add(1);
        if state.accept_count >= work.policy.accept_bars {
            return apply_accept(work, LsmRow::L10);
        }
        return Ok(());
    }
    if work.track.state.departure_ok && geometry::is_retest_hold(range, &geom, a, work.policy)? {
        return apply_accept(work, LsmRow::L11);
    }
    if matches!(band, CloseBand::NearOut | CloseBand::NearHalf) {
        return apply_break_fail(work, source);
    }
    let state = &mut work.track.state;
    state.dwell = state.dwell.saturating_add(1);
    if state.dwell >= work.policy.retest_dwell_max {
        work.enter_phase(LsmPhase::Testing);
        return work.record(LsmRow::L13, Qualifiers::default());
    }
    work.record(LsmRow::L12, Qualifiers::default())
}

/// L10 · L11: ACCEPT + ROLE_FLIP → IDLE with `a` reversed (Level 역할 불변식).
fn apply_accept(work: &mut Work<'_>, row: LsmRow) -> Result<(), LsmError> {
    let at = work.bar_ref.close_time;
    let state = &mut work.track.state;
    let tested = geometry::evaluate_tested_role(state.a);
    let from = state.role_history.last().map_or(tested, |change| change.to);
    let to = geometry::flip_role(tested);
    if from != to {
        state.role_history.push(RoleChange { at, from, to });
    }
    state.a = geometry::flip_side(state.a);
    state.role_uncertain = false;
    work.end_episode(LsmPhase::Idle);
    let q = Qualifiers {
        retest_hold: row == LsmRow::L11,
        ..Qualifiers::default()
    };
    work.record(row, q)?;
    work.finish_result()
}

/// L14: BREAK_FAIL → TESTING, new episode re-frozen from this close's revision, fail_count + 1.
fn apply_break_fail(work: &mut Work<'_>, source: ZoneSource<'_>) -> Result<(), LsmError> {
    let state = &mut work.track.state;
    state.fail_count = state.fail_count.saturating_add(1);
    match work.read_refreeze_geom(source)? {
        Some(geom) => {
            work.start_episode(geom, LsmPhase::Testing)?;
            work.record(LsmRow::L14, Qualifiers::default())
        }
        None => {
            work.enter_phase(LsmPhase::Testing);
            work.record(LsmRow::L14, Qualifiers::default())?;
            work.finish_result()
        }
    }
}

/// HELD: L15 (BEYOND close, new episode) → L17 (close beyond `n_leave · A` of the frozen band).
fn apply_held_rows(
    work: &mut Work<'_>,
    source: ZoneSource<'_>,
    range: &PriceRange,
) -> Result<(), LsmError> {
    let geom = work.frozen_geom()?;
    let a = work.track.state.a;
    if geometry::evaluate_close_band(range.close, &geom, a) == CloseBand::Beyond {
        let Some(next_geom) = work.read_refreeze_geom(source)? else {
            return work.expire();
        };
        work.start_episode(next_geom, LsmPhase::BrokenProv)?;
        work.start_break()?;
        work.record_touch_id()?;
        return work.record(LsmRow::L15, Qualifiers::default());
    }
    let leave = geometry::compute_a_multiple(work.policy.n_leave, geom.a_f64)?;
    let distance = geometry::compute_band_distance(range.close, geom.lo, geom.hi);
    if distance > i128::from(leave.0) {
        work.end_episode(LsmPhase::Idle);
        work.record(LsmRow::L17, Qualifiers::default())?;
        return work.finish_result();
    }
    Ok(())
}
