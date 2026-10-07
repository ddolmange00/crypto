//! Only consumed economic identities are imported; approval certificates remain non-decodable.
use super::SpentIntents;
use crate::snapshot::{SnapshotBudget, SnapshotError, SnapshotLimits, ordered_set, require};
use crypto_domain::ids::Digest32;
use serde::{Deserialize, Serialize};

pub const SPENT_SNAPSHOT_SCHEMA: &str = "crypto.v3.SpentIntentsSnapshot.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SpentIntentsSnapshot {
    pub schema: String,
    pub spent: Vec<Digest32>,
}

impl SpentIntents {
    pub fn capture_snapshot(&self) -> SpentIntentsSnapshot {
        SpentIntentsSnapshot {
            schema: SPENT_SNAPSHOT_SCHEMA.into(),
            spent: self.spent.iter().copied().collect(),
        }
    }

    pub fn restore_snapshot_checked(
        snapshot: SpentIntentsSnapshot,
        limits: SnapshotLimits,
    ) -> Result<Self, SnapshotError> {
        require(
            snapshot.schema == SPENT_SNAPSHOT_SCHEMA,
            "unknown spent-intent schema",
        )?;
        SnapshotBudget::new(limits)?.charge(snapshot.spent.len())?;
        Ok(Self {
            spent: ordered_set(snapshot.spent)?,
        })
    }
}
