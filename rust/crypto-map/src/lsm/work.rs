//! Working copy of one LSM step: the track being transitioned, the events recorded so far, and the
//! state helpers every row uses (episode start / end, break start, expiry, event recording).
use crypto_domain::bar::BarRef;
use crypto_domain::ids::{BreakId, EpisodeId, TouchId, compute_lsm_touch_id};
use crypto_domain::level::{EpisodeGeom, HeldShape, LevelEvent, LevelEventFields, LevelEventKind};
use crypto_domain::level::{LsmPhase, LsmRow};
use crypto_domain::num::{NumError, Px, Ts};

use super::{BREAK_BAR_COUNT, BarRun, BoundBand, LevelTrack, LsmError, geometry, input_error};
use crate::policy::LsmPolicy;
use crate::views::ViewEntry;

/// Where a step reads its zone geometry: the live track follows the view revisions (re-freezes
/// at TOUCH / L14, may find the zone absent); the pinned step (`lsm_pinned_step`) always reads the
/// campaign's pinned geometry — never re-frozen, never absent, never re-keyed.
#[derive(Debug, Clone, Copy)]
pub(super) enum ZoneSource<'v> {
    Live(Option<&'v ViewEntry>),
    Pinned(&'v EpisodeGeom),
}

impl ZoneSource<'_> {
    /// The live zone is absent from the revision of this close (L18 / L19).
    pub(super) fn is_absent(&self) -> bool {
        matches!(self, ZoneSource::Live(None))
    }
}

/// Event qualifiers of one row (applied to the kinds they belong to).
#[derive(Debug, Clone, Copy, Default)]
pub(super) struct Qualifiers {
    pub(super) held_shape: Option<HeldShape>,
    pub(super) gapped: bool,
    pub(super) retest_hold: bool,
    pub(super) retest: bool,
}

/// Working copy of one step.
pub(super) struct Work<'p> {
    pub(super) track: LevelTrack,
    pub(super) events: Vec<LevelEvent>,
    pub(super) bar_ref: BarRef,
    pub(super) available_at: Ts,
    pub(super) tick: Px,
    pub(super) policy: &'p LsmPolicy,
    /// Touch cleared by `end_episode` in this step: the touch the ending row resolves.
    pub(super) resolved_touch: Option<TouchId>,
}

