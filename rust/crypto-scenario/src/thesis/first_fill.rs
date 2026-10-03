//! Verified same-close first-fill events, read by the existing SC-CORE without stepping twice.
use super::{
    PinnedThesis, ThesisError, ThesisPolicy, ThesisStep, is_acceptance, read_event, tested_side,
};
use crypto_domain::bar::Bar;
use crypto_domain::level::{EpisodeGeom, LevelEvent, LevelEventKind, LsmPhase};
use crypto_domain::num::Ts;
use crypto_map::lsm::geometry::{CloseBand, PriceRange, evaluate_close_band, evaluate_held_shape};
use crypto_map::policy::LsmPolicy;

/// Actual first-fill L14 and its retained CLOSE_BREAK, with both confirmed bars and the live
/// band's geometry. Reading a copied post-L14 state must not lose that close's pair fire.
pub struct FirstFillBreakFailProof<'a> {
    pub event: &'a LevelEvent,
    pub close_break: &'a LevelEvent,
    pub bar: &'a Bar,
    pub break_bar: &'a Bar,
    pub live_geom: &'a EpisodeGeom,
    pub filled_at: Ts,
}

impl FirstFillBreakFailProof<'_> {
    fn validates(&self, thesis: &PinnedThesis) -> bool {
        let (event, prior, geom) = (self.event, self.close_break, &thesis.geom);
        let state = &thesis.track.state;
        let same_bar = |event: &LevelEvent, bar: &Bar| {
            // Derived late marks materialization time; event availability and close bound PIT.
            bar.finalized
                && !event.gapped
                && event.bar_ref.symbol == bar.series_id.symbol
                && event.stf == bar.tf
                && event.bar_ref.tf == bar.tf
                && event.bar_ref.open_time == bar.open_time
                && bar.close_time().ok() == Some(event.bar_ref.close_time)
                && event.available_at >= event.bar_ref.close_time
                && event.available_at <= self.filled_at
        };
        is_acceptance(thesis.card_kind)
            && !thesis.own_accept_seen
            && !thesis.dead
            && state.phase == LsmPhase::Testing
            && state.a == tested_side(thesis.card_kind)
            && thesis.pinned_episode.stf == state.stf
            && thesis.pinned_episode.view_id == state.view_id
            && thesis.pinned_episode.episode_id == state.episode_id
            && thesis.track.progress.last_stf_close == Some(self.filled_at)
            && thesis.track.progress.prev_stf_close == Some(self.bar.close)
            && event.kind == LevelEventKind::BreakFail
            && event.lsm_row == crypto_domain::level::LsmRow::L14
            && event.bar_ref.close_time == self.filled_at
            && event.episode_id == state.episode_id
            && event.touch_id == state.touch_id
            && prior.kind == LevelEventKind::CloseBreak
            && matches!(
                prior.lsm_row,
                crypto_domain::level::LsmRow::L03
                    | crypto_domain::level::LsmRow::L05
                    | crypto_domain::level::LsmRow::L15
            )
            && prior.episode_id.0.checked_add(1) == Some(event.episode_id.0)
            && prior.touch_id.is_some()
            && prior.touch_id == event.touch_id
            && prior.available_at < event.available_at
            && prior.bar_ref.close_time < event.bar_ref.close_time
            && [event, prior].iter().all(|e| {
                e.track_id == state.track_id
                    && e.view_id == thesis.pinned_episode.view_id
                    && e.stf == state.stf
            })
            && same_bar(event, self.bar)
            && same_bar(prior, self.break_bar)
            && self.bar.series_id.symbol == self.break_bar.series_id.symbol
            && self.live_geom.lo == geom.lo
            && self.live_geom.hi == geom.hi
            && self.live_geom.mid == geom.mid
            && evaluate_close_band(self.break_bar.close, geom, state.a) == CloseBand::Beyond
            && matches!(
                evaluate_close_band(self.bar.close, geom, state.a),
                CloseBand::NearOut | CloseBand::NearHalf
            )
    }
}

