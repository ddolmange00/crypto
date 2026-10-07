//! Checked restoration of the exact line-history producer, without merging or dropping entries.
use super::{StopLineAt, StopLineHistory};
use crate::protection::snapshot::{
    ProtectionSnapshotError, STOP_LINE_HISTORY_SNAPSHOT_SCHEMA, StopLineAtSnapshot,
    StopLineHistorySnapshot, check_bound, require,
};
use crypto_domain::num::Ts;

impl StopLineHistory {
    pub(crate) fn validate_snapshot(
        snapshot: &StopLineHistorySnapshot,
        captured_at: Ts,
        max_entries: usize,
    ) -> Result<(), ProtectionSnapshotError> {
        validate_history(snapshot, captured_at, max_entries)
    }

    pub fn capture_snapshot(
        &self,
        captured_at: Ts,
        max_entries: usize,
    ) -> Result<StopLineHistorySnapshot, ProtectionSnapshotError> {
        check_bound("line history", self.entries.len(), max_entries)?;
        let snapshot = StopLineHistorySnapshot {
            schema: STOP_LINE_HISTORY_SNAPSHOT_SCHEMA.into(),
            captured_at,
            entries: self
                .entries
                .iter()
                .map(|entry| StopLineAtSnapshot {
                    effective_from: entry.effective_from,
                    line: entry.line,
                })
                .collect(),
        };
        validate_history(&snapshot, captured_at, max_entries)?;
        Ok(snapshot)
    }

    pub fn restore_snapshot_checked(
        snapshot: StopLineHistorySnapshot,
        captured_at: Ts,
        max_entries: usize,
    ) -> Result<Self, ProtectionSnapshotError> {
        validate_history(&snapshot, captured_at, max_entries)?;
        Ok(Self {
            entries: snapshot
                .entries
                .into_iter()
                .map(|entry| StopLineAt {
                    effective_from: entry.effective_from,
                    line: entry.line,
                })
                .collect(),
        })
    }
}

fn validate_history(
    snapshot: &StopLineHistorySnapshot,
    captured_at: Ts,
    max_entries: usize,
) -> Result<(), ProtectionSnapshotError> {
    check_bound("line history", snapshot.entries.len(), max_entries)?;
    require(
        snapshot.schema == STOP_LINE_HISTORY_SNAPSHOT_SCHEMA && snapshot.captured_at == captured_at,
        "line history schema/capture identity mismatch",
    )?;
    require(!snapshot.entries.is_empty(), "line history is empty")?;
    for entry in &snapshot.entries {
        require(
            entry.effective_from <= captured_at,
            "line history contains a future effective time",
        )?;
        require(
            entry.line.px.0 > 0,
            "line history contains a nonpositive stop price",
        )?;
    }
    require(
        snapshot.entries.windows(2).all(|pair| {
            pair[0].line.version < pair[1].line.version
                && pair[0].effective_from <= pair[1].effective_from
        }),
        "line history versions/times are duplicated or out of order",
    )
}
