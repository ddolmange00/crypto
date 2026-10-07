//! Native owned/borrowed history dispatch for the enclosing kernel checkpoint.
use super::ScenarioDriver;
use super::history::DriverHistory;
pub use super::history::borrowed_snapshot::BorrowedHistorySnapshot;
use super::history_snapshot::{OwnedHistorySnapshot, PreparedHistory};
use crate::dump::DumpError;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "mode", content = "state", deny_unknown_fields)]
pub enum DriverHistorySnapshot {
    Owned(Box<OwnedHistorySnapshot>),
    Borrowed(Box<BorrowedHistorySnapshot>),
}
mod artifact;

pub(crate) enum PreparedDriverHistory<'a> {
    Owned(PreparedHistory<'a>),
    Borrowed(PreparedBorrowedHistory<'a>),
}

pub(crate) struct PreparedBorrowedHistory<'a>(DriverHistory<'a>);

impl<'a> ScenarioDriver<'a> {
    pub(crate) fn immutable_history_binding(
        &self,
    ) -> Result<crypto_domain::ids::Digest32, DumpError> {
        self.history.immutable_history_binding()
    }
    pub fn capture_borrowed_history_snapshot(
        &self,
        at: Ts,
    ) -> Result<BorrowedHistorySnapshot, DumpError> {
        self.history.capture_borrowed_snapshot(self.settings, at)
    }
    pub(crate) fn prepare_borrowed_history_snapshot(
        &self,
        s: BorrowedHistorySnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<PreparedBorrowedHistory<'a>, DumpError> {
        Ok(PreparedBorrowedHistory(
            self.history
                .prepare_borrowed_snapshot(s, self.settings, at, limits)?,
        ))
    }
    pub fn capture_history_snapshot(&self, at: Ts) -> Result<DriverHistorySnapshot, DumpError> {
        if self.history.is_borrowed() {
            Ok(DriverHistorySnapshot::Borrowed(Box::new(
                self.capture_borrowed_history_snapshot(at)?,
            )))
        } else {
            Ok(DriverHistorySnapshot::Owned(Box::new(
                self.capture_owned_history_snapshot(at)?,
            )))
        }
    }
    pub(crate) fn prepare_history_snapshot(
        &self,
        s: DriverHistorySnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<PreparedDriverHistory<'a>, DumpError> {
        match s {
            DriverHistorySnapshot::Owned(s) => Ok(PreparedDriverHistory::Owned(
                self.prepare_owned_history_snapshot(*s, at, limits)?,
            )),
            DriverHistorySnapshot::Borrowed(s) => Ok(PreparedDriverHistory::Borrowed(
                self.prepare_borrowed_history_snapshot(*s, at, limits)?,
            )),
        }
    }
    pub(crate) fn apply_history_snapshot(&mut self, s: PreparedDriverHistory<'a>) {
        match s {
            PreparedDriverHistory::Owned(s) => self.apply_owned_history_snapshot(s),
            PreparedDriverHistory::Borrowed(history) => self.history = history.0,
        }
    }
}
