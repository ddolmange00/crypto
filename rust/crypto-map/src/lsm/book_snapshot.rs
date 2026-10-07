//! Complete live LSM book; individual tracks use the existing exact checked representation.
use super::*;
use crypto_domain::symbol::Symbol;
use std::collections::BTreeSet;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LsmBookSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub symbol: Symbol,
    pub stf: Tf,
    pub tracks: Vec<LevelTrackSnapshot>,
    pub last_close: Option<Ts>,
    pub last_gap: Option<Ts>,
}

impl LsmBook {
    pub fn capture_snapshot(&self, at: Ts) -> LsmBookSnapshot {
        LsmBookSnapshot {
            schema: "crypto.v3.LsmBookSnapshot.v1".into(),
            captured_at: at,
            symbol: self.symbol,
            stf: self.stf,
            tracks: self
                .tracks
                .iter()
                .map(LevelTrackSnapshot::capture)
                .collect(),
            last_close: self.last_close,
            last_gap: self.last_gap,
        }
    }
    pub fn restore_snapshot_checked(
        s: LsmBookSnapshot,
        at: Ts,
        max_entries: usize,
    ) -> Result<Self, LevelTrackSnapshotError> {
        let refuse = LevelTrackSnapshotError::Invariant;
        if s.schema != "crypto.v3.LsmBookSnapshot.v1"
            || s.captured_at != at
            || !crypto_domain::level::is_scenario_tf(s.stf)
            || s.tracks.len() > max_entries
            || !s
                .tracks
                .windows(2)
                .all(|w| w[0].state.view_id < w[1].state.view_id)
        {
            return Err(refuse("book schema/cut/TF/order/budget differs"));
        }
        for t in [s.last_close, s.last_gap].into_iter().flatten() {
            if t > at || !s.stf.is_bar_open(t)? {
                return Err(refuse("future/unaligned LSM book cursor"));
            }
        }
        let mut ids = BTreeSet::new();
        let mut tracks = Vec::with_capacity(s.tracks.len());
        for snapshot in s.tracks {
            let t = snapshot.restore_checked(at, max_entries)?;
            if t.state.stf != s.stf
                || !ids.insert(t.state.track_id)
                || t.state.phase == LsmPhase::Expired
                || s.last_close.is_none()
                || t.progress
                    .last_stf_close
                    .is_some_and(|t| Some(t) != s.last_close)
                || t.progress
                    .gap_reported
                    .is_some_and(|t| s.last_gap.is_none_or(|gap| t > gap))
            {
                return Err(refuse("track owner/cursor differs from live LSM book"));
            }
            tracks.push(t);
        }
        Ok(Self {
            symbol: s.symbol,
            stf: s.stf,
            tracks,
            last_close: s.last_close,
            last_gap: s.last_gap,
        })
    }
}
