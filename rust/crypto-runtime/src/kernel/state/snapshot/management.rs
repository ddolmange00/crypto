//! Management memories are data, not replayed grants. Preserve one-use checkpoint, proof and
//! promotion cursors; do not reconstruct them from the current market or entry card.
use super::*;
use crypto_domain::campaign::PromotionRecord;
use crypto_domain::level::LevelEvent;
use crypto_scenario::bundle::management::ManagementPermissions;
use crypto_scenario::bundle::management_axes::ManagementAxisGates;
use crypto_scenario::bundle::management_conditions::PullbackProof;
use crypto_scenario::bundle::management_event_conditions::{
    PinnedVoidProof, TargetAxisProof, TargetEventProof,
};
use crypto_scenario::thesis::ThesisEmission;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StfProofSnapshot {
    pub bar: crypto_domain::bar::BarRef,
    pub swing_observed: bool,
    pub new_trail_swing: Option<Px>,
    pub pullback: Option<PullbackProof>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct VoidProofSnapshot {
    pub event: LevelEvent,
    pub close_break: Option<LevelEvent>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TargetEventSnapshot {
    pub event: LevelEvent,
    pub oriented: crypto_domain::campaign::TEvent,
    pub predecessor: Option<LevelEvent>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TargetProofSnapshot {
    pub view_id: ViewId,
    pub track_id: crypto_domain::ids::LevelTrackId,
    pub zone: ZoneBand,
    pub observed_at: Option<Ts>,
    pub close_break: Option<LevelEvent>,
    pub accepted: Option<LevelEvent>,
    pub event: Option<TargetEventSnapshot>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CheckpointMemorySnapshot {
    pub extensions: u8,
    pub reduce_used: bool,
    pub due_bars: u32,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BlueSkySnapshot {
    pub px: Px,
    pub approach_due: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ManagementSnapshot {
    pub scenario_change_refusal: Option<String>,
    pub package_stf_proof: Option<StfProofSnapshot>,
    pub package_permissions: Option<ManagementPermissions>,
    pub package_refusal: Option<String>,
    pub package_axis_gates: Option<ManagementAxisGates>,
    pub package_close_break: Option<LevelEvent>,
    pub package_thesis_death: Option<ThesisEmission>,
    pub package_pinned_touch: Option<LevelEvent>,
    pub package_break_void: Option<VoidProofSnapshot>,
    pub package_target: Option<TargetProofSnapshot>,
    pub checkpoint: Option<CheckpointMemorySnapshot>,
    pub last_proof_at: Option<Ts>,
    pub target_reached: bool,
    pub leverage: u32,
    pub promotions: Vec<PromotionRecord>,
    pub alignment: Option<Alignment>,
    pub blocking_inside: Option<Vec<ViewId>>,
    pub htf_flip_seen: Option<Ts>,
    pub pyramid_retest: Option<(u8, ZoneBand)>,
    /// L-3 (2026-10-14): absent in snapshots taken before BLUE_SKY management.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub blue_sky: Option<BlueSkySnapshot>,
    /// D-95 (2026-10-21): absent before the profit lock and while no TP1 filled.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub profit_lock: Option<ProfitLockSnapshot>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProfitLockSnapshot {
    pub tp1_px: Px,
    pub peak_px: Px,
}

impl ManagementSnapshot {
    pub(super) fn capture(m: &ManagementMemory) -> Self {
        Self {
            scenario_change_refusal: m.scenario_change_refusal.clone(),
            package_stf_proof: m.package_stf_proof.as_ref().map(|p| StfProofSnapshot {
                bar: p.bar,
                swing_observed: p.swing_observed,
                new_trail_swing: p.new_trail_swing,
                pullback: p.pullback.clone(),
            }),
            package_permissions: m.package_permissions,
            package_refusal: m.package_refusal.clone(),
            package_axis_gates: m.package_axis_gates,
            package_close_break: m.package_close_break,
            package_thesis_death: m.package_thesis_death,
            package_pinned_touch: m.package_pinned_touch,
            package_break_void: m.package_break_void.map(|p| VoidProofSnapshot {
                event: p.event,
                close_break: p.close_break,
            }),
            package_target: m.package_target.map(|p| TargetProofSnapshot {
                view_id: p.view_id,
                track_id: p.track_id,
                zone: p.zone,
                observed_at: p.observed_at,
                close_break: p.close_break,
                accepted: p.accepted,
                event: p.event.map(|e| TargetEventSnapshot {
                    event: e.event,
                    oriented: e.oriented,
                    predecessor: e.predecessor,
                }),
            }),
            checkpoint: m.checkpoint.map(|c| CheckpointMemorySnapshot {
                extensions: c.extensions,
                reduce_used: c.reduce_used,
                due_bars: c.due_bars,
            }),
            last_proof_at: m.last_proof_at,
            target_reached: m.target_reached,
            leverage: m.leverage,
            promotions: m.promotions.clone(),
            alignment: m.alignment,
            blocking_inside: m
                .blocking_inside
                .as_ref()
                .map(|set| set.iter().copied().collect()),
            htf_flip_seen: m.htf_flip_seen,
            pyramid_retest: m.pyramid_retest,
            blue_sky: m.blue_sky.map(|b| BlueSkySnapshot {
                px: b.px,
                approach_due: b.approach_due,
            }),
            profit_lock: m.profit_lock.map(|p| ProfitLockSnapshot {
                tp1_px: p.tp1_px,
                peak_px: p.peak_px,
            }),
        }
    }

    pub(super) fn restore_checked(
        self,
        limits: CampaignSnapshotLimits,
    ) -> Result<ManagementMemory, CampaignSnapshotError> {
        require(
            self.promotions.len() <= limits.max_entries
                && self.blocking_inside.as_ref().is_none_or(|s| {
                    s.len() <= limits.max_entries && s.windows(2).all(|w| w[0] < w[1])
                }),
            "management memory bounds/order",
        )?;
        require(
            [
                self.scenario_change_refusal.as_ref(),
                self.package_refusal.as_ref(),
            ]
            .into_iter()
            .flatten()
            .all(|s| s.len() <= limits.max_string_bytes),
            "management diagnostic string bounds",
        )?;
        require(
            self.blue_sky.is_none_or(|b| b.px.0 > 0),
            "BLUE_SKY target price",
        )?;
        require(
            self.profit_lock
                .is_none_or(|p| p.tp1_px.0 > 0 && p.peak_px.0 > 0),
            "profit lock prices",
        )?;
        Ok(ManagementMemory {
            scenario_change_refusal: self.scenario_change_refusal,
            package_stf_proof: self.package_stf_proof.map(|p| PackageStfProof {
                bar: p.bar,
                swing_observed: p.swing_observed,
                new_trail_swing: p.new_trail_swing,
                pullback: p.pullback,
            }),
            package_permissions: self.package_permissions,
            package_refusal: self.package_refusal,
            package_axis_gates: self.package_axis_gates,
            package_close_break: self.package_close_break,
            package_thesis_death: self.package_thesis_death,
            package_pinned_touch: self.package_pinned_touch,
            package_break_void: self.package_break_void.map(|p| PinnedVoidProof {
                event: p.event,
                close_break: p.close_break,
            }),
            package_target: self.package_target.map(|p| TargetAxisProof {
                view_id: p.view_id,
                track_id: p.track_id,
                zone: p.zone,
                observed_at: p.observed_at,
                close_break: p.close_break,
                accepted: p.accepted,
                event: p.event.map(|e| TargetEventProof {
                    event: e.event,
                    oriented: e.oriented,
                    predecessor: e.predecessor,
                }),
            }),
            checkpoint: self
                .checkpoint
                .map(|c| crypto_campaign::checkpoint::CheckpointState {
                    extensions: c.extensions,
                    reduce_used: c.reduce_used,
                    due_bars: c.due_bars,
                }),
            last_proof_at: self.last_proof_at,
            target_reached: self.target_reached,
            leverage: self.leverage,
            promotions: self.promotions,
            alignment: self.alignment,
            blocking_inside: self.blocking_inside.map(|s| s.into_iter().collect()),
            htf_flip_seen: self.htf_flip_seen,
            pyramid_retest: self.pyramid_retest,
            blue_sky: self.blue_sky.map(|b| crate::kernel::state::BlueSkyTarget {
                px: b.px,
                approach_due: b.approach_due,
            }),
            profit_lock: self.profit_lock.map(|p| crate::kernel::state::ProfitLock {
                tp1_px: p.tp1_px,
                peak_px: p.peak_px,
            }),
        })
    }
}