impl Work<'_> {
    pub(super) fn record_kinds(
        &mut self,
        row: LsmRow,
        kinds: &[LevelEventKind],
        q: Qualifiers,
    ) -> Result<(), LsmError> {
        use LevelEventKind as K;
        let state = &self.track.state;
        for &kind in kinds {
            self.events.push(LevelEvent::try_from(LevelEventFields {
                track_id: state.track_id,
                view_id: state.view_id,
                stf: state.stf,
                kind,
                lsm_row: row,
                held_shape: q.held_shape.filter(|_| kind == K::LevelHeld),
                gapped: q.gapped && kind == K::CloseBreak,
                retest_hold: q.retest_hold && kind == K::Accept,
                retest: q.retest && kind == K::Touch,
                episode_id: state.episode_id,
                touch_id: state.touch_id.or(self.resolved_touch),
                bar_ref: self.bar_ref,
                available_at: self.available_at,
            })?);
        }
        self.track.progress.emitted |= !kinds.is_empty();
        Ok(())
    }

    /// TOUCH rows (L02 · L03 · L15 · L16): the episode just started gets its `touch_id`.
    pub(super) fn record_touch_id(&mut self) -> Result<(), LsmError> {
        let state = &mut self.track.state;
        let touched_at = self.bar_ref.close_time;
        let touch = compute_lsm_touch_id(state.track_id, state.stf, state.episode_id, touched_at)?;
        state.touch_id = Some(touch);
        Ok(())
    }

    pub(super) fn record(&mut self, row: LsmRow, q: Qualifiers) -> Result<(), LsmError> {
        self.record_kinds(row, row.emitted_kinds(), q)
    }

    pub(super) fn frozen_geom(&self) -> Result<EpisodeGeom, LsmError> {
        let rule = "TESTING / HELD / BROKEN_PROV carry the frozen geometry";
        self.track.state.geom.ok_or(input_error(rule))
    }

    /// Geometry of the zone now: the live view revision (`None` = absent) or the pinned geometry.
    pub(super) fn read_zone_geom(
        &self,
        source: ZoneSource<'_>,
    ) -> Result<Option<EpisodeGeom>, LsmError> {
        match source {
            ZoneSource::Live(Some(view)) => self.build_view_geom(view).map(Some),
            ZoneSource::Live(None) => Ok(None),
            ZoneSource::Pinned(geom) => Ok(Some(*geom)),
        }
    }

    /// Geometry a mid-episode re-freeze (L14 · L15 · L16) freezes: live = the current view unless
    /// the zone vanished or its band is disjoint from the frozen one ([`Work::read_refreeze_view`]);
    /// pinned = the pinned geometry again (never re-frozen, OBS-05 논지 판정용 핀 기하).
    pub(super) fn read_refreeze_geom(
        &mut self,
        source: ZoneSource<'_>,
    ) -> Result<Option<EpisodeGeom>, LsmError> {
        match source {
            ZoneSource::Live(view) => match self.read_refreeze_view(view)? {
                Some(view) => self.build_view_geom(view).map(Some),
                None => Ok(None),
            },
            ZoneSource::Pinned(geom) => Ok(Some(*geom)),
        }
    }

    /// View a mid-episode re-freeze (L14 · L15 · L16) may read: none when the zone vanished (L19)
    /// or its current band is disjoint from the frozen band — then the id names a different level
    /// and the view counts as vanished for this track (`pending_expire`, lead decision 2026-09-26).
    pub(super) fn read_refreeze_view<'v>(
        &mut self,
        view: Option<&'v ViewEntry>,
    ) -> Result<Option<&'v ViewEntry>, LsmError> {
        let geom = self.frozen_geom()?;
        let frozen = BoundBand {
            lo: geom.lo,
            hi: geom.hi,
        };
        if view.is_some_and(|view| frozen.is_disjoint(&BoundBand::read_view(view))) {
            self.track.state.pending_expire = true;
        }
        let pending = self.track.state.pending_expire;
        Ok(view.filter(|_| !pending))
    }

    /// Geometry of the current view revision (ε from its `A_s`).
    pub(super) fn build_view_geom(&self, view: &ViewEntry) -> Result<EpisodeGeom, LsmError> {
        let band = (view.view.lo, view.view.hi);
        let eps = geometry::compute_zone_eps(view.view.a_s_f64, self.tick, band, self.policy)?;
        Ok(view.build_episode_geom(eps)?)
    }

    /// New episode (TOUCH · BREAK_FAIL): `episode_id + 1`, geometry frozen, counters of the
    /// episode cleared.
    pub(super) fn start_episode(
        &mut self,
        geom: EpisodeGeom,
        phase: LsmPhase,
    ) -> Result<(), LsmError> {
        let state = &mut self.track.state;
        let next = state.episode_id.0.checked_add(1);
        state.episode_id = EpisodeId(next.ok_or(NumError::Overflow { op: "episode_id" })?);
        state.geom = Some(geom);
        self.enter_phase(phase);
        Ok(())
    }

    /// CLOSE_BREAK: BROKEN_PROV, count = 1 (break bar), dwell 0, next `break_id`.
    pub(super) fn start_break(&mut self) -> Result<(), LsmError> {
        let state = &mut self.track.state;
        let next = state.break_id.map_or(0, |id| id.0).checked_add(1);
        state.break_id = Some(BreakId(next.ok_or(NumError::Overflow { op: "break_id" })?));
        self.enter_phase(LsmPhase::BrokenProv);
        self.track.state.accept_count = BREAK_BAR_COUNT;
        Ok(())
    }

    /// Phase change that resets the per-stay counters and runs.
    pub(super) fn enter_phase(&mut self, phase: LsmPhase) {
        let state = &mut self.track.state;
        state.phase = phase;
        state.dwell = 0;
        state.accept_count = 0;
        state.departure_ok = false;
        let progress = &mut self.track.progress;
        progress.separation = BarRun::default();
        progress.separated = false;
        progress.departure = BarRun::default();
    }

    /// Back to IDLE / APPROACHING: the episode ends and the geometry follows the view again.
    pub(super) fn end_episode(&mut self, phase: LsmPhase) {
        self.enter_phase(phase);
        self.track.state.geom = None;
        if let Some(touch) = self.track.state.touch_id.take() {
            self.resolved_touch = Some(touch);
        }
    }

    /// After a result transition: a pending expiry completes (L19 → EXPIRED, LEVEL_EXPIRE), at the
    /// next close after a branch verdict (module doc, `LsmProgress::expire_next_close`).
    pub(super) fn finish_result(&mut self) -> Result<(), LsmError> {
        if !self.track.state.pending_expire {
            return Ok(());
        }
        if self
            .events
            .iter()
            .any(|event| is_branch_verdict(event.kind))
        {
            self.track.progress.expire_next_close = true;
            return Ok(());
        }
        self.expire()
    }

    /// EXPIRED with LEVEL_EXPIRE, silently when the track never emitted (module doc).
    pub(super) fn expire(&mut self) -> Result<(), LsmError> {
        self.track.progress.expire_next_close = false;
        self.end_episode(LsmPhase::Expired);
        if !self.track.progress.emitted {
            return Ok(());
        }
        self.record(LsmRow::L18, Qualifiers::default())
    }
}

/// A result the scenario book acts on (its branch events): HELD · BREAK_FAIL · ACCEPT.
pub(super) fn is_branch_verdict(kind: LevelEventKind) -> bool {
    matches!(
        kind,
        LevelEventKind::LevelHeld | LevelEventKind::BreakFail | LevelEventKind::Accept
    )
}
