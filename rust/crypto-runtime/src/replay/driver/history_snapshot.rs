//! Component composition for owned live history. Other driver owners are restored separately.
pub use super::history::snapshot::OwnedHistorySnapshot;
use super::{ScenarioDriver, history::DriverHistory};
use crate::dump::DumpError;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;

pub(crate) struct PreparedHistory<'a>(DriverHistory<'a>);
impl<'a> ScenarioDriver<'a> {
    pub fn capture_owned_history_snapshot(
        &self,
        at: Ts,
    ) -> Result<OwnedHistorySnapshot, DumpError> {
        self.history.capture_owned_snapshot(self.settings, at)
    }
    pub(crate) fn prepare_owned_history_snapshot(
        &self,
        s: OwnedHistorySnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<PreparedHistory<'a>, DumpError> {
        Ok(PreparedHistory(self.history.prepare_owned_snapshot(
            s,
            self.settings,
            at,
            limits,
        )?))
    }
    pub(crate) fn apply_owned_history_snapshot(&mut self, s: PreparedHistory<'a>) {
        self.history = s.0;
    }
}
