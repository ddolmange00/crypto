//! Map/LSM lane and scenario-book checkpoint section. History, sweeps, event/feed tails and
//! context producers are separate owners and must be restored at the same cut by full recovery.
use super::*;
use crypto_domain::level::LsmPhase;
use crypto_domain::snapshot::{SnapshotLimits, TrendContextSnapshot};
use crypto_map::lsm::LsmBookSnapshot;
use crypto_map::snapshot::ViewSetSnapshot;
use crypto_scenario::book::snapshot::ScenarioBookSnapshot;
use crypto_scenario::bundle::facts::TrendObservation;
use serde::{Deserialize, Serialize};

fn refuse(error: impl std::fmt::Display) -> DumpError {
    DumpError::History(format!("book snapshot: {error}"))
}
fn require(ok: bool, rule: &'static str) -> Result<(), DumpError> {
    if ok { Ok(()) } else { Err(refuse(rule)) }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrendSnapshot {
    pub tf: Tf,
    pub value: Option<TrendContextSnapshot>,
    pub available_at: Ts,
    pub valid_until: Ts,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LaneBooksSnapshot {
    pub stf: Tf,
    pub trend: Option<TrendSnapshot>,
    pub lsm: LsmBookSnapshot,
    pub views: Option<ViewSetSnapshot>,
    pub pending: Vec<LevelEvent>,
    pub fed: bool,
    /// Native dropped states are EXPIRED: no geometry remains, so their normal wire is exact.
    pub dropped: Vec<LsmState>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DriverBooksSnapshot {
    pub schema: String,
    pub captured_at: Ts,
    pub symbol: Symbol,
    pub config_hash: Digest32,
    pub map_revision: u64,
    pub lanes: Vec<LaneBooksSnapshot>,
    pub scenario: ScenarioBookSnapshot,
}

struct PreparedLane {
    lsm: LsmBook,
    views: Option<ViewSet>,
    trend: Option<TrendObservation>,
    pending: Vec<LevelEvent>,
    fed: bool,
    dropped: BTreeMap<LevelTrackId, LsmState>,
}
pub(crate) struct PreparedBooks {
    lanes: Vec<PreparedLane>,
    scenario: ScenarioBook,
    map_revision: u64,
}

impl ScenarioDriver<'_> {
    pub fn capture_books_snapshot(&self, at: Ts) -> Result<DriverBooksSnapshot, DumpError> {
        Ok(DriverBooksSnapshot {
            schema: "crypto.v3.DriverBooksSnapshot.v1".into(),
            captured_at: at,
            symbol: self.settings.symbol,
            config_hash: self.settings.config_hash,
            map_revision: self.map_revision,
            lanes: self
                .lanes
                .iter()
                .map(|l| LaneBooksSnapshot {
                    stf: l.stf,
                    trend: l.trend.map(|t| TrendSnapshot {
                        tf: t.tf,
                        value: t.value.as_ref().map(TrendContextSnapshot::capture),
                        available_at: t.available_at,
                        valid_until: t.valid_until,
                    }),
                    lsm: l.lane.lsm.capture_snapshot(at),
                    views: l.lane.views.as_ref().map(|v| v.capture_snapshot(at)),
                    pending: l.pending.clone(),
                    fed: l.fed,
                    dropped: l.dropped.values().cloned().collect(),
                })
                .collect(),
            scenario: self.scenario.capture_snapshot(at).map_err(refuse)?,
        })
    }

    pub(crate) fn prepare_books_snapshot(
        &self,
        s: DriverBooksSnapshot,
        at: Ts,
        limits: SnapshotLimits,
    ) -> Result<PreparedBooks, DumpError> {
        require(
            s.schema == "crypto.v3.DriverBooksSnapshot.v1"
                && s.captured_at == at
                && s.symbol == self.settings.symbol
                && s.config_hash == self.settings.config_hash
                && s.lanes.len() == self.lanes.len(),
            "driver identity/cut/lane count differs",
        )?;
        let scenario =
            ScenarioBook::restore_snapshot_checked(s.scenario, at, limits).map_err(refuse)?;
        require(
            scenario.read_open_card_ids().iter().all(|id| {
                scenario.read_card(*id).ok().flatten().is_some_and(|c| {
                    c.card.symbol == s.symbol && self.settings.stfs.contains(&c.card.scenario_tf)
                })
            }),
            "scenario owner differs from driver",
        )?;
        let mut lanes = Vec::with_capacity(s.lanes.len());
        for (saved, original) in s.lanes.into_iter().zip(&self.lanes) {
            require(
                saved.stf == original.stf
                    && saved.lsm.symbol == s.symbol
                    && saved.lsm.stf == saved.stf
                    && saved.pending.len() <= limits.max_entries
                    && saved.dropped.len() <= limits.max_entries,
                "lane ownership/allocation differs",
            )?;
            let lsm = LsmBook::restore_snapshot_checked(saved.lsm, at, limits.max_entries)
                .map_err(refuse)?;
            let views = saved
                .views
                .map(|v| ViewSet::restore_snapshot_checked(v, at, limits.max_entries))
                .transpose()
                .map_err(refuse)?;
            require(
                match &views {
                    Some(v) => {
                        v.symbol == s.symbol
                            && v.stf == saved.stf
                            && lsm.last_close == Some(v.decision_at)
                    }
                    None => lsm.last_close.is_none() && lsm.tracks.is_empty(),
                },
                "lane view revision differs from LSM cursor",
            )?;
            let trend = saved
                .trend
                .map(|t| {
                    Ok::<_, DumpError>(TrendObservation {
                        tf: t.tf,
                        value: t
                            .value
                            .map(TrendContextSnapshot::restore_checked)
                            .transpose()
                            .map_err(refuse)?,
                        available_at: t.available_at,
                        valid_until: t.valid_until,
                    })
                })
                .transpose()?;
            require(
                trend.is_none_or(|t| {
                    t.tf == saved.stf
                        && t.available_at <= at
                        && t.valid_until > t.available_at
                        && t.value.is_none_or(|v| v.tf == saved.stf)
                }),
                "lane trend time/TF differs",
            )?;
            require(
                saved.pending.iter().all(|e| {
                    e.stf == saved.stf
                        && e.bar_ref.symbol == s.symbol
                        && e.bar_ref.close_time <= e.available_at
                        && e.available_at <= at
                }),
                "future/foreign pending lane event",
            )?;
            require(
                saved
                    .dropped
                    .windows(2)
                    .all(|w| w[0].track_id < w[1].track_id)
                    && saved.dropped.iter().all(|d| {
                        d.stf == saved.stf
                            && d.phase == LsmPhase::Expired
                            && d.geom.is_none()
                            && d.touch_id.is_none()
                            && d.dwell == 0
                            && d.accept_count == 0
                            && !d.departure_ok
                            && d.role_history.len() <= limits.max_entries
                            && d.role_history.iter().all(|r| r.at <= at)
                    }),
                "invalid dropped lane state",
            )?;
            lanes.push(PreparedLane {
                lsm,
                views,
                trend,
                pending: saved.pending,
                fed: saved.fed,
                dropped: saved.dropped.into_iter().map(|d| (d.track_id, d)).collect(),
            });
        }
        Ok(PreparedBooks {
            lanes,
            scenario,
            map_revision: s.map_revision,
        })
    }

    pub(crate) fn apply_books_snapshot(&mut self, s: PreparedBooks) {
        for (lane, s) in self.lanes.iter_mut().zip(s.lanes) {
            lane.lane.lsm = s.lsm;
            lane.lane.views = s.views;
            lane.trend = s.trend;
            lane.pending = s.pending;
            lane.fed = s.fed;
            lane.dropped = s.dropped;
        }
        self.scenario = s.scenario;
        self.map_revision = s.map_revision;
    }
}
