//! Small native hour metadata; no rows, history walk, or clock-derived missing hours.
use std::collections::VecDeque;

use crate::tape::{SegmentEnd, SegmentId, SegmentSummary, TapeError};

#[derive(Clone, Copy)]
pub(super) struct HourCandidate {
    pub(super) hour: SegmentId,
    pub(super) interrupted_source: bool,
}

pub(super) struct HourCandidates {
    // One entry per actual unsealed hour, bounded by the same retained Z2 source files.
    pending: VecDeque<HourCandidate>,
    // An empty interrupted newest source can acquire rows in a new segment after reopen.
    interrupted_last_hour: Option<SegmentId>,
}

impl HourCandidates {
    pub(super) fn from_scan(
        scan: &[SegmentSummary],
        sealed: Option<SegmentId>,
    ) -> Result<Self, TapeError> {
        let mut candidates = Self {
            pending: VecDeque::new(),
            interrupted_last_hour: None,
        };
        let mut group: Option<(HourCandidate, bool)> = None;
        for source in scan.iter().filter(|source| {
            sealed.is_none_or(|sealed| source.id > sealed && !source.id.is_same_hour(&sealed))
        }) {
            let hour = SegmentId {
                seg: 0,
                ..source.id
            };
            if group.is_some_and(|(last, _)| last.hour != hour) {
                candidates.append_scanned(group.take());
            }
            if group.is_none() {
                candidates.reserve_hour(hour)?;
                group = Some((
                    HourCandidate {
                        hour,
                        interrupted_source: false,
                    },
                    false,
                ));
            }
            if let Some((candidate, has_rows)) = &mut group {
                // The cold scan runs under the replacement writer lease. A complete-message
                // EOF belongs to a dead writer and will never be appended again. A torn
                // message still blocks the prefix; no hour or bytes may be skipped.
                candidate.interrupted_source |= matches!(source.end, SegmentEnd::TornTail { .. });
                *has_rows |= source.records != 0;
            }
        }
        if let Some((last, _)) = group {
            candidates.interrupted_last_hour = last.interrupted_source.then_some(last.hour);
        }
        candidates.append_scanned(group);
        Ok(candidates)
    }

    fn append_scanned(&mut self, group: Option<(HourCandidate, bool)>) {
        if let Some((candidate, true)) = group {
            self.pending.push_back(candidate);
        }
    }

    pub(super) fn first(&self) -> Option<HourCandidate> {
        self.pending.front().copied()
    }

    /// Reserve metadata before filesystem effects. Appends then update without allocation.
    pub(super) fn reserve_hour(&mut self, id: SegmentId) -> Result<(), TapeError> {
        if self
            .pending
            .back()
            .is_none_or(|last| !last.hour.is_same_hour(&id))
        {
            self.pending
                .try_reserve(1)
                .map_err(|error| TapeError::Policy(format!("Tape hour metadata: {error}")))?;
        }
        Ok(())
    }

    pub(super) fn observe_append(&mut self, id: SegmentId) {
        if self
            .pending
            .back()
            .is_none_or(|last| !last.hour.is_same_hour(&id))
        {
            self.pending.push_back(HourCandidate {
                hour: SegmentId { seg: 0, ..id },
                interrupted_source: self
                    .interrupted_last_hour
                    .is_some_and(|last| last.is_same_hour(&id)),
            });
        }
    }

    pub(super) fn confirm_seal(&mut self, id: SegmentId) {
        if self
            .pending
            .front()
            .is_some_and(|first| first.hour.is_same_hour(&id))
        {
            self.pending.pop_front();
        }
    }
}
