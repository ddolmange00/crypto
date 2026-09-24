//! Model artifact contract (ARCHITECTURE.md §2 `ModelArtifact` · §10-5 loader). No IO.
//!
//! Python writes candidate artifacts (canonical JSON, no pickle); the Rust loader accepts one only
//! if `available_at <= decision_at` and no trained window overlaps a locked FINAL window. That
//! loader check lives with the loader; this type keeps the fields and their shape invariants.
use serde::{Deserialize, Serialize};

use crate::error::{ContractError, ensure};
use crate::ids::{ArtifactId, Digest32};
use crate::num::{Dur, Ts};

/// Half-open time window `[start, end)`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TimeWindow {
    pub start: Ts,
    pub end: Ts,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ModelArtifactFields {
    pub artifact_id: ArtifactId,
    pub kind: String,
    pub schema_version: u32,
    pub trained_window: Vec<TimeWindow>,
    pub excluded_windows: Vec<TimeWindow>,
    pub trained_through: Ts,
    pub available_at: Ts,
    pub embargo_us: Dur,
    pub input_manifest_hash: Digest32,
    pub code_hash: Digest32,
    pub sha256: Digest32,
}

fn check_model_artifact(fields: &ModelArtifactFields) -> Result<(), ContractError> {
    const OBJECT: &str = "ModelArtifact";
    let proper = |window: &TimeWindow| window.start < window.end;
    ensure(
        fields.trained_window.iter().all(proper) && fields.excluded_windows.iter().all(proper),
        OBJECT,
        "every window has start < end",
    )?;
    ensure(
        fields
            .trained_window
            .iter()
            .all(|window| window.end <= fields.trained_through),
        OBJECT,
        "trained windows end by trained_through",
    )?;
    ensure(
        fields.trained_through <= fields.available_at,
        OBJECT,
        "trained_through <= available_at (no lookahead)",
    )?;
    ensure(fields.embargo_us.0 >= 0, OBJECT, "embargo_us >= 0")
}

validated_contract!(
    /// Calibration or model artifact; probabilities inside are Rate e8.
    #[derive(Debug, Clone, PartialEq, Eq)]
    ModelArtifact,
    ModelArtifactFields,
    check_model_artifact
);
