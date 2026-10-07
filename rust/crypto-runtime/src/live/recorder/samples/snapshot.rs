//! Exact last-sample recurrence; restoration does not close a minute or consume a sample.
use super::*;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

const SCHEMA: &str = "crypto.v3.LastSampleBuilder.v2";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OpenSampleSnapshot<S> {
    pub open_time: Ts,
    pub sample_time: Ts,
    pub sample: S,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LastSampleBuilderSnapshot<S> {
    pub schema: String,
    pub open: Option<OpenSampleSnapshot<S>>,
    pub last_emitted: Option<Ts>,
    pub interrupted_through: Option<Ts>,
    pub dropped_late: u64,
}

impl<S> LastSampleBuilderSnapshot<S> {
    /// Entries include the retained sample, emitted-minute cursor and interruption fence.
    /// The validator owns allocations inside a generic sample; recorder sample types have none.
    pub fn entry_count(&self) -> usize {
        usize::from(self.open.is_some())
            + usize::from(self.last_emitted.is_some())
            + usize::from(self.interrupted_through.is_some())
    }

    pub fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        Ok(SnapshotLimits {
            max_entries: self.entry_count(),
            max_string_bytes: self.schema.len(),
        })
    }
}

impl<S: Clone> LastSampleBuilder<S> {
    pub fn capture_snapshot(&self) -> LastSampleBuilderSnapshot<S> {
        LastSampleBuilderSnapshot {
            schema: SCHEMA.into(),
            open: self.open.as_ref().map(|open| OpenSampleSnapshot {
                open_time: open.open_time,
                sample_time: open.sample_time,
                sample: open.sample.clone(),
            }),
            last_emitted: self.last_emitted,
            interrupted_through: self.interrupted_through,
            dropped_late: self.dropped_late,
        }
    }

    /// `validate` checks the stream's existing row contract against a synthetic minute-close
    /// row. That row is never emitted; a timer-overdue open minute remains open after restore.
    /// Caller must byte-bound deserialization before this check.
    pub fn restore_snapshot_checked(
        dto: LastSampleBuilderSnapshot<S>,
        cutoff: Ts,
        limits: SnapshotLimits,
        validate: impl FnOnce(&ClosedSample<S>) -> Result<(), LiveError>,
    ) -> Result<Self, LiveError> {
        let refuse = || LiveError::frame("invalid last-sample builder snapshot");
        if dto.schema != SCHEMA
            || dto.schema.len() > limits.max_string_bytes
            || dto.entry_count() > limits.max_entries
            || (dto.open.is_none()
                && dto.last_emitted.is_none()
                && dto.interrupted_through.is_none()
                && dto.dropped_late != 0)
            || dto.interrupted_through.is_some_and(|fence| fence > cutoff)
        {
            return Err(refuse());
        }
        if let Some(last) = dto.last_emitted
            && (!Tf::M1.is_bar_open(last)? || last.checked_add(Dur::MINUTE)? > cutoff)
        {
            return Err(refuse());
        }
        if let Some(open) = &dto.open {
            let close = open.open_time.checked_add(Dur::MINUTE)?;
            if !Tf::M1.is_bar_open(open.open_time)?
                || open.sample_time < open.open_time
                || open.sample_time >= close
                || open.sample_time > cutoff
                || dto.last_emitted.is_some_and(|last| open.open_time <= last)
                || dto
                    .interrupted_through
                    .is_some_and(|fence| open.sample_time <= fence)
            {
                return Err(refuse());
            }
            validate(&ClosedSample {
                open_time: open.open_time,
                sample_time: open.sample_time,
                sample: open.sample.clone(),
                available_at: close,
            })?;
        }
        Ok(Self {
            open: dto.open.map(|open| OpenMinute {
                open_time: open.open_time,
                sample_time: open.sample_time,
                sample: open.sample,
            }),
            last_emitted: dto.last_emitted,
            interrupted_through: dto.interrupted_through,
            dropped_late: dto.dropped_late,
        })
    }
}
