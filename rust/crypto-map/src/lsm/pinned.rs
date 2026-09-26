//! `lsm_pinned_step` (STRATEGY §3 OBS-05 특수 경로 "논지 판정용 핀 기하 … 첫 체결 에피소드의 핀
//! 기하로 같은 전이표를 돌려 판정한다", 부록 S-01; ARCHITECTURE §1-3: owned here, called by
//! `crypto-scenario::thesis`).
//!
//! The same 21-row transition code as the live track ([`super::lsm_on_1m`] ·
//! [`super::lsm_on_stf_close`]) run on one fixed geometry: every row that would read or freeze a
//! view revision (L01 · L02 · L03 · L04 · L21 and the re-freezes of L14 · L15 · L16) reads the
//! pinned geometry instead, so the pinned band never moves; the zone is never absent (no L18 /
//! L19), never re-keyed and never drift-re-bound (those live in the book, which a pinned track is
//! not part of). L20 (GAPPED) and idempotency are the live ones. The state is one [`LevelTrack`]
//! per campaign (checkpointable), independent of the live track after [`create_pinned_track`].
//!
//! Decisions (canon silent):
//! - The pinned track starts as a copy of the live track at the first fill (phase, counters,
//!   episode, `track_id`, touch), with its geometry set to the pinned one; its events therefore
//!   carry the live `track_id` and, while both geometries agree, the same idempotency keys as the
//!   live events. Once they diverge the pinned events are the thesis facts, not durable LevelEvents
//!   of the map.
//! - Returning to IDLE / APPROACHING (ACCEPT, LEAVE, TEST_TIMEOUT) drops the frozen geometry as on
//!   the live track; the next TOUCH freezes the pinned geometry again.
use crypto_domain::bar::Bar;
use crypto_domain::level::{EpisodeGeom, LsmPhase};

use super::work::ZoneSource;
use super::{LevelTrack, LsmContext, LsmError, LsmOutput, StfClose, step_intrabar, step_stf_close};
use crate::policy::LsmPolicy;

/// One input of a pinned step.
#[derive(Debug, Clone, Copy)]
pub enum PinnedBar<'a> {
    /// A confirmed 1m bar (5m where 1m is missing), as [`super::lsm_on_1m`].
    Intrabar(&'a Bar),
    /// An sTF close, as [`super::lsm_on_stf_close`].
    Close(StfClose<'a>),
}

/// The pinned track of a campaign from the live track at its first fill (module decisions).
pub fn create_pinned_track(live: &LevelTrack, pinned: &EpisodeGeom) -> LevelTrack {
    let mut track = live.clone();
    let in_episode = matches!(
        track.state.phase,
        LsmPhase::Testing | LsmPhase::Held | LsmPhase::BrokenProv
    );
    track.state.geom = in_episode.then_some(*pinned);
    track.state.pending_expire = false;
    track.progress.bound = None;
    track
}

/// One step of the transition table on the pinned geometry (module doc).
pub fn lsm_pinned_step(
    track: &LevelTrack,
    pinned: &EpisodeGeom,
    bar: PinnedBar<'_>,
    ctx: &LsmContext,
    policy: &LsmPolicy,
) -> Result<LsmOutput, LsmError> {
    let source = ZoneSource::Pinned(pinned);
    match bar {
        PinnedBar::Intrabar(bar) => step_intrabar(track, source, bar, ctx, policy),
        PinnedBar::Close(close) => step_stf_close(track, source, close, ctx, policy),
    }
}
