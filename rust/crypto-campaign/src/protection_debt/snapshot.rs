//! Inventory, acknowledged coverage and the original uncovered-stretch time.
use super::{Coverage, ProtectionDebtBook};
use crate::snapshot::{SnapshotBudget, SnapshotError, SnapshotLimits, ordered_map, require};
use crypto_domain::ids::CampaignId;
use crypto_domain::num::{Qty, Ts};
use serde::{Deserialize, Serialize};

pub const DEBT_SNAPSHOT_SCHEMA: &str = "crypto.v3.ProtectionDebtBookSnapshot.v1";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProtectionCoverageSnapshot {
    pub inventory: Qty,
    pub covered: Qty,
    pub debt_since: Option<Ts>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProtectionDebtBookSnapshot {
    pub schema: String,
    pub campaigns: Vec<(CampaignId, ProtectionCoverageSnapshot)>,
}

impl ProtectionDebtBook {
    pub fn capture_snapshot(&self) -> ProtectionDebtBookSnapshot {
        ProtectionDebtBookSnapshot {
            schema: DEBT_SNAPSHOT_SCHEMA.into(),
            campaigns: self
                .campaigns
                .iter()
                .map(|(id, coverage)| {
                    (
                        *id,
                        ProtectionCoverageSnapshot {
                            inventory: coverage.inventory,
                            covered: coverage.covered,
                            debt_since: coverage.debt_since,
                        },
                    )
                })
                .collect(),
        }
    }

    pub fn restore_snapshot_checked(
        snapshot: ProtectionDebtBookSnapshot,
        limits: SnapshotLimits,
    ) -> Result<Self, SnapshotError> {
        require(
            snapshot.schema == DEBT_SNAPSHOT_SCHEMA,
            "unknown protection-debt schema",
        )?;
        SnapshotBudget::new(limits)?.charge(snapshot.campaigns.len())?;
        let campaigns = ordered_map(snapshot.campaigns)?
            .into_iter()
            .map(|(id, coverage)| {
                require(
                    coverage.inventory.0 >= 0
                        && coverage.covered.0 >= 0
                        && coverage.covered <= coverage.inventory,
                    "invalid inventory/acknowledged coverage",
                )?;
                require(
                    (coverage.covered < coverage.inventory) == coverage.debt_since.is_some(),
                    "uncovered stretch lost or invented its original time",
                )?;
                Ok((
                    id,
                    Coverage {
                        inventory: coverage.inventory,
                        covered: coverage.covered,
                        debt_since: coverage.debt_since,
                    },
                ))
            })
            .collect::<Result<_, SnapshotError>>()?;
        Ok(Self { campaigns })
    }
}
