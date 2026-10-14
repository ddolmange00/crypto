//! Identity-drift guard of the book (lead decision 2026-09-26; module doc of `lsm`). A view id of a
//! rolling member slot can re-point to a band disjoint from the one its track is bound to; the
//! track then expires (LEVEL_EXPIRE, row L18) and a fresh IDLE track binds to the new band, so an
//! approach side or role recorded on the old band never carries over. Frozen episodes are never
//! re-pointed (I3): the test runs when the track is (again) IDLE / APPROACHING.
use crypto_domain::bar::Bar;
use crypto_domain::level::{LevelEvent, LsmPhase};

use super::work::is_branch_verdict;
use super::{BoundBand, LevelTrack, LsmContext, LsmError, LsmOutput, StfClose, Work};
use super::{create_level_track, lsm_on_stf_close, validate_step};
use crate::policy::LsmPolicy;
use crate::views::ViewEntry;

fn is_live(phase: LsmPhase) -> bool {
    matches!(phase, LsmPhase::Idle | LsmPhase::Approaching)
}

/// One track at one sTF close: the track after it, its events, and the final state of the track
/// it replaced (EXPIRED) when the drift guard re-bound the view to a fresh track.
pub(super) struct TrackClose {
    pub(super) track: LevelTrack,
    pub(super) events: Vec<LevelEvent>,
    pub(super) replaced: Option<LevelTrack>,
}

impl TrackClose {
    fn kept((track, events): LsmOutput) -> TrackClose {
        TrackClose {
            track,
            events,
            replaced: None,
        }
    }
}

/// One track at one sTF close with the drift guard around [`lsm_on_stf_close`].
pub(super) fn apply_track_close(
    track: &LevelTrack,
    view: Option<&ViewEntry>,
    close: StfClose<'_>,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<TrackClose, LsmError> {
    let (StfClose::Closed { bar, .. }, Some(view)) = (close, view) else {
        return lsm_on_stf_close(track, view, close, ctx, policy).map(TrackClose::kept);
    };
    let close_time = bar.close_time()?;
    if track
        .progress
        .last_stf_close
        .is_some_and(|t| close_time <= t)
    {
        return lsm_on_stf_close(track, Some(view), close, ctx, policy).map(TrackClose::kept);
    }
    let band = BoundBand::read_view(view);
    let bound = track.progress.bound;
    if is_live(track.state.phase) && bound.is_some_and(|b| b.is_disjoint(&band)) {
        return transition_to_rebound_track(track, Vec::new(), view, bar, (ctx, policy));
    }
    let frozen = track.state.geom.filter(|_| !is_live(track.state.phase));
    let (mut next, events) = lsm_on_stf_close(track, Some(view), close, ctx, policy)?;
    if next.state.phase == LsmPhase::Expired && track.state.phase != LsmPhase::Expired {
        // Expired on a vanished / disjoint zone while its id is in this revision: re-bind now.
        let fresh = create_rebound_track(&next, view, bar)?;
        return Ok(TrackClose {
            track: fresh,
            events,
            replaced: Some(next),
        });
    }
    if !is_live(next.state.phase) || next.progress.expire_next_close {
        // A verdict on the frozen band keeps the track one close (L19, G-1); a re-bind waits too.
        return Ok(TrackClose::kept((next, events)));
    }
    let frozen_band = frozen.map(|geom| BoundBand {
        lo: geom.lo,
        hi: geom.hi,
    });
    if frozen_band.is_some_and(|f| f.is_disjoint(&band)) {
        if events.iter().any(|event| is_branch_verdict(event.kind)) {
            // The verdict on the frozen band acts first; the re-bind and its LEVEL_EXPIRE wait one
            // close (L19 · G-1, `LsmProgress::expire_next_close`). The disjoint view counts as a
            // vanished zone for this track (L19), so the expiry is pending until then.
            next.state.pending_expire = true;
            next.progress.expire_next_close = true;
            return Ok(TrackClose::kept((next, events)));
        }
        return transition_to_rebound_track(&next, events, view, bar, (ctx, policy));
    }
    next.progress.bound = Some(band);
    Ok(TrackClose::kept((next, events)))
}

/// Expires `track` (after `events` of this close) and re-binds `view` to a fresh track.
fn transition_to_rebound_track(
    track: &LevelTrack,
    mut events: Vec<LevelEvent>,
    view: &ViewEntry,
    bar: &Bar,
    (ctx, policy): (&LsmContext, &LsmPolicy),
) -> Result<TrackClose, LsmError> {
    let (expired, fresh, emitted) = expire_for_rebind(track, view, bar, ctx, policy)?;
    events.extend(emitted);
    Ok(TrackClose {
        track: fresh,
        events,
        replaced: Some(expired),
    })
}

/// LEVEL_EXPIRE (row L18; silent when `track` never emitted) for `track`, then a fresh IDLE track
/// of `view` bound to its band (new `track_id`); `episode_id` and `break_id` continue,
/// `role_history` does not.
pub fn apply_identity_drift(
    track: &LevelTrack,
    view: &ViewEntry,
    bar: &Bar,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<LsmOutput, LsmError> {
    let (_, fresh, events) = expire_for_rebind(track, view, bar, ctx, policy)?;
    Ok((fresh, events))
}

/// The expired final state of `track`, the fresh track of `view`, and the expiry events.
fn expire_for_rebind(
    track: &LevelTrack,
    view: &ViewEntry,
    bar: &Bar,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<(LevelTrack, LevelTrack, Vec<LevelEvent>), LsmError> {
    validate_step(track, ctx, policy)?;
    let mut work = Work {
        track: track.clone(),
        events: Vec::new(),
        bar_ref: bar.bar_ref()?,
        available_at: ctx.available_at,
        tick: ctx.tick,
        policy,
        resolved_touch: None,
    };
    work.expire()?;
    let fresh = create_rebound_track(track, view, bar)?;
    Ok((work.track, fresh, work.events))
}

/// Fresh IDLE track of `view` after `previous` (its own `track_id`): `episode_id` and `break_id`
/// continue, `role_history` does not.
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
