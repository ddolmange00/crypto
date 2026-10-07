//! Source-hysteresis memory, including a candidate that has not yet produced a transition.
use super::MarkSourceTracker;
use crate::protection::snapshot::{
    MARK_SOURCE_TRACKER_SNAPSHOT_SCHEMA, MarkSourceCandidateSnapshot, MarkSourceTrackerSnapshot,
    ProtectionSnapshotError, require,
};
use crypto_domain::num::Ts;

impl MarkSourceTracker {
    pub fn capture_snapshot(
        &self,
        captured_at: Ts,
    ) -> Result<MarkSourceTrackerSnapshot, ProtectionSnapshotError> {
        let snapshot = MarkSourceTrackerSnapshot {
            schema: MARK_SOURCE_TRACKER_SNAPSHOT_SCHEMA.into(),
            captured_at,
            recorded: self.recorded,
            candidate: self
                .candidate
                .map(|(source, since)| MarkSourceCandidateSnapshot { source, since }),
        };
        validate_tracker(&snapshot, captured_at)?;
        Ok(snapshot)
    }

    pub fn restore_snapshot_checked(
        snapshot: MarkSourceTrackerSnapshot,
        captured_at: Ts,
    ) -> Result<Self, ProtectionSnapshotError> {
        validate_tracker(&snapshot, captured_at)?;
        Ok(Self {
            recorded: snapshot.recorded,
            candidate: snapshot
                .candidate
                .map(|candidate| (candidate.source, candidate.since)),
        })
    }
}

fn validate_tracker(
    snapshot: &MarkSourceTrackerSnapshot,
    captured_at: Ts,
) -> Result<(), ProtectionSnapshotError> {
    require(
        snapshot.schema == MARK_SOURCE_TRACKER_SNAPSHOT_SCHEMA
            && snapshot.captured_at == captured_at,
        "mark-source tracker schema/capture identity mismatch",
    )?;
    if let Some(candidate) = snapshot.candidate {
        require(
            snapshot
                .recorded
                .is_some_and(|source| source != candidate.source),
            "mark-source candidate lacks a distinct recorded source",
        )?;
        require(
            candidate.since <= captured_at,
            "mark-source candidate begins after capture",
        )?;
    }
    Ok(())
}
