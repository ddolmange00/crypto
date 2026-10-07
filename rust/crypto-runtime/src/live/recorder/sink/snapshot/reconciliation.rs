//! Recheckpoint original publication proofs and remaining reconciliation owners together.
use super::*;
use crate::live::recorder::core::publication::TradePublicationReplaySnapshot;
use crate::live::recorder::sink::recovery_guard::RecoveryPublicationsSnapshot;
use crypto_store::lake::PublicationHistorySnapshot;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(in crate::live::recorder) struct StoreReconciliationSnapshot {
    pub history: PublicationHistorySnapshot,
    pub replay: Option<TradePublicationReplaySnapshot>,
    pub recovery: Option<RecoveryPublicationsSnapshot>,
}

impl StoreRollupSink {
    pub(super) fn capture_reconciliation(
        &self,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<Option<StoreReconciliationSnapshot>, LiveError> {
        let Some(history) = &self.publication else {
            return if self.trade_publications.is_some() || self.recovery.is_some() {
                Err(sink_error(
                    "reconciliation owners lack original publication history",
                ))
            } else {
                Ok(None)
            };
        };
        let saved = StoreReconciliationSnapshot {
            history: history
                .capture_snapshot_checked(limits)
                .map_err(sink_error)?,
            replay: self
                .trade_publications
                .as_ref()
                .map(|r| r.capture_snapshot()),
            recovery: self.recovery.as_ref().map(|r| r.capture_snapshot()),
        };
        saved.validate_checked(at, limits)?;
        Ok(Some(saved))
    }
}

impl StoreReconciliationSnapshot {
    pub(super) fn budget_usage(&self) -> Result<SnapshotLimits, LiveError> {
        let mut usage = self.history.budget_usage().map_err(sink_error)?;
        add_entries(&mut usage, 1)?;
        if let Some(replay) = &self.replay {
            let used = replay.budget_usage()?;
            add_entries(&mut usage, used.max_entries)?;
        }
        if let Some(recovery) = &self.recovery {
            let used = recovery.budget_usage()?;
            add_entries(&mut usage, used.max_entries)?;
        }
        Ok(usage)
    }

    pub(super) fn validate_checked(&self, at: Ts, limits: SnapshotLimits) -> Result<(), LiveError> {
        validate_budget(self.budget_usage()?, limits)?;
        self.history
            .validate_checked(at.0, limits)
            .map_err(sink_error)?;
        if self.recovery.is_some() && self.replay.is_none() {
            return Err(sink_error(
                "checkpoint recovery guard lacks trade obligations",
            ));
        }
        if let Some(replay) = &self.replay {
            replay.validate_checked(at, limits)?;
            replay.validate_originals(&self.history)?;
        }
        if let Some(recovery) = &self.recovery {
            recovery.validate_checked(at, limits)?;
        }
        Ok(())
    }
}
