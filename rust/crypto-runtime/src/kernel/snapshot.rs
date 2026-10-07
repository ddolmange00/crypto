//! All native kernel owners at one completed cut. A captured handle originates only from an
//! existing kernel; arbitrary decoded sections cannot manufacture that handle. Durable artifact
//! authentication/encoding and suffix reconciliation belong to the recovery coordinator.
pub mod artifact;
pub(super) mod binding;
mod restore;

use super::aux_snapshot::KernelAuxSnapshot;
use super::book_snapshot::KernelBooksSnapshot;
use super::input_snapshot::KernelInputSnapshot;
use super::ledger::snapshot::LedgerTaskSnapshot;
use super::state::decision_snapshot::DecisionStateSnapshot;
use super::state::snapshot::CampaignSnapshotLimits;
use super::*;
use crate::replay::context::AuxContextSnapshotIdentity;
use crate::replay::driver::borrowed_history_snapshot::DriverHistorySnapshot;
use crypto_domain::snapshot::SnapshotLimits;
use serde::{Deserialize, Serialize};

const SCHEMA: &str = "crypto.v3.KernelStateSections.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct KernelStateBinding {
    pub config_digest: Digest32,
    pub contexts: AuxContextSnapshotIdentity,
    pub symbols: Vec<(Symbol, Digest32)>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct KernelStateSections {
    pub schema: String,
    pub engine: String,
    pub run_key: RunKey,
    pub captured_at: Ts,
    pub binding: KernelStateBinding,
    pub decision: DecisionStateSnapshot,
    pub ledger: LedgerTaskSnapshot,
    pub books: KernelBooksSnapshot,
    pub inputs: KernelInputSnapshot,
    pub auxiliary: KernelAuxSnapshot,
    pub history: Vec<DriverHistorySnapshot>,
}

/// Trusted in-memory capture, deliberately not Deserialize. The future durable reader must
/// authenticate the sealed artifact before creating an equivalent recovery capability.
#[derive(Debug, Clone)]
pub struct CapturedKernelState {
    sections: KernelStateSections,
}
impl CapturedKernelState {
    pub fn sections(&self) -> &KernelStateSections {
        &self.sections
    }
}

#[derive(Debug, Clone, Copy)]
pub struct KernelSnapshotLimits {
    pub owner: SnapshotLimits,
    pub campaign: CampaignSnapshotLimits,
}

fn refuse(detail: impl std::fmt::Display) -> KernelError {
    KernelError::Batch(format!("kernel state sections: {detail}"))
}

impl Kernel<'_> {
    /// Compare the cached immutable binding without recapturing historical owners.
    pub(crate) fn validate_snapshot_binding(
        &self,
        expected: &KernelStateBinding,
    ) -> Result<(), KernelError> {
        let actual = self.snapshot_binding.as_ref().map_err(refuse)?;
        if actual != expected {
            return Err(refuse("immutable kernel snapshot binding differs"));
        }
        Ok(())
    }

    /// Capture native owners. Campaign export validates its native constraints; owner import
    /// budgets are supplied to restore, as with the individual owner capture APIs.
    pub fn capture_full_state(
        &self,
        at: Ts,
        campaign_limits: CampaignSnapshotLimits,
    ) -> Result<CapturedKernelState, KernelError> {
        self.validate_snapshot_cut(at)?;
        let binding = self.snapshot_binding.as_ref().map_err(refuse)?.clone();
        let history = self
            .lanes
            .iter()
            .map(|lane| lane.driver.capture_history_snapshot(at))
            .collect::<Result<_, _>>()?;
        Ok(CapturedKernelState {
            sections: KernelStateSections {
                schema: SCHEMA.into(),
                engine: crate::replay::kernel_run::KERNEL_ENGINE_VERSION.into(),
                run_key: self.config.run_key,
                captured_at: at,
                binding,
                decision: self
                    .state
                    .capture_snapshot(self.config, at, campaign_limits)?,
                ledger: self.ledger.capture_snapshot(self.config.run_key, at)?,
                books: self.capture_books_snapshot(at)?,
                inputs: self.capture_input_snapshot(at)?,
                auxiliary: self.capture_aux_snapshot(at)?,
                history,
            },
        })
    }
}
