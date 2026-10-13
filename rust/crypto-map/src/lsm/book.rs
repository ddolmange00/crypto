//! Per-(symbol, sTF) owner of the LSM tracks (STRATEGY §3 OBS-05 상태 키 `(level_id#sub, sTF)`;
//! 1H and 4H books are independent and never read each other, OBS-05 "TF 간 상태 충돌").
//!
//! Each call applies one bar to every track in view-id order and returns the events in that order
//! (deterministic, §5-5). A call either commits every track or none. Re-applying a bar at or before
//! the last applied one is a no-op (C40-05, T06): repeated polling never double-counts dwell.
use std::collections::BTreeSet;

use crypto_domain::bar::Bar;
use crypto_domain::ids::ViewId;
use crypto_domain::level::{LevelEvent, LsmPhase, is_scenario_tf};
use crypto_domain::num::Ts;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use serde::{Deserialize, Serialize};

use super::{LevelTrack, LsmContext, LsmError, StfClose, input_error};
use super::{continuity, create_level_track, drift, lsm_on_1m};
use crate::policy::LsmPolicy;
use crate::views::ViewSet;

/// Output of one sTF close: the events (view-id order) and the final states of the tracks this
/// close expired — dropped from the book, replaced by an identity-drift re-bind, or expired
/// silently — ordered by (view id, track id), so callers read the last facts of a track from the
/// kernel instead of keeping their own copy.
#[derive(Debug, Clone, Default)]
pub struct LsmCloseStep {
    pub events: Vec<LevelEvent>,
    pub expired: Vec<LevelTrack>,
}

/// LSM tracks of one symbol and sTF (checkpointed).
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LsmBook {
    pub symbol: Symbol,
    pub stf: Tf,
    /// Ascending by `view_id`; EXPIRED tracks are dropped after the close that expired them.
    pub tracks: Vec<LevelTrack>,
    /// Close time of the last applied FINALIZED sTF bar = `decision_at` of the revision in force.
    pub last_close: Option<Ts>,
    /// Close time of the last GAPPED sTF bar reported.
    pub last_gap: Option<Ts>,
}

impl LsmBook {
    pub fn create(symbol: Symbol, stf: Tf) -> Result<Self, LsmError> {
        if !is_scenario_tf(stf) {
            return Err(input_error("sTF is 15m, 1H or 4H"));
        }
        Ok(Self {
            symbol,
            stf,
            tracks: Vec::new(),
            last_close: None,
            last_gap: None,
        })
    }

    pub fn read_track(&self, view_id: ViewId) -> Option<&LevelTrack> {
        self.tracks
            .binary_search_by_key(&view_id, |track| track.state.view_id)
            .ok()
            .and_then(|index| self.tracks.get(index))
    }

    /// Views marked `role_uncertain` (L21), for the next view build (`ViewInput::role_uncertain`).
    pub fn read_role_uncertain_views(&self) -> BTreeSet<ViewId> {
        let uncertain = self
            .tracks
            .iter()
            .filter(|track| track.state.role_uncertain);
        uncertain.map(|track| track.state.view_id).collect()
    }

    fn validate_views(&self, views: &ViewSet) -> Result<(), LsmError> {
        if views.symbol != self.symbol || views.stf != self.stf {
            return Err(input_error("view set is of the book's symbol and sTF"));
        }
        Ok(())
    }

    fn validate_bar(&self, bar: &Bar) -> Result<(), LsmError> {
        if bar.series_id.symbol != self.symbol {
            return Err(input_error("bar is of the book's symbol"));
        }
        Ok(())
    }

