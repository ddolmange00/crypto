//! Identity-drift guard of the book (lead decision 2026-09-26; module doc of `lsm`). A view id of a
//! rolling member slot can re-point to a band disjoint from the one its track is bound to; the
//! track then expires (LEVEL_EXPIRE, row L18) and a fresh IDLE track binds to the new band, so an
//! approach side or role recorded on the old band never carries over. Frozen episodes are never
//! re-pointed (I3): the test runs when the track is (again) IDLE / APPROACHING.
use crypto_domain::bar::Bar;
use crypto_domain::level::{LsmPhase, LsmRow};

use super::{BoundBand, LevelTrack, LsmContext, LsmError, LsmOutput, Qualifiers, StfClose, Work};
use super::{create_level_track, lsm_on_stf_close, validate_step};
use crate::policy::LsmPolicy;
use crate::views::ViewEntry;

fn is_live(phase: LsmPhase) -> bool {
    matches!(phase, LsmPhase::Idle | LsmPhase::Approaching)
}

/// One track at one sTF close with the drift guard around [`lsm_on_stf_close`].
pub(super) fn apply_track_close(
    track: &LevelTrack,
    view: Option<&ViewEntry>,
    close: StfClose<'_>,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<LsmOutput, LsmError> {
    let (StfClose::Closed { bar, .. }, Some(view)) = (close, view) else {
        return lsm_on_stf_close(track, view, close, ctx, policy);
    };
    let close_time = bar.close_time()?;
    if track
        .progress
        .last_stf_close
        .is_some_and(|t| close_time <= t)
    {
        return lsm_on_stf_close(track, Some(view), close, ctx, policy);
    }
    let band = BoundBand::read_view(view);
    let bound = track.progress.bound;
    if is_live(track.state.phase) && bound.is_some_and(|b| b.is_disjoint(&band)) {
        return apply_identity_drift(track, view, bar, ctx, policy);
    }
    let frozen = track.state.geom.filter(|_| !is_live(track.state.phase));
    let (mut next, mut events) = lsm_on_stf_close(track, Some(view), close, ctx, policy)?;
    if next.state.phase == LsmPhase::Expired && track.state.phase != LsmPhase::Expired {
        // Expired on a vanished / disjoint zone while its id is in this revision: re-bind now.
        return Ok((create_rebound_track(&next, view, bar)?, events));
    }
    if !is_live(next.state.phase) {
        return Ok((next, events));
    }
    let frozen_band = frozen.map(|geom| BoundBand {
        lo: geom.lo,
        hi: geom.hi,
    });
    if frozen_band.is_some_and(|f| f.is_disjoint(&band)) {
        let (fresh, expired) = apply_identity_drift(&next, view, bar, ctx, policy)?;
        events.extend(expired);
        return Ok((fresh, events));
    }
    next.progress.bound = Some(band);
    Ok((next, events))
}

/// LEVEL_EXPIRE (row L18) for `track`, then a fresh IDLE track of `view` bound to its band;
/// `episode_id` and `break_id` continue, `role_history` does not.
pub fn apply_identity_drift(
    track: &LevelTrack,
    view: &ViewEntry,
    bar: &Bar,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<LsmOutput, LsmError> {
    validate_step(track, ctx, policy)?;
    let mut work = Work {
        track: track.clone(),
        events: Vec::new(),
        bar_ref: bar.bar_ref()?,
        available_at: ctx.available_at,
        tick: ctx.tick,
        policy,
    };
    work.record(LsmRow::L18, Qualifiers::default())?;
    Ok((create_rebound_track(track, view, bar)?, work.events))
}

/// Fresh IDLE track of `view` after `previous`: `episode_id` and `break_id` continue (unique
/// keys), `role_history` does not.
fn create_rebound_track(
    previous: &LevelTrack,
    view: &ViewEntry,
    bar: &Bar,
) -> Result<LevelTrack, LsmError> {
    let mut fresh = create_level_track(view, bar)?;
    fresh.state.episode_id = previous.state.episode_id;
    fresh.state.break_id = previous.state.break_id;
    Ok(fresh)
}