/// Consume a verified first-fill L14 through the existing SC-CORE reader, without stepping the
/// already-applied bar again or fabricating a LevelEvent. Missing/moved/future inputs are refused.
pub fn apply_first_fill_break_fail(
    thesis: &PinnedThesis,
    proof: &FirstFillBreakFailProof<'_>,
    policy: &ThesisPolicy,
) -> Result<(PinnedThesis, ThesisStep), ThesisError> {
    if !proof.validates(thesis) {
        return Err(ThesisError::Input {
            rule: "first-fill BREAK_FAIL requires actual same-close L14, adjacent episode/touch, retained CLOSE_BREAK and pinned-band confirmed bars",
        });
    }
    let mut next = thesis.clone();
    let emission = read_event(&mut next, proof.event, policy).ok_or(ThesisError::Input {
        rule: "first-fill BREAK_FAIL must fire the card's existing pair",
    })?;
    next.last_event = Some(*proof.event);
    Ok((
        next,
        ThesisStep {
            pinned_events: vec![*proof.event],
            signals: vec![emission],
            checkpoint: None,
        },
    ))
}

/// Actual same-close L06 HELD on the unchanged pinned band and its finalized bar.
/// TOUCH retention is a separate package prerequisite; it must not veto a verified common exit.
pub struct FirstFillHeldProof<'a> {
    pub event: &'a LevelEvent,
    pub bar: &'a Bar,
    pub live_geom: &'a EpisodeGeom,
    pub filled_at: Ts,
}

impl FirstFillHeldProof<'_> {
    fn validates(&self, thesis: &PinnedThesis, policy: &LsmPolicy) -> bool {
        let (event, bar, geom) = (self.event, self.bar, &thesis.geom);
        let state = &thesis.track.state;
        let range = PriceRange {
            low: bar.low,
            high: bar.high,
            close: bar.close,
        };
        is_acceptance(thesis.card_kind)
            && !thesis.own_accept_seen
            && !thesis.dead
            && state.phase == LsmPhase::Held
            && state.a == tested_side(thesis.card_kind)
            && thesis.pinned_episode.stf == state.stf
            && thesis.pinned_episode.view_id == state.view_id
            && thesis.pinned_episode.episode_id == state.episode_id
            && thesis.track.progress.last_stf_close == Some(self.filled_at)
            && thesis.track.progress.prev_stf_close == Some(bar.close)
            && event.kind == LevelEventKind::LevelHeld
            && event.lsm_row == crypto_domain::level::LsmRow::L06
            && event.track_id == state.track_id
            && event.view_id == state.view_id
            && event.stf == state.stf
            && event.episode_id == state.episode_id
            && event.touch_id.is_some()
            && event.touch_id == state.touch_id
            && bar.finalized
            && !event.gapped
            && event.bar_ref.symbol == bar.series_id.symbol
            && event.stf == bar.tf
            && event.bar_ref.tf == bar.tf
            && event.bar_ref.open_time == bar.open_time
            && bar.close_time().ok() == Some(self.filled_at)
            && event.bar_ref.close_time == self.filled_at
            && event.available_at >= event.bar_ref.close_time
            && event.available_at <= self.filled_at
            && self.live_geom.lo == geom.lo
            && self.live_geom.hi == geom.hi
            && self.live_geom.mid == geom.mid
            && evaluate_close_band(bar.close, geom, state.a) == CloseBand::NearOut
            && event.held_shape.is_some()
            && evaluate_held_shape(&range, geom, state.a, policy)
                .ok()
                .flatten()
                == event.held_shape
    }
}

/// Read the actual HELD through the canonical pair reader; missing/foreign/future bars are refused.
pub fn apply_first_fill_held(
    thesis: &PinnedThesis,
    proof: &FirstFillHeldProof<'_>,
    lsm_policy: &LsmPolicy,
    thesis_policy: &ThesisPolicy,
) -> Result<(PinnedThesis, ThesisStep), ThesisError> {
    if !proof.validates(thesis, lsm_policy) {
        return Err(ThesisError::Input {
            rule: "first-fill HELD requires actual same-close L06, exact pinned identity and confirmed pinned-band shape",
        });
    }
    let mut next = thesis.clone();
    let emission = read_event(&mut next, proof.event, thesis_policy).ok_or(ThesisError::Input {
        rule: "first-fill HELD must fire the card's existing pair",
    })?;
    next.last_event = Some(*proof.event);
    Ok((
        next,
        ThesisStep {
            pinned_events: vec![*proof.event],
            signals: vec![emission],
            checkpoint: None,
        },
    ))
}