    /// One confirmed 1m bar (5m where 1m is missing) against the revision in force = the view set
    /// of the last applied close.
    pub fn apply_intrabar_bar(
        &mut self,
        views: &ViewSet,
        bar: &Bar,
        ctx: &LsmContext,
        policy: &LsmPolicy,
    ) -> Result<Vec<LevelEvent>, LsmError> {
        self.validate_views(views)?;
        self.validate_bar(bar)?;
        let bar_close = bar.close_time()?;
        if self.last_close.is_some_and(|close| bar_close <= close) {
            return Ok(Vec::new());
        }
        if self
            .last_close
            .is_some_and(|close| close != views.decision_at)
        {
            return Err(input_error(
                "intrabar bars read the view set of the last applied close",
            ));
        }
        if views.decision_at > bar.open_time {
            return Err(input_error(
                "the view revision is available before the bar opens (I1)",
            ));
        }
        let mut next = Vec::with_capacity(self.tracks.len());
        let mut events = Vec::new();
        for track in &self.tracks {
            let view = views.read_view(track.state.view_id);
            let (track, emitted) = lsm_on_1m(track, view, bar, ctx, policy)?;
            next.push(track);
            events.extend(emitted);
        }
        self.tracks = next;
        Ok(events)
    }

    /// The view set a close reads: required for FINALIZED (built at this close), unused for GAPPED.
    fn read_close_views<'v>(
        &self,
        close: StfClose<'_>,
        views: Option<&'v ViewSet>,
        close_time: Ts,
    ) -> Result<Option<&'v ViewSet>, LsmError> {
        match (close, views) {
            (StfClose::Closed { .. }, Some(views)) => {
                self.validate_views(views)?;
                if views.decision_at != close_time {
                    return Err(input_error("the view set is built at this sTF close"));
                }
                Ok(Some(views))
            }
            (StfClose::Closed { .. }, None) => {
                Err(input_error("a FINALIZED sTF close carries its view set"))
            }
            (StfClose::Gapped { .. }, _) => Ok(None),
        }
    }

    /// One sTF close. FINALIZED: `views` = the view set built at this close (required); tracks of
    /// vanished views are first re-keyed to overlapping new view ids (track continuity, `lsm`
    /// module doc), the rest expire (L18 / L19), a view id re-pointed to a disjoint band re-binds
    /// (identity-drift guard, `lsm` module doc), new view ids start IDLE. GAPPED: L20 only, `views` unused.
    pub fn apply_stf_close(
        &mut self,
        close: StfClose<'_>,
        views: Option<&ViewSet>,
        ctx: &LsmContext,
        policy: &LsmPolicy,
    ) -> Result<LsmCloseStep, LsmError> {
        let close_time = match close {
            StfClose::Closed { bar, .. } => {
                self.validate_bar(bar)?;
                bar.close_time()?
            }
            StfClose::Gapped { bar_ref } => {
                if bar_ref.symbol != self.symbol {
                    return Err(input_error("bar is of the book's symbol"));
                }
                bar_ref.close_time
            }
        };
        let applied = self.last_close.is_some_and(|last| close_time <= last);
        let gapped = matches!(close, StfClose::Gapped { .. });
        if applied || (gapped && self.last_gap == Some(close_time)) {
            return Ok(LsmCloseStep::default());
        }
        let views = self.read_close_views(close, views, close_time)?;
        let mut current = self.tracks.clone();
        if let Some(views) = views {
            continuity::apply_track_continuity(&mut current, views);
            current.sort_by_key(|track| track.state.view_id);
        }
        let mut next = Vec::with_capacity(current.len());
        let mut step = LsmCloseStep::default();
        for track in &current {
            let view = views.and_then(|set| set.read_view(track.state.view_id));
            let out = drift::apply_track_close(track, view, close, ctx, policy)?;
            next.push(out.track);
            step.events.extend(out.events);
            step.expired.extend(out.replaced);
        }
        if let (StfClose::Closed { bar, .. }, Some(views)) = (close, views) {
            let known: BTreeSet<ViewId> = next.iter().map(|track| track.state.view_id).collect();
            for entry in views.views.iter().chain(views.overlays.iter()) {
                if !known.contains(&entry.view.view_id) {
                    next.push(create_level_track(entry, bar)?);
                }
            }
            next.sort_by_key(|track| track.state.view_id);
            let (expired, kept): (Vec<LevelTrack>, Vec<LevelTrack>) = next
                .into_iter()
                .partition(|track| track.state.phase == LsmPhase::Expired);
            step.expired.extend(expired);
            step.expired
                .sort_by_key(|track| (track.state.view_id, track.state.track_id));
            next = kept;
            self.last_close = Some(close_time);
        } else {
            self.last_gap = Some(close_time);
        }
        self.tracks = next;
        Ok(step)
    }
}
