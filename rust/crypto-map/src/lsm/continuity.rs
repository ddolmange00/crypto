//! Track continuity of the book (lead decision 2026-09-26; module doc of `lsm`). A view id changes
//! when its anchor member leaves the lookback, a higher-TF member joins, or an overlap cut
//! reassigns members, while the level itself stays; expiring the track there killed ~8–10 % of the
//! armed approaches (2026-06..08, BTC/ETH/SOL 1H). At a FINALIZED close, before the close rows, a
//! track whose view id vanished is re-keyed to a newly appeared view id whose band overlaps its
//! band (frozen band in an episode, else the bound band).
use std::collections::BTreeSet;

use crypto_domain::ids::ViewId;
use crypto_domain::level::LsmPhase;

use super::{BoundBand, LevelTrack};
use crate::views::{ViewEntry, ViewSet};

/// Band a vanished track is matched on: the frozen band in an episode, else the bound band.
fn read_match_band(track: &LevelTrack) -> Option<BoundBand> {
    match track.state.phase {
        LsmPhase::Testing | LsmPhase::Held | LsmPhase::BrokenProv => {
            track.state.geom.map(|geom| BoundBand {
                lo: geom.lo,
                hi: geom.hi,
            })
        }
        LsmPhase::Idle | LsmPhase::Approaching => track.progress.bound,
        LsmPhase::Expired => None,
    }
}

/// Length of the common part of two bands; `None` when disjoint (touching edges overlap with 0).
fn compute_overlap(left: &BoundBand, right: &BoundBand) -> Option<i128> {
    let (lo, hi) = (left.lo.max(right.lo), left.hi.min(right.hi));
    (lo <= hi).then(|| i128::from(hi.0) - i128::from(lo.0))
}

/// Deterministic greedy re-keying: tracks in view-id order (`tracks` ascend by view id); each
/// vanished track takes the unclaimed new view with the largest overlap (tie → smaller view id).
/// A re-keyed track keeps `track_id`, counters, `role_history` and frozen geometry, re-binds its
/// bound band to the new view and clears `pending_expire`; no event is emitted.
pub(super) fn apply_track_continuity(tracks: &mut [LevelTrack], views: &ViewSet) {
    let known: BTreeSet<ViewId> = tracks.iter().map(|track| track.state.view_id).collect();
    let mut open: Vec<&ViewEntry> = views
        .views
        .iter()
        .filter(|entry| !known.contains(&entry.view.view_id))
        .collect();
    open.sort_by_key(|entry| entry.view.view_id);
    for track in tracks.iter_mut() {
        // D-70: a vanished overlay track is never re-keyed (its successor is a new IDLE track);
        // a structure track re-keys among structure views only (`open`).
        if views.read_view(track.state.view_id).is_some() || track.state.view_id.is_overlay() {
            continue;
        }
        let Some(band) = read_match_band(track) else {
            continue;
        };
        let overlaps = open.iter().enumerate().filter_map(|(index, entry)| {
            compute_overlap(&band, &BoundBand::read_view(entry)).map(|length| (length, index))
        });
        let best = overlaps.max_by(|(left, li), (right, ri)| left.cmp(right).then(ri.cmp(li)));
        let Some((_, index)) = best else {
            continue;
        };
        let entry = open.remove(index);
        track.state.view_id = entry.view.view_id;
        track.state.pending_expire = false;
        track.progress.bound = Some(BoundBand::read_view(entry));
    }
}
