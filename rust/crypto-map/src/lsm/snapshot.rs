//! Exact checkpoint representation, separate from the normal stat-e8 LSM wire contract.
use crypto_domain::error::ContractError;
use crypto_domain::ids::{BreakId, EpisodeId, LevelTrackId, TouchId, ViewId};
use crypto_domain::level::{ApproachSide, LsmPhase, LsmState, RoleChange, is_scenario_tf};
use crypto_domain::num::{Dur, Ts};
use crypto_domain::snapshot::EpisodeGeomSnapshot;
use crypto_domain::time::{Tf, TimeError};
use serde::{Deserialize, Serialize};

use super::{BarRun, LevelTrack, LsmProgress};

pub const LEVEL_TRACK_SNAPSHOT_SCHEMA: &str = "crypto.v3.LevelTrackSnapshot.v1";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LsmStateSnapshot {
    pub track_id: LevelTrackId,
    pub view_id: ViewId,
    pub stf: Tf,
    pub phase: LsmPhase,
    pub a: ApproachSide,
    pub episode_id: EpisodeId,
    pub geom: Option<EpisodeGeomSnapshot>,
    pub break_id: Option<BreakId>,
    pub accept_count: u32,
    pub dwell: u32,
    pub retest_count: u32,
    pub fail_count: u32,
    pub departure_ok: bool,
    pub pending_expire: bool,
    pub role_uncertain: bool,
    pub role_history: Vec<RoleChange>,
    pub touch_id: Option<TouchId>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LevelTrackSnapshot {
    pub schema: String,
    pub state: LsmStateSnapshot,
    pub progress: LsmProgress,
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum LevelTrackSnapshotError {
    #[error("level track snapshot: {0}")]
    Invariant(&'static str),
    #[error("level track snapshot: role history {count} exceeds limit {limit}")]
    Capacity { count: usize, limit: usize },
    #[error(transparent)]
    Geometry(#[from] ContractError),
    #[error(transparent)]
    Time(#[from] TimeError),
}

fn require(holds: bool, rule: &'static str) -> Result<(), LevelTrackSnapshotError> {
    if holds {
        Ok(())
    } else {
        Err(LevelTrackSnapshotError::Invariant(rule))
    }
}

impl LevelTrackSnapshot {
    /// Runtime bounds the native collection and the encoded checkpoint before export.
    pub fn capture(track: &LevelTrack) -> Self {
        let state = &track.state;
        Self {
            schema: LEVEL_TRACK_SNAPSHOT_SCHEMA.into(),
            state: LsmStateSnapshot {
                track_id: state.track_id,
                view_id: state.view_id,
                stf: state.stf,
                phase: state.phase,
                a: state.a,
                episode_id: state.episode_id,
                geom: state.geom.as_ref().map(EpisodeGeomSnapshot::capture),
                break_id: state.break_id,
                accept_count: state.accept_count,
                dwell: state.dwell,
                retest_count: state.retest_count,
                fail_count: state.fail_count,
                departure_ok: state.departure_ok,
                pending_expire: state.pending_expire,
                role_uncertain: state.role_uncertain,
                role_history: state.role_history.clone(),
                touch_id: state.touch_id,
            },
            progress: track.progress.clone(),
        }
    }

    pub fn restore_checked(
        self,
        captured_at: Ts,
        max_history_entries: usize,
    ) -> Result<LevelTrack, LevelTrackSnapshotError> {
        if self.state.role_history.len() > max_history_entries {
            return Err(LevelTrackSnapshotError::Capacity {
                count: self.state.role_history.len(),
                limit: max_history_entries,
            });
        }
        require(
            self.schema == LEVEL_TRACK_SNAPSHOT_SCHEMA,
            "unknown snapshot schema",
        )?;
        validate_phase(&self.state, &self.progress)?;
        validate_times(&self.state, &self.progress, captured_at)?;
        validate_history(&self.state, &self.progress)?;
        let s = self.state;
        let geom = s
            .geom
            .map(EpisodeGeomSnapshot::restore_checked)
            .transpose()?;
        Ok(LevelTrack {
            state: LsmState {
                track_id: s.track_id,
                view_id: s.view_id,
                stf: s.stf,
                phase: s.phase,
                a: s.a,
                episode_id: s.episode_id,
                geom,
                break_id: s.break_id,
                accept_count: s.accept_count,
                dwell: s.dwell,
                retest_count: s.retest_count,
                fail_count: s.fail_count,
                departure_ok: s.departure_ok,
                pending_expire: s.pending_expire,
                role_uncertain: s.role_uncertain,
                role_history: s.role_history,
                touch_id: s.touch_id,
            },
            progress: self.progress,
        })
    }
}

fn validate_phase(s: &LsmStateSnapshot, p: &LsmProgress) -> Result<(), LevelTrackSnapshotError> {
    require(is_scenario_tf(s.stf), "track sTF is 15m, 1H or 4H")?;
    let active = matches!(
        s.phase,
        LsmPhase::Testing | LsmPhase::Held | LsmPhase::BrokenProv
    );
    require(
        s.geom.is_some() == active && s.touch_id.is_some() == active,
        "phase geometry/touch lineage mismatch",
    )?;
    require(
        !active || (s.episode_id.0 > 0 && p.emitted),
        "active episode lacks identity/emission",
    )?;
    require(
        s.break_id.is_none_or(|id| id.0 > 0),
        "break identity was never started",
    )?;
    let broken = s.phase == LsmPhase::BrokenProv;
    require(
        if broken {
            s.break_id.is_some() && s.accept_count > 0
        } else {
            s.accept_count == 0
        },
        "phase accept counter/break identity mismatch",
    )?;
    require(
        broken || (!s.departure_ok && p.departure == BarRun::default()),
        "departure state belongs to BROKEN_PROV",
    )?;
    require(
        s.phase == LsmPhase::Held || (!p.separated && p.separation == BarRun::default()),
        "separation state belongs to HELD",
    )?;
    require(active || s.dwell == 0, "inactive phase carries dwell")?;
    require(
        !matches!(s.phase, LsmPhase::Idle | LsmPhase::Approaching)
            || !s.pending_expire
            || p.expire_next_close,
        "live inactive phase carries pending expiry",
    )?;
    require(
        !p.expire_next_close || s.pending_expire,
        "a deferred expiry belongs to a pending zone",
    )?;
    require(
        !p.awaiting_departure || matches!(s.phase, LsmPhase::Idle | LsmPhase::Approaching),
        "a departure wait belongs to a live phase",
    )?;
    require(
        p.bound.is_none_or(|band| band.lo <= band.hi),
        "bound band is reversed",
    )
}

fn validate_times(
    s: &LsmStateSnapshot,
    p: &LsmProgress,
    captured_at: Ts,
) -> Result<(), LevelTrackSnapshotError> {
    require(
        p.last_stf_close.is_some() == p.prev_stf_close.is_some(),
        "finalized close cursor/price presence mismatch",
    )?;
    require(
        p.prev_stf_close.is_none_or(|price| price.0 > 0),
        "previous close is nonpositive",
    )?;
    for at in [p.last_stf_close, p.gap_reported].into_iter().flatten() {
        require(
            at <= captured_at && s.stf.is_bar_open(at)?,
            "sTF cursor is future or off-grid",
        )?;
    }
    if let Some(at) = p.last_intrabar_close {
        require(
            at <= captured_at && at.0.rem_euclid(Dur::MINUTE.0) == 0,
            "intrabar cursor is future or off-grid",
        )?;
    }
    require(
        p.last_stf_close
            .is_none_or(|last| p.last_intrabar_close.is_some_and(|at| last <= at)),
        "intrabar cursor precedes the finalized close",
    )?;
    // A reported gap can be newer than the last finalized close, and stays recorded after
    // later finalized/intrabar bars. Do not turn it into an applied-bar watermark.
    Ok(())
}

fn validate_history(s: &LsmStateSnapshot, p: &LsmProgress) -> Result<(), LevelTrackSnapshotError> {
    require(
        s.role_history
            .windows(2)
            .all(|pair| pair[0].to == pair[1].from && pair[0].at < pair[1].at),
        "role history is not a strictly ordered flip chain",
    )?;
    for change in &s.role_history {
        require(
            change.from != change.to
                && s.stf.is_bar_open(change.at)?
                && p.last_stf_close.is_some_and(|last| change.at <= last),
            "role change is non-flipping, off-grid or later than the finalized cursor",
        )?;
    }
    // Continuity can re-key view_id while track_id remains unchanged; identity drift can keep
    // episode_id and break_id in a fresh IDLE track. Neither identity is recomputed/reset here.
    Ok(())
}
